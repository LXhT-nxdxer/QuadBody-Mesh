import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import adapters
import context_hub
from studio import runtime, capabilities


class NativeClaude(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        doc = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf8")
        profile = json.loads(doc.split("### Claude Code")[1].split("```json")[1].split("```")[0])
        self.cfg = {"agents": {"claude": profile}}
        self.driver = adapters.create_adapter("claude", self.cfg, self.root)
        self.req = adapters.InvokeRequest("M","I","user","claude","read-only",self.root,"审查")
        mock = patch("adapters.subprocess.Popen")
        self.spawn = mock.start()
        self.addCleanup(mock.stop)
        self.proc = self.spawn.return_value
        self.proc.returncode = 0
        self.proc.communicate.return_value = (json.dumps(dict(type="result", subtype="success",
            is_error=False, result="完成", usage={"input_tokens":3})).encode(), b"")
        self.driver.cfg["binary"] = str(Path(sys.executable))

    def test_read(self):
        self.assertTrue(self.driver.health()["binary_exists"])
        result = self.driver.invoke(self.req)
        self.assertTrue(result.ok)
        self.assertEqual(result.usage["input_tokens"],3)
        self.assertIn("Read,Glob,Grep",self.spawn.call_args.args[0])
        self.assertIn("dontAsk",self.spawn.call_args.args[0])

    def test_edit(self):
        self.req.mode, self.req.allow_paths = "edit", ["a.txt"]
        self.assertTrue(self.driver.invoke(self.req).ok)
        cmd = self.spawn.call_args.args[0]
        for flag in ("acceptEdits", "--restricted", "--strict-mcp-config", "--disable-slash-commands"):
            self.assertIn(flag, cmd)
        deny = json.loads(cmd[cmd.index("--settings")+1])["permissions"]["deny"]
        for rule in ("Edit(**/.git/**)", "Edit(**/node_modules/**)", "Edit(**/*.sqlite3)"):
            self.assertIn(rule, deny)

    def test_outside(self):
        with patch("adapters.snapshot_workspace",side_effect=[{},{"x":"hash"}]):
            self.assertEqual(self.driver.invoke(self.req).error_code,"OUTSIDE_FILES_CHANGED")

    def test_invalid(self):
        self.proc.communicate.return_value = (b"broken",b"")
        self.assertFalse(self.driver.invoke(self.req).ok)

    def test_blocked(self):
        self.req.mode = "edit"
        with self.assertRaises(adapters.AdapterError):
            self.driver.invoke(self.req)
        self.driver.cfg["enabled"] = False
        with self.assertRaises(adapters.AdapterError):
            self.driver.invoke(self.req)
        self.spawn.assert_not_called()

    def test_routes(self):
        self.assertEqual(capabilities.describe("claude",self.cfg)["driver"],"claude-code")
        self.assertEqual(capabilities.describe("claude")["driver"],"agy")
        with self.assertRaises(ValueError):
            context_hub.find_sessions(self.cfg,agent="claude")
        self.assertFalse(context_hub.cleanup_ephemeral_session(self.cfg,"claude","12345678")["cleaned"])
        runtime.quota_data(self.cfg,self.root)
        self.spawn.assert_not_called()

    def test_denied_tool_is_not_success(self):
        response = dict(type="result", subtype="success", is_error=False,
                        result="部分完成", permission_denials=[{"tool_name": "Write"}])
        self.proc.communicate.return_value = json.dumps(response).encode(), b""
        result = self.driver.invoke(self.req)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "CLAUDE_PERMISSION_DENIED")
        self.assertEqual(self.spawn.call_count, 1)


