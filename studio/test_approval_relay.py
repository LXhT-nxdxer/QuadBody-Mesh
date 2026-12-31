"""独立验证测试：studio/approval_relay.py、Engine decide_approval、侧栏脱敏与 SSE 版本递增。"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

import adapters
from studio import approval_relay, capabilities
from studio.engine import Engine, StudioError
from studio.service import brief


class ApprovalRelayAndEngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "studio.sqlite3"
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.cfg_dir = Path(__file__).resolve().parent.parent
        self.cfg = json.loads((self.cfg_dir / "config.example.json").read_text("utf-8"))
        for name in ("codex", "gemini", "claude", "dsh"):
            if name in self.cfg["agents"]:
                self.cfg["agents"][name]["enabled"] = True

    def test_broker_register_sanitize_resolve_and_cleanup(self):
        broker = approval_relay.ApprovalBroker()
        replied = []
        v0 = broker.version
        ev = {
            "id": "req-101",
            "type": "command",
            "params": {
                "itemId": "it-1",
                "threadId": "th-1",
                "turnId": "tu-1",
                "startedAtMs": 1798564000000,
                "command": "curl -H 'Authorization: Bearer secret_token_1234567890abcdef' https://example.com",
                "reason": "测试脱敏",
            },
        }
        row = broker.register("m-1", "it-1", "codex", ev, lambda rid, dec: replied.append((rid, dec)))
        self.assertEqual(row["id"], "req-101")
        self.assertEqual(row["status"], "pending")
        self.assertIn("<REDACTED>", row["detail"])
        self.assertNotIn("secret_token_1234567890abcdef", row["detail"])
        self.assertEqual(broker.version, v0 + 1)
        self.assertEqual(len(broker.pending_for("m-1")), 1)

        # 非法决定拒绝，不消耗待审项
        with self.assertRaises(approval_relay.ApprovalError):
            broker.resolve("m-1", "req-101", "auto-allow")
        self.assertEqual(len(broker.pending_for("m-1")), 1)

        # 合法决定回传原 ID 并移除待审项
        res = broker.resolve("m-1", "req-101", "decline")
        self.assertEqual(res["decision"], "decline")
        self.assertEqual(replied, [("req-101", "decline")])
        self.assertEqual(broker.pending_for("m-1"), [])
        self.assertEqual(broker.version, v0 + 2)

        # 重复回应被拒
        with self.assertRaises(approval_relay.ApprovalError):
            broker.resolve("m-1", "req-101", "accept")

        # 取消/清理不触发自动批准
        broker.register("m-1", "it-2", "codex", {**ev, "id": "req-102"}, lambda rid, dec: replied.append((rid, dec)))
        broker.clear_mission("m-1")
        self.assertEqual(broker.pending_for("m-1"), [])
        self.assertEqual(replied, [("req-101", "decline")])

    def test_engine_decide_approval_and_sidebar_redaction(self):
        eng = Engine(self.db, self.cfg, self.cfg_dir, state_dir=self.state_dir, demo=True)
        self.addCleanup(eng.close)
        created = eng.command(
            "create",
            dict(
                title="审批联调测试",
                goal="验证网页审批决策回传与侧栏脱敏",
                criteria="审批回传成功",
                workspace=str(self.root),
                controller="codex",
                members=[
                    dict(id="codex", role="后端实现", model="gpt-6.1-terra", effort="medium"),
                    dict(id="gemini", role="前端实现", model="gemini-4-neon-medium", effort="medium"),
                ],
                mode="read-only",
                allow=[],
            ),
            "req-create-0001",
        )
        mid = created["id"]
        replied = []
        eng._approvals.register(
            mid,
            "it-1",
            "codex",
            {
                "id": "appr-42",
                "type": "file",
                "params": {
                    "itemId": "it-1",
                    "threadId": "t-1",
                    "turnId": "u-1",
                    "startedAtMs": 1798564100000,
                    "path": "studio/engine.py",
                    "reason": "更新审批接口",
                },
            },
            lambda rid, dec: replied.append((rid, dec)),
        )
        tasks = eng.tasks()
        t = next(x for x in tasks if x["id"] == mid)
        self.assertEqual(len(t["pendingApprovals"]), 1)
        self.assertEqual(t["pendingApprovals"][0]["id"], "appr-42")

        # 侧栏 brief() 只传数量，不泄露 detail 原文
        side = brief(
            dict(
                library="demo",
                agents=[],
                prefs={"shareTitles": False},
                prefVersion=1,
                setup=True,
                legacyCount=0,
                tasks=tasks,
            ),
            "http://127.0.0.1:8000/",
        )
        self.assertEqual(side["tasks"][0]["pendingApprovalCount"], 1)
        self.assertNotIn("pendingApprovals", side["tasks"][0])

        # 通过 Engine.command("decide_approval") 回传决定并写事件
        dec = eng.command(
            "decide_approval",
            dict(id=mid, requestId="appr-42", decision="accept"),
            "req-decide-0001",
            t["version"],
        )
        self.assertEqual(dec["id"], mid)
        self.assertEqual(replied, [("appr-42", "accept")])
        t_after = next(x for x in eng.tasks() if x["id"] == mid)
        self.assertEqual(t_after["pendingApprovals"], [])

    def test_app_server_transport_mock_roundtrip(self):
        # 使用临时子进程脚本模拟 JSON-RPC app-server 握手与审批请求往返
        fake_srv = self.root / "fake_app_server.py"
        fake_srv.write_text(
            "import json, sys\n"
            "init = json.loads(sys.stdin.readline())\n"
            "print(json.dumps({'id': init['id'], 'result': {'ok': True}}), flush=True)\n"
            "sys.stdin.readline()\n"
            "print(json.dumps({'id': 77, 'method': 'item/commandExecution/requestApproval', 'params': {'itemId': 'i1', 'threadId': 't1', 'turnId': 'u1', 'startedAtMs': 1798564200000, 'command': 'pytest'}}), flush=True)\n"
            "reply = json.loads(sys.stdin.readline())\n"
            "print(json.dumps({'method': 'done', 'reply': reply}), flush=True)\n",
            encoding="utf-8",
        )
        tr = approval_relay.AppServerTransport([sys.executable, "-u", str(fake_srv)])
        try:
            res = tr.initialize(timeout=5)
            self.assertEqual(res, {"ok": True})
            msg = tr.next_message(timeout=5)
            broker = approval_relay.ApprovalBroker()
            broker.register_transport("m-tr", "i1", "codex", tr, msg)
            broker.resolve("m-tr", 77, "decline")
            ack = tr.next_message(timeout=5)
            self.assertEqual(ack["reply"], {"id": 77, "result": {"decision": "decline"}})
        finally:
            tr.close()

    def test_app_server_turn_waits_for_explicit_accept(self):
        server = """
