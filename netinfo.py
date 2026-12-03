"""Work out the addresses other machines can use to reach this server, and notice when they change.

The server listens on every interface, so a new DHCP address needs no restart. This module only
keeps the *advertised* addresses current: a stable <name>.local (Bonjour) name that follows the Mac
whatever IP it gets, and the current IP as a fallback. Standard library only.
"""
import socket
import subprocess
import threading
import time


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_default_interface(route_output):
    """The interface name from `route -n get default` output (for example "en0"), or None."""
    for line in route_output.splitlines():
        key, _, value = line.strip().partition(":")
        if key == "interface" and value.strip():
            return value.strip()
    return None


def primary_ip():
    """The IPv4 address of the default-route interface (Wi-Fi or Ethernet), or None when offline.

    VPN tunnels often answer a plain "which route" probe first, which would advertise an address
    colleagues cannot use, so the default interface is asked for directly. If that is not
    possible, a UDP "connect" (no packet is sent) is the fallback.
    """
    iface = parse_default_interface(_run(["route", "-n", "get", "default"]))
    if iface:
        ip = _run(["ipconfig", "getifaddr", iface]).strip()
        if ip and not ip.startswith("127."):
            return ip
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(1)
        s.connect(("192.0.2.1", 1))
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") or ip == "0.0.0.0" else ip
    except OSError:
        return None
    finally:
        s.close()


def bonjour_name():
    """The <name>.local address of this Mac. It does not depend on the IP address."""
    try:
        out = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=3)
        name = out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        name = ""
    if not name:
        name = socket.gethostname().split(".")[0]
    return (name + ".local") if name else None


class NetWatcher:
    """Re-checks the address every `interval` seconds and logs when it changes."""

    def __init__(self, port, interval=30, ip_fn=primary_ip, name_fn=bonjour_name, log=print):
        self.port = port
        self.interval = interval
        self.ip_fn = ip_fn
        self.name_fn = name_fn
        self.log = log
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._checked = False
        self._ip = None
        self._name = None
        self._changed = None

    def check(self):
        """Look at the network now. Returns True when the IP address changed since the last check."""
        ip, name = self.ip_fn(), self.name_fn()
        with self._lock:
            old, self._ip, self._name = self._ip, ip, name
            changed = self._checked and ip != old
            if changed or not self._checked:
                self._changed = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self._checked = True
        if changed:
            stamp = time.strftime("%d/%b/%Y %H:%M:%S")
            if not ip:
                self.log("%s  Network is down (was %s). Waiting for an address..." % (stamp, old), flush=True)
            else:
                self.log("%s  Network address changed %s -> %s. Now reachable at %s" % (
                    stamp, old or "(offline)", ip, ", ".join(self.urls())), flush=True)
        return changed

    def urls(self):
        with self._lock:
            ip, name = self._ip, self._name
        out = []
        if name:
            out.append("http://%s:%d/" % (name, self.port))
        if ip:
            out.append("http://%s:%d/" % (ip, self.port))
        return out

    def info(self):
        with self._lock:
            return {"ip": self._ip, "name": self._name, "port": self.port, "changedAt": self._changed}

    def _loop(self):
        while not self._stop.wait(self.interval):
            try:
                self.check()
            except Exception as e:  # never let the watcher thread die
                self.log("network check failed: %r" % (e,), flush=True)

    def start(self):
        self.check()
        threading.Thread(target=self._loop, name="net-watch", daemon=True).start()

    def stop(self):
        self._stop.set()