class ClaudePreferences(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "state"
        self.example = self.root / "config.example.json"
        self.example.write_bytes((runtime.ROOT / "config.example.json").read_bytes())
        self.available = {"agy", "claude-code"}

        def ready(name, cfg, folder, demo):
            available = demo or (name == "claude" and cfg["agents"][name]["driver"] in self.available)
            return available, "可用" if available else "未安装", "测试"

        patcher = patch("studio.runtime._ready", side_effect=ready)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.open_runtime()

    def open_runtime(self):
        self.r = runtime.Runtime(self.home, self.root)
        self.addCleanup(self.r.close)

    def save(self, source, enabled=True):
        snap = self.r.snapshot("live")
        prefs = snap["prefs"]
        prefs["claudeSource"] = source
        member = next(a for a in snap["agents"] if a["id"] == "claude")
        entry = member["sources"].get(source, member)
        prefs["agents"] = [dict(a, enabled=enabled, model=entry["model"], effort=entry["effort"])
                           if a["id"] == "claude" else a for a in prefs["agents"]]
        self.r.preferences("live", prefs, snap["prefVersion"])

    def test_change_restart_demo_and_switch_back(self):
        self.assertEqual(self.r.snapshot("live")["prefs"]["claudeSource"], "auto")
        self.assertEqual(self.r.effective("live")["agents"]["claude"]["driver"], "agy")
        self.save("claude-code")
        self.assertEqual(self.r.engines["live"].cfg["agents"]["claude"]["driver"], "claude-code")
        demo = self.r.snapshot("demo")
        self.assertNotIn("claudeSource", demo["prefs"])
        self.r.preferences("demo", demo["prefs"], demo["prefVersion"])
        self.r.close()
        self.open_runtime()
        self.assertEqual(self.r.snapshot("live")["prefs"]["claudeSource"], "claude-code")
        self.assertEqual(self.r.effective("live")["agents"]["claude"]["available_models"], ["sonnet", "opus"])
        self.save("agy")
        self.assertEqual(self.r.engines["live"].cfg["agents"]["claude"]["driver"], "agy")
        self.assertFalse((self.root / "config.json").exists())

    def test_reject_unknown_stale_busy_and_wrong_model(self):
        with self.assertRaises(runtime.StudioError):
            self.save("bad")
        with patch.object(self.r.engines["live"], "busy", return_value=True):
            with self.assertRaises(runtime.StudioError):
                self.save("claude-code")
        prefs = dict(self.r.snapshot("live")["prefs"], claudeSource="claude-code")
        with self.assertRaises(runtime.StudioError):
            self.r.preferences("live", prefs, self.r.version)
        self.assertEqual(self.r.version, 0)
        self.save("agy")
        with self.assertRaises(runtime.StudioError):
            self.r.preferences("live", prefs, 0)

    def test_analysis_uses_saved_model_and_effort(self):
        from unittest.mock import Mock
        self.save("claude-code")
        prefs = self.r.snapshot("live")["prefs"]
        prefs["agents"] = [dict(a, model="opus", effort="high") if a["id"] == "claude" else a
                           for a in prefs["agents"]]
        self.r.preferences("live", prefs, self.r.version)
        engine = self.r.engines["live"]
        client = Mock()
        client.invoke.return_value = adapters.InvokeResult(True, "完成", 0, "test", 0)
        with patch.object(engine, "adapter_factory", return_value=client):
            engine._invoke_readonly_helper("test", "claude", "检查", str(self.home))
        req = client.invoke.call_args.args[0]
        self.assertEqual((req.model, req.effort), ("opus", "high"))

    def test_corrupt_saved_source_never_enables_provider(self):
        self.save("agy")
        self.r.close()
        path = self.home / "prefs.json"
        saved = json.loads(path.read_text(encoding="utf8"))
        saved["claudeSource"] = ["unknown"]
        runtime.save_json(path, saved)
        self.open_runtime()
        self.assertEqual(self.r.claude_source, "auto")
        self.assertFalse(self.r.effective("live")["agents"]["claude"]["enabled"])

    def test_auto_and_uninstalled(self):
        self.r.close()
        self.available.remove("agy")
        self.open_runtime()
        self.assertEqual(self.r.catalog["live"]["claude"]["driver"], "claude-code")
        with self.assertRaises(runtime.StudioError):
            self.save("agy")
        self.save("agy", False)
        self.assertFalse(self.r.effective("live")["agents"]["claude"]["enabled"])
        self.save("auto")
        self.assertTrue(self.r.effective("live")["agents"]["claude"]["enabled"])

    def test_configured_native_is_preserved_without_path_leak(self):
        self.r.close()
        cfg = json.loads(self.example.read_text(encoding="utf8"))
        cfg["agents"]["claude"].update(driver="claude-code", binary="private-entry",
                                      default_model="opus", available_models=["opus"])
        runtime.save_json(self.root / "config.json", cfg)
        self.open_runtime()
        self.assertNotIn("private-entry", json.dumps(self.r.snapshot("live")))
        self.save("agy")
        self.assertNotEqual(self.r.effective("live")["agents"]["claude"]["binary"], "private-entry")
        self.save("claude-code")
        self.assertEqual(self.r.effective("live")["agents"]["claude"]["binary"], "private-entry")