import json, os, sys
def read():
    return json.loads(sys.stdin.buffer.readline())
def send(**msg):
    print(json.dumps(msg), flush=True)
init = read()
assert init['method'] == 'initialize'
send(id=init['id'], result={})
assert read()['method'] == 'initialized'
thread = read()
assert thread['method'] == 'thread/start'
assert thread['params'] == dict(cwd=os.getcwd(), approvalPolicy='on-request', sandbox='read-only')
send(method='thread/started', params={})
send(id=thread['id'], result={'thread': {'id': 't1'}})
turn = read()
assert turn['method'] == 'turn/start'
assert turn['params'] == dict(threadId='t1', input=[dict(type='text', text='制定计划')])
send(id=turn['id'], result={'turn': {'id': 'u1'}})
send(id=77, method='item/commandExecution/requestApproval',
     params=dict(threadId='t1', turnId='u1', itemId='cmd', startedAtMs=1798564200000, command='pytest'))
assert read() == {'id': 77, 'result': {'decision': 'accept'}}
send(method='item/agentMessage/delta', params=dict(itemId='a', delta='已'))
send(method='item/completed', params=dict(item=dict(id='a', type='agentMessage', text='已批准')))
send(method='turn/completed', params=dict(turn=dict(id='u1', status='completed')))
"""
        broker = approval_relay.ApprovalBroker()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                approval_relay.run_codex_app_server_turn, [sys.executable, "-B", "-u", "-c", server],
                cwd=self.root, env=None, prompt="制定计划", mission_id="m", item_id="plan",
                actor="codex", broker=broker, leader_mode="request", timeout=8)
            until = time.monotonic() + 5
            while not broker.pending_for("m") and not future.done() and time.monotonic() < until:
                time.sleep(.01)
            pending = broker.pending_for("m")
            self.assertEqual([(r["id"], r["itemId"]) for r in pending], [(77, "plan")])
            self.assertFalse(future.done())
            broker.resolve("m", 77, "accept")
            self.assertEqual(future.result(timeout=5), (True, "已批准", 0, None, None))
        self.assertEqual(broker.pending_for("m"), [])

    def _demo_decision(self, decision):
        eng = Engine(self.db, self.cfg, self.cfg_dir, state_dir=self.state_dir, demo=True)
        self.addCleanup(eng.close)
        draft = dict(goal="检查项目说明", criteria="输出计划", workspace=str(self.root),
                     controller="codex", mode="read-only", flow="leader_plan", leaderMode="request",
                     members=[dict(id="codex", role="首脑", model="gpt-6.1-terra", effort="medium")])
        ref = eng.command("create", draft, "create-plan")
        mid = ref["id"]
        with mock.patch("studio.engine._DEMO_SECONDS", .01), \
                mock.patch.object(eng._approvals, "register", wraps=eng._approvals.register) as register:
            eng.command("approve", {"id": mid}, "approve-plan", ref["version"])
            until = time.monotonic() + 5
            while eng.busy() and not eng.tasks()[0]["pendingApprovals"] and time.monotonic() < until:
                time.sleep(.01)
            task = eng.tasks()[0]
            self.assertTrue(eng.busy())
            self.assertEqual(len(task["pendingApprovals"]), 1)
            row = task["pendingApprovals"][0]
            self.assertEqual(row["type"], "command")
            self.assertIn("检查项目说明并生成分工计划", row["detail"])
            self.assertEqual([(i["id"], i["state"]) for i in task["items"]], [(row["itemId"], "RUNNING")])
            eng.command("decide_approval", dict(id=mid, requestId=row["id"], decision=decision),
                        "decide", task["version"])
            until = time.monotonic() + 5
            while eng.busy() and time.monotonic() < until:
                time.sleep(.01)
            self.assertFalse(eng.busy())
            register.assert_called_once()
        task = eng.tasks()[0]
        self.assertEqual(task["pendingApprovals"], [])
        return task

    def test_demo_request_accept_completes(self):
        task = self._demo_decision("accept")
        self.assertEqual(task["state"], "COMPLETED")
        self.assertEqual([i["state"] for i in task["items"]], ["ACCEPTED"] * 3)

    def test_demo_request_decline_stops_without_retry(self):
        task = self._demo_decision("decline")
        self.assertEqual(task["state"], "CHECK_REQUIRED")
        self.assertEqual([i["state"] for i in task["items"]], ["CHECK_REQUIRED"])
        self.assertIn("拒绝", task["items"][0]["error"])

    def test_capabilities_leader_mode_policy_alignment(self):
        self.assertEqual(set(approval_relay.LEADER_MODE_POLICY), set(capabilities.LEADER_MODES))
        neg = capabilities.negotiate(leader="codex", workers=[], leader_mode="request")
        self.assertTrue(neg["supported"])

    def test_engine_delete_completed_cancelled_and_pending_tasks(self):
        eng = Engine(self.db, self.cfg, self.cfg_dir, state_dir=self.state_dir, demo=True)
        self.addCleanup(eng.close)
        draft = dict(
            title="待删除测试",
            goal="验证删除待确认与已取消任务",
            criteria="删除后列表为空",
            workspace=str(self.root),
            controller="codex",
            members=[dict(id="codex", role="首脑", model="gpt-6.1-terra", effort="medium")],
            mode="read-only",
            allow=[],
        )
        ref1 = eng.command("create", draft, "req-del-create-01")
        eng.command("delete", {"id": ref1["id"]}, "req-del-pending-01", ref1["version"])
        self.assertEqual(eng.tasks(), [])

        ref2 = eng.command("create", draft, "req-del-create-02")
        cancelled = eng.command("cancel", {"id": ref2["id"]}, "req-del-cancel-02", ref2["version"])
        eng.command("delete", {"id": ref2["id"]}, "req-del-cancelled-02", cancelled["version"])
        self.assertEqual(eng.tasks(), [])

    def test_demo_analysis_pipeline_and_adopt_recommended_plan(self):
        eng = Engine(self.db, self.cfg, self.cfg_dir, state_dir=self.state_dir, demo=True)
        self.addCleanup(eng.close)
        draft = dict(
            title="需求解析与首脑初判演练",
            goal="重构登录流程并补全异常测试",
            criteria="测试通过",
            workspace=str(self.root),
            controller="codex",
            analyst="gemini",
            members=[
                dict(id="codex", role="自动安排", model="gpt-6.1-terra", effort="medium"),
                dict(id="gemini", role="自动安排", model="gemini-4-neon-medium", effort="medium"),
            ],
            mode="read-only",
            allow=[],
        )
        ref = eng.command("create", draft, "req-ana-create-01")
        with mock.patch("studio.engine._DEMO_SECONDS", .02):
            eng.command("analyze", {"id": ref["id"]}, "req-ana-run-01", ref["version"])
            until = time.monotonic() + 5
            while eng.busy() and time.monotonic() < until:
                time.sleep(.01)
            task = eng.tasks()[0]
            self.assertEqual(task["analyst"], "gemini")
            ana = task["analysis"]
            self.assertEqual(ana["status"], "ready")
            self.assertIn("重构登录流程并补全异常测试", ana["refinedGoal"])
            triage = ana["triage"]
            self.assertTrue(triage["needsModelUpgrade"])
            rec_members = [
                dict(id=m["id"], role=m["role"], model=m["model"], effort=m["effort"])
                for m in triage["members"]
            ]
            # 采纳首脑推荐的模型、强度与新分工直接批准启动
            eng.command("approve", {"id": ref["id"], "members": rec_members}, "req-ana-approve-01", task["version"])
            until = time.monotonic() + 5
            while eng.busy() and time.monotonic() < until:
                time.sleep(.01)
        final_task = eng.tasks()[0]
        self.assertEqual(final_task["state"], "ACTIVE")
        self.assertEqual([m["role"] for m in final_task["members"]], [m["role"] for m in rec_members])

    def test_live_analysis_pipeline_calls_analyst_then_controller(self):
        calls = []

        class FakeAdapter:
            def __init__(self, target):
                self.target = target

            def ensure_enabled(self):
                return None

            def invoke(self, req):
                calls.append((req.target, req.prompt))
                if req.target == "gemini" and "需求解析智能体" in req.prompt:
                    return adapters.InvokeResult(True, "结构化需求：1.补齐边界校验 2.输出回归测试", 0, "ana-1", .05)
                if req.target == "codex" and "指定首脑" in req.prompt:
                    payload = {
                        "is_heavy": True,
                        "task_intensity": "较重",
                        "summary_reason": "涉及边界校验与回归，建议 Codex 升级至高强度",
                        "members": {
                            "codex": {"role": "核心实现", "model": "gpt-6.3-astra", "effort": "high", "reason": "复杂编码"},
                            "gemini": {"role": "验收复核", "model": "nonexistent-model", "effort": "medium", "reason": "保持默认"},
                        },
                    }
                    return adapters.InvokeResult(True, json.dumps(payload, ensure_ascii=False), 0, "tri-1", .05)
                return adapters.InvokeResult(True, "执行回执", 0, "exec-1", .05)

        eng = Engine(self.db, self.cfg, self.cfg_dir, state_dir=self.state_dir, demo=False,
                     adapter_factory=lambda target, _cfg, _dir: FakeAdapter(target))
        self.addCleanup(eng.close)
        draft = dict(
            title="真实需求解析链路测试",
            goal="加一个数据导出",
            criteria="测试通过",
            workspace=str(self.root),
            controller="codex",
            analyst="gemini",
            members=[
                dict(id="codex", role="自动安排", model="gpt-6.1-terra", effort="medium"),
                dict(id="gemini", role="自动安排", model="gemini-4-neon-medium", effort="medium"),
            ],
            mode="read-only",
            allow=[],
        )
        ref = eng.command("create", draft, "req-live-ana-01")
        eng.command("analyze", {"id": ref["id"]}, "req-live-ana-02", ref["version"])
        until = time.monotonic() + 5
        while eng.busy() and time.monotonic() < until:
            time.sleep(.01)
        self.assertEqual([c[0] for c in calls], ["gemini", "codex"])
        self.assertIn("结构化需求：1.补齐边界校验", calls[1][1])
        task = eng.tasks()[0]
        triage = task["analysis"]["triage"]
        self.assertTrue(triage["needsModelUpgrade"])
        by_id = {m["id"]: m for m in triage["members"]}
        # 合法升级保留，幻觉模型安全回退到原默认模型
        self.assertEqual(by_id["codex"]["model"], "gpt-6.3-astra")
        self.assertEqual(by_id["codex"]["effort"], "high")
        self.assertEqual(by_id["gemini"]["model"], "gemini-4-neon-medium")


if __name__ == "__main__":
    unittest.main()
