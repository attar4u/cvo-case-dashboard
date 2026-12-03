#!/usr/bin/env python3
"""Local server for the CVO Data Services case dashboard.

Zero dependencies (Python 3 standard library only).

    ./run.sh                 # serve on http://127.0.0.1:5173 and open the browser
    ./run.sh --port 8080     # different port
    ./run.sh --no-open       # do not open the browser
    ./run.sh --lan           # listen on all interfaces so other machines can reach it

Every request needs a login: user "cvo" and a password. The password comes from
CVO_DASHBOARD_PASSWORD, or is generated once into .dashboard-password (git-ignored).

Edit cases.json and reload the page to update the data (caching is disabled).
"""
import argparse
import base64
import functools
import hmac
import http.server
import os
import secrets
import socketserver
import threading
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVED = {"index.html", "app.js", "styles.css", "cases.json", "favicon.svg"}
PASSWORD_FILE = os.path.join(ROOT, ".dashboard-password")
AUTH_USER = "cvo"
PASSWORD = ""  # set in main()


def load_or_create_password():
    """Password from CVO_DASHBOARD_PASSWORD, else from .dashboard-password (created on first run)."""
    env = os.environ.get("CVO_DASHBOARD_PASSWORD")
    if env:
        return env
    if os.path.exists(PASSWORD_FILE):
        with open(PASSWORD_FILE) as f:
            return f.read().strip()
    pw = secrets.token_urlsafe(12)
    fd = os.open(PASSWORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(pw + "\n")
    return pw


class Handler(http.server.SimpleHTTPRequestHandler):
    def _authorized(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            user, _, pw = base64.b64decode(header[6:]).decode("utf-8").partition(":")
        except (ValueError, UnicodeDecodeError):
            return False
        return hmac.compare_digest(user, AUTH_USER) and hmac.compare_digest(pw, PASSWORD)

    def _challenge(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="CVO case dashboard", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Login required.\n")

    def do_GET(self):
        if not self._authorized():
            self._challenge()
            return
        path = self.path.split("?", 1)[0].lstrip("/") or "index.html"
        if path not in SERVED:
            self.send_error(404, "Not found")
            return
        self.path = "/" + path
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        print("%s  %s" % (self.log_date_time_string(), fmt % args), flush=True)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=5173)
    p.add_argument("--lan", action="store_true", help="listen on 0.0.0.0 instead of 127.0.0.1")
    p.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = p.parse_args()

    global PASSWORD
    PASSWORD = load_or_create_password()

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    handler = functools.partial(Handler, directory=ROOT)
    try:
        httpd = Server((host, args.port), handler)
    except OSError as e:
        raise SystemExit("Cannot listen on %s:%d (%s). Try --port <other>." % (host, args.port, e))

    url = "http://127.0.0.1:%d/" % args.port
    print("CVO case dashboard running at %s  (Ctrl+C to stop)" % url, flush=True)
    print("Login: user '%s', password from %s (or CVO_DASHBOARD_PASSWORD)" % (AUTH_USER, PASSWORD_FILE), flush=True)
    if args.lan:
        print("Network mode: listening on all interfaces. Share the URL with your IP, port %d, and the password." % args.port, flush=True)
    if not args.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
