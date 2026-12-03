#!/usr/bin/env python3
"""Local server for the CVO Data Services case dashboard.

Zero dependencies (Python 3 standard library only).

    ./run.sh                 # serve on http://127.0.0.1:5173 and open the browser
    ./run.sh --port 8080     # different port
    ./run.sh --no-open       # do not open the browser
    ./run.sh --lan           # listen on all interfaces so other machines can reach it

Edit cases.json and reload the page to update the data (caching is disabled).
"""
import argparse
import functools
import http.server
import os
import socketserver
import threading
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVED = {"index.html", "app.js", "styles.css", "cases.json", "favicon.svg"}


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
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

    host = "0.0.0.0" if args.lan else "127.0.0.1"
    handler = functools.partial(Handler, directory=ROOT)
    try:
        httpd = Server((host, args.port), handler)
    except OSError as e:
        raise SystemExit("Cannot listen on %s:%d (%s). Try --port <other>." % (host, args.port, e))

    url = "http://127.0.0.1:%d/" % args.port
    print("CVO case dashboard running at %s  (Ctrl+C to stop)" % url, flush=True)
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
