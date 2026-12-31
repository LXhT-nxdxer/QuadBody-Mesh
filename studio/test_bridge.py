"""只启动临时回环服务和独立 stdio 子进程，不连接本机任务库或真实宿主。"""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = Path(__file__).resolve().parent
PLUGIN = HERE / "plugin"
AGY = "com.google.antigravity/ui"
UI = "io.modelcontextprotocol/ui"
CAPS = {UI: {}, AGY: {"entrypoints": ["aux_pane"], "tabKeys": ["resourceUri"]}}
URI = "ui://quadbody-studio/panel.html"
MIME = "text/html;profile=mcp-app"
MEMBER = dict(id="codex", role="检查", model="test", effort="low")
DRAFT = dict(title="草稿", goal="仅模拟", criteria="通过", workspace="", mode="read-only",
             allow=[], controller="codex", members=[MEMBER])


def rpc(method, **params):
    return dict(jsonrpc="2.0", method=method, params=params)


def call(op, **kwargs):
    return rpc("tools/call", name="quadbody_" + op, arguments=kwargs)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers["Content-Type"],
                                  self.headers["X-QuadBody-Bridge"] == self.server.key, body))
        status, reply = self.server.replies.pop(0)
        payload = json.dumps(reply, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        if status == 302:
            self.send_header("Location", "/unexpected")
        self.end_headers()
        self.wfile.write(payload)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.script = self.home / "bridge.py"
        shutil.copyfile(PLUGIN / "bridge.py", self.script)
        # 构建产物由另一个入口生成；此处只测试静态资源传输，不写入插件目录。
        self.panel = self.home / "panel.html"
        self.html = "<!doctype html><title>模拟面板</title>\n<p>仅测试</p>"
        self.panel.write_bytes(self.html.encode())
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.calls, self.server.replies = [], []
        self.server.key = secrets.token_urlsafe(32)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.session = self.home / "session.json"
        self.session.write_text(json.dumps(dict(port=self.server.server_port, bridge=self.server.key)),
                                encoding="utf-8")

    def exchange(self, *requests, extensions=CAPS, version="2025-11-25", notifications=()):
        init = rpc("initialize", protocolVersion=version, capabilities={"extensions": extensions},
                   clientInfo=dict(name="test", version="1.0.0"))
        messages = [dict(init, id=0), rpc("notifications/initialized"), *notifications]
        messages.extend(dict(r, id=i) for i, r in enumerate(requests, 1))
        stream = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages).encode()
        result = subprocess.run([sys.executable, "-X", "utf8", "-I", "-S", "-B", str(self.script)],
                                cwd=HERE, env=dict(os.environ, QUADBODY_STUDIO_HOME=str(self.home)),
                                input=stream, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.stderr)
        self.assertFalse(self.server.key.encode() in result.stdout)
        self.assertFalse(b"PRIVATE_MARKER" in result.stdout)
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in responses], list(range(len(requests) + 1)))
        self.assertTrue(all(r["jsonrpc"] == "2.0" for r in responses))
        return responses

    def test_metadata_and_panel(self):
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        config = json.loads((PLUGIN / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["mcpServers"]["panel"], dict(command="py", args=[
            "-3", "-X", "utf8", "-I", "-S", "-B", "${PLUGIN_ROOT}/bridge.py"]))
        init, tools, listing, read, bad, empty, opened = self.exchange(
            rpc("tools/list"), rpc("resources/list"), rpc("resources/read", uri=URI),
            rpc("resources/read", uri=URI + "/../session.json"), call("open"),
            call("open", library="demo", id="abc_1-2"))
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(init["result"]["serverInfo"]["version"], manifest["version"])
        self.assertIn("resources", init["result"]["capabilities"])
        tools = {t["name"]: t for t in tools["result"]["tools"]}
        self.assertEqual(set(tools), {"quadbody_" + s for s in (
            "open", "snapshot", "state", "capabilities", "command",
            "preferences", "quota", "picker", "draft", "link")})
        meta = tools.pop("quadbody_open")["_meta"]
        self.assertEqual(meta["ui"]["resourceUri"], URI)
        self.assertEqual(meta[AGY]["entrypoints"], [
            dict(type="aux_pane", title=manifest["displayName"], tabKey="resourceUri")])
        for tool in tools.values():
            self.assertEqual(tool["_meta"]["ui"]["visibility"], ["app"])
        self.assertEqual(listing["result"]["resources"][0]["uri"], URI)
        resource, = read["result"]["contents"]
        self.assertEqual((resource["uri"], resource["mimeType"], resource["text"]), (URI, MIME, self.html))
        self.assertIn("error", bad)
        self.assertEqual(empty["result"]["structuredContent"], {})
        self.assertEqual(opened["result"]["structuredContent"], dict(library="demo", id="abc_1-2"))
        self.assertFalse(self.server.calls)

    def test_plain_clients_cannot_call_hidden_tools(self):
        for ext in ({}, {UI: {}}, {AGY: CAPS[AGY]}, {UI: {}, AGY: {"entrypoints": ["global"]}},
                    {UI: {}, AGY: {"entrypoints": "aux_pane"}}):
            init, tools, opened, res, hidden = self.exchange(
                rpc("tools/list"), call("open"), rpc("resources/read", uri=URI),
                call("snapshot", library="live"), extensions=ext, version="2025-06-18")
            self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
            self.assertNotIn("resources", init["result"]["capabilities"])
            entry, = tools["result"]["tools"]
            self.assertEqual(entry["name"], "quadbody_open")
            self.assertNotIn("_meta", entry)
            self.assertEqual(set(opened["result"]), {"content"})
            self.assertIn("error", res)
            self.assertIn("error", hidden)
        self.assertFalse(self.server.calls)

    def test_allowed_calls_and_projection(self):
        item = dict(id="w1", actor="codex", title="步骤", state="QUEUED", round=1, model="test",
                    effort="low", mode="read-only", files=["PRIVATE_MARKER"], error="PRIVATE_MARKER",
                    result="PRIVATE_MARKER", tokens=None, elapsed=None, deps=[])
        task = dict(DRAFT, id="a", version=1, state="ACTIVE", created=1, updated=2,
                    goal="PRIVATE_MARKER", workspace="PRIVATE_MARKER", items=[item], canComplete=False,
                    warning="C:/PRIVATE_MARKER/info")
        snapshot = dict(library="demo", tasks=[task], baseUrl=self.url, prefs=dict(agents=[], theme="system",
                        library="demo", reduceMotion=False), setup=True, legacyCount=0, prefVersion=1,
                        agents=[], defaultWorkspace="PRIVATE_MARKER", quota=[], extra="PRIVATE_MARKER")
        data = [snapshot, {"url": self.url + "?lib=demo&draft=" + "a"*32},
                {"url": self.url + "?lib=live&task=x_1&tree=1"}, {"url": self.url + "?lib=demo"}]
        self.server.replies = [(200, dict(ok=True, data=d)) for d in data]
        bodies = [dict(op="snapshot", library="demo"), dict(op="draft", library="demo", draft=DRAFT),
                  dict(op="link", library="live", id="x_1", tree=True), dict(op="link", library="demo")]
        _, *answers = self.exchange(*(call(**b) for b in bodies))
        self.assertEqual(self.server.calls, [("/bridge", "application/json", True, b) for b in bodies])
        for i, answer in enumerate(answers):
            result = answer["result"]
            value = result["structuredContent"]
            self.assertNotIn("127.0.0.1", str(result["content"]))
            if i:
                self.assertEqual(value, data[i])
            else:
                self.assertEqual(value["tasks"][0]["items"][0]["files"], [])
                self.assertEqual(value["tasks"][0]["title"], "草稿")
                self.assertEqual(value["defaultWorkspace"], "")
                self.assertEqual(value["tasks"][0]["warning"], "")

    def test_invalid_input_no_http(self):
        calls = [call("approve", library="live"), call("open", id="../a"), call("link", library="bad"),
                 call("link", library="live", tree=1), call("snapshot", library="live", url="x"),
                 rpc("tools/call", name="quadbody_link", arguments={"op": "approve", "library": "live"}),
                 call("draft", library="live", draft=dict(DRAFT, action="approve")),
                 call("draft", library="demo", draft=dict(DRAFT, members=[dict(MEMBER, secret="x")]))]
        _, *answers = self.exchange(*calls)
        for a in answers:
            self.assertTrue("error" in a or a["result"]["isError"])
        self.assertFalse(self.server.calls)

    def test_invalid_replies_are_not_forwarded(self):
        self.server.replies = [(200, dict(ok=False, error="PRIVATE_MARKER")), (302, {}), (403, {})]
        urls = ["http://localhost:1234/", self.url+"?lib=live&task=x", self.url+"?lib=demo",
                self.url+"?lib=live&action=approve", self.url+"?lib=live#PRIVATE_MARKER"]
        self.server.replies += [(200, dict(ok=True, data=dict(url=u))) for u in urls]
        self.server.replies += [(200, dict(ok=True, data=dict(library="live", baseUrl="http://localhost/"))),
                                (200, dict(ok=True, data=dict(url=self.url+"?lib=live&draft=abc")))]
        _, *answers = self.exchange(*([call("link", library="live")] * (3+len(urls))),
                                   call("snapshot", library="live"), call("draft", library="live", draft=DRAFT))
        for a in answers:
            self.assertTrue(a["result"]["isError"])
            self.assertNotIn("structuredContent", a["result"])
        self.assertEqual(len(self.server.calls), len(answers))

    def test_notifications_and_invalid_resources(self):
        self.panel.unlink()
        _, missing, second, ping = self.exchange(
            rpc("resources/read", uri=URI), rpc("initialize", protocolVersion="2025-11-25", capabilities={}),
            rpc("ping"), notifications=[call("draft", library="live", draft=DRAFT)])
        self.assertIn("error", missing)
        self.assertIn("error", second)
        self.assertEqual(ping["result"], {})
        self.assertFalse(self.server.calls)

    def test_snapshot_rejects_secret_and_nested_payload(self):
        data = dict(library="demo", tasks=[], baseUrl=self.url, prefs=dict(agents=[]), quota=[], agents=[])
        self.server.replies = [
            (200, dict(ok=True, data=dict(data, agents=[dict(reason=reason)])))
            for reason in (self.server.key, {"detail": "PRIVATE_MARKER"})]
        _, *answers = self.exchange(call("snapshot", library="demo"), call("snapshot", library="demo"))
        for answer in answers:
            self.assertTrue(answer["result"]["isError"])

    def test_missing_or_invalid_session(self):
        self.session.unlink()
        for descriptor in (None, {"port": True, "bridge": self.server.key},
                           {"port": self.server.server_port, "bridge": "PRIVATE_MARKER\r\n"}):
            if descriptor:
                self.session.write_text(json.dumps(descriptor), encoding="utf-8")
            _, result, ping = self.exchange(call("snapshot", library="live"), rpc("ping"))
            self.assertTrue(result["result"]["isError"])
            self.assertEqual(ping["result"], {})
        self.assertFalse(self.server.calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
