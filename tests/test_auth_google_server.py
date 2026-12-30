#!/usr/bin/env python3
"""Proof of the server checks of rule A8: the good app passes, and each check
taken out of it is caught."""
import os
import shlex
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import auth_check as ac  # noqa: E402

fails = 0
START, BACK = "GET /auth/google", "GET /auth/google/callback"
APP = os.path.join(ROOT, "tests", "auth_google_app.py")


def check(name, cond, detail=""):
    global fails
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    fails += 0 if cond else 1


def config(bug="", start=None, exceptions=()):
    start = start or f"BUG={bug} exec {shlex.quote(sys.executable)} {shlex.quote(APP)} {{port}}"
    return {"mode": "absolute", "methods": ["google_oidc"], "identifier": "sub", "fake_login": False, "server": {"start": start, "url": "http://127.0.0.1:{port}"},
            "routes": [{"route": START, "kind": "oauth_start"}, {"route": BACK, "kind": "oauth_callback"}],
            "exceptions": [{"hatch": h, "reason": "r", "approved_by": "security", "date": "2026-12-30"} for h in exceptions]}


def failed(cfg):
    res, errors = ac.dynamic(cfg, ROOT)
    return {f"{r['sub']}" for r in res if not r["ok"]}, res, errors


got, res, errors = failed(config())
check("good: every check runs and passes", not got and not errors and len(res) == 13, (got, errors, res))

for what, bug, want in [
        ("state not compared", "state", {"dyn-state", "dyn-no-state", "dyn-cookie"}),
        ("a crash in place of a refusal", "crash", {"dyn-state", "dyn-no-state", "dyn-cookie"}),
        ("a fixed state and nonce", "fixed", {"dyn-fresh", "dyn-state"}),
        ("states kept by the server, not tied to the browser", "server-state", {"dyn-state", "dyn-cookie"}),
        ("a limit that answers every later callback", "state,iss,aud,nonce,exp,replay,limited",
         {"dyn-replay", "dyn-state", "dyn-no-state", "dyn-cookie", "dyn-iss", "dyn-aud", "dyn-nonce", "dyn-exp", "dyn-still"}),
        ("a refused exchange still signs in", "replay", {"dyn-replay"}),
        ("iss not checked", "iss", {"dyn-iss"}),
        ("aud not checked", "aud", {"dyn-aud"}),
        ("nonce not compared with the cookie's", "cookie", {"dyn-nonce"}),
        ("exp not checked", "exp", {"dyn-exp"}),
        ("an override that only looks local", "lookalike", {"dyn-lookalike"}),
        ("GOOGLE_OIDC_URL ignored", "no-override", {"dyn-override"}),
        ("a good sign-in that fails", "verifier", {"dyn-good"})]:
    got, res, errors = failed(config(bug))
    check(f"caught: {what}", got == want and not errors, (sorted(got), errors, [r["detail"] for r in res if not r["ok"]]))

got, res, errors = failed(config(start="exit 1"))
check("a server that does not start is an error", errors and not res, (errors, res))

full = ac.check(config("aud"), ROOT, True, True, "someone/site")
check("check(): the finding has its own id", f"A8:{BACK}:dyn-aud" in {f["id"] for f in full["findings"]}, full["findings"])
check("check(): no escape when the checks run", full["escapes"] == [], full["escapes"])
skip = [f"no_dynamic:{START}", f"no_dynamic:{BACK}"]
full = ac.check(config(exceptions=skip, start="exit 1"), ROOT, True, True, "someone/site")
check("check(): a registered exception leaves the server checks out", full["checks"] == [] and full["escapes"] == skip
      and not any("server" in e for e in full["errors"]), full)

full = ac.check(config(exceptions=skip[:1], start="exit 1"), ROOT, True, True, "someone/site")
check("check(): one exception alone does not leave the other route unchecked in silence",
      f"A0:escape:{skip[1]}" in {f["id"] for f in full["findings"]} and full["checks"] == [], full["findings"])

print(f"{fails} failure(s)")
sys.exit(1 if fails else 0)
