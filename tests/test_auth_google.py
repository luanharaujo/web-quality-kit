#!/usr/bin/env python3
"""Proof of rule A8 of the login check (sign in with Google): the good example
passes, the bad one is caught on every item, each rule is caught alone when the
good example loses it, and other honest ways to write the same thing pass."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = os.path.join(ROOT, "scripts")
CASES = os.path.join(ROOT, "tests", "cases", "auth_google")
sys.path.insert(0, S)
import auth_check as ac  # noqa: E402

fails = 0
START, BACK = "GET /auth/google", "GET /auth/google/callback"
G, O, L, W, P = "src/auth/google.ts", "src/auth/oidc.ts", "src/auth/log.ts", "wrangler.jsonc", "src/preview.ts"
FLOW = ".github/workflows/deploy.yml"


def check(name, cond, detail=""):
    global fails
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    fails += 0 if cond else 1


def load(variant="good"):
    return json.load(open(os.path.join(CASES, variant, ".quality", "auth.json")))


def app(*edits):
    """A copy of the good example with (file, old, new) edits."""
    root = os.path.join(tempfile.mkdtemp(), "app")
    shutil.copytree(os.path.join(CASES, "good"), root)
    for f, old, text in edits:
        p = os.path.join(root, f)
        t = open(p).read()
        assert old in t, (f, old)
        open(p, "w").write(t.replace(old, text))
    return root


def put(root, name, text):
    p = os.path.join(root, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)


def run(root, cfg=None, dynamic=True):
    return ac.check(cfg or load(), root, True, dynamic, "someone/site")


def ids(res):
    return {f["id"] for f in res["findings"]}


def panel(result):
    head = os.path.join(tempfile.mkdtemp(), "h.json")
    json.dump({"kit": 1, "metrics": {"auth": result}}, open(head, "w"))
    p = subprocess.run([sys.executable, os.path.join(S, "web_health.py"), "compare", "-", head], capture_output=True, text=True)
    return p.returncode, p.stdout


# --- good ---------------------------------------------------------------------------
good = run(app())
check("good: no errors, no findings", good["errors"] == [] and good["findings"] == [], good["errors"] + good["findings"])
check("good: no Turnstile asked of the two routes", not any(i.startswith("A3") for i in ids(good)))
check("good: no server is started for the two routes", good["checks"] == [], good["checks"])
rc, out = panel(good)
check("good: panel green, the two exceptions listed, policy A0-A8",
      rc == 0 and "🔴" not in out and f"no_dynamic:{BACK}" in out and "A0-A8" in out, out)

# --- without a server the server checks cannot run: the exception is needed -------------------
c = load()
c["exceptions"] = []
want = {f"A0:escape:no_dynamic:{START}", f"A0:escape:no_dynamic:{BACK}"}
check("no server: without the exceptions both routes fail", ids(run(app(), c)) == want, ids(run(app(), c)))
c = load()
c["server"] = {"start": "exit 1", "url": "http://127.0.0.1:{port}"}
res = run(app(), c)
check("server declared and the exceptions kept: nothing is started", res["findings"] == [] and res["errors"] == [], res)

# --- bad: every item ----------------------------------------------------------------------
bad = run(os.path.join(CASES, "bad"), load("bad"))
got = ids(bad)
for i in [f"A2:{START}", f"A2:{BACK}", f"A6:{START}", f"A6:console:{BACK}"] + [f"A8:{x}" for x in (
        f"endpoint:{START}", f"response-type:{START}", f"response-mode:{START}", f"scope:{START}", f"state:{START}",
        f"nonce:{START}", f"pkce:{START}", f"redirect-uri:{START}", f"order-ratelimit:{BACK}", f"order-state:{BACK}",
        f"order-d1:{BACK}", f"token-redirect:{BACK}", f"token-timeout:{BACK}", f"client-secret:{BACK}", f"pkce:{BACK}",
        f"redirect-uri:{BACK}", f"iss:{BACK}", f"aud:{BACK}", f"nonce:{BACK}", f"exp:{BACK}", f"cache-control:{BACK}",
        f"referrer-policy:{BACK}", f"event:{BACK}", "override-wrangler:wrangler.toml", f"override-guard:{BACK}", f"log-private:{BACK}",
        "token-stored:src/index.ts", "token-stored:src/schema.sql", "token-kept:src/index.ts", "browser-token:src/index.ts",
        "invocation-logs:wrangler.toml", "fake-in-production:src/index.ts", "fake-shipped", "fake-marker", "fake-host",
        "fake-ci", "fake-live")]:
    check(f"bad: caught: {i}", i in got, sorted(got))
check("bad: every message is readable and says where", all(len(f["msg"]) > 30 and f["where"] for f in bad["findings"]))
rc, out = panel(bad)
check("bad: panel red, exit 1", rc == 1 and "🔴" in out and "sign in with Google" in out, out[:300])

# --- one rule at a time: exactly that finding -------------------------------------------------
FRESH = "const state = randomToken();"
LIMITED = '  if (await limited(c, "callback")) return c.text("Try again in a minute.", 429, { "Retry-After": "60" });\n'
STATE = '  if (!state || !savedState || !sameText(state, savedState)) return refuse("state");\n'
EXCHANGE = "  const idToken = await exchangeCode(c.env, code, verifier);\n"
CLAIMS = "  const claims = checkClaims(idToken, c.env.GOOGLE_CLIENT_ID, savedNonce);\n"
SESSION = "  await startSession(c, claims);\n"
SAVE = '  await c.env.DB.prepare("SELECT 1").first();\n'
for what, want, edits in [
        ("another authorization endpoint", f"endpoint:{START}", [(G, "/o/oauth2/v2/auth", "/o/oauth2/auth")]),
        ("implicit flow", f"response-type:{START}", [(G, 'response_type: "code"', 'response_type: "code id_token"')]),
        ("response_mode form_post", f"response-mode:{START}", [(G, 'response_type: "code"', 'response_type: "code", response_mode: "form_post"')]),
        ("an extra scope", f"scope:{START}", [(G, "openid email profile", "openid email profile https://www.googleapis.com/auth/drive")]),
        ("a missing scope", f"scope:{START}", [(G, "openid email profile", "openid email")]),
        ("a scope from the request", f"scope:{START}", [(G, '"openid email profile"', 'c.req.query("scope")')]),
        ("no state", f"state:{START}", [(G, "    state,\n    nonce,", "    nonce,")]),
        ("a fixed state", f"state:{START}", [(G, "    state,\n    nonce,", '    state: "1",\n    nonce,')]),
        ("no nonce", f"nonce:{START}", [(G, "    state,\n    nonce,", "    state,")]),
        ("no code_challenge", f"pkce:{START}", [(G, "    code_challenge: await sha256url(verifier),\n", "")]),
        ("PKCE plain", f"pkce:{START}", [(G, '"S256"', '"plain"')]),
        ("redirect_uri from the request's address", f"redirect-uri:{START}",
         [(G, "redirect_uri: c.env.GOOGLE_REDIRECT_URI", 'redirect_uri: new URL("/auth/google/callback", c.req.url).href')]),
        ("redirect_uri from the Host header through a name", f"redirect-uri:{START}",
         [(G, FRESH, 'const host = c.req.header("host");\n  const back = `https://${host}/auth/google/callback`;\n  ' + FRESH),
          (G, "redirect_uri: c.env.GOOGLE_REDIRECT_URI", "redirect_uri: back")]),
        ("redirect_uri from the request in the exchange", f"redirect-uri:{BACK}",
         [(G, "exchangeCode(c.env, code, verifier)", "exchangeCode(c.env, code, verifier, c.req.url)"),
          (O, "verifier: string): Promise", "verifier: string, back: string): Promise"),
          (O, "redirect_uri: env.GOOGLE_REDIRECT_URI", "redirect_uri: back")]),
        ("redirect_uri to another path", f"redirect-uri:{START}",
         [(G, "redirect_uri: c.env.GOOGLE_REDIRECT_URI", 'redirect_uri: "https://example.org/other"')]),
        ("the state never compared", f"state:{BACK}", [(G, "!state || !savedState || !sameText(state, savedState)", "!state || !savedState")]),
        ("the state compared with a fixed text", f"state:{BACK}", [(G, "!sameText(state, savedState)", 'state !== "1"')]),
        ("the state compared before the rate limit", f"order-ratelimit:{BACK}",
         [(G, LIMITED, ""), (G, STATE, STATE + LIMITED)]),
        ("the state compared after the exchange", f"order-state:{BACK}", [(G, STATE, ""), (G, EXCHANGE, EXCHANGE + STATE)]),
        ("D1 before the exchange", f"order-d1:{BACK}", [(G, STATE, STATE + SAVE)]),
        ("D1 before the claims", f"order-d1:{BACK}", [(G, CLAIMS, SAVE + CLAIMS)]),
        ("the session made before the claims", f"order-d1:{BACK}", [(G, SESSION, ""), (G, CLAIMS, SESSION + CLAIMS)]),
        ("another token endpoint", f"token-endpoint:{BACK}", [(O, "https://oauth2.googleapis.com/token", "https://login.example.net/token")]),
        ("a token endpoint from another variable", f"token-endpoint:{BACK}", [(O, "fetch(googleAddress(TOKEN_URL, env.GOOGLE_OIDC_URL)", "fetch(env.TOKEN ?? TOKEN_URL")]),
        ("redirects followed", f"token-redirect:{BACK}", [(O, '    redirect: "manual",\n', "")]),
        ("redirect: follow", f"token-redirect:{BACK}", [(O, 'redirect: "manual"', 'redirect: "follow"')]),
        ("no time limit", f"token-timeout:{BACK}", [(O, "    signal: AbortSignal.timeout(5000),\n", "")]),
        ("no client_secret", f"client-secret:{BACK}", [(O, "      client_secret: env.GOOGLE_CLIENT_SECRET,\n", "")]),
        ("client_secret in the source", f"client-secret:{BACK}", [(O, "client_secret: env.GOOGLE_CLIENT_SECRET", 'client_secret: "example"')]),
        ("client_secret as a wrangler variable", f"client-secret:{BACK}", [(W, '"vars": {\n    "GOOGLE_CLIENT_ID"', '"vars": {\n    "GOOGLE_CLIENT_SECRET": "example",\n    "GOOGLE_CLIENT_ID"')]),
        ("no code_verifier", f"pkce:{BACK}", [(O, "      code_verifier: verifier,\n", "")]),
        ("another grant", f"grant-type:{BACK}", [(O, 'grant_type: "authorization_code"', 'grant_type: "refresh_token"')]),
        ("iss not checked", f"iss:{BACK}", [(O, "  if (!ISSUERS.includes(claims.iss)) return null;\n", "")]),
        ("another issuer", f"iss:{BACK}", [(O, '"accounts.google.com"]', '"accounts.google.com", "https://login.example.net"]')]),
        ("aud not checked", f"aud:{BACK}", [(O, "  if (claims.aud !== clientId) return null;\n", "")]),
        ("aud only tested for its type", f"aud:{BACK}", [(O, "claims.aud !== clientId", 'typeof claims.aud !== "string"')]),
        ("aud compared with something else", f"aud:{BACK}", [(G, "checkClaims(idToken, c.env.GOOGLE_CLIENT_ID,", 'checkClaims(idToken, c.req.query("client"),')]),
        ("exp not checked", f"exp:{BACK}", [(O, " || claims.exp + SKEW_SECONDS < Date.now() / 1000", "")]),
        ("exp with a tolerance of an hour", f"exp:{BACK}", [(O, "SKEW_SECONDS = 60", "SKEW_SECONDS = 60 * 60")]),
        ("exp in milliseconds with a tolerance of 5 minutes", f"exp:{BACK}",
         [(O, "claims.exp + SKEW_SECONDS < Date.now() / 1000", "claims.exp * 1000 < Date.now() - 300_000")]),
        ("nonce not compared", f"nonce:{BACK}", [(O, "!savedNonce || claims.nonce !== savedNonce", "!savedNonce || !claims.nonce")]),
        ("the callback may be cached", f"cache-control:{BACK}", [(G, '  c.header("Cache-Control", "no-store");\n', "")]),
        ("the callback leaks its address", f"referrer-policy:{BACK}", [(G, '"no-referrer"', '"no-referrer-when-downgrade"')]),
        ("the override without its check", None, [(O, 'if (u.protocol === "http:" && (u.hostname === "127.0.0.1" || u.hostname === "localhost")) {', "{")]),
        ("the override in wrangler", f"override-wrangler:{W}", [(W, '"vars": {\n    "GOOGLE_CLIENT_ID"', '"vars": {\n    "GOOGLE_OIDC_URL": "http://127.0.0.1:1",\n    "GOOGLE_CLIENT_ID"')]),
        ("a refresh token kept", "token-stored:src/auth/session.ts", [("src/auth/session.ts", "INTO sessions (token_hash,", "INTO sessions (refresh_token, token_hash,")]),
        ("an id token in the log", f"token-kept:{O}", [(O, "  return id_token ?? null;", "  console.log(id_token);\n  return id_token ?? null;")]),
        ("the whole answer in a store", f"token-kept:{O}",
         [(O, "  return id_token ?? null;", '  const all: any = {};\n  const t = all.access_token;\n  await env.KV.put("k", JSON.stringify(all));\n  return id_token ?? null;')]),
        ("a token renamed in the log", f"token-kept:{O}", [(O, "  return id_token ?? null;", "  const kept = all.access_token;\n  console.log(kept);\n  return id_token ?? null;")]),
        ("the Google button", "browser-token:src/app.ts", [("src/app.ts", "<h1>Example</h1>", "<script src='https://accounts.google.com/gsi/client'></script>")]),
        ("the event without its method", None, [(L, 'auth_method: "google_oidc", ', "")]),
        ("invocation_logs on", f"invocation-logs:{W}", [(W, '"invocation_logs": false', '"invocation_logs": true')]),
        ("invocation_logs not set", f"invocation-logs:{W}", [(W, ', "invocation_logs": false', "")]),
        ("invocation_logs lost in an environment", f"invocation-logs:{W}", [(W, '      "main": "src/preview.ts",', '      "main": "src/preview.ts",\n      "observability": { "enabled": true },')]),
        ("the fake login without a host check", "fake-host", [(P, "  if (!HOSTS.test(new URL(c.req.url).hostname)) return c.notFound();\n", "")]),
        ("the marker not in the file", "fake-marker", [(P, "fake-login-7c1e", "something-else")]),
        ("no CI step for the marker", "fake-ci", [("scripts/check_bundle.sh", "fake-login-7c1e", "other")]),
        ("the marker only in a comment of the script", "fake-ci", [("scripts/check_bundle.sh", "if grep", "# fake-login-7c1e\nif grep"), ("scripts/check_bundle.sh", '-rq "fake-login-7c1e"', '-rq "other"')]),
        ("no 404 after the deploy", "fake-live", [(FLOW, "= 404", "= 200")])]:
    res = run(app(*edits))
    got = ids(res)
    if want is None:
        expect = {f"A8:override-guard:{START}", f"A8:override-guard:{BACK}"} if "override" in what else {f"A8:event:{START}", f"A8:event:{BACK}"}
    else:
        expect = {f"A8:{want}"} | ({f"A8:log-private:{BACK}"} if "in the log" in what else set())
    check(f"caught: {what}", got == expect and res["errors"] == [], (sorted(got), res["errors"]))

# Checked, and then nobody looks at the result.
CMP = "  if (claims.aud !== clientId) return null;\n"
for what, want, edits in [
        ("the state compared for nothing", "ignored-state", [(G, "!state || !savedState || !sameText(state, savedState)", "!state || !savedState"), (G, EXCHANGE, "  sameText(state, savedState);\n" + EXCHANGE)]),
        ("the state's result in a name nobody reads", "ignored-state", [(G, "!state || !savedState || !sameText(state, savedState)", "!state || !savedState"), (G, EXCHANGE, "  const same = state === savedState;\n" + EXCHANGE)]),
        ("the rate limit's result thrown away", "ignored-ratelimit", [(G, LIMITED, '  await limited(c, "callback");\n')]),
        ("aud compared for nothing", "ignored-aud", [(O, CMP, "  const other = claims.aud !== clientId;\n")]),
        ("the claims' result thrown away", None, [(G, CLAIMS, CLAIMS.replace("const claims = ", "")), (G, '  if (!claims) return refuse("claims");\n', ""), (G, "startSession(c, claims)", 'startSession(c, { sub: "1" })')])]:
    got = ids(run(app(*edits)))
    want = {f"A8:{want}:{BACK}"} if want else {f"A8:ignored-{x}:{BACK}" for x in ("iss", "aud", "nonce", "exp")}
    check(f"caught: {what}", got == want, sorted(got))
for what, edits in [
        ("a result with a name, read by an if", [(O, CMP, "  const other = claims.aud !== clientId;\n  if (other) return null;\n")]),
        ("every claim in one named result", [(O, CMP, ""), (O, "  return claims.sub ? claims : null;", "  const ok = claims.aud === clientId && claims.sub;\n  return ok ? claims : null;")]),
        ("the same name in another function", [(O, "  return id_token ?? null;\n}", "  const data: any = {};\n  const t = data.id_token;\n  return id_token ?? t;\n}\n\nexport function save(db: any) {\n  const data = 1;\n  return db.prepare(\"x\").bind(data);\n}")]),
        ("the same parameter name in another function", [(O, "  return id_token ?? null;\n}", "  return id_token ?? null;\n}\n\nexport const read = (data: any) => { return data.id_token; };\nexport const save = (db: any, data: any) => { return db.prepare(\"x\").bind(data); };\n")])]:
    res = run(app(*edits))
    check(f"passes: {what}", res["findings"] == [], res["findings"])

# A refusal that does not leave the handler is not a refusal.
for what, want, edits in [
        ("the state refused without return", ["state"], [(G, 'return refuse("state");', 'refuse("state");')]),
        ("the claims refused without return", ["iss", "aud", "nonce", "exp"], [(G, 'return refuse("claims");', 'refuse("claims");')]),
        ("the rate limit's answer only logged", ["ratelimit"], [(G, 'if (await limited(c, "callback")) return c.text(', 'if (await limited(c, "callback")) c.text(')])]:
    got = ids(run(app(*edits)))
    check(f"caught: {what}", got == {f"A8:ignored-{x}:{BACK}" for x in want}, sorted(got))
for what, edits in [
        ("the sign-in inside the block", [(G, '  if (!claims) return refuse("claims");\n  await startSession(c, claims);\n',
                                           '  if (claims) {\n    await startSession(c, claims);\n  } else {\n    return refuse("claims");\n  }\n')]),
        ("a result set by an if, read by another", [(O, CMP, "  let ok = true;\n  if (claims.aud !== clientId) ok = false;\n  if (!ok) return null;\n")])]:
    res = run(app(*edits))
    check(f"passes: {what}", res["findings"] == [], res["findings"])

# Another integration's token is not Google's.
root = app()
put(root, "src/crm.ts", "export async function sync(env: any) {\n  const { access_token } = await (await fetch(\"https://crm.example.net/t\")).json();\n"
    '  await env.KV.put("crm", access_token);\n}\n')
res = run(root)
check("passes: the token of another integration", res["findings"] == [], res["findings"])
got = ids(run(app((O, "  return id_token ?? null;", "  keep(env, id_token);\n  return id_token ?? null;"),
                  (O, "export async function exchangeCode", "function keep(env: any, value: any) {\n  env.KV.put(\"k\", value);\n}\n\nexport async function exchangeCode"))))
check("caught: a token kept by a helper under another name", got == {f"A8:token-kept:{O}"}, sorted(got))

# A route registered with a list of functions, as a second registration.
got = ids(run(app(("src/app.ts", "  return app;", '  app.get("/auth/google/callback", [async (c: any) => c.text("ok")]);\n  return app;'))))
check("caught: a second registration with a list of functions", f"A8:state:{BACK}" in got, sorted(got))

# A script of package.json counts only when the workflow runs it.
moved = [(FLOW, "bash scripts/check_bundle.sh", "true")]
for what, command, want in [("a script nobody runs", "true", {"A8:fake-ci"}), ("a script the workflow runs", "npm run bundle", set()),
                            ("npm with a flag", "npm --prefix . run bundle", set()), ("yarn by name", "yarn bundle", set()),
                            ("run-s", "run-s lint bundle", set()), ("another npm command with the name", "npm view bundle", {"A8:fake-ci"})]:
    root = app((FLOW, "bash scripts/check_bundle.sh", command))
    put(root, "package.json", '{"scripts": {"bundle": "bash scripts/check_bundle.sh"}}')
    got = ids(run(root))
    check(f"package.json: {what}", got == want, sorted(got))

asked = ac.auth_google.Check.asked
check("package.json: `npm ci` does not run the script ci, `npm test` runs test", not asked("ci", "npm ci")
      and asked("test", "npm test") and asked("test", "npm t") and asked("start", "npm start") and not asked("view", "npm view x"))

# Sign in with Google found and not declared.
c = load()
c.update(methods=["passkey"], routes=[{"route": "POST /login", "kind": "login"}])
got = ids(run(app(), c))
check("caught: sign in with Google not declared", "A0:google-undeclared" in got, sorted(got))
root = app()
put(root, "only/drive.js", 'const u = "https://accounts.google.com/o/oauth2/v2/auth?scope=https://www.googleapis.com/auth/drive";\n')
check("an integration without openid is not a login", not ac.detect_login(root, [os.path.join(root, "only/drive.js")]))
check("an authorization address with openid is one", ac.detect_login(root, [os.path.join(root, G)])[0][0] == "Sign in with Google")

IN = "  const code = c.req.query(\"code\");\n"
BOTH = [f"redirect-uri:{x}" for x in (START, BACK)]
URI = '"GOOGLE_REDIRECT_URI": "https://example.org/auth/google/callback"'
AUD, EXP = "claims.aud !== clientId", "claims.exp + SKEW_SECONDS < Date.now() / 1000"
LIVE = '"env": {\n    "production": { "vars": { "GOOGLE_CLIENT_ID": "x"%s } },'
for what, want, edits in [
        ("another client accepted in aud", [f"aud:{BACK}"], [(O, AUD, '![clientId, "other.apps.googleusercontent.com"].includes(claims.aud)')]),
        ("exp compared with zero", [f"exp:{BACK}"], [(O, EXP, "claims.exp <= 0")]),
        ("a long tolerance through two names", [f"exp:{BACK}"],
         [(O, "  let claims: Claims;", "  const LONG = 86400;\n  const now = Date.now() / 1000;\n  const oldest = now - LONG;\n  let claims: Claims;"), (O, EXP, "claims.exp < oldest")]),
        ("two tolerances added up", [f"exp:{BACK}"], [(O, EXP, "claims.exp + 60 < Date.now() / 1000 - 60")]),
        ("a tolerance from env", [f"exp:{BACK}"], [(O, "SKEW_SECONDS = 60", "SKEW_SECONDS = Number(env.SKEW)")]),
        ("a tolerance from a package", [f"exp:{BACK}"], [(O, EXP, "claims.exp + skew() < Date.now() / 1000")]),
        ("a rate limit with a fixed key", [f"ratelimit-key:{x}" for x in (START, BACK)], [(G, '`${route}:${c.req.header("cf-connecting-ip") ?? ""}`', "route")]),
        ("a rate limit by a header the client writes", [f"ratelimit-key:{x}" for x in (START, BACK)], [(G, "cf-connecting-ip", "x-forwarded-for")]),
        ("the address in the log", [f"log-private:{BACK}", f"log-address:{G}"], [(G, IN, IN + "  console.log(c.req.url);\n")]),
        ("the whole query in the log", [f"log-private:{BACK}", f"log-address:{G}"], [(G, IN, IN + "  console.log(c.req.query());\n")]),
        ("the state in the log", [f"log-private:{BACK}", f"log-address:{G}"], [(G, IN, IN + '  console.error("bad", c.req.query("state"));\n')]),
        ("the state in the log, by its name", [f"log-private:{BACK}"], [(G, IN, IN + '  console.error("bad", state);\n')]),
        ("the claims in the log", [f"log-private:{BACK}"], [(G, SESSION, SESSION + "  console.log(claims);\n")]),
        ("the address logged by a middleware", ["log-address:src/app.ts"], [("src/app.ts", "  return app;", '  app.use("*", async (c, next) => { console.log(c.req.url); await next(); });\n  return app;')]),
        ("hono/logger", ["log-address:src/app.ts"], [("src/app.ts", 'import { Hono } from "hono";', 'import { Hono } from "hono";\nimport { logger } from "hono/logger";')]),
        ("traces on", [f"traces:{W}"], [(W, '"observability": {', '"observability": {\n    "traces": { "enabled": true },')]),
        ("redirect_uri in a variable nobody sets", BOTH, [(W, URI + ",", "")]),
        ("redirect_uri missing in one production environment", BOTH, [(W, '"env": {', LIVE % "")]),
        ("redirect_uri with a longer path", BOTH, [(W, URI, URI.replace("org/", "org/x/"))]),
        ("redirect_uri without a scheme", BOTH, [(W, URI, URI.replace("https://", ""))]),
        ("redirect_uri with a query", BOTH, [(W, URI, URI[:-1] + '?a=1"')]),
        ("localhost in production", BOTH, [(W, URI, URI.replace("https://example.org", "http://localhost:8787"))])]:
    got = ids(run(app(*edits)))
    check(f"caught: {what}", got == {f"A8:{x}" for x in want}, sorted(got))
for what, edits in [
        ("redirect_uri set in every production environment", [(W, '"env": {', LIVE % (", " + URI))]),
        ("the status of the exchange in the log", [(O, "  if (!answer || answer.status", '  console.log("exchange", answer?.status);\n  if (!answer || answer.status')]),
        ("the clock in a function", [(O, "/** The token came", "const now = () => Math.floor(Date.now() / 1000);\n\n/** The token came"), (O, EXP, "claims.exp < now() - 60")]),
        ("the client's address in a function", [(G, "/** The cheap", 'const ip = (c: Ctx) => c.req.header("cf-connecting-ip") ?? "";\n\n/** The cheap'), (G, '${c.req.header("cf-connecting-ip") ?? ""}', "${ip(c)}")])]:
    res = run(app(*edits))
    check(f"passes: {what}", res["findings"] == [], res["findings"])

for what, want, edits in [
        ("no rate limit in the start", {f"A2:{START}"}, [(G, '  if (await limited(c, "start")) return c.text("Try again in a minute.", 429, { "Retry-After": "60" });\n', "")]),
        ("no rate limit in the callback", {f"A2:{BACK}", f"A8:order-ratelimit:{BACK}"}, [(G, LIMITED, "")]),
        ("D1 before the rate limit", {f"A2:{BACK}:order", f"A8:order-d1:{BACK}"}, [(G, LIMITED, SAVE + LIMITED)]),
        ("an e-mail in the event", {i for x in (START, BACK) for i in (f"A6:event:{x}:email", f"A6:console:{x}")}, [(L, "result, risk, reason }))", "result, risk, reason, email: 1 }))")]),
        ("the claims checked before the exchange", {f"A8:order-{x}:{BACK}" for x in ("iss", "aud", "nonce", "exp")},
         [(G, CLAIMS, ""), (G, EXCHANGE, CLAIMS.replace("idToken", "code") + EXCHANGE)])]:
    got = ids(run(app(*edits)))
    check(f"caught: {what}", got == want, sorted(got))

# The fake login in production, by an `if` or by an import.
root = app(("src/index.ts", 'import { createApp } from "./app";', 'import { createApp } from "./app";\nimport { MARKER } from "./preview";'))
check("caught: production imports the fake login", "A8:fake-shipped" in ids(run(root)), ids(run(root)))
root = app(("src/app.ts", "  return app;", '  app.post("/x", (c) => (c.env.DEV ? devLogin(c) : c.notFound()));\n  return app;'))
check("caught: a fake login behind an `if`", ids(run(root)) == {"A8:fake-in-production:src/app.ts"}, ids(run(root)))
c = load()
c["fake_login"] = False
got = ids(run(app(), c))
check("caught: fake_login false with a fake login in the previews", got == {f"A8:fake-undeclared:{P}"}, got)
root = app((P, "fake-login-7c1e", "letmein-7c1e"))
check("caught: fake_login false, a preview entry that makes a session under another name", ids(run(root, c)) == {f"A8:fake-undeclared:{P}"}, ids(run(root, c)))
root = app((W, '"main": "src/preview.ts",\n', '"main": "src/index.ts",\n'))
os.remove(os.path.join(root, P))
check("passes: fake_login false where there is none, nothing asked of the pipeline", ids(run(root, c)) == set(), ids(run(root, c)))
for what, text in [("its route", 'app.post("/preview/enter", (c) => (c.env.LAB ? letIn(c) : c.notFound()));'),
                   ("its marker", 'app.get("/y", (c) => c.text("fake-login-7c1e".slice(1)));')]:
    root = app(("src/app.ts", "  return app;", f"  {text}\n  return app;"))
    check(f"caught: production holds {what}", ids(run(root)) == {"A8:fake-in-production:src/app.ts"}, ids(run(root)))

# --- other honest ways to write it ------------------------------------------------------------------
INLINE = '''import { Hono } from "hono";
import { getCookie } from "hono/cookie";
import { createMiddleware } from "hono/factory";
import * as crypt from "@/auth/random";
import { startSession } from "./session";

const CLIENT = "example.apps.googleusercontent.com";
const google = new Hono<{ Bindings: { DB: D1Database } }>().basePath("/google");
const limiter = createMiddleware<{ Bindings: any }>(async (c, next) => {
  const rl = await c.env.RATELIMIT.limit({ key: c.req.header("cf-connecting-ip") ?? "" });
  if (!rl.success) return c.text("later", 429);
  await next();
});
const SITE = "https://example.org";
const BASE = { client_id: CLIENT, response_type: "code", response_mode: "query", scope: ["openid", "email", "profile"].join(" ") };

google.get("/", limiter, async (c) => {
  console.log(JSON.stringify({ event: "login_attempt", auth_method: "google_oidc", result: "ok" }));
  const u = new URL("https://accounts.google.com/o/oauth2/v2/auth");
  for (const [k, v] of Object.entries(BASE)) u.searchParams.set(k, v);
  u.searchParams.set("redirect_uri", SITE + "/auth/google/callback");
  u.searchParams.set("state", crypt.randomToken());
  u.searchParams.set("nonce", crypt.randomToken());
  u.searchParams.set("code_challenge", await crypt.sha256url("v"));
  u.searchParams.set("code_challenge_method", "S256");
  return c.redirect(u.toString());
});

google.get("/callback", limiter, async (c) => {
  const db = c.env.DB;
  const saved = JSON.parse(getCookie(c, "__Host-oauth") ?? "{}");
  const headers = { "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" };
  const done = async (sub: string) => { await db.prepare("SELECT 1").bind(sub).run(); };
  if (c.req.query("state") !== saved.state) return c.text("no", 400, headers);
  const abort = new AbortController();
  setTimeout(() => abort.abort(), 5000);
  const form = new URLSearchParams();
  form.set("grant_type", "authorization_code");
  form.set("code", c.req.query("code") ?? "");
  form.set("code_verifier", saved.verifier);
  form.set("client_id", CLIENT);
  form.set("client_secret", c.env.GOOGLE_CLIENT_SECRET);
  form.set("redirect_uri", `${SITE}/auth/google/callback`);
  let tokens: any;
  tokens = await (await fetch("https://oauth2.googleapis.com/token", { method: "POST", body: form, redirect: "manual", signal: abort.signal })).json();
  const { iss, aud, exp, nonce, sub } = JSON.parse(atob(tokens.id_token.split(".")[1]));
  const now = Math.floor(Date.now() / 1000);
  if (iss !== "https://accounts.google.com" && iss !== "accounts.google.com") return c.text("no", 400, headers);
  if (aud !== CLIENT || nonce !== saved.nonce || now > exp + 30) return c.text("no", 400, headers);
  console.log(JSON.stringify({ event: "login_attempt", auth_method: "google_oidc", result: "ok" }));
  await done(sub);
  return c.redirect("/");
});

export default google;
'''
root = app(("src/app.ts", 'import { google } from "./auth/google";', 'import google from "./auth/google";'))
put(root, G, INLINE)
res = run(root)
check("passes: inline handlers, a middleware, basePath, a default export, searchParams.set, an alias path",
      res["findings"] == [] and res["errors"] == [], res["errors"] + res["findings"])
put(root, G, INLINE.replace("saved.state) return", "saved.state) console.log(1);\n  if (await done(\"x\")) return"))
check("caught there: D1 through a function defined in the handler, before the exchange",
      ids(run(root)) == {f"A8:order-d1:{BACK}", f"A8:ignored-state:{BACK}"}, ids(run(root)))
put(root, G, INLINE.replace('google.get("/callback", limiter, ', 'google.get("/callback", '))
check("caught there: the middleware left out of the callback",
      ids(run(root)) == {f"A2:{BACK}", f"A8:order-ratelimit:{BACK}"}, ids(run(root)))
put(root, G, INLINE.replace("now > exp + 30", "now > exp + 3600"))
check("caught there: the tolerance", ids(run(root)) == {f"A8:exp:{BACK}"}, ids(run(root)))
put(root, G, INLINE.replace("aud !== CLIENT", 'aud !== "other"'))
check("caught there: another audience", ids(run(root)) == {f"A8:aud:{BACK}"}, ids(run(root)))
put(root, G, INLINE.replace('const SITE = "https://example.org"', 'const SITE = "http://example.org"'))
check("caught there: redirect_uri without https", ids(run(root)) == {f"A8:redirect-uri:{x}" for x in (START, BACK)}, ids(run(root)))

for what, text in [("a client's call", 'axios.get("/auth/google");'), ("a client's call with options", 'const o = { t: 1 };\nclient.get("/auth/google/callback", o);'),
                   ("a client's call with an object", 'client.get("/auth/google", { t: 1 });'), ("a Map", 'const a = map.get("/auth/google/callback");')]:
    root = app()
    put(root, "src/client.ts", text + "\n")
    check(f"passes: {what} is not a route", run(root)["findings"] == [], run(root)["findings"])
root = app(("src/app.ts", "  return app;", '  app.get("/auth/google/callback", async (c) => c.text("ok"));\n  return app;'))
check("caught: the same route registered twice, the second one without the rules", f"A8:exchange:{BACK}" in ids(run(root)), ids(run(root)))
t0 = time.process_time()
root = app((G, IN, IN + "".join(f"  const v{i} = code + {i};\n" for i in range(2000))))
check("a long handler does not take minutes", run(root)["findings"] == [] and time.process_time() - t0 < 30, time.process_time() - t0)

PLAIN = '''import { start, callback } from "./auth/handlers";
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/auth/google") return start(request, env);
    if (request.method === "GET" && url.pathname === "/auth/google/callback") {
      return callback(request, env);
    }
    return new Response("", { status: 404 });
  },
};
'''
HANDLERS = open(os.path.join(CASES, "good", G)).read().replace("google.get(\"/google\", async (c) => {", "export const start = async (c: Ctx) => {") \
    .replace("google.get(\"/google/callback\", async (c) => {", "export const callback = async (c: Ctx): Promise<Response> => {").replace("\n});\n", "\n};\n")
root = app()
os.remove(os.path.join(root, G))
put(root, "src/index.ts", PLAIN)
put(root, "src/auth/handlers.ts", HANDLERS)
os.remove(os.path.join(root, "src/app.ts"))
res = run(root)
check("passes: a router by pathname", res["findings"] == [], res["findings"])
c = load()
c["routes"][0]["handler"], c["routes"][1]["handler"] = "src/auth/handlers.ts:start", "src/auth/handlers.ts:callback"
put(root, "src/index.ts", "export * from './auth/handlers';\n")
res = run(root, c)
check("passes: \"handler\": \"file:function\"", res["findings"] == [], res["findings"])
got = ids(run(root))
check("a route that is not found fails", got == {f"A0:handler:{START}", f"A0:handler:{BACK}"}, got)

JOSE = '''  const { payload: claims } = await jwtVerify(idToken, KEYS, { issuer: ISSUERS, audience: clientId, clockTolerance: 60 });
  if (!savedNonce || claims.nonce !== savedNonce) return null;
  return claims;
}
'''
text = open(os.path.join(CASES, "good", O)).read()
head = text[:text.index("  let claims: Claims;")]
root = app()
put(root, O, 'import { jwtVerify } from "jose";\n' + head + JOSE)
check("passes: the claims checked by jose", run(root)["findings"] == [], run(root)["findings"])
put(root, O, 'import { jwtVerify } from "jose";\n' + head + JOSE.replace("clockTolerance: 60", "clockTolerance: 600"))
check("caught: jose with a long tolerance", ids(run(root)) == {f"A8:exp:{BACK}"}, ids(run(root)))
put(root, O, 'import { jwtVerify } from "jose";\n' + head + JOSE.replace("audience: clientId, ", ""))
check("caught: jose without audience", ids(run(root)) == {f"A8:aud:{BACK}"}, ids(run(root)))

root = app()
os.remove(os.path.join(root, W))
TOML = '''name = "example"
main = "src/index.ts"
[vars]
GOOGLE_REDIRECT_URI = "https://example.org/auth/google/callback"
[observability]
enabled = true
[observability.logs]
invocation_logs = false
[[ratelimits]]
name = "RATELIMIT"
'''
put(root, "wrangler.toml", TOML)
check("passes: wrangler.toml", run(root)["findings"] == [], run(root)["findings"])
put(root, "wrangler.toml", TOML.replace("[observability]\nenabled = true\n[observability.logs]\n", "").replace(
    "[vars]", "observability = { enabled = true, logs = { invocation_logs = false } }\n[vars]").replace("invocation_logs = false\n[[", "[["))
check("passes: an inline table", run(root)["findings"] == [], run(root)["findings"])
put(root, "wrangler.toml", TOML.replace("example.org/auth/google/callback", "example.org/other"))
check("caught: the variable of redirect_uri holds another path",
      ids(run(root)) == {f"A8:redirect-uri:{x}" for x in (START, BACK)}, ids(run(root)))

# --- the declaration ------------------------------------------------------------------------------------
for what, change in [
        ("the kinds without the method", lambda c: c.update(methods=["passkey"])),
        ("the method without a callback", lambda c: c["routes"].pop(1)),
        ("a POST", lambda c: c["routes"][0].update(route="POST /auth/google")),
        ("public: false", lambda c: c["routes"][0].update(public=False)),
        ("no fake_login", lambda c: c.pop("fake_login")),
        ("fake_login written as text", lambda c: c.update(fake_login="src/preview.ts")),
        ("fake_login without a marker", lambda c: c["fake_login"].pop("marker"))]:
    c = load()
    change(c)
    res = run(app(), c)
    check(f"config: {what} is an error", res["errors"] != [] and panel(res)[0] == 1, res)
c = load()
c["routes"].append({"route": "POST /login", "kind": "login"})
root = app(("src/app.ts", "  return app;", '  app.post("/login", async (c) => c.text("ok"));\n  return app;'))
got = ids(run(root, c))
check("only the two kinds are free of Turnstile: another route still needs it", "A3:POST /login:missing" in got and "A2:POST /login" in got, got)
t = json.load(open(os.path.join(ROOT, "templates", "auth-google.json")))
check("the template has a valid shape", ac.shape_errors(t) == [] and ac.check_config(t) == [] and t["mode"] == "absolute", ac.check_config(t))

sys.exit(1 if fails else 0)
