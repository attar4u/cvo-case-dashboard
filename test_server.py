import os
import unittest
from unittest import mock

import server


class FakeRefresher:
    """Stands in for the real Refresher: records calls and returns a canned result."""

    def __init__(self, ok=True, busy=False, error=None):
        self.ok, self.busy, self.error = ok, busy, error
        self.calls = 0

    def run_once(self, blocking=True):
        if self.busy:
            return False
        self.calls += 1
        return True

    def status(self):
        return {"lastError": self.error, "caseCount": 21}


class RefreshNowTests(unittest.TestCase):
    def setUp(self):
        server._last_manual[0] = None
        self.env = mock.patch.dict(os.environ, {"INSIGHTS_API_KEY": "good-key"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        server._last_manual[0] = None

    def use(self, refresher):
        patch = mock.patch.object(server, "REFRESHER", refresher)
        patch.start()
        self.addCleanup(patch.stop)
        return refresher

    def test_refuses_without_api_key(self):
        self.use(FakeRefresher())
        with mock.patch.dict(os.environ, {}, clear=True):
            status, body = server.refresh_now()
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertIn("INSIGHTS_API_KEY", body["error"])

    def test_success_runs_one_refresh(self):
        r = self.use(FakeRefresher())
        status, body = server.refresh_now()
        self.assertEqual((status, body["ok"], r.calls), (200, True, 1))

    def test_second_click_within_cooldown_is_rejected(self):
        r = self.use(FakeRefresher())
        server.refresh_now()
        status, body = server.refresh_now()
        self.assertEqual(status, 429)
        self.assertIn("Try again in", body["error"])
        self.assertEqual(r.calls, 1)

    def test_busy_refresh_is_reported_not_queued(self):
        self.use(FakeRefresher(busy=True))
        status, body = server.refresh_now()
        self.assertEqual(status, 409)
        self.assertIsNone(server._last_manual[0])  # a rejected click does not start the cooldown

    def test_insights_error_is_502_with_message(self):
        self.use(FakeRefresher(error="Cannot reach Insights: timed out"))
        status, body = server.refresh_now()
        self.assertEqual(status, 502)
        self.assertEqual(body["error"], "Cannot reach Insights: timed out")


if __name__ == "__main__":
    unittest.main()
