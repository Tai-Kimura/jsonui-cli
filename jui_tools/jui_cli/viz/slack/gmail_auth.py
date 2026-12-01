"""``jui viz slack gmail-auth``: the spam folder's read-only key, made once (design 2026-11-02 §9.5b).

The person makes an OAuth client of the "Desktop app" type in Google Cloud (consent screen "Internal", scope
gmail.readonly), then runs this. The client id and secret are asked at a prompt (never an argument); the browser opens
Google's consent page; the answer comes back to 127.0.0.1 on a free port (PKCE, a state value); the refresh token is
written to slack.json's gmail.spamApi (0600, config.save). The access token is not written anywhere. A token whose
scope is anything but gmail.readonly is thrown away.
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import http.server
import json
import secrets
import sys
import threading
import urllib.parse
import webbrowser

from . import config as C
from . import gmail
from ..i18n import tl

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
WAIT_SEC = 300


class AuthError(Exception):
    pass


def auth_url(client_id: str, redirect: str, challenge: str, state: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": C.GMAIL_SCOPE,
        "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent",
        "state": state})


def wait_for_code(state: str, timeout: float = WAIT_SEC) -> tuple[http.server.HTTPServer, threading.Event, dict]:
    got: dict = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"state does not match\n")
                return
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write((tl("cli.gmailAuth.page") + "\n").encode())
            done.set()

        def log_message(self, *args):  # nothing on stderr: the query carries the code
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, done, got


def exchange(client_id: str, secret: str, code: str, redirect: str, verifier: str, http=gmail.http_request) -> str:
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "client_id": client_id,
                                   "client_secret": secret, "redirect_uri": redirect, "code_verifier": verifier}).encode()
    status, got = http("POST", gmail.TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
    if status != 200:
        raise AuthError(f"Google refused the code (HTTP {status}{', ' + got['error'] if isinstance(got.get('error'), str) else ''})")
    scopes = set(str(got.get("scope") or "").split())
    if scopes != {C.GMAIL_SCOPE}:
        raise AuthError("the key's scope is not gmail.readonly only; it was thrown away (make the consent screen ask for "
                        "gmail.readonly only)")
    token = got.get("refresh_token")
    if not isinstance(token, str) or not token:
        raise AuthError("Google gave no refresh token (remove this app's access in your Google account and run again)")
    return token


def store_key(client_id: str, secret: str, refresh: str) -> None:
    """Into slack.json as written (only gmail.spamApi changes), 0600. The file is made when there is none."""
    C.load()                                   # refuses a slack.json readable by others, or not a regular file
    path = C.path()
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(raw, dict):
        raise AuthError(f"{path}: not a JSON object")
    gm = raw.setdefault("gmail", {})
    if not isinstance(gm, dict):
        raise AuthError(f"{path}: gmail is not an object")
    gm["spamApi"] = {"clientId": client_id, "clientSecret": secret, "refreshToken": refresh}
    C.save(raw)


def main(argv=None, ask=input, ask_secret=getpass.getpass, open_browser=webbrowser.open) -> int:
    print(tl("cli.gmailAuth.intro"))
    client_id = ask("client ID: ").strip()
    secret = ask_secret(tl("cli.gmailAuth.secret")).strip()
    if not client_id or not secret:
        print(tl("cli.gmailAuth.both"), file=sys.stderr)
        return 2
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    server, done, got = wait_for_code(state)
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    url = auth_url(client_id, redirect, challenge, state)
    print(tl("cli.gmailAuth.open", url=url))
    open_browser(url)
    try:
        if not done.wait(WAIT_SEC):
            print(tl("cli.gmailAuth.timeout", sec=WAIT_SEC), file=sys.stderr)
            return 1
    finally:
        server.shutdown()
    if "code" not in got:
        print(tl("cli.gmailAuth.noConsent", why=got.get("error", "no code")), file=sys.stderr)
        return 1
    try:
        refresh = exchange(client_id, secret, got["code"], redirect, verifier)
        store_key(client_id, secret, refresh)
    except (AuthError, gmail.GmailError, C.ConfigError, OSError, ValueError) as exc:
        print(tl("cli.gmailAuth.failed", why=exc), file=sys.stderr)
        return 1
    print(tl("cli.gmailAuth.done", path=C.path()))
    return 0
