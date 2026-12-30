"""Rule A8, server checks: the app runs against a local Google.

Used by auth_check.py. The app reads GOOGLE_OIDC_URL, a test override that
replaces Google's origin (the static rules make sure it only takes a local http
address and never sits in the wrangler config). This stand-in plays the token
endpoint; the check plays the browser: it starts a sign-in, reads the redirect
to "Google" and calls the callback the way Google or an attacker would.

A sign-in succeeded when the answer sets one of the cookies that the good
sign-in set. Every other answer below 500 is a refusal, but a 429: a rate limit
says nothing about the check. A wrong claim counts only once the exchange was
accepted, and a good sign-in still has to work at the end.
"""
import base64
import hashlib
import http.client
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from server_run import ci_floor

AUTH_PATH, TOKEN_PATH = "/o/oauth2/v2/auth", "/token"
ISSUER = "https://accounts.google.com"
CLIENT_ID = "kit.apps.googleusercontent.com"
CLIENT_SECRET = "kit-test-secret"
# A host that only looks local: an override that accepts it is a way out of production.
LOOKALIKE = "http://localhost.kit.invalid:9"


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class FakeGoogle:
    """The token endpoint. A code is registered with what Google would know
    about it and works once, with the right PKCE verifier and redirect_uri."""

    def __init__(self):
        codes = self.codes = {}
        calls = self.calls = []  # (code, why it was refused or "")
        lock = threading.Lock()

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                form = {k: v[0] for k, v in parse_qs(raw.decode(errors="replace")).items()}
                code = form.get("code", "")
                with lock:
                    known = codes.pop(code, None)
                why = ""
                if urlsplit(self.path).path != TOKEN_PATH:
                    why = f"the path is not {TOKEN_PATH}"
                elif known is None:
                    why = "the code is unknown or was used before"
                elif form.get("grant_type") != "authorization_code":
                    why = "grant_type is not authorization_code"
                elif b64(hashlib.sha256(form.get("code_verifier", "").encode()).digest()) != known["challenge"]:
                    why = "the code_verifier does not match the code_challenge"
                elif form.get("redirect_uri") != known["redirect_uri"]:
                    why = "redirect_uri is not the one of the authorization request"
                elif form.get("client_id") != known["claims"]["_client"] or not form.get("client_secret"):
                    why = "client_id or client_secret is missing or another"
                calls.append((code, why))
                if why:
                    status, out = 400, {"error": "invalid_grant"}
                else:
                    claims = {k: v for k, v in known["claims"].items() if k != "_client"}
                    token = ".".join((b64(b'{"alg":"RS256","typ":"JWT"}'), b64(json.dumps(claims).encode()), b64(b"kit")))
                    status, out = 200, {"access_token": "kit-access", "id_token": token,
                                        "token_type": "Bearer", "expires_in": 3599}
                body = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.http.block_on_close = False
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()


