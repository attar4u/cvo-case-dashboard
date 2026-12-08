"""Pull the open CVO Data Services cases from NetApp Insights and rewrite cases.json.

Insights exposes its data as a remote MCP server (JSON-RPC over HTTP). This module is a
small standard-library client for it. The API key is read from the INSIGHTS_API_KEY
environment variable only; it is never written to disk or logged.
"""
import datetime
import json
import os
import re
import urllib.error
import urllib.request

DEFAULT_URL = "https://insights.netapp.com/mcp/"
PROTOCOL_VERSION = "2025-03-26"
STATUS_ORDER = ("Active", "Pending Customer", "Solution Proposed")

SQL = """
select c.case_id, c.status_text, c.priority, c.customer_name,
  trim(coalesce(c.owner_first_name, '') || ' ' || coalesce(c.owner_last_name, '')) as owner,
  c.geo,
  floor(extract(epoch from (now() - c.created_date)) / 86400)::int as age_d,
  floor(extract(epoch from (now() - coalesce(c.status_changed_on, c.created_date))) / 86400)::int as in_status_d,
  c.hours_since_last_customer_response as hrs_cust,
  c.current_ai_sentiment as sent, c.current_ai_urgency as urg,
  c.cpe_escalated as cpe, c.customer_top100 as top100, c.customer_strategic as strat,
  c.data_unavailability as du, c.upgrade_involved as upg,
  c.bug_references as bugs,
  left(split_part(coalesce(c.description, c.symptom_text, ''), chr(10), 1), 120) as title,
  s.next_steps as next_steps,
  s.resolution_status as resolution,
  s.case_synopsis as synopsis
from prd.cases c
left join (
  select distinct on (case_id) case_id, next_steps, resolution_status, case_synopsis
  from prd.case_summary
  order by case_id, last_run_time_stamp desc
) s on s.case_id = c.case_id
where c.tag_category_2 = '4308'
  and c.status_text in ('Active', 'Pending Customer', 'Solution Proposed')
order by c.status_text, c.created_date
"""


class InsightsError(Exception):
    """A problem talking to Insights. The message never contains the API key."""


class McpClient:
    """Minimal MCP Streamable-HTTP client: initialize, call tools, close."""

    def __init__(self, url, api_key, timeout=60):
        if not api_key:
            raise InsightsError("INSIGHTS_API_KEY is not set")
        self.url = url
        self._api_key = api_key
        self.timeout = timeout
        self.session_id = None
        self.protocol = PROTOCOL_VERSION
        self._next_id = 1

    # -- transport -------------------------------------------------------
    def _headers(self):
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "x-api-key": self._api_key,
            "MCP-Protocol-Version": self.protocol,
        }
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    def _post(self, payload):
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode("utf-8"), headers=self._headers(), method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                ctype = resp.headers.get("Content-Type", "")
                body = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise InsightsError("Insights rejected the API key (HTTP %d)" % e.code)
            raise InsightsError("Insights returned HTTP %d" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise InsightsError("Cannot reach Insights: %s" % getattr(e, "reason", e))
        return ctype, body

    @staticmethod
    def _messages(ctype, body):
        """Yield JSON-RPC messages from a JSON or text/event-stream response body."""
        if "text/event-stream" in ctype:
            data = []
            for line in body.splitlines() + [""]:
                if line.startswith("data:"):
                    data.append(line[5:].lstrip())
                elif line == "" and data:
                    try:
                        yield json.loads("\n".join(data))
                    except ValueError:
                        pass
                    data = []
        elif body.strip():
            try:
                parsed = json.loads(body)
            except ValueError:
                return
            for m in parsed if isinstance(parsed, list) else [parsed]:
                yield m

    def _rpc(self, method, params):
        rid = self._next_id
        self._next_id += 1
        ctype, body = self._post({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        for msg in self._messages(ctype, body):
            if isinstance(msg, dict) and msg.get("id") == rid:
                if "error" in msg:
                    raise InsightsError("Insights error: %s" % str(msg["error"].get("message", msg["error"]))[:300])
                return msg.get("result") or {}
        raise InsightsError("No response from Insights to %s" % method)

    # -- MCP -------------------------------------------------------------
    def connect(self):
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "cvo-case-dashboard", "version": "1.0"},
            },
        )
        self.protocol = result.get("protocolVersion") or self.protocol
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_tool(self, name, arguments):
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        return extract_json(result)

    def close(self):
        if not self.session_id:
            return
        req = urllib.request.Request(self.url, headers=self._headers(), method="DELETE")
        try:
            urllib.request.urlopen(req, timeout=10).close()
        except Exception:
            pass  # best effort


