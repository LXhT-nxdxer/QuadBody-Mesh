"""用临时目录、临时回环端口、真实 HTTP 和合成适配器检验两条入口。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock
import uuid

from . import engine
from .runtime import Runtime, save_json, quota_data
from .service import Server, encoded
from .test_engine import _config, _ok
from .plugin.bridge import checked
from .__main__ import exclusive, reuse


class StudioHttp(unittest.TestCase):
    def test_capability_endpoint_is_authenticated_and_never_claims_unverified_support(self):
        self.assertEqual(401, self.http('/api/capabilities?lib=live', bare=True)[0])
        status, result, _ = self.http('/api/capabilities?lib=live')
        self.assertEqual(200, status)
        data = result['data']
        self.assertEqual('live', data['library'])
        self.assertFalse(data['simulated'])
        self.assertEqual({'codex', 'dsh', 'gemini', 'claude'}, {v['member'] for v in data['members']})
        for v in data['members']:
            self.assertEqual(v['workerFullAccess'], v['member'] == 'codex')
            self.assertEqual(v['approvalRelay'], v['member'] == 'codex')
        self.assertFalse(self.calls)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "private"
        self.project = self.root / "项目 #1"
        self.project.mkdir()
        self.cfg = _config()
        self.cfg["db_path"] = "live.sqlite3"
        save_json(self.root / "config.example.json", self.cfg)
        self.calls = []
        def client(name, *_):
            def invoke(req):
                self.calls.append(name)
                return _ok(req)
            return Mock(invoke=invoke)
        def factory(*args, **kwargs):
            return engine.Engine(*args, adapter_factory=client, **kwargs)
        self.factory = factory
        ready = patch("studio.runtime._ready", return_value=(True, "可用", "测试"))
        ready.start()
        self.addCleanup(ready.stop)
        self.r = Runtime(self.home, self.root, engine=factory)
        self.addCleanup(self.r.close)
        self.s = Server(self.r)
        self.addCleanup(self.s.server_close)
        self.thread = threading.Thread(target=self.s.serve_forever, args=(0.025,), daemon=True)
        self.thread.start()
        self.addCleanup(self.s.shutdown)
        self.base = self.s.origin
        self.auth = {}
        self.login()

    def http(self, path, body=None, *, headers=None, bare=False):
        h = {} if bare else dict(self.auth)
        if body is not None:
            h["Content-Type"] = "application/json"
            if not bare:
                h["Origin"] = self.base
        h.update(headers or {})
        with closing(http.client.HTTPConnection("127.0.0.1", self.s.server_port, timeout=5)) as conn:
            conn.request("GET" if body is None else "POST", path,
                         body if isinstance(body, bytes) else None if body is None else encoded(body), h)
            with conn.getresponse() as reply:
                data = reply.read()
                if data and reply.getheader("Content-Type", "").startswith("application/json"):
                    data = json.loads(data)
                return reply.status, data, reply.headers

    def login(self):
        self.key = self.s.ticket()
        code, result, h = self.http("/api/session", {"key": self.key})
        self.assertEqual(200, code)
        self.assertIn("HttpOnly", h["Set-Cookie"])
        self.assertIn("SameSite=Strict", h["Set-Cookie"])
        self.auth = {"Cookie": h["Set-Cookie"].split(";")[0], "X-QuadBody-CSRF": result["data"]["csrf"]}

    def read(self, lib):
        status, result, _ = self.http("/api/state?lib=" + lib)
        self.assertEqual(200, status, result)
        return result["data"]

    def cmd(self, action, payload, expected=None, lib="demo", rid=None):
        status, result, _ = self.http("/api/command", dict(action=action, payload=payload, library=lib,
                                         requestId=rid or uuid.uuid4().hex, expected=expected))
        return status, result

    def bridge(self, fields):
        return self.http("/bridge", fields, headers={"X-QuadBody-Bridge": self.s.bridge}, bare=True)[:2]

    def draft(self):
        return dict(title="本机保密标题", goal="保密目标", criteria="核实", mode="read-only",
                    workspace=str(self.project), allow=[], controller="dsh",
                    members=[dict(id=a, model=self.cfg["agents"][a]["default_model"], role="保密分工",
                                  effort="low") for a in ("gemini", "dsh")])

    def setup_live(self):
        old = self.read("live")
        result = self.http("/api/preferences", dict(library="live", prefs=old["prefs"], expected=old["prefVersion"]))
        self.assertEqual(200, result[0], result[1])

    def test_launch_tickets_origin_cookie_and_csrf(self):
        self.assertEqual(401, self.http("/api/state?lib=demo", bare=True)[0])
        self.assertEqual(401, self.http("/api/session", {"key": self.key}, bare=True,
                                       headers={"Origin": self.base})[0])
        for header in [{"Host": "not-our-host"}, {"Origin": "https://example.invalid"},
                       {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}]:
            self.assertEqual(403, self.http("/api/state?lib=demo", headers=header)[0])
        self.assertEqual(401, self.http("/api/command", {}, headers={"X-QuadBody-CSRF": ""})[0])
        self.assertEqual(403, self.http("/api/command", {}, bare=True, headers=self.auth)[0])
        self.assertEqual(400, self.http("/api/command", b'{"a":NaN}')[0])
        self.assertEqual(400, self.http("/api/command", b"{" + b"a" * (130 * 1024))[0])
        self.assertEqual(404, self.http("/config.json?lib=demo")[0])
        self.assertEqual(403, self.http("/launcher", {}, bare=True)[0])
        self.assertEqual(403, self.http("/launcher", {}, headers={"X-QuadBody-Launcher": self.s.launcher})[0])
        self.assertFalse(self.r.paths["live"].exists())
        self.assertFalse(self.calls)

    def test_long_jobs_have_matching_lease_and_visible_timeout(self):
        self.setup_live()
        limits = self.r.effective("live")["limits"]
        self.assertEqual(1200, limits["default_timeout"])
        self.assertGreaterEqual(limits["lease_ttl_seconds"], 1380)
        self.assertEqual(200, self.cmd("create", self.draft(), lib="live")[0])
        task = self.read("live")["tasks"][0]
        self.assertEqual(1200, task["timeoutSeconds"])
        self.assertIn("1200", task["warning"])
        self.r.cfg["live"]["limits"]["default_timeout"] = 90
        self.assertEqual(90, self.r.effective("live")["limits"]["default_timeout"])
        self.r.cfg["live"]["limits"]["studio_timeout"] = 220
        self.assertEqual(220, self.r.effective("live")["limits"]["default_timeout"])
        self.assertFalse(self.calls)

    def test_existing_config_is_referenced_not_copied(self):
        old = self.root / "previous"
        old.mkdir()
        cfg = {**self.cfg, "db_path": "original.sqlite3"}
        save_json(old / "config.json", cfg)
        catalog = {f.name: f.read_bytes() for f in old.iterdir()}
        alt = Runtime(self.root / "separate", self.root, engine=self.factory, config_dir=old)
        self.addCleanup(alt.close)
        self.assertEqual(alt.engines["live"].cfg_dir, old)
        self.assertEqual(alt.paths["live"], old / "original.sqlite3")
        self.assertFalse(alt.snapshot("live")["setup"])
        self.assertEqual(1, len(alt.snapshot("demo")["tasks"]))
        self.assertFalse((self.root / "config.json").exists())
        self.assertEqual(catalog, {f.name: f.read_bytes() for f in old.iterdir()})

    def test_legacy_wal_profile_is_not_initialized_or_exposed(self):
        import sqlite3
        from .service import revision
        path = self.r.paths["live"]
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE missions(title)")
            db.execute("INSERT INTO missions VALUES('历史私有标题')")
            db.commit()
        before = {k.name: k.read_bytes() for k in self.root.glob("live.sqlite3*")}
        self.assertEqual(["live.sqlite3"], list(before))
        second = Runtime(self.home, self.root, engine=self.factory)
        self.addCleanup(second.close)
        value = second.snapshot("live")
        self.assertEqual(1, value["legacyCount"])
        self.assertNotIn("历史私有标题", str(value))
        self.assertEqual(0, revision(second, "live")[0])
        self.assertEqual(before, {k.name: k.read_bytes() for k in self.root.glob("live.sqlite3*")})
        self.assertFalse(self.calls)

    def test_new_profile_never_starts_live_before_setup(self):
        self.assertFalse(self.read("live")["setup"])
        self.assertEqual("PENDING_APPROVAL", self.read("demo")["tasks"][0]["state"])
        self.assertEqual(400, self.cmd("create", self.draft(), lib="live")[0])
        self.assertFalse(self.r.paths["live"].exists())
        self.assertFalse(self.calls)

    def test_single_instance_and_launcher_reuse(self):
        with exclusive(self.home) as first:
            self.assertTrue(first)
            # Windows 和 POSIX 的进程锁都由实际操作系统提供。
            with exclusive(self.home) as second:
                self.assertFalse(second)
            save_json(self.home / "browser.json", {"port": self.s.server_port, "launcher": self.s.launcher})
            self.assertTrue(reuse(self.home, False))
        with exclusive(self.home) as again:
            self.assertTrue(again)

    def test_saved_preferences_isolation_and_version(self):
        before = self.read("live")
        prefs = before["prefs"]
        prefs["theme"] = "dark"
        prefs["library"] = "live"
        prefs["agents"][0]["model"] = "claude-test-high"
        body = dict(library="live", prefs=prefs, expected=before["prefVersion"])
        self.assertEqual(400, self.http("/api/preferences", body)[0])
        prefs["agents"][0]["effort"] = "high"
        self.assertEqual(200, self.http("/api/preferences", body)[0])
        self.assertEqual(409, self.http("/api/preferences", body)[0])
        self.assertEqual("low", self.read("demo")["agents"][0]["effort"])
        self.assertEqual("high", self.read("live")["agents"][0]["effort"])
        self.assertFalse(self.r.paths["live"].exists())
        reopened = Runtime(self.home, self.root, engine=self.factory)
        self.addCleanup(reopened.close)
        self.assertEqual(prefs, reopened.snapshot("live")["prefs"])
        other = Runtime(self.root / "different-user", self.root, engine=self.factory)
        self.addCleanup(other.close)
        self.assertFalse(other.snapshot("live")["setup"])
        self.assertEqual("low", other.snapshot("live")["agents"][0]["effort"])
        self.assertFalse(self.calls)

    def test_panel_titles_opt_in_and_revocation(self):
        state = self.read("demo")
        title = state["tasks"][0]["title"]
        self.assertNotIn(title, str(self.bridge(dict(op="snapshot", library="demo"))))
        prefs = state["prefs"]
        prefs["shareTitles"] = True
        status, _, _ = self.http("/api/preferences", dict(library="demo", prefs=prefs, expected=0))
        self.assertEqual(200, status)
        record = self.bridge(dict(op="snapshot", library="demo"))[1]["data"]["tasks"][0]
        self.assertEqual(title, record["title"])
        self.assertFalse(record["goal"])
        self.assertEqual(200, self.cmd("create", dict(self.draft(), title="检查 /private/secret 项目"))[0])
        public = self.bridge(dict(op="snapshot", library="demo"))[1]["data"]
        self.assertNotIn("/private", str(public))
        prefs["shareTitles"] = False
        self.assertEqual(200, self.http("/api/preferences", dict(library="demo", prefs=prefs, expected=1))[0])
        latest = self.bridge(dict(op="snapshot", library="demo", since=public["revision"]))[1]["data"]
        self.assertNotIn(title, str(latest))
        self.assertFalse(latest.get("unchanged"))

    def test_mcp_summary_and_single_use_draft_cannot_run_or_approve(self):
        self.setup_live()
        draft = self.draft()
        self.assertEqual(200, self.cmd("create", draft, lib="live")[0])
        now = self.read("live")["tasks"][0]
        args = {"library": "live"}
        for op in ("command", "approve", "start", "preferences", "open"):
            self.assertEqual(400, self.bridge(dict(op=op, **args))[0])
        self.assertEqual(200, self.bridge(dict(op="capabilities", **args))[0])
        self.assertEqual(200, self.bridge(dict(op="state", **args))[0])
        self.assertEqual(403, self.http("/bridge", {"op": "snapshot", **args}, bare=True)[0])
        self.assertEqual(403, self.http("/bridge", {"op": "snapshot", **args},
                                       headers={"X-QuadBody-Bridge": self.s.bridge})[0])
        code, result = self.bridge(dict(op="snapshot", **args))
        self.assertEqual(200, code)
        clean = checked(result["data"], "snapshot", args, self.base + "/")
        for term in ("保密", str(self.root), self.s.csrf, self.s.browser, self.s.bridge, self.s.launcher):
            self.assertNotIn(term, str(clean))
        self.assertEqual(now["id"], clean["tasks"][0]["id"])
        query = dict(**args, since=clean["revision"])
        with patch.object(self.r, "snapshot", side_effect=AssertionError("不应重查历史任务")):
            code, msg = self.bridge(dict(op="snapshot", **query))
        self.assertEqual(200, code)
        short = checked(msg["data"], "snapshot", query, self.base + "/")
        self.assertTrue(short["unchanged"])
        self.assertNotIn("tasks", short)
        self.assertEqual(400, self.bridge(dict(op="draft", draft={**draft, "approve": True}, **args))[0])
        status, result = self.bridge(dict(op="draft", draft=draft, **args))
        self.assertEqual(200, status)
        url = checked(result["data"], "draft", args, self.base + "/")["url"]
        key = url.split("&draft=")[1]
        self.assertNotIn(self.s.browser, url)
        self.assertEqual(400, self.http("/api/draft", {"library": "demo", "key": key})[0])
        self.assertEqual(draft, self.http("/api/draft", {**args, "key": key})[1]["data"])
        self.assertEqual(400, self.http("/api/draft", {**args, "key": key})[0])
        args.update(id=now["id"], tree=True)
        status, msg = self.bridge(dict(op="link", **args))
        self.assertEqual(200, status)
        self.assertTrue(checked(msg["data"], "link", args, self.base + "/")["url"].endswith("&tree=1"))
        self.assertEqual([now], self.read("live")["tasks"])
        self.assertFalse(self.calls)

    def test_two_browser_approvals_exactly_one_and_selected_pair_only(self):
        self.setup_live()
        draft = self.draft()
        rid = uuid.uuid4().hex
        results = [self.cmd("create", draft, lib="live", rid=rid) for i in range(2)]
        self.assertEqual(200, results[0][0])
        self.assertEqual(results[0], results[1])
        self.assertEqual(409, self.cmd("create", dict(draft, title="另一项"), lib="live", rid=rid)[0])
        tasks = self.read("live")["tasks"]
        self.assertEqual(1, len(tasks))
        task = tasks[0]
        mid = task["id"]
        self.assertFalse(self.calls)
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: self.cmd("approve", {"id": mid}, task["version"], "live"), range(2)))
        self.assertEqual([200, 409], sorted(r[0] for r in responses))
        for name in ["gemini", "dsh"]:
            until = time.monotonic() + 5
            while True:
                t = self.read("live")["tasks"][0]
                item = next((x for x in t["items"] if x["actor"] == name), {})
                if item.get("state") == "READY_FOR_REVIEW" or time.monotonic() > until:
                    break
                time.sleep(.03)
            self.assertEqual("READY_FOR_REVIEW", item.get("state"), str(t))
            self.assertIsNone(item["tokens"])
            self.assertEqual(200, self.cmd("accept", dict(id=mid, item=item["id"]), t["version"], "live")[0])
        t = self.read("live")["tasks"][0]
        self.assertTrue(t["canComplete"])
        self.assertEqual(200, self.cmd("complete", {"id": mid}, t["version"], "live")[0])
        self.assertEqual(["gemini", "dsh"], self.calls)
        self.assertEqual("COMPLETED", self.read("live")["tasks"][0]["state"])

    def test_projection_is_scoped_and_read_only(self):
        mid = self.read("demo")["tasks"][0]["id"]
        self.assertEqual(401, self.http("/tree?lib=demo", bare=True)[0])
        self.assertEqual(404, self.http("/tree?lib=live&task=" + mid)[0])
        status, raw, h = self.http("/tree?lib=demo&embed=1&task=" + mid)
        self.assertEqual(200, status)
        self.assertEqual("SAMEORIGIN", h["X-Frame-Options"])
        marker = re.search(rb'name="qb-token" content="([^"]+)"', raw).group(1).decode()
        self.assertNotEqual("__QB_VIEW_TOKEN__", marker)
        self.assertEqual(403, self.http("/api/tree")[0])
        headers = {"X-QuadBody-View": marker}
        status, body, h = self.http("/api/tree", bare=True, headers=headers)
        self.assertEqual(200, status)
        self.assertEqual([mid], [m["id"] for m in body["missions"]])
        headers["If-None-Match"] = h["ETag"]
        self.assertEqual(304, self.http("/api/tree", bare=True, headers=headers)[0])
        self.assertEqual(401, self.http("/api/state?lib=demo", bare=True, headers=headers)[0])
        self.assertFalse(self.calls)

    def test_sse_has_only_notifications(self):
        with closing(http.client.HTTPConnection("127.0.0.1", self.s.server_port, timeout=3)) as conn:
            conn.request("GET", "/api/events?lib=demo", headers=self.auth)
            with conn.getresponse() as res:
                self.assertEqual(200, res.status)
                self.assertEqual(b"data: change\n", res.readline())
                self.assertEqual(b"\n", res.readline())
                start = time.monotonic()
                self.assertEqual(200, self.cmd("create", self.draft())[0])
                self.assertEqual(b"data: change\n", res.readline())
                self.assertLess(time.monotonic() - start, 2)

    def test_quota_is_explicit_no_fake_zeros(self):
        quota = {"ok": True, "data": {"command": {"data": {"groups": [
            {"name": "Gemini Models", "buckets": [
                {"id": "weekly", "remaining_fraction": .255}, {"window": "5h", "remaining_fraction": 0}]},
            {"name": "Claude and GPT models", "buckets": [{"id": "5h"}]}]}}}}
        with patch("studio.runtime.adapters.create_adapter") as make:
            make.return_value.check_quota.return_value = quota
            self.assertEqual([], self.read("live")["quota"])
            self.assertEqual(400, self.http("/api/quota", {"library": "demo"})[0])
            self.assertEqual(400, self.http("/api/quota", {"library": "live"})[0])
            self.setup_live()
            make.assert_not_called()
            self.assertEqual(200, self.http("/api/quota", {"library": "live"})[0])
            make.assert_called_once()
            out = self.read("live")["quota"]
            self.assertEqual([25.5, 0, None, None, None], [record["remainingPercent"] for record in out])
            self.assertFalse(self.calls)
