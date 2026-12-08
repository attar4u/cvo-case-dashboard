"""Tests for the Insights refresh. Run with:  python3 -B -m unittest -v test_refresh

Uses a fake local MCP server, so no network access and no API key are needed.
"""
import http.server
import json
import os
import tempfile
import threading
import unittest

import refresh
import server

ROW = {
    "case_id": 2010000001, "status_text": "Pending Customer", "priority": 2, "customer_name": "Acme Corp",
    "owner": "Pat Lee", "geo": "EMEA", "age_d": 12, "in_status_d": 3, "hrs_cust": 49.96,
    "sent": "neutral", "urg": "low", "cpe": True, "top100": False, "strat": True, "du": False, "upg": True,
    "bugs": [{"bug_id": "CPE-1", "status": "Open"}, {"bug_id": "CPE-1"}, {"bug_id": "CONTAP-2"}],
    "title": "Deploy fails", "next_steps": "Owner: Pat Lee. Send the logs to support by Friday. Then retest.",
    "resolution": "r", "synopsis": "s",
}


class FakeInsights(http.server.BaseHTTPRequestHandler):
    """Speaks just enough MCP over HTTP. Behaviour is chosen per test via `mode`."""

    mode = "sse"
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_DELETE(self):
        self._send(200)

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeInsights.seen.append((msg.get("method"), self.headers.get("x-api-key"), self.headers.get("Mcp-Session-Id")))
        if self.headers.get("x-api-key") != "good-key":
            return self._send(401)
        method = msg.get("method")
        if method == "notifications/initialized":
            return self._send(202)
        if method == "initialize":
            body = {"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-03-26"}}
            return self._send(200, json.dumps(body).encode(), extra={"Mcp-Session-Id": "sess-1"})
        if method == "tools/call":
            if FakeInsights.mode == "tool-error":
                result = {"isError": True, "content": [{"type": "text", "text": "relation does not exist"}]}
            else:
                payload = {"returned": 1, "rows": [ROW]}
                result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
            body = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
            if FakeInsights.mode == "sse":
                sse = ("event: message\ndata: %s\n\n" % json.dumps(body)).encode()
                return self._send(200, sse, ctype="text/event-stream")
            return self._send(200, json.dumps(body).encode())
        self._send(400)


class InsightsClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.HTTPServer(("127.0.0.1", 0), FakeInsights)
        cls.url = "http://127.0.0.1:%d/mcp/" % cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        FakeInsights.seen = []
        FakeInsights.mode = "sse"

    def test_rows_over_event_stream(self):
        rows = refresh.fetch_rows(refresh.McpClient(self.url, "good-key"))
        self.assertEqual(rows[0]["case_id"], 2010000001)

    def test_rows_over_plain_json(self):
        FakeInsights.mode = "json"
        rows = refresh.fetch_rows(refresh.McpClient(self.url, "good-key"))
        self.assertEqual(len(rows), 1)

    def test_session_id_is_sent_after_initialize(self):
        refresh.fetch_rows(refresh.McpClient(self.url, "good-key"))
        later = [s for (m, _k, s) in FakeInsights.seen if m in ("tools/call", "notifications/initialized")]
        self.assertTrue(later and all(s == "sess-1" for s in later))

    def test_bad_key_is_reported_without_leaking_it(self):
        with self.assertRaises(refresh.InsightsError) as cm:
            refresh.fetch_rows(refresh.McpClient(self.url, "wrong-secret-key"))
        self.assertIn("rejected the API key", str(cm.exception))
        self.assertNotIn("wrong-secret-key", str(cm.exception))

    def test_tool_error_is_reported(self):
        FakeInsights.mode = "tool-error"
        with self.assertRaises(refresh.InsightsError) as cm:
            refresh.fetch_rows(refresh.McpClient(self.url, "good-key"))
        self.assertIn("relation does not exist", str(cm.exception))

    def test_missing_key_is_reported(self):
        with self.assertRaises(refresh.InsightsError):
            refresh.McpClient(self.url, "")

    def test_unreachable_server(self):
        with self.assertRaises(refresh.InsightsError):
            refresh.fetch_rows(refresh.McpClient("http://127.0.0.1:9/mcp/", "good-key", timeout=2))