def extract_json(result):
    """Pull the JSON object a tool returned out of an MCP tools/call result."""
    texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
    if result.get("isError"):
        raise InsightsError("Insights tool error: %s" % " ".join(texts)[:300])
    candidates = [result.get("structuredContent")]
    for t in texts:
        try:
            candidates.append(json.loads(t))
        except ValueError:
            pass
    for obj in candidates:
        if isinstance(obj, dict):
            if isinstance(obj.get("rows"), list):
                return obj
            inner = obj.get("result")
            if isinstance(inner, dict) and isinstance(inner.get("rows"), list):
                return inner
    raise InsightsError("Unexpected response shape from Insights")


# -- transform ---------------------------------------------------------------
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


def one_line(*texts, limit=150):
    """First sentence of the first non-empty text, collapsed to one line of at most `limit` chars."""
    text = ""
    for t in texts:
        text = " ".join((t or "").split())
        if text:
            break
    if not text:
        return "No summary available yet."
    parts = _SENTENCE.split(text)
    # Next-steps text often opens with a bare "Owner: <name>." fragment; skip it when more follows.
    while len(parts) > 1 and re.match(r"^Owner:", parts[0]) and len(parts[0]) < 90:
        parts = parts[1:]
    line = parts[0]
    if len(line) < 25 and len(parts) > 1:
        line = line + " " + parts[1]
    if len(line) > limit:
        line = line[:limit].rsplit(" ", 1)[0].rstrip(",;:- ") + "\u2026"
    return line


def _clean(text):
    """Full text with runs of blank space tidied, but no length limit."""
    return " ".join((text or "").split())


def _refs(bugs):
    if isinstance(bugs, str):
        try:
            bugs = json.loads(bugs)
        except ValueError:
            bugs = []
    out = []
    for b in bugs or []:
        bid = b.get("bug_id") if isinstance(b, dict) else b
        if bid and bid not in out:
            out.append(str(bid))
    return out


def to_case(row):
    hrs = row.get("hrs_cust")
    return {
        "id": int(row["case_id"]),
        "status": row["status_text"],
        "pri": int(row.get("priority") or 0),
        "customer": row.get("customer_name") or "Unknown customer",
        "owner": row.get("owner") or "Unassigned",
        "geo": row.get("geo") or "Unknown",
        "age": int(row.get("age_d") or 0),
        "inStatus": int(row.get("in_status_d") if row.get("in_status_d") is not None else row.get("age_d") or 0),
        "custHrs": None if hrs is None else round(float(hrs), 1),
        "sentiment": row.get("sent") or "unknown",
        "urgency": row.get("urg") or "unknown",
        "cpe": bool(row.get("cpe")),
        "top100": bool(row.get("top100")),
        "strategic": bool(row.get("strat")),
        "du": bool(row.get("du")),
        "upgrade": bool(row.get("upg")),
        "refs": _refs(row.get("bugs")),
        "title": row.get("title") or "",
        "now": one_line(row.get("next_steps"), row.get("resolution"), row.get("synopsis")),
        # Full text for the pop-up shown when the status line is clicked.
        "details": {
            "nextSteps": _clean(row.get("next_steps")),
            "resolution": _clean(row.get("resolution")),
            "synopsis": _clean(row.get("synopsis")),
        },
    }


def build_cases(rows):
    cases = [to_case(r) for r in rows if r.get("status_text") in STATUS_ORDER]
    cases.sort(key=lambda c: (STATUS_ORDER.index(c["status"]), -c["age"]))
    return cases


# -- orchestration -----------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_rows(client):
    client.connect()
    try:
        data = client.call_tool("run_sql", {"query": " ".join(SQL.split())})
    finally:
        client.close()
    return data["rows"]


def write_cases(path, cases):
    """Rewrite cases.json atomically, keeping the existing meta block (link bases etc.)."""
    meta = {}
    try:
        with open(path) as f:
            meta = json.load(f).get("meta", {})
    except (OSError, ValueError):
        pass
    meta["snapshot"] = datetime.date.today().isoformat()
    meta["refreshedAt"] = now_iso()
    meta["source"] = "Insights, open cases in category CVO Data Services (tag 4308), refreshed automatically"
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"meta": meta, "cases": cases}, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def refresh_once(path, client):
    cases = build_cases(fetch_rows(client))
    write_cases(path, cases)
    return len(cases)


def make_client():
    return McpClient(os.environ.get("INSIGHTS_MCP_URL", DEFAULT_URL), os.environ.get("INSIGHTS_API_KEY", ""))