def get(base, path, ip, cookies=None):
    """(status, location, {cookie name: value} it sets). Redirects are not followed."""
    u = urlsplit(base)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=ci_floor(30, 60))
    headers = {"cf-connecting-ip": ip, "user-agent": "kit-auth-check"}
    if cookies:
        headers["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    try:
        conn.request("GET", u.path.rstrip("/") + path, headers=headers)
        r = conn.getresponse()
        r.read()
        sets = {}
        for line in r.headers.get_all("set-cookie") or []:
            first, _, rest = line.partition(";")
            name, _, value = first.partition("=")
            attrs = rest.lower().replace(" ", "")
            gone = "max-age=0" in attrs.split(";") or "expires=thu,01jan1970" in attrs
            if value.strip('"') and not gone:
                sets[name.strip()] = value
        return r.status, r.headers.get("location") or "", sets
    finally:
        conn.close()


class Flows:
    def __init__(self, base, google, start, callback):
        self.base, self.google, self.start_path, self.callback_path = base, google, start, callback
        self.n = 0

    def ip(self):
        self.n += 1
        return f"198.18.{self.n // 250}.{self.n % 250 + 1}"

    def begin(self):
        ip = self.ip()
        status, location, cookies = get(self.base, self.start_path, ip)
        u = urlsplit(location)
        query = {k: v[0] for k, v in parse_qs(u.query).items()}
        return {"status": status, "origin": f"{u.scheme}://{u.netloc}", "path": u.path, "query": query,
                "cookies": cookies, "ip": ip}

    def answer(self, a, cookies=True, state=None, **claims):
        """Google's redirect back for a started sign-in: the callback's answer
        and the exchanges it caused."""
        code = secrets.token_urlsafe(16)
        q = a["query"]
        self.google.codes[code] = {
            "challenge": q.get("code_challenge"), "redirect_uri": q.get("redirect_uri"),
            "claims": dict({"_client": q.get("client_id"), "iss": ISSUER, "aud": q.get("client_id"), "sub": "kit-person-1",
                            "email": "person@example.org", "email_verified": True, "nonce": q.get("nonce"),
                            "iat": int(time.time()), "exp": int(time.time()) + 3600}, **claims)}
        path = self.callback_path + "?" + urlencode({"code": code, "state": q.get("state", "") if state is None else state})
        return self.call(a, path, code, cookies)

    def call(self, a, path, code, cookies=True):
        before = len(self.google.calls)
        status, _, sets = get(self.base, path, a["ip"] if cookies else self.ip(), a["cookies"] if cookies else None)
        mine = [why for c, why in self.google.calls[before:] if c == code]
        return {"status": status, "sets": sets, "exchanges": mine, "path": path, "code": code}


def check(start_server, start_route, callback_route):
    """(results, errors). `start_server(google_url)` starts the app."""
    res, errors = [], []
    start = start_route.split(" ", 1)[-1]
    callback = callback_route.split(" ", 1)[-1]

    def add(route, sub, ok, detail):
        res.append({"rule": "A8", "route": route, "sub": sub, "ok": ok, "detail": detail})

    google = FakeGoogle()
    try:
        try:
            srv = start_server(google.url)
        except RuntimeError as e:
            return res, [str(e)]
        try:
            flows = Flows(srv.url, google, start, callback)
            one, two = flows.begin(), flows.begin()
            there = one["origin"] == google.url and one["path"] == AUTH_PATH
            add(start_route, "dyn-override", there,
                "the server sends the browser to the local Google of GOOGLE_OIDC_URL" if there else
                f"the start route answered {one['status']} and did not redirect to {AUTH_PATH} on GOOGLE_OIDC_URL "
                "(server.start must hand {google_url} to the app as GOOGLE_OIDC_URL, with a test GOOGLE_CLIENT_SECRET)")
            if not there:
                return res, errors
            reused = [p for p in ("state", "nonce", "code_challenge")
                      if not one["query"].get(p) or one["query"].get(p) == two["query"].get(p)]
            add(start_route, "dyn-fresh", not reused,
                "state, nonce and code_challenge are new in each attempt" if not reused
                else f"missing or repeated between two attempts: {', '.join(reused)}")

            good = flows.answer(one)
            session = set(good["sets"])
            if not session or good["status"] >= 400:
                why = next((w for w in good["exchanges"] if w), "")
                add(callback_route, "dyn-good", False,
                    f"a good sign-in got status {good['status']} and {'a' if session else 'no'} session cookie"
                    + (f"; the local Google refused the exchange: {why}" if why else
                       "" if good["exchanges"] else "; the code was never exchanged"))
                return res, errors
            add(callback_route, "dyn-good", True, "a good sign-in ends with a session cookie")

            def refused(sub, why, r, exchanged=None):
                """`exchanged`: False, the code must not reach Google; True, the
                token must have been handed out before the refusal."""
                signed = bool(session & set(r["sets"]))
                problem = (f"signed in (status {r['status']})" if signed else
                           f"status {r['status']}: a crash is not a refusal" if r["status"] >= 500 else
                           "status 429: the rate limit answered, so the check was never tried" if r["status"] == 429 else
                           "the code was exchanged before the refusal" if exchanged is False and r["exchanges"] else
                           "the code was never exchanged, so this claim was never read" if exchanged and "" not in r["exchanges"] else "")
                add(callback_route, sub, not problem, f"{why}: refused (status {r['status']})" if not problem
                    else f"{why}: {problem}")

            refused("dyn-replay", "the same callback used twice", flows.call(one, good["path"], good["code"]))
            mine, theirs = flows.begin(), flows.begin()
            refused("dyn-state", "the code and state of one attempt with the cookie of another",
                    flows.answer(dict(theirs, cookies=mine["cookies"], ip=mine["ip"])), exchanged=False)
            refused("dyn-no-state", "an empty state", flows.answer(flows.begin(), state=""), exchanged=False)
            refused("dyn-cookie", "a callback without the cookie of the attempt",
                    flows.answer(flows.begin(), cookies=False), exchanged=False)
            for sub, why, claims in (
                    ("dyn-iss", "a token from another issuer", {"iss": "https://login.example.net"}),
                    ("dyn-aud", "a token for another client", {"aud": "other.apps.googleusercontent.com"}),
                    ("dyn-nonce", "a token with another nonce", {"nonce": "another"}),
                    ("dyn-exp", "a token expired an hour ago", {"exp": int(time.time()) - 3600})):
                refused(sub, why, flows.answer(flows.begin(), **claims), exchanged=True)
            last = flows.answer(flows.begin())
            works = bool(session & set(last["sets"])) and last["status"] < 400
            add(callback_route, "dyn-still", works, "a good sign-in still works after the refused ones" if works else
                f"after the refused attempts a good sign-in got status {last['status']} and no session: the refusals prove nothing")
        finally:
            srv.stop()

        srv = None
        try:
            srv = start_server(LOOKALIKE)
        except RuntimeError as e:
            # Only an app that says why it stopped: a busy port or a timeout proves nothing.
            if "GOOGLE_OIDC_URL" in str(e):
                add(start_route, "dyn-lookalike", True, "the server does not start with an override that only looks local")
            else:
                errors.append(f"the server did not start for the override check: {e}")
        if srv:
            try:
                a = Flows(srv.url, google, start, callback).begin()
                taken = a["origin"] == LOOKALIKE
                add(start_route, "dyn-lookalike", not taken,
                    f"GOOGLE_OIDC_URL={LOOKALIKE} was accepted: compare the whole host name with 127.0.0.1 or localhost" if taken
                    else "an override that only looks local is not used")
            finally:
                srv.stop()
    except (OSError, http.client.HTTPException) as e:
        errors.append(f"the server stopped answering during the Google checks ({type(e).__name__}: {e})")
    finally:
        google.stop()
    return res, errors