class TransformTests(unittest.TestCase):
    def test_case_fields(self):
        c = refresh.to_case(ROW)
        self.assertEqual((c["id"], c["status"], c["pri"], c["geo"]), (2010000001, "Pending Customer", 2, "EMEA"))
        self.assertEqual((c["age"], c["inStatus"], c["custHrs"]), (12, 3, 50.0))
        self.assertEqual(c["refs"], ["CPE-1", "CONTAP-2"])  # de-duplicated, order kept
        self.assertTrue(c["strategic"] and c["cpe"] and c["upgrade"])
        self.assertFalse(c["top100"] or c["du"])

    def test_missing_values_get_safe_defaults(self):
        c = refresh.to_case({"case_id": 1, "status_text": "Active"})
        self.assertEqual((c["customer"], c["owner"], c["sentiment"], c["custHrs"], c["refs"]),
                         ("Unknown customer", "Unassigned", "unknown", None, []))
        self.assertEqual(c["now"], "No summary available yet.")

    def test_only_the_three_workflow_statuses_are_kept_and_ordered(self):
        rows = [dict(ROW, case_id=i, status_text=s, age_d=a) for i, s, a in
                [(1, "Solution Proposed", 5), (2, "Unassigned", 1), (3, "Active", 9), (4, "Solution Proposed", 50)]]
        got = refresh.build_cases(rows)
        self.assertEqual([c["id"] for c in got], [3, 4, 1])

    def test_one_line_skips_owner_fragment_and_stops_at_first_sentence(self):
        self.assertEqual(
            refresh.one_line("Owner: Pat Lee. Send the full diagnostic logs to support by Friday. Then retest."),
            "Send the full diagnostic logs to support by Friday.",
        )

    def test_one_line_joins_a_very_short_first_sentence(self):
        self.assertEqual(refresh.one_line("Wait. For the customer to reply today."), "Wait. For the customer to reply today.")

    def test_one_line_truncates_at_a_word_boundary(self):
        out = refresh.one_line("word " * 100)
        self.assertLessEqual(len(out), 151)
        self.assertTrue(out.endswith("\u2026"))

    def test_details_keep_the_full_text_while_the_line_stays_short(self):
        long_text = ("Send the logs to support. " + "More detail here. " * 80).strip()
        c = refresh.to_case(dict(ROW, next_steps=long_text, resolution="Resolved\n\nfor now.", synopsis=None))
        self.assertEqual(c["details"]["nextSteps"], long_text)
        self.assertGreater(len(c["details"]["nextSteps"]), 600)
        self.assertEqual(c["details"]["resolution"], "Resolved for now.")
        self.assertEqual(c["details"]["synopsis"], "")
        self.assertLessEqual(len(c["now"]), 151)

    def test_one_line_falls_back_to_later_texts(self):
        self.assertEqual(refresh.one_line("", None, "Fallback synopsis."), "Fallback synopsis.")


class RefresherTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "cases.json")
        with open(self.path, "w") as f:
            json.dump({"meta": {"jiraBase": "https://jira.example/browse/"}, "cases": [{"id": 1}]}, f)

    def saved(self):
        with open(self.path) as f:
            return json.load(f)

    def test_write_cases_keeps_meta_and_stamps_refresh_time(self):
        refresh.write_cases(self.path, [refresh.to_case(ROW)])
        data = self.saved()
        self.assertEqual(data["meta"]["jiraBase"], "https://jira.example/browse/")
        self.assertIn("refreshedAt", data["meta"])
        self.assertEqual(len(data["cases"]), 1)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_failed_refresh_keeps_old_data_and_records_error(self):
        class Boom:
            def connect(self):
                raise refresh.InsightsError("Cannot reach Insights: timed out")
            close = connect

        r = server.Refresher(self.path, 10, make_client=lambda: Boom())
        r.run_once()
        self.assertEqual(self.saved()["cases"], [{"id": 1}])
        st = r.status()
        self.assertEqual(st["lastError"], "Cannot reach Insights: timed out")
        self.assertIsNone(st["lastSuccess"])

    def test_successful_refresh_clears_a_previous_error(self):
        class Good:
            def connect(self): pass
            def close(self): pass
            def call_tool(self, name, args): return {"rows": [ROW]}

        r = server.Refresher(self.path, 10, make_client=lambda: Good())
        r._update(lastError="old problem")
        r.run_once()
        st = r.status()
        self.assertIsNone(st["lastError"])
        self.assertEqual(st["caseCount"], 1)
        self.assertEqual(self.saved()["cases"][0]["id"], 2010000001)


if __name__ == "__main__":
    unittest.main()
