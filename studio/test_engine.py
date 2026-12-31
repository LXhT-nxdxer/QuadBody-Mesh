"""操控台引擎验收。仅使用临时项目、独立任务库和合成客户端，不读取个人配置。"""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import adapters
import mesh_store as store
from studio import engine


def _config():
    agents = {}
    for name in ("codex", "dsh", "gemini", "claude"):
        driver = name if name in ("codex", "dsh") else "agy"
        models = [name + "-test-" + level for level in ("low", "high")] if driver == "agy" else [
            name + "-test", name + "-plus"]
        agents[name] = dict(driver=driver, enabled=True, default_model=models[0], default_effort="low",
                            available_models=models, available_efforts=["low", "high"])
    return dict(agents=agents, limits={"max_call_depth": 2, "max_rework": 2},
                effort_policy={"require_user_approval_on_change": True},
                heavy_collaboration_gate={"enabled": True, "min_members": 3})


def _ok(req, **extra):
    return adapters.InvokeResult(True, f"结果 {req.target} {req.item_id}", 0, req.item_id, .1, **extra)


class EngineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.project = self.home / "project"
        self.project.mkdir()
        self.db = self.home / "tasks.sqlite3"
        self.cfg = _config()
        self.calls = []
        self.invoke = _ok
        self.e = self.open()

    def open(self, *, db=None, state=None, demo=False, factory=None):
        instance = engine.Engine(db or self.db, self.cfg, self.home,
                                 state_dir=state or self.home, demo=demo,
                                 adapter_factory=factory or self.factory)
        self.addCleanup(instance.close)
        return instance

    def factory(self, name, cfg, cfg_dir):
        def run(req):
            self.calls.append((name, cfg, req))
            return self.invoke(req)
        return mock.Mock(invoke=run)

    def draft(self, *names, edit=False):
        members = [dict(id=n, role="负责 " + n, model=self.cfg["agents"][n]["default_model"], effort="low")
                   for n in names]
        return dict(title="隔离任务", goal="分析项目并给出实现建议", criteria="有可核查结果",
                    workspace=str(self.project), mode="edit" if edit else "read-only",
                    allow=["src/a.py"] if edit else [], controller=names[0], members=members)

    def create(self, *names, edit=False, service=None):
        return (service or self.e).command("create", self.draft(*names, edit=edit), uuid.uuid4().hex)

    def task(self, ref):
        return next(t for t in self.e.tasks() if t["id"] == ref["id"])

    def act(self, ref, action, **payload):
        return self.e.command(action, {"id": ref["id"], **payload}, uuid.uuid4().hex, ref["version"])

    def wait(self, ref):
        deadline = time.monotonic() + 6
        while self.e.busy() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.e.busy(), "隔离工作项未按时收尾")
        return self.task(ref)

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(engine.StudioError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code)

    def test_empty_and_legacy_store_are_read_only(self):
        self.assertEqual(self.e.tasks(), [])
        self.assertFalse(self.db.exists())
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE legacy(k TEXT)")
        db.close()
        digest = hashlib.sha256(self.db.read_bytes()).digest()
        other = self.open()
        self.assertEqual(other.tasks(), [])
        self.rejected("MISSION_NOT_FOUND", other.command, "pause", {"id": "missing"}, "none", 1)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).digest(), digest)
        self.assertEqual(list(self.home.glob("tasks.sqlite3*")), [self.db])

    def test_pair_approval_dependency_evidence_and_completion(self):
        self.cfg["agents"].pop("gemini")
        draft = self.draft("codex", "dsh", edit=True)
        pending = self.e.command("create", draft, "save")
        self.assertRegex(pending["id"], r"^studio-[a-f0-9]{16}$")
        self.assertEqual(self.e.command("create", draft, "save"), pending)
        self.assertEqual(self.task(pending)["state"], "PENDING_APPROVAL")
        self.assertFalse(self.e.busy())
        self.assertFalse(self.calls)
        self.rejected("APPROVAL_REQUIRED", self.act, pending, "resume")
        self.rejected("MEMBER_NOT_ALLOWED", self.act, pending, "approve", members=draft["members"][:1])
        chosen = copy.deepcopy(draft["members"])
        chosen[0].update(model="codex-plus", effort="high")
        self.invoke = lambda r: _ok(r, changed_files=["src/a.py"], usage={"input_tokens": 2, "output_tokens": 3}
                                    ) if r.target == "codex" else _ok(r)
        first = self.wait(self.act(pending, "approve", members=chosen))
        upstream, controller = first["items"]
        self.assertEqual(first["members"], chosen)
        self.assertEqual([i["state"] for i in first["items"]], [store.REVIEW, "QUEUED"])
        self.assertEqual(controller["deps"], [upstream["id"]])
        self.assertIsNone(upstream["tokens"])
        self.assertEqual(self.calls[0][2].mode, "read-only")
        self.assertEqual(self.calls[0][2].allow_paths, [])
        self.assertEqual(len(self.calls), 1)
        self.rejected("COMPLETION_BLOCKED", self.act, first, "complete")
        self.rejected("WORK_PENDING", self.act, first, "handoff", to="dsh")
        self.rejected("MEMBER_NOT_ALLOWED", self.act, first, "append", to="claude", brief="不应派发")
        main = self.wait(self.act(first, "accept", item=upstream["id"]))
        self.assertEqual([row[0] for row in self.calls], ["dsh", "codex"])
        _, cfg, req = self.calls[1]
        self.assertTrue(cfg["limits"]["studio_single_call"])
        self.assertNotIn("studio_single_call", self.cfg["limits"])
        self.assertEqual(req.extra_env["MESH_LEAF_ONLY"], "1")
        self.assertIn(upstream["result"], req.prompt)
        self.assertIn(draft["criteria"], req.prompt)
        self.assertEqual((req.caller, req.mode, req.model, req.effort), ("user", "edit", "codex-plus", "high"))
        self.assertEqual(req.allow_paths, ["src/a.py"])
        self.assertFalse(main["canComplete"])
        self.assertEqual(main["items"][1]["files"], ["src/a.py"])
        self.assertEqual(main["items"][1]["tokens"], 5)
        accepted = self.task(self.act(main, "accept", item=controller["id"]))
        self.assertTrue(accepted["canComplete"])
        done = self.task(self.act(accepted, "complete"))
        self.assertEqual(done["state"], "COMPLETED")
        self.assertFalse(done["canComplete"])

    def test_three_members_local_triage_and_parallelism(self):
        pending = self.create("dsh", "codex", "gemini", edit=True)
        with self.e._reader() as db:
            m = store._load_mission(db, pending["id"])
            self.assertEqual(m["upgrade_gate_state"], "PENDING_USER_APPROVAL")
            self.assertEqual(m["upgrade_plan"]["triage_source"], "local_heuristic")
        self.assertFalse(self.calls)
        barrier = threading.Barrier(2, timeout=3)

        def parallel(req):
            if req.target != "dsh":
                barrier.wait()
            return _ok(req)

        self.invoke = parallel
        selected = self.task(pending)["members"]
        selected[2].update(model="gemini-test-high", effort="high")
        first = self.wait(self.act(pending, "approve", members=selected))
        self.assertCountEqual([c[0] for c in self.calls], ["gemini", "codex"])
        self.assertTrue(all(c[2].mode == "read-only" for c in self.calls))
        self.assertEqual([i["state"] for i in first["items"]], [store.REVIEW, store.REVIEW, "QUEUED"])
        with self.e._reader() as db:
            m = store._load_mission(db, pending["id"])
            self.assertEqual(m["upgrade_gate_state"], "APPROVED_CUSTOM")
            self.assertEqual(m["upgrade_plan"]["effective_config"]["gemini"]["effort"], "high")
        one = self.wait(self.act(first, "accept", item=first["items"][0]["id"]))
        self.assertEqual(len(self.calls), 2)
        both = self.wait(self.act(one, "accept", item=first["items"][1]["id"]))
        self.assertEqual(both["items"][-1]["state"], store.REVIEW)
        self.assertEqual(self.calls[-1][0], "dsh")
        for r in first["items"][:2]:
            self.assertIn(r["result"], self.calls[-1][2].prompt)

    def test_cross_entry_idempotency_and_version(self):
        task = self.create("dsh")
        peer = self.open()
        payload = {"id": task["id"]}
        args = ("approve", payload, "same", task["version"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda service: service.command(*args), [self.e, peer]))
        self.assertEqual(results[0], results[1])
        peer.close()
        view = self.wait(task)
        self.assertEqual(self.e.command(*args), results[0])
        self.rejected("STALE_VERSION", self.e.command, "approve", payload, "new", task["version"])
        self.rejected("REQUEST_CONFLICT", self.e.command, "cancel", payload, "same", view["version"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(view["items"][0]["state"], store.REVIEW)

    def test_rework_rewires_dependencies_and_check_is_not_acceptance(self):
        self.invoke = lambda r: adapters.InvokeResult(False, "", 1, "mock", .2, error_code="TIMEOUT")
        failed = self.wait(self.act(self.create("dsh", "codex"), "approve"))
        self.assertEqual(failed["state"], "CHECK_REQUIRED")
        old = failed["items"][0]["id"]
        self.rejected("NOT_READY_FOR_REVIEW", self.act, failed, "accept", item=old)
        self.assertEqual(len(self.calls), 1)
        self.invoke = _ok
        retried = self.wait(self.act(failed, "rework", item=old, note="核对时限"))
        self.assertEqual(retried["items"][0]["state"], "REWORK_REQUESTED")
        new = retried["items"][-1]
        self.assertEqual(new["prior"], old)
        self.assertEqual(new["round"], 2)
        self.assertIn("核对时限", self.calls[-1][2].prompt)
        self.assertEqual(retried["items"][1]["deps"], [new["id"]])
        self.rejected("CANNOT_REWORK", self.act, retried, "rework", item=old, note="重复")
        result = self.wait(self.act(retried, "accept", item=new["id"]))
        self.assertEqual([c[0] for c in self.calls], ["codex", "codex", "dsh"])
        self.assertIn(new["result"], self.calls[-1][2].prompt)
        done = self.task(self.act(result, "accept", item=result["items"][1]["id"]))
        self.assertTrue(done["canComplete"])

    def test_handoff_downgrades_former_controller_and_append(self):
        t = self.wait(self.act(self.create("codex", "dsh", edit=True), "approve"))
        t = self.wait(self.act(t, "accept", item=t["items"][0]["id"]))
        old = t["items"][1]["id"]
        t = self.task(self.act(t, "handoff", to="dsh"))
        self.assertEqual(t["controller"], "dsh")
        self.assertEqual(len(self.calls), 2)
        t = self.wait(self.act(t, "rework", item=old, note="再读一次"))
        req = self.calls[-1][2]
        self.assertEqual((req.target, req.mode, req.allow_paths), ("codex", "read-only", []))
        t = self.wait(self.act(t, "append", to="dsh", brief="补充验证"))
        req = self.calls[-1][2]
        self.assertEqual((req.target, req.mode, req.allow_paths), ("dsh", "edit", ["src/a.py"]))
        self.assertIn("补充验证", req.prompt)
        self.assertEqual(t["items"][-1]["state"], store.REVIEW)

    def test_pause_cancel_preserve_running_and_late_usage(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def blocked(req):
            entered.set()
            release.wait(4)
            return _ok(req, usage={"total_tokens": 8})

        self.invoke = blocked
        ref = self.act(self.create("codex", "dsh"), "approve")
        self.assertTrue(entered.wait(2))
        running = self.task(ref)
        self.rejected("WORK_PENDING", self.act, running, "handoff", to="dsh")
        paused = self.task(self.act(running, "pause"))
        self.assertEqual(paused["state"], "PAUSED")
        self.assertIn("正在执行", paused["warning"])
        cancelled = self.task(self.act(paused, "cancel"))
        self.assertEqual([i["state"] for i in cancelled["items"]], ["RUNNING", "CANCELLED"])
        self.assertIn("正在执行", cancelled["warning"])
        release.set()
        final = self.wait(cancelled)
        self.assertEqual(final["items"][0]["tokens"], 8)
        self.assertEqual(final["items"][0]["state"], "CANCELLED")
        self.assertEqual(len(self.calls), 1)

    def test_disabled_and_invalid_scope_rejected_before_dispatch(self):
        self.cfg["agents"]["codex"]["enabled"] = False
        self.rejected("AGENT_DISABLED", self.create, "codex")
        self.cfg["agents"]["codex"]["enabled"] = True
        (self.project / "src").mkdir()
        for path in ("../a", "*", "C:/x", "src/a:stream", "src/con", "a/", "src", "src/x.",
                     ".git/config", "node_modules/a.js", "mesh.sqlite3", "file.tmp"):
            with self.subTest(path=path):
                draft = self.draft("dsh", edit=True)
                draft["allow"] = [path]
                self.rejected("INVALID_PATH", self.e.command, "create", draft, "invalid")
        for path in ("//machine/share", r"\\?\C:\project", r"\\.\pipe\project", "relative"):
            with self.subTest(workspace=path):
                draft = self.draft("dsh")
                draft["workspace"] = path
                self.rejected("INVALID_WORKSPACE", self.e.command, "create", draft, "invalid")
        draft = self.draft("gemini")
        draft["members"][0]["effort"] = "high"
        self.rejected("MODEL_EFFORT_MISMATCH", self.e.command, "create", draft, "invalid")
        self.assertFalse(self.calls)
        self.assertEqual(self.e.tasks(), [])

    def test_reject_hard_link_and_parent_file(self):
        original = self.home / "separate.txt"
        original.write_text("隔离文件", encoding="utf8")
        link = self.project / "alias.txt"
        try:
            link.hardlink_to(original)
        except OSError:
            self.skipTest("该临时文件系统不支持硬链接")
        for path in ("alias.txt", "alias.txt/other"):
            draft = self.draft("codex", edit=True)
            draft["allow"] = [path]
            self.rejected("INVALID_PATH", self.e.command, "create", draft, "link")
        self.assertEqual(original.read_text(encoding="utf8"), "隔离文件")
        self.assertFalse(self.calls)

    def test_pausing_before_claim_never_dispatches(self):
        pending = self.create("dsh")
        with self.e._lock:
            approved = self.act(pending, "approve")
            self.act(approved, "pause")
        paused = self.wait(approved)
        self.assertEqual(paused["state"], "PAUSED")
        self.assertEqual(paused["items"][0]["state"], "QUEUED")
        self.assertFalse(self.calls)
        final = self.wait(self.act(paused, "resume"))
        self.assertEqual(final["items"][0]["state"], store.REVIEW)
        self.assertEqual(len(self.calls), 1)

    def test_conflicting_writer_holds_until_manual_resume(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def blocked(req):
            entered.set()
            release.wait(5)
            return _ok(req)

        self.invoke = blocked
        owner = self.act(self.create("codex", edit=True), "approve")
        self.assertTrue(entered.wait(2))
        other = self.act(self.create("dsh", edit=True), "approve")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and self.task(other)["state"] == "ACTIVE":
            time.sleep(.01)
        held = self.task(other)
        self.assertEqual(held["state"], "PAUSED")
        self.assertIn("FILE_LOCK_CONFLICT", held["warning"])
        self.assertEqual(held["items"][0]["state"], "QUEUED")
        release.set()
        self.assertEqual(self.wait(owner)["items"][0]["state"], store.REVIEW)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.wait(self.act(held, "resume"))["items"][0]["state"], store.REVIEW)
        self.assertEqual([row[0] for row in self.calls], ["codex", "dsh"])

    def test_exception_redacts_secret_and_releases_lease(self):
        def interrupted(req):
            raise adapters.AdapterError("MOCK_FAILURE", "token=abcdefghijklmnop")

        self.invoke = interrupted
        held = self.wait(self.act(self.create("codex", edit=True), "approve"))
        self.assertEqual(held["state"], "CHECK_REQUIRED")
        self.assertIn("MOCK_FAILURE", held["items"][0]["error"])
        self.assertNotIn("abcdefghijklmnop", held["items"][0]["error"])
        with self.e._reader() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM file_leases").fetchone()[0], 0)
        self.assertEqual(len(self.calls), 1)

    def test_config_rechecked_before_accept_and_before_claim(self):
        ref = self.wait(self.act(self.create("codex", "dsh"), "approve"))
        updated = copy.deepcopy(self.cfg)
        updated["agents"]["codex"]["enabled"] = False
        self.e.update_config(updated)
        upstream = ref["items"][0]["id"]
        self.rejected("AGENT_DISABLED", self.act, ref, "accept", item=upstream)
        self.assertEqual(self.task(ref)["version"], ref["version"])
        self.e.update_config(self.cfg)
        with self.e._lock:
            self.act(ref, "accept", item=upstream)
            self.e.update_config(updated)
        held = self.wait(ref)
        self.assertEqual(held["state"], "PAUSED")
        self.assertIn("AGENT_DISABLED", held["warning"])
        self.assertEqual(len(self.calls), 1)
        updated["agents"]["codex"].update(enabled=True, default_model="codex-plus", default_effort="high")
        self.e.update_config(updated)
        self.wait(self.act(held, "resume"))
        self.assertEqual((self.calls[-1][2].model, self.calls[-1][2].effort), ("codex-test", "low"))

    def test_missing_evidence_and_outside_files_block_review(self):
        for edit, change in ((False, "other.py"), (True, "src/unlisted.py"), (True, "src/a.py/sub")):
            with self.subTest(edit=edit, change=change):
                self.invoke = lambda r: _ok(r, changed_files=[change])
                t = self.wait(self.act(self.create("codex", edit=edit), "approve"))
                self.assertEqual(t["state"], "CHECK_REQUIRED")
                self.assertEqual(t["items"][0]["error"], "OUTSIDE_FILES_CHANGED")
                self.assertFalse(t["canComplete"])
        self.invoke = lambda r: adapters.InvokeResult(True, " ", 0, "empty", .1)
        t = self.wait(self.act(self.create("dsh"), "approve"))
        self.assertIn("EVIDENCE_EMPTY", t["items"][0]["error"])

    def test_restart_quarantines_only_own_claims_no_auto_retry(self):
        store.create_mission(self.db, "cli", "外部只读任务", str(self.project), "dsh", ["dsh"])
        _, foreign = store.create_work_item(self.db, "cli", "dsh", "dsh", "仅作隔离验证")
        store.claim_work_item(self.db, foreign["item_id"])
        pending = self.create("codex", edit=True)
        args = ("approve", {"id": pending["id"]}, "interrupted", pending["version"])
        with mock.patch.object(self.e, "_schedule"):
            response = self.e.command(*args)
            queued = self.act(self.create("dsh"), "approve")
        item = self.task(pending)["items"][0]
        self.assertIsNotNone(self.e._claim(pending["id"], item["id"]))
        self.e.close()
        self.e = self.open()
        self.assertEqual(len(self.e.tasks()), 2)
        self.assertEqual(self.e.command(*args), response)
        t = self.task(response)
        self.assertEqual(t["state"], "CHECK_REQUIRED")
        self.assertIn("INTERRUPTED", t["items"][0]["error"])
        self.assertEqual(self.task(queued)["state"], "PAUSED")
        self.assertFalse(self.calls)
        with self.e._reader() as db:
            self.assertEqual(db.execute("SELECT state FROM work_items WHERE mission_id='cli'").fetchone()[0],
                             "RUNNING")
            self.assertEqual(db.execute("SELECT count(*) FROM file_leases").fetchone()[0], 0)
        self.wait(self.act(t, "rework", item=item["id"], note="已核实，重新提交"))
        self.wait(self.act(self.task(queued), "resume"))
        self.assertEqual([c[0] for c in self.calls], ["codex", "dsh"])

    def test_demo_and_owner_isolation(self):
        live = self.create("dsh")
        self.assertEqual(self.open(state=self.home / "other").tasks(), [])
        self.e = self.open(demo=True)
        self.assertEqual(self.e.tasks(), [])
        self.rejected("MISSION_NOT_FOUND", self.act, live, "approve")
        ghost = self.home / "missing"
        draft = self.draft("codex", edit=True)
        draft["workspace"] = str(ghost)
        with mock.patch.object(engine, "_DEMO_SECONDS", .01):
            ref = self.e.command("create", draft, "demo")
            t = self.wait(self.act(ref, "approve"))
        self.assertEqual(t["workspace"], str(ghost))
        self.assertEqual(t["items"][0]["state"], store.REVIEW)
        self.assertIn("演练", t["items"][0]["result"])
        self.assertFalse(ghost.exists())
        self.assertFalse(self.calls)

    def test_real_adapter_with_mock_subprocess_no_retry(self):
        self.e = self.open(factory=adapters.create_adapter)
        answer = "\n".join(json.dumps(e) for e in [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "模拟成功"}},
            {"type": "turn.completed", "usage": {"input_tokens": 4, "output_tokens": 2}}])
        with mock.patch.object(adapters, "resolve_codex_binary", return_value=self.home / "mock.exe"), \
                mock.patch.object(adapters, "build_base_env", return_value={}), \
                mock.patch.object(adapters, "is_transient_network_error", return_value=True) as transient, \
                mock.patch.object(adapters.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.returncode = 0
            proc.communicate.return_value = (answer.encode(), b"")
            t = self.wait(self.act(self.create("codex"), "approve"))
            self.assertEqual(t["items"][0]["tokens"], 6)
            self.assertEqual(t["items"][0]["result"], "模拟成功")
            self.assertIn("read-only", popen.call_args.args[0])
            proc.returncode = 1
            proc.communicate.return_value = (b"", b"EOF")
            t = self.wait(self.act(self.create("codex"), "approve"))
            self.assertEqual(t["state"], "CHECK_REQUIRED")
            self.assertEqual(popen.call_count, 2)
            transient.assert_not_called()

    def test_agy_unavailable_model_never_falls_back(self):
        self.e = self.open(factory=adapters.create_adapter)
        with mock.patch.object(adapters.AgyAdapter, "_binary", return_value=self.home / "mock.exe"), \
                mock.patch.object(adapters, "build_base_env", return_value={}), \
                mock.patch.object(adapters, "list_live_agy_models") as list_models, \
                mock.patch.object(adapters, "is_model_unavailable_error", return_value=True) as unavailable, \
                mock.patch.object(adapters.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.returncode = 1
            proc.communicate.return_value = (b"", b"Model not found")
            t = self.wait(self.act(self.create("gemini"), "approve"))
            self.assertEqual(t["state"], "CHECK_REQUIRED")
            self.assertEqual(popen.call_count, 1)
            self.assertIn("gemini-test-low", popen.call_args.args[0])
            unavailable.assert_not_called()
            list_models.assert_not_called()


if __name__ == "__main__":
    unittest.main()
