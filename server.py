#!/usr/bin/env python3
"""Local server for the CVO Data Services case dashboard.

Zero dependencies (Python 3 standard library only).

    ./run.sh                 # serve on http://127.0.0.1:5173 and open the browser
    ./run.sh --port 8080     # different port
    ./run.sh --no-open       # do not open the browser
    ./run.sh --lan           # listen on all interfaces so other machines can reach it

Every request needs a login: user "cvo" and a password. The password comes from
CVO_DASHBOARD_PASSWORD, or is generated once into .dashboard-password (git-ignored).

Live data: if INSIGHTS_API_KEY is set in the environment, the server pulls the open
CVO Data Services cases from NetApp Insights at startup and then every 10 minutes
(--refresh-minutes N, 0 turns it off), rewriting cases.json. The key is read from the
environment only. If a refresh fails, the previous data stays in place and the page
shows the error. Without the key, the server just serves cases.json as it is.

    INSIGHTS_API_KEY=... ./run.sh --lan
"""
import argparse
import base64
import functools
import hmac
import http.server
import json
import os
import secrets
import socketserver
import threading
import time
import webbrowser

import netinfo
import refresh

ROOT = os.path.dirname(os.path.abspath(__file__))
CASES_FILE = os.path.join(ROOT, "cases.json")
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


class Refresher:
    """Background thread that refreshes cases.json from Insights on a fixed interval."""

    def __init__(self, path, interval_minutes, make_client=refresh.make_client):
        self.path = path
        self.interval = max(0, interval_minutes) * 60
        self.make_client = make_client
        self.enabled = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._run_lock = threading.Lock()  # one refresh at a time, whether timed or on demand
        self._state = {"lastSuccess": None, "lastAttempt": None, "lastError": None, "nextAttempt": None, "caseCount": None}

    def status(self):
        with self._lock:
            return dict(self._state, enabled=self.enabled, intervalMinutes=self.interval // 60)

    def _update(self, **kw):
        with self._lock:
            self._state.update(kw)

    def run_once(self, blocking=True):
        """Refresh now. Returns False (and does nothing) if a refresh is running and blocking is False."""
        if not self._run_lock.acquire(blocking=blocking):
            return False
        try:
            self._update(lastAttempt=refresh.now_iso())
            try:
                n = refresh.refresh_once(self.path, self.make_client())
            except refresh.InsightsError as e:
                self._update(lastError=str(e))
                print("%s  refresh failed: %s" % (time.strftime("%d/%b/%Y %H:%M:%S"), e), flush=True)
            except Exception as e:  # keep the loop alive whatever happens
                self._update(lastError="Unexpected error: %s" % type(e).__name__)
                print("%s  refresh failed: %r" % (time.strftime("%d/%b/%Y %H:%M:%S"), e), flush=True)
            else:
                self._update(lastSuccess=refresh.now_iso(), lastError=None, caseCount=n)
                print("%s  refreshed %d cases from Insights" % (time.strftime("%d/%b/%Y %H:%M:%S"), n), flush=True)
            return True
        finally:
            self._run_lock.release()

    def _loop(self):
        while not self._stop.is_set():
            self.run_once()
            nxt = time.time() + self.interval
            self._update(nextAttempt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(nxt)))
            if self._stop.wait(self.interval):
                break

    def start(self):
        self.enabled = True
        threading.Thread(target=self._loop, name="insights-refresh", daemon=True).start()

    def stop(self):
        self._stop.set()


REFRESHER = Refresher(CASES_FILE, 0)
NETWATCH = None  # a netinfo.NetWatcher in --lan mode


MANUAL_COOLDOWN_S = 30  # minimum gap between on-demand refreshes, so the page cannot hammer Insights
_last_manual = [None]  # time.monotonic() of the last on-demand refresh


def refresh_now():
    """Run one refresh now for the 'Refresh now' button. Returns (http_status, body)."""
    if not os.environ.get("INSIGHTS_API_KEY"):
        return 400, {"ok": False, "error": "Refresh needs INSIGHTS_API_KEY. It was not set when the server started."}
    if _last_manual[0] is not None:
        wait = MANUAL_COOLDOWN_S - (time.monotonic() - _last_manual[0])
        if wait > 0:
            return 429, {"ok": False, "error": "Insights was refreshed a moment ago. Try again in %d s." % (int(wait) + 1)}
    if not REFRESHER.run_once(blocking=False):
        return 409, {"ok": False, "error": "A refresh is already running. Wait for it to finish."}
    _last_manual[0] = time.monotonic()
    st = REFRESHER.status()
    if st.get("lastError"):
        return 502, {"ok": False, "error": st["lastError"], "status": st}
    return 200, {"ok": True, "error": None, "status": st}


def share_info():
    """What the page shows about how to reach this server from other machines."""
    if NETWATCH is None:
        return {"lan": False}
    return dict(NETWATCH.info(), lan=True)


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
        if path in ("refresh-status", "share-info"):
            body = json.dumps(REFRESHER.status() if path == "refresh-status" else share_info()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path not in SERVED:
            self.send_error(404, "Not found")
            return
        self.path = "/" + path
        super().do_GET()

    def do_POST(self):
        if not self._authorized():
            self._challenge()
            return
        if self.path.split("?", 1)[0].lstrip("/") != "refresh-now":
            self.send_error(404, "Not found")
            return
        # Browsers never add this header on a cross-site form post, so other sites cannot trigger a refresh.
        if self.headers.get("X-Requested-With") != "dashboard":
            status, body = 403, {"ok": False, "error": "Missing X-Requested-With header."}
        else:
            status, body = refresh_now()
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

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
    p.add_argument("--refresh-minutes", type=int, default=10, help="Insights refresh interval, 0 to disable (default 10)")
    args = p.parse_args()

    global PASSWORD, REFRESHER, NETWATCH
    PASSWORD = load_or_create_password()
    REFRESHER = Refresher(CASES_FILE, args.refresh_minutes)
    if args.lan:
        NETWATCH = netinfo.NetWatcher(args.port)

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
        NETWATCH.start()
        print("Network mode: listening on all interfaces, so a new DHCP address needs no restart.", flush=True)
        for u in NETWATCH.urls():
            print("  Share: %s   (login user '%s' and the password)" % (u, AUTH_USER), flush=True)
        print("  The .local name stays the same when the IP changes; the IP is re-checked every %d s." % NETWATCH.interval, flush=True)
    if args.refresh_minutes <= 0:
        print("Insights refresh: off (--refresh-minutes 0). Serving cases.json as it is.", flush=True)
    elif not os.environ.get("INSIGHTS_API_KEY"):
        print("Insights refresh: off (INSIGHTS_API_KEY is not set). Serving cases.json as it is.", flush=True)
    else:
        print("Insights refresh: every %d min (INSIGHTS_API_KEY found)" % args.refresh_minutes, flush=True)
        REFRESHER.start()
    if not args.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        REFRESHER.stop()
        if NETWATCH:
            NETWATCH.stop()
        httpd.server_close()


if __name__ == "__main__":
    main()
