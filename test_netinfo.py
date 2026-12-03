import unittest

import netinfo


class Sequence:
    """Returns the given values one by one, repeating the last one."""

    def __init__(self, *values):
        self.values = list(values)

    def __call__(self):
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]


class NetWatcherTests(unittest.TestCase):
    def watcher(self, ips, name="aattar-mac-0.local"):
        self.logs = []
        return netinfo.NetWatcher(5173, ip_fn=Sequence(*ips), name_fn=lambda: name,
                                  log=lambda msg, **kw: self.logs.append(msg))

    def test_first_check_is_not_reported_as_a_change(self):
        w = self.watcher(["10.0.0.5"])
        self.assertFalse(w.check())
        self.assertEqual(self.logs, [])
        self.assertEqual(w.urls(), ["http://aattar-mac-0.local:5173/", "http://10.0.0.5:5173/"])

    def test_ip_change_is_detected_logged_and_urls_follow(self):
        w = self.watcher(["10.0.0.5", "10.0.0.9"])
        w.check()
        self.assertTrue(w.check())
        self.assertEqual(w.info()["ip"], "10.0.0.9")
        self.assertEqual(w.urls()[1], "http://10.0.0.9:5173/")
        self.assertIn("10.0.0.5 -> 10.0.0.9", self.logs[0])

    def test_unchanged_ip_is_quiet(self):
        w = self.watcher(["10.0.0.5"])
        w.check()
        self.assertFalse(w.check())
        self.assertEqual(self.logs, [])

    def test_going_offline_then_back_online_with_a_new_address(self):
        w = self.watcher(["10.0.0.5", None, "192.168.1.20"])
        w.check()
        self.assertTrue(w.check())
        self.assertIn("Network is down", self.logs[0])
        self.assertEqual(w.urls(), ["http://aattar-mac-0.local:5173/"])  # name only while offline
        self.assertTrue(w.check())
        self.assertEqual(w.info()["ip"], "192.168.1.20")

    def test_name_is_kept_when_ip_changes(self):
        w = self.watcher(["10.0.0.5", "10.0.0.9"])
        w.check()
        w.check()
        self.assertEqual(w.info()["name"], "aattar-mac-0.local")

    def test_default_interface_is_read_from_route_output(self):
        out = "   route to: default\n    gateway: 10.136.192.1\n  interface: en0\n      flags: <UP,GATEWAY>\n"
        self.assertEqual(netinfo.parse_default_interface(out), "en0")
        self.assertIsNone(netinfo.parse_default_interface("route: writing to routing socket: not in table"))
        self.assertIsNone(netinfo.parse_default_interface(""))

    def test_primary_ip_never_returns_loopback(self):
        ip = netinfo.primary_ip()
        self.assertTrue(ip is None or not ip.startswith("127."))


if __name__ == "__main__":
    unittest.main()
