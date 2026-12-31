"""AGY 单次工具批准开关；仅模拟子进程，不访问真实模型与配置。"""
from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters


class AgySkipApprovalsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = {"enabled": True, "driver": "agy", "default_model": "gemini-test-high", "default_effort": "high",
                    "available_models": ["gemini-test-high"]}
        self.request = adapters.InvokeRequest(mission_id="TEST", item_id="I", caller="codex", target="gemini",
                                             mode="edit", workspace=self.home, prompt="测试",
                                             allow_paths=["output.txt"], model="gemini-test-high", effort="high")
        self.binary = patch.object(adapters.AgyAdapter, "_binary", return_value=self.home / "fake-agy.exe")
        self.spawn = patch.object(adapters.subprocess, "Popen")
        self.fake_binary = self.binary.start(); self.addCleanup(self.binary.stop)
        self.popen = self.spawn.start(); self.addCleanup(self.spawn.stop)
        self.proc = self.popen.return_value
        self.proc.returncode = 0
        self.proc.communicate.return_value = (b'{"response":"ok"}', b'')

    def invoke(self, limits=None, request=None):
        return adapters.AgyAdapter("gemini", self.cfg, self.home, limits or {}).invoke(request or self.request)

    def test_default_and_false_preserve_previous_args(self):
        for limits in ({}, {"studio_worker_skip_tool_approvals": False}):
            with self.subTest(limits=limits):
                self.assertTrue(self.invoke(limits).ok)
                cmd = self.popen.call_args.args[0]
                self.assertNotIn("--dangerously-skip-permissions", cmd)
                self.assertEqual(cmd[cmd.index("--mode")+1], "accept-edits")

    def test_explicit_edit_adds_single_call_flag_without_global_configuration(self):
        settings = {"studio_worker_skip_tool_approvals": True}
        self.assertTrue(self.invoke(settings).ok)
        cmd = self.popen.call_args.args[0]
        self.assertEqual(cmd.count("--dangerously-skip-permissions"), 1)
        self.assertEqual(cmd[cmd.index("--mode")+1], "accept-edits")
        self.assertNotIn("--settings", cmd)
        self.assertEqual(settings, {"studio_worker_skip_tool_approvals": True})
        self.assertEqual(list(self.home.iterdir()), [])
        self.popen.reset_mock()
        self.assertTrue(self.invoke().ok)
        self.assertNotIn("--dangerously-skip-permissions", self.popen.call_args.args[0])

    def test_invalid_type_rejected_before_binary_or_process(self):
        for bad in (1, "true", None, [], {}):
            with self.subTest(value=bad):
                self.popen.reset_mock(); self.fake_binary.reset_mock()
                with self.assertRaises(adapters.AdapterError) as ex:
                    self.invoke({"studio_worker_skip_tool_approvals": bad})
                self.assertEqual(ex.exception.code, "INVALID_PERMISSION")
                self.popen.assert_not_called(); self.fake_binary.assert_not_called()

    def test_read_only_conflict_rejected_before_process(self):
        self.request.mode = "read-only"
        self.request.allow_paths = []
        with self.assertRaises(adapters.AdapterError) as ex:
            self.invoke({"studio_worker_skip_tool_approvals": True})
        self.assertEqual(ex.exception.code, "INVALID_PERMISSION")
        self.popen.assert_not_called(); self.fake_binary.assert_not_called()

    def test_failure_does_not_retry_or_fallback_when_skip_enabled(self):
        self.proc.returncode = 1
        self.proc.communicate.return_value = (b'', b'transient')
        with patch.object(adapters, "is_transient_network_error", return_value=True) as transient, \
             patch.object(adapters, "list_live_agy_models") as models:
            result = self.invoke({"studio_worker_skip_tool_approvals": True})
        self.assertFalse(result.ok)
        self.assertEqual(self.popen.call_count, 1)
        transient.assert_not_called(); models.assert_not_called()

    def test_enabling_auto_approval_does_not_expand_file_allowlist(self):
        def run(**_):
            (self.home / "unexpected.txt").write_text("changed", encoding="utf8")
            return (b'{"response":"ok"}', b'')
        self.proc.communicate.side_effect = run
        result = self.invoke({"studio_worker_skip_tool_approvals": True})
        self.assertTrue(result.ok)
        self.assertEqual(result.outside_files, ["unexpected.txt"])
        self.assertIn("unexpected.txt", result.changed_files)
    def test_extra_environment_does_not_enable_the_flag(self):
        self.request.extra_env = {"studio_worker_skip_tool_approvals": "true"}
        self.assertTrue(self.invoke().ok)
        self.assertNotIn("--dangerously-skip-permissions", self.popen.call_args.args[0])


if __name__ == "__main__":
    unittest.main()