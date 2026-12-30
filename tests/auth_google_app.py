"""A small app with sign in with Google, for the server checks of A8. BUG=a,b
takes checks out of it."""
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

BUG = set(os.environ.get("BUG", "").split(","))
CLIENT, SECRET = os.environ["GOOGLE_CLIENT_ID"], os.environ["GOOGLE_CLIENT_SECRET"]
BACK = os.environ["GOOGLE_REDIRECT_URI"]
CALLBACKS, ISSUED = [], set()


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def google(path):
    real = "https://accounts.google.com" if "auth" in path else "https://oauth2.googleapis.com"
    over = os.environ.get("GOOGLE_OIDC_URL", "")
    u = urlsplit(over)
    local = u.hostname in ("127.0.0.1", "localhost") or ("lookalike" in BUG and "localhost" in over)
    return (over if "no-override" not in BUG and u.scheme == "http" and local else real) + path


class H(BaseHTTPRequestHandler):
    def reply(self, status, headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("content-length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path == "/auth/google":
            state, nonce, verifier = (secrets.token_hex(16) for _ in range(3))
            if "fixed" in BUG:
                state = nonce = "fixed"
            ISSUED.add(state)
            query = {"client_id": CLIENT, "redirect_uri": BACK, "state": state, "nonce": nonce,
                     "code_challenge": b64(hashlib.sha256(verifier.encode()).digest())}
            return self.reply(302, [("location", google("/o/oauth2/v2/auth") + "?" + urlencode(query)),
                                    ("set-cookie", f"__Host-oauth={state}.{nonce}.{verifier}; Path=/; Max-Age=600")])
        if u.path == "/auth/google/callback":
            return self.callback({k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()})
        self.reply(200 if u.path == "/" else 404)

    def callback(self, q):
        jar = dict(p.strip().split("=", 1) for p in self.headers.get("cookie", "").split(";") if "=" in p)
        drop = ("set-cookie", "__Host-oauth=; Path=/; Max-Age=0")
        saved = jar.get("__Host-oauth", "..").split(".")
        state, nonce, verifier = saved
        CALLBACKS.append(1)
        if "limited" in BUG and len(CALLBACKS) > 1:
            return self.reply(429, [drop])
        if "server-state" in BUG:  # any state the server issued, whoever asks
            if q.get("state") not in ISSUED:
                return self.reply(400, [drop])
        elif "state" not in BUG and (not state or q.get("state") != state):
            return self.reply(500 if "crash" in BUG else 400, [drop])
        form = {"grant_type": "authorization_code", "code": q.get("code", ""), "code_verifier": verifier,
                "client_id": CLIENT, "client_secret": SECRET, "redirect_uri": BACK}
        if "verifier" in BUG:
            form["code_verifier"] = "other"
        claims = None
        try:
            with urllib.request.urlopen(google("/token"), urlencode(form).encode(), timeout=30) as r:
                part = json.load(r)["id_token"].split(".")[1]
                claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        except OSError:
            if "replay" not in BUG:
                return self.reply(400, [drop])
        if claims:
            wrong = [("iss", claims["iss"] != "https://accounts.google.com"), ("aud", claims["aud"] != CLIENT),
                     ("nonce", "cookie" not in BUG and claims["nonce"] != nonce), ("exp", claims["exp"] < time.time())]
            if any(bad and name not in BUG for name, bad in wrong):
                return self.reply(400, [drop])
        self.reply(303, [("location", "/"), drop, ("set-cookie", f"__Host-session={secrets.token_hex(16)}; Path=/")])

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
