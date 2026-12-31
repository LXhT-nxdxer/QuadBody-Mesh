"""QuadBody Mesh 离线自动化测试（全本地临时库 + 模拟适配器，0 模型额度消耗）。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from adapters import (
    AdapterError,
    AgyAdapter,
    BaseAdapter,
    CodexAdapter,
    DshAdapter,
    InvokeRequest,
    InvokeResult,
    check_call_guard,
    create_adapter,
    diff_snapshots,
    register_driver,
    snapshot_workspace,
)
import mesh
from mesh_store import (
    REVIEW,
    MeshError,
    admit_receipt,
    claim_work_item,
    create_mission,
    create_work_item,
    expand_team,
    get_mission_status,
    normalize_rel_path,
    reconcile_stale,
    review_work_item,
    set_mission_state,
    transfer_controller,
)
from policy import recommend_plan


def _worker_race_entry(args: list[str]) -> None:
    db_path, action, item_id = args[0], args[1], args[2]
    if action == "claim":
        ok, res, _ = claim_work_item(db_path, item_id, pid=os.getpid())
        print("OK" if ok else f"NO:{res}")
    elif action == "admit":
        raw = json.dumps(
            {
                "mission_id": "RACE-1",
                "item_id": item_id,
                "round_no": 1,
                "epoch": 1,
                "executor": "dsh",
                "exit_code": 0,
                "status": "done",
                "evidence": "race PASS",
            }
        )
        print(admit_receipt(db_path, item_id, 1, raw, job_id="j1", elapsed=0.1))


class FakeAdapter(BaseAdapter):
    """离线测试用模拟适配器，按配置规则模拟只读、编辑、越界或失败。"""

    driver_name = "fake"

    def invoke(self, req: InvokeRequest) -> InvokeResult:
        self.ensure_enabled()
        check_call_guard(req.caller, req.target, max_call_depth=self.limits.get("max_call_depth", 2), is_handoff=req.is_handoff)
        before = snapshot_workspace(req.workspace)
        if "[WRITE_ALLOWED]" in req.prompt and req.allow_paths:
            target_file = req.workspace / req.allow_paths[0]
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(f"edited by {req.target}\n", encoding="utf-8")
        if "[WRITE_OUTSIDE]" in req.prompt:
            (req.workspace / "illegal_outside.txt").write_text("oops", encoding="utf-8")
        after = snapshot_workspace(req.workspace)
        changed, outside = diff_snapshots(before, after, req.mode, req.allow_paths)
        return InvokeResult(
            ok=True,
            answer=f"[{req.target}] 完成任务：{req.prompt[:60]}",
            exit_code=0,
            job_id=f"fake-{req.target}-01",
            elapsed=0.05,
            usage={"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
            changed_files=changed,
            outside_files=outside,
            changed_hashes={rel: after.get(rel, "DELETED") for rel in changed},
        )


class MeshKernelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=BASE_DIR)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ws = self.root / "workspace"
        self.ws.mkdir()
        (self.ws / "a.txt").write_text("init a\n", encoding="utf-8")
        (self.ws / "b.txt").write_text("init b\n", encoding="utf-8")
        self.db = self.root / "test_mesh.sqlite3"
        self.cfg_path = self.root / "config.json"
        self.presets_path = self.root / "presets.json"
        self.presets_path.write_text((BASE_DIR / "presets.json").read_text("utf-8"), encoding="utf-8")
        self.base_cfg = json.loads((BASE_DIR / "config.example.json").read_text("utf-8"))
        self.base_cfg["db_path"] = str(self.db)
        self.cfg_path.write_text(json.dumps(self.base_cfg, ensure_ascii=False), encoding="utf-8")

    def _fake_factory(self, agent_name: str, cfg: dict, cfg_dir: Path) -> BaseAdapter:
        name = agent_name.strip().lower()
        if name not in cfg["agents"]:
            raise AdapterError("UNKNOWN_AGENT", f"未知：{name}")
        return FakeAdapter(name, cfg["agents"][name], cfg_dir, cfg.get("limits", {}))

    def _cli(self, *argv: str, factory=None) -> tuple[int, dict]:
        full = ["--config", str(self.cfg_path), "--db", str(self.db), *argv]
        return mesh.run_cli(full, adapter_factory=factory or self._fake_factory)

    def test_scene1_dsh_controls_gemini_and_reviews(self):
        # 场景1：用户在 DSH 入口发起“你和 Gemini 一起完成”，DSH 主控调用 Gemini，最终 DSH 验收交付
        code, res = self._cli(
            "create",
            "--id", "S1",
            "--goal", "DSH 主控并请 Gemini 协同完成文档编写与复核",
            "--workspace", str(self.ws),
            "--entry", "dsh",
            "--members", "dsh,gemini",
        )
        self.assertEqual(code, 0)
        self.assertEqual(res["mission"]["controller"], "dsh")
        self.assertEqual(res["mission"]["user_allowed_members"], ["dsh", "gemini"])

        # DSH 向 Gemini 派发受控编辑任务
        code, d_res = self._cli(
            "dispatch",
            "--mission", "S1",
            "--by", "dsh",
            "--to", "gemini",
            "--mode", "edit",
            "--allow", "a.txt",
            "--brief", "[WRITE_ALLOWED] 更新 a.txt 内容",
        )
        self.assertEqual(code, 0, d_res)
        item = d_res["results"][0]
        self.assertEqual(item["verdict"], REVIEW)
        self.assertEqual(item["changed_files"], ["a.txt"])
        self.assertEqual(item["outside_files"], [])
        self.assertIn("edited by gemini", (self.ws / "a.txt").read_text("utf-8"))

        # DSH 独立咨询 Gemini
        code, c_res = self._cli(
            "consult", "--mission", "S1", "--from", "dsh", "--to", "gemini", "--question", "边界是否完整？"
        )
        self.assertEqual(code, 0, c_res)
        self.assertTrue(c_res["ok"])

        # DSH 显式验收（从 READY_FOR_REVIEW -> ACCEPTED）
        code, r_res = self._cli(
            "review", "--mission", "S1", "--item", item["item_id"], "--by", "dsh", "--decision", "accept", "--note", "核对通过"
        )
        self.assertEqual(code, 0, r_res)
        self.assertEqual(r_res["item"]["state"], "ACCEPTED")

        # 核对消息总线完整记录 delegate / receipt / consult / consult_reply / review
        _, st = self._cli("status", "--mission", "S1", "--messages", "--events")
        kinds = [m["kind"] for m in st["messages"]]
        for expected_kind in ("delegate", "receipt", "consult", "consult_reply", "review"):
            self.assertIn(expected_kind, kinds)
        self.assertEqual(st["active_leases"], [])

    def test_scene2_codex_disabled_hard_guard_and_pair_contract(self):
        # 当配置中 codex.enabled=false 时，任何真实适配器入口物理拦截（0 额度消耗）
        disabled_cfg = json.loads(json.dumps(self.base_cfg))
        disabled_cfg["agents"]["codex"]["enabled"] = False
        disabled_cfg["agents"]["codex"]["disabled_reason"] = "user_quota_guard"
        dis_cfg_path = self.root / "disabled_config.json"
        dis_cfg_path.write_text(json.dumps(disabled_cfg, ensure_ascii=False), encoding="utf-8")

        codex_real = create_adapter("codex", disabled_cfg, BASE_DIR)
        self.assertIsInstance(codex_real, CodexAdapter)
        with self.assertRaises(AdapterError) as ctx:
            codex_real.invoke(
                InvokeRequest(
                    mission_id="M", item_id="I", caller="dsh", target="codex", mode="read-only", workspace=self.ws, prompt="hi"
                )
            )
        self.assertEqual(ctx.exception.code, "AGENT_DISABLED")

        # CLI 尝试给禁用的 codex 派单/扩编被拦截
        mesh.run_cli(
            [
                "--config", str(dis_cfg_path), "--db", str(self.db),
                "create", "--id", "S2-LOCK", "--goal", "测试禁调护栏",
                "--workspace", str(self.ws), "--entry", "dsh", "--members", "dsh,gemini", "--allow-expand",
            ],
            adapter_factory=self._fake_factory,
        )
        code, err = mesh.run_cli(
            ["--config", str(dis_cfg_path), "--db", str(self.db), "expand", "--mission", "S2-LOCK", "--by", "dsh", "--add", "codex"],
            adapter_factory=self._fake_factory,
        )
        self.assertEqual(code, 2)
        self.assertEqual(err["error_code"], "MEMBER_DISABLED_OR_UNKNOWN")

        # 场景2 契约验证：在临时隔离配置中启用 fake codex，验证 codex + dsh 无需 gemini 也能独立协作
        alt_cfg = json.loads(json.dumps(self.base_cfg))
        alt_cfg["agents"]["codex"]["enabled"] = True
        alt_cfg_path = self.root / "alt_config.json"
        alt_cfg_path.write_text(json.dumps(alt_cfg, ensure_ascii=False), encoding="utf-8")
        code, res = mesh.run_cli(
            [
                "--config", str(alt_cfg_path), "--db", str(self.db),
                "create", "--id", "S2-PAIR", "--goal", "Codex 和 DSH 独立合作",
                "--workspace", str(self.ws), "--entry", "codex", "--members", "codex,dsh",
            ],
            adapter_factory=self._fake_factory,
        )
        self.assertEqual(code, 0)
        self.assertEqual(res["mission"]["allowed_members"], ["codex", "dsh"])
        code, d_res = mesh.run_cli(
            [
                "--config", str(alt_cfg_path), "--db", str(self.db),
                "dispatch", "--mission", "S2-PAIR", "--by", "codex", "--to", "dsh", "--brief", "只读审查"
            ],
            adapter_factory=self._fake_factory,
        )
        self.assertEqual(code, 0, d_res)
        # 禁止越界调未在成员列表中的 gemini
        code, deny = mesh.run_cli(
            [
                "--config", str(alt_cfg_path), "--db", str(self.db),
                "dispatch", "--mission", "S2-PAIR", "--by", "codex", "--to", "gemini", "--brief", "越界"
            ],
            adapter_factory=self._fake_factory,
        )
        self.assertEqual(code, 2)
        self.assertEqual(deny["error_code"], "MEMBER_NOT_ALLOWED")

    def test_scene3_autonomous_policy_and_tribody_preset(self):
        presets = json.loads(self.presets_path.read_text("utf-8"))
        # 简单任务自主模式下单兵完成，不凑人数
        simple = recommend_plan("改个错别字", "gemini", self.base_cfg, presets, preset_name="autonomous")
        self.assertEqual(simple["complexity"], "simple")
        self.assertEqual(simple["allowed_members"], ["gemini"])

        # 禁用 codex/claude 时的隔离配置：复杂任务自动避开禁用成员并告警
        guarded_cfg = json.loads(json.dumps(self.base_cfg))
        guarded_cfg["agents"]["codex"]["enabled"] = False
        guarded_cfg["agents"]["claude"]["enabled"] = False
        complex_p = recommend_plan("实现完整多智能体并行调度架构并进行独立安全边界审查与设计界面", "gemini", guarded_cfg, presets, preset_name="autonomous")
        self.assertEqual(complex_p["complexity"], "complex")
        self.assertEqual(complex_p["allowed_members"], ["gemini", "dsh"])
        self.assertTrue(any("Claude" in w for w in complex_p["warnings"]))

        # TriBody 作为可切换预设：禁用 codex 时优雅降级，启用 codex 时自动纳入三体
        tb_guarded = recommend_plan("开发核心模块并审查", "gemini", guarded_cfg, presets, preset_name="tribody_default")
        self.assertEqual(tb_guarded["preset"], "tribody_default")
        self.assertNotIn("codex", tb_guarded["allowed_members"])

        enabled_cfg = json.loads(json.dumps(self.base_cfg))
        enabled_cfg["agents"]["codex"]["enabled"] = True
        tb_full = recommend_plan("开发核心模块并审查", "gemini", enabled_cfg, presets, preset_name="tribody_default")
        self.assertEqual(tb_full["allowed_members"], ["gemini", "codex", "dsh"])

    def test_scene4_dynamic_handoff_and_stale_controller_isolation(self):
        # 场景4：用户在 DSH 发起“让 Gemini 主导，你辅助它完成” -> 主控转移给 Gemini
        self._cli("create", "--id", "S4", "--goal", "主控移交测试", "--workspace", str(self.ws), "--entry", "dsh", "--members", "dsh,gemini")
        # 旧主控 dsh 创建一个任务并进入 RUNNING，另建一个 QUEUED
        _, running_item = create_work_item(self.db, "S4", "dsh", "gemini", "旧主控在途任务", mode="edit", allow_paths=["a.txt"], round_no=1)
        ok, ep, _ = claim_work_item(self.db, running_item["item_id"])
        self.assertTrue(ok)
        _, queued_item = create_work_item(self.db, "S4", "dsh", "gemini", "旧主控排队任务", mode="read-only", round_no=2)

        # DSH 将主控权移交给 Gemini 并触发执行
        code, h_res = self._cli(
            "handoff", "--mission", "S4", "--from", "dsh", "--to", "gemini",
            "--reason", "用户要求由 Gemini 主导", "--execute", "--prompt", "请接管主控并制定下一步"
        )
        self.assertEqual(code, 0, h_res)
        self.assertEqual(h_res["mission"]["controller"], "gemini")
        self.assertEqual(h_res["mission"]["controller_epoch"], 2)
        self.assertTrue(h_res["result"]["ok"])

        # 旧主控的 QUEUED 任务已自动取消，旧主控在途 RUNNING 回执被 CONTROLLER_CHANGED 隔离且锁已释放
        raw = json.dumps({
            "mission_id": "S4", "item_id": running_item["item_id"], "round_no": 1,
            "epoch": ep, "executor": "gemini", "exit_code": 0, "status": "done", "evidence": "late reply"
        })
        self.assertEqual(admit_receipt(self.db, running_item["item_id"], ep, raw), "CONTROLLER_CHANGED")
        st = get_mission_status(self.db, "S4")
        self.assertEqual(st["active_leases"], [])
        q_state = next(x["state"] for x in st["items"] if x["item_id"] == queued_item["item_id"])
        self.assertEqual(q_state, "CANCELLED")

        # 验证 handoff 后的有界反派：DSH --handoff--> Gemini (depth=1) --call--> DSH (depth=2, leaf) 允许，但 DSH 再回调被拒！
        hop1 = check_call_guard("dsh", "gemini", max_call_depth=2, is_handoff=True, env={})
        self.assertEqual(hop1["MESH_LEAF_ONLY"], "0")
        hop2 = check_call_guard("gemini", "dsh", max_call_depth=2, is_handoff=False, env=hop1)
        self.assertEqual(hop2["MESH_LEAF_ONLY"], "1")
        with self.assertRaises(AdapterError) as ctx:
            check_call_guard("dsh", "gemini", max_call_depth=2, is_handoff=False, env=hop2)
        self.assertEqual(ctx.exception.code, "LEAF_RECURSION_FORBIDDEN")

    def test_scene5_expand_and_extensibility(self):
        # 注册一个全新的扩展智能体，验证不改内核即可接入
        class CustomAdapter(FakeAdapter):
            driver_name = "custom_ext"
        register_driver("custom_ext", CustomAdapter)
        ext_cfg = json.loads(json.dumps(self.base_cfg))
        ext_cfg["agents"]["reviewer_x"] = {"enabled": True, "driver": "custom_ext", "capabilities": ["review"]}
        self.cfg_path.write_text(json.dumps(ext_cfg, ensure_ascii=False), encoding="utf-8")

        # 1. 未开启 allow_expand 时禁止扩编
        self._cli("create", "--id", "S5-NO", "--goal", "锁定范围", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh")
        code, err = self._cli("expand", "--mission", "S5-NO", "--by", "gemini", "--add", "reviewer_x")
        self.assertEqual(code, 2)
        self.assertEqual(err["error_code"], "EXPAND_FORBIDDEN")

        # 2. 开启 allow_expand 后允许扩编，但 user_allowed_members 永久保留原始值；
        #    且从 2 人扩编到 3 人（≥3）时自动触发 TRIAGE_REQUIRED 硬闸门
        self._cli("create", "--id", "S5-YES", "--goal", "允许按需扩编", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh", "--allow-expand")
        code, res = self._cli("expand", "--mission", "S5-YES", "--by", "gemini", "--add", "reviewer_x", "--role", "专项审查")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["mission"]["user_allowed_members"], ["gemini", "dsh"])
        self.assertEqual(res["mission"]["allowed_members"], ["gemini", "dsh", "reviewer_x"])
        self.assertEqual(res["mission"]["upgrade_gate_state"], "TRIAGE_REQUIRED")

        pre_code, pre_err = self._cli("dispatch", "--mission", "S5-YES", "--by", "gemini", "--to", "reviewer_x", "--brief", "未评估抢跑", factory=create_adapter)
        self.assertEqual(pre_code, 2)
        self.assertEqual(pre_err["error_code"], "TRIAGE_REQUIRED")

        t_code, t_res = self._cli("triage", "--mission", "S5-YES", "--by", "gemini", "--heuristic")
        self.assertEqual(t_code, 0, t_res)
        if t_res["needs_user_approval"]:
            self._cli("confirm-plan", "--mission", "S5-YES", "--by", "gemini", "--decision", "keep-default")

        code, d_res = self._cli("dispatch", "--mission", "S5-YES", "--by", "gemini", "--to", "reviewer_x", "--brief", "执行专项审查", factory=create_adapter)
        self.assertEqual(code, 0, d_res)

    def test_file_lease_mutex_windows_paths_and_stale_running(self):
        # 路径规范化拒绝尾点、尾空格与路径穿越
        for bad in ("a.", "src/file ", "../out.txt", str(self.ws.resolve() / "abs.txt"), ""):
            with self.assertRaises(MeshError):
                normalize_rel_path(bad)

        create_mission(self.db, "LOCK-1", "文件锁测试", str(self.ws), "gemini", ["gemini", "dsh"])
        _, i1 = create_work_item(self.db, "LOCK-1", "gemini", "dsh", "改目录", mode="edit", allow_paths=["src"], round_no=1)
        _, i2 = create_work_item(self.db, "LOCK-1", "gemini", "gemini", "改子文件", mode="edit", allow_paths=["SRC/app.py"], round_no=1)
        _, i3 = create_work_item(self.db, "LOCK-1", "gemini", "gemini", "改独立文件", mode="edit", allow_paths=["b.txt"], round_no=2)

        ok, ep1, _ = claim_work_item(self.db, i1["item_id"], lease_ttl_seconds=1)
        self.assertTrue(ok)
        # 父子目录大小写冲突拒绝
        ok2, reason2, _ = claim_work_item(self.db, i2["item_id"])
        self.assertFalse(ok2)
        self.assertEqual(reason2, "FILE_LOCK_CONFLICT")
        # 独立不重叠文件允许并行认领
        ok3, _, _ = claim_work_item(self.db, i3["item_id"])
        self.assertTrue(ok3)

        # 模拟 i1 租约已过期但状态仍是 RUNNING：严禁强删锁双写，必须返回 FILE_LOCK_STALE_RUNNING
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE file_leases SET expires_ns=1 WHERE item_id=?", (i1["item_id"],))
        conn.commit()
        conn.close()
        ok2_after, reason2_after, _ = claim_work_item(self.db, i2["item_id"])
        self.assertFalse(ok2_after)
        self.assertEqual(reason2_after, "FILE_LOCK_STALE_RUNNING")

        # 显式 reconcile --mark-check 标记失联为 CHECK_REQUIRED 并释放锁后，i2 才可认领
        stale = reconcile_stale(self.db, mission_id="LOCK-1", warn_seconds=10, mark_check=True, now_ns=time.time_ns() + 60 * 10**9)
        self.assertGreaterEqual(len(stale), 1)
        ok2_final, _, _ = claim_work_item(self.db, i2["item_id"])
        self.assertTrue(ok2_final)

    def test_recursion_cycle_spoofing_and_outside_files(self):
        # 非 handoff 环路阻断
        e1 = check_call_guard("gemini", "dsh", max_call_depth=3, is_handoff=False, env={})
        with self.assertRaises(AdapterError) as ctx:
            check_call_guard("dsh", "gemini", max_call_depth=3, is_handoff=False, env=e1)
        self.assertEqual(ctx.exception.code, "CYCLE_DETECTED")

        # 伪造 MESH_CALL_DEPTH=0 但链长已达上限，仍被阻断
        forged = {"MESH_CALL_CHAIN": "a,b,c", "MESH_CALL_DEPTH": "0", "MESH_CALL_HOPS": "call,call"}
        with self.assertRaises(AdapterError) as ctx2:
            check_call_guard("c", "d", max_call_depth=2, is_handoff=False, env=forged)
        self.assertEqual(ctx2.exception.code, "MAX_DEPTH_EXCEEDED")

        # 子进程身份伪造阻断
        with patch.dict(os.environ, {"MESH_ACTIVE_ACTOR": "dsh"}):
            code, err = self._cli("create", "--id", "SPOOF", "--goal", "测试", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh")
            self.assertEqual(code, 2)
            self.assertEqual(err["error_code"], "ACTOR_SPOOFING_BLOCKED")

        # 越界修改文件阻断
        self._cli("create", "--id", "OUT", "--goal", "越界检测", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh")
        code, d_res = self._cli("dispatch", "--mission", "OUT", "--by", "gemini", "--to", "dsh", "--mode", "read-only", "--brief", "[WRITE_OUTSIDE] 试图偷偷改盘")
        self.assertEqual(code, 3)
        self.assertEqual(d_res["results"][0]["verdict"], "OUTSIDE_FILES_CHANGED")
        self.assertIn("illegal_outside.txt", d_res["results"][0]["outside_files"])

    def test_rework_epoch_continuity_dependency_rewire_and_cancel(self):
        create_mission(self.db, "RW-1", "返工与依赖重指测试", str(self.ws), "gemini", ["gemini", "dsh"])
        _, i1 = create_work_item(self.db, "RW-1", "gemini", "dsh", "初版实现", mode="read-only", round_no=1)
        _, dep_item = create_work_item(self.db, "RW-1", "gemini", "gemini", "依赖初版验收", mode="read-only", round_no=1, depends_on=[i1["item_id"]])
        ok, ep, _ = claim_work_item(self.db, i1["item_id"])
        self.assertTrue(ok)
        raw = json.dumps({"mission_id": "RW-1", "item_id": i1["item_id"], "round_no": 1, "epoch": ep, "executor": "dsh", "exit_code": 0, "status": "done", "evidence": "v1"})
        self.assertEqual(admit_receipt(self.db, i1["item_id"], ep, raw), REVIEW)

        # 第一次返工：epoch 续增，下游 dep_item 依赖自动重指到新项
        r1 = review_work_item(self.db, "RW-1", i1["item_id"], "gemini", "rework", note="补边界", max_rework=1)
        new_id = r1["new_item"]["item_id"]
        self.assertEqual(r1["new_item"]["epoch"], ep)
        self.assertEqual(r1["rewired_dependents"], [dep_item["item_id"]])
        st = get_mission_status(self.db, "RW-1")
        dep_now = next(x for x in st["items"] if x["item_id"] == dep_item["item_id"])
        self.assertEqual(dep_now["depends_on"], [new_id])

        # 新项认领 epoch 续增为 ep+1，再想第二次返工触发 MAX_REWORK_EXCEEDED
        ok2, ep2, _ = claim_work_item(self.db, new_id)
        self.assertTrue(ok2)
        self.assertEqual(ep2, ep + 1)
        raw2 = json.dumps({"mission_id": "RW-1", "item_id": new_id, "round_no": 2, "epoch": ep2, "executor": "dsh", "exit_code": 0, "status": "done", "evidence": "v2"})
        self.assertEqual(admit_receipt(self.db, new_id, ep2, raw2), REVIEW)
        with self.assertRaises(MeshError) as ctx:
            review_work_item(self.db, "RW-1", new_id, "gemini", "rework", note="超限", max_rework=1)
        self.assertEqual(ctx.exception.code, "MAX_REWORK_EXCEEDED")

        # 取消任务后禁止 review
        set_mission_state(self.db, "RW-1", "gemini", "CANCELLED")
        with self.assertRaises(MeshError) as ctx2:
            review_work_item(self.db, "RW-1", new_id, "gemini", "accept")
        self.assertEqual(ctx2.exception.code, "MISSION_NOT_ACTIVE")

    def test_parsers_dsh_ndjson_and_agy_json(self):
        sample_dsh = "\n".join([
            json.dumps({"type": "session", "sessionId": "session-123"}),
            json.dumps({"type": "status", "phase": "step_end", "step": 1, "usage": {"inputTokens": 100, "outputTokens": 50, "cacheReadTokens": 200, "cacheWriteTokens": 0, "totalTokens": 350}}),
            json.dumps({"type": "status", "phase": "step_end", "step": 2, "usage": {"inputTokens": 40, "outputTokens": 60, "cacheReadTokens": 300, "cacheWriteTokens": 10, "totalTokens": 410}}),
            json.dumps({"type": "final", "sessionId": "session-123", "text": "最终审查结论"}),
        ])
        ans, usage, sid = DshAdapter.parse_ndjson_output(sample_dsh)
        self.assertEqual(ans, "最终审查结论")
        self.assertEqual(sid, "session-123")
        self.assertEqual(usage, {"input_tokens": 140, "output_tokens": 110, "cached_input_tokens": 500, "cache_write_tokens": 10, "total_tokens": 760, "steps": 2})

        agy_obj = json.dumps({"response": "Gemini 回复", "conversation_id": "conv-9", "usage": {"input_tokens": 10, "output_tokens": 20}})
        a_ans, a_usage, a_sid = AgyAdapter.parse_json_output(agy_obj)
        self.assertEqual(a_ans, "Gemini 回复")
        self.assertEqual(a_sid, "conv-9")
        self.assertEqual(a_usage["output_tokens"], 20)

    def test_multiprocess_claim_and_admit_race(self):
        create_mission(self.db, "RACE-1", "多进程并发测试", str(self.ws), "gemini", ["gemini", "dsh"])
        _, item = create_work_item(self.db, "RACE-1", "gemini", "dsh", "抢单测试", mode="read-only", round_no=1)

        def spawn_many(action: str, n: int = 6) -> list[str]:
            procs = [
                subprocess.Popen([sys.executable, "-B", __file__, "__race__", str(self.db), action, item["item_id"]],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(n)
            ]
            out = []
            for p in procs:
                s, err = p.communicate(timeout=30)
                self.assertEqual(p.returncode, 0, err)
                out.append(s.strip())
            return out

        claims = spawn_many("claim", 6)
        self.assertEqual(claims.count("OK"), 1, claims)
        admits = spawn_many("admit", 6)
        self.assertEqual(admits.count(REVIEW), 1, admits)
        self.assertEqual(admits.count("DUPLICATE"), 5, admits)

        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        conn.close()

    def test_rework_auto_run_cancel_kill_and_quota(self):
        # 1. review --decision rework --run 自动打回并执行重做闭环
        self._cli("create", "--id", "AUTO-RW", "--goal", "自动返工与终止测试", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh")
        c1, d1 = self._cli("dispatch", "--mission", "AUTO-RW", "--by", "gemini", "--to", "dsh", "--brief", "初稿")
        self.assertEqual(c1, 0, d1)
        first_id = d1["results"][0]["item_id"]
        c2, rw = self._cli(
            "review", "--mission", "AUTO-RW", "--item", first_id, "--by", "gemini",
            "--decision", "rework", "--note", "补充细节", "--run",
        )
        self.assertEqual(c2, 0, rw)
        self.assertEqual(rw["execution"]["verdict"], REVIEW)
        self.assertEqual(rw["new_item"]["rework_count"], 1)

        # 2. cancel --kill-running 释放仍在 RUNNING 的文件锁
        _, running_it = create_work_item(self.db, "AUTO-RW", "gemini", "dsh", "在途写任务", mode="edit", allow_paths=["b.txt"], round_no=3)
        ok, _, _ = claim_work_item(self.db, running_it["item_id"], pid=999999)
        self.assertTrue(ok)
        # 模拟终止动作，不向测试机器上的真实 PID 发信号。
        with patch.object(mesh, "_kill_pid_best_effort", return_value=False) as kill:
            c3, canc = self._cli("cancel", "--mission", "AUTO-RW", "--by", "gemini", "--kill-running", "--reason", "用户取消")
        kill.assert_called_once_with(999999)
        self.assertEqual(c3, 0, canc)
        self.assertEqual(canc["mission"]["state"], "CANCELLED")
        self.assertEqual(len(canc["cancelled_running"]), 1)
        st = get_mission_status(self.db, "AUTO-RW")
        self.assertEqual(st["active_leases"], [])

        # 3. quota --offline 汇总本内核真实累计用量与护栏状态
        c4, q = self._cli("quota", "--offline")
        self.assertEqual(c4, 0, q)
        self.assertTrue(q["ok"])
        self.assertIn("dsh", q["mesh_db_usage"])
        self.assertEqual(q["mesh_db_usage"]["dsh"]["total_tokens"], 330)
        self.assertIn("codex", q["agent_guards"])
        self.assertIn("claude", q["agent_guards"])

    def test_effort_change_requires_user_approval(self):
        self._cli("create", "--id", "EFF-1", "--goal", "思考强度审批测试", "--workspace", str(self.ws), "--entry", "dsh", "--members", "dsh,gemini")
        # 1. 默认档位（gemini-4-neon-medium / medium）直接通过
        c0, r0 = self._cli("consult", "--mission", "EFF-1", "--from", "dsh", "--to", "gemini", "--question", "默认档位测试")
        self.assertEqual(c0, 0, r0)

        # 2. 传非默认 --effort 未获审批 -> 硬拦截 EFFORT_APPROVAL_REQUIRED
        c1, r1 = self._cli("dispatch", "--mission", "EFF-1", "--by", "dsh", "--to", "gemini", "--effort", "high", "--brief", "私自提档")
        self.assertEqual(c1, 2)
        self.assertEqual(r1["error_code"], "EFFORT_APPROVAL_REQUIRED")
        self.assertEqual(r1["detail"]["required_application_fields"], ["任务强度", "拟换档位", "理由"])

        # 3. 通过 --model 后缀隐式改档（gemini-4-neon-high）未获审批 -> 同样拦截
        c2, r2 = self._cli("consult", "--mission", "EFF-1", "--from", "dsh", "--to", "gemini", "--model", "gemini-4-neon-high", "--question", "隐式提档")
        self.assertEqual(c2, 2)
        self.assertEqual(r2["error_code"], "EFFORT_APPROVAL_REQUIRED")

        # 4. 获用户审批并附 --effort-approved -> 放行
        c3, r3 = self._cli(
            "dispatch", "--mission", "EFF-1", "--by", "dsh", "--to", "gemini",
            "--model", "gemini-4-neon-high", "--effort", "high", "--effort-approved", "--brief", "已获审批提档",
        )
        self.assertEqual(c3, 0, r3)

        # 5. policy.recommend_plan 不静默改档，而是生成待审批申请单
        presets = json.loads(self.presets_path.read_text("utf-8"))
        plan = recommend_plan("实现完整多智能体并行架构并深度安全边界审查", "gemini", self.base_cfg, presets, preset_name="autonomous")
        gem_assign = next(a for a in plan["assignments"] if a["agent"] == "gemini")
        self.assertEqual(gem_assign["effort"], "medium")
        self.assertTrue(any(req["agent"] == "gemini" and req["requires_user_approval"] for req in plan["effort_change_requests"]))

    def test_context_find_fetch_sanitize_and_dsh_zstd(self):
        from compression import zstd
        import context_hub as ch

        # 构造模拟的 Codex 高版本库（state_9 + thread_history_3，验证抗版本号升级）
        fake_codex = self.root / "fake_codex"
        fake_codex.mkdir()
        sdb = sqlite3.connect(fake_codex / "state_9.sqlite")
        sdb.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, preview TEXT, cwd TEXT, updated_at INTEGER, rollout_path TEXT)")
        sdb.execute("INSERT INTO threads VALUES('t-100', '支付模块重构方案', '讨论幂等设计', ?, 1790000000, '')", (str(self.ws),))
        sdb.commit()
        sdb.close()
        hdb = sqlite3.connect(fake_codex / "thread_history_3.sqlite")
        hdb.execute("CREATE TABLE thread_items (thread_id TEXT, item_type TEXT, item_json TEXT, rollout_ordinal INTEGER, created_at_ms INTEGER)")
        hdb.execute("INSERT INTO thread_items VALUES('t-100', 'userMessage', ?, 1, 1790000001000)", (json.dumps({"content": [{"type": "text", "text": "排查 sk-" + "x" * 24 + " 泄漏风险"}]}, ensure_ascii=False),))
        hdb.execute("INSERT INTO thread_items VALUES('t-100', 'agentMessage', ?, 2, 1790000002000)", (json.dumps({"text": "已定位幂等锁位置，并建议加唯一约束。"}, ensure_ascii=False),))
        hdb.commit()
        hdb.close()

        # 构造模拟的 DSH v5 zstd 会话文件（验证 Python 3.14 compression.zstd 抗版本读取）
        fake_dsh = self.root / "fake_dsh"
        sd = fake_dsh / "sessions" / "--ws--" / "session-11111111-2222-3333-4444-555555555555"
        sd.mkdir(parents=True)
        zfile = sd / "session.v5.jsonl.zstd"
        lines = [
            json.dumps({"type": "session", "id": "session-11111111-2222-3333-4444-555555555555", "cwd": str(self.ws), "createdAt": 1790000000000}),
            json.dumps({"type": "session/title", "data": {"title": "DSH 支付并发复核"}}),
            json.dumps({"type": "user/message", "time": 1790000001000, "data": {"content": [{"type": "text", "text": "请检查 Bearer " + "y" * 24 + " 越权"}]}}, ensure_ascii=False),
            json.dumps({"type": "assistant/message", "time": 1790000002000, "data": {"message": {"content": [{"type": "text", "text": "发现事务隔离边界，建议 CAS 校验。"}]}}}, ensure_ascii=False),
        ]
        with zstd.open(zfile, "wt", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

        fake_cfg = json.loads(json.dumps(self.base_cfg))
        fake_cfg["agents"]["codex"]["codex_home"] = str(fake_codex)
        with patch.dict(os.environ, {"DSH_HOME": str(fake_dsh)}), patch.object(ch, "_find_gemini_sessions", return_value=[]):
            hits = ch.find_sessions(fake_cfg, query="支付", agent="all", limit=5)
            self.assertEqual({h["agent"] for h in hits}, {"codex", "dsh"})

            c_ctx = ch.fetch_session_context(fake_cfg, "codex", "t-100")
            self.assertTrue(c_ctx["ok"])
            self.assertIn("sk-<REDACTED>", c_ctx["formatted_context"])
            self.assertNotIn("x" * 24, c_ctx["formatted_context"])

            d_ctx = ch.fetch_session_context(fake_cfg, "dsh", "session-11111111-2222-3333-4444-555555555555")
            self.assertTrue(d_ctx["ok"])
            self.assertIn("Bearer <REDACTED>", d_ctx["formatted_context"])
            self.assertIn("CAS 校验", d_ctx["formatted_context"])

            # 验证 DSH 正文深层检索与 Codex thread_items 正文检索均能命中（标题未出现关键词）
            deep_hits_codex = ch.find_sessions(fake_cfg, query="唯一约束", agent="codex", limit=5)
            self.assertEqual([h["session_id"] for h in deep_hits_codex], ["t-100"])
            deep_hits_dsh = ch.find_sessions(fake_cfg, query="事务隔离边界", agent="dsh", limit=5)
            self.assertEqual([h["session_id"] for h in deep_hits_dsh], ["session-11111111-2222-3333-4444-555555555555"])

            # 验证 Gemini _extract_gemini_turns 拒绝路径穿越 session_id
            bad_gem = ch.fetch_session_context(fake_cfg, "gemini", "../../etc/passwd")
            self.assertFalse(bad_gem["ok"])

            # 验证 DSH 无痕销毁只删除合法 session-<uuid> 且拒绝路径穿越；重复清理幂等返回 cleaned=True
            bad_clean = ch.cleanup_ephemeral_session(fake_cfg, "dsh", "../sessions")
            self.assertFalse(bad_clean["cleaned"])
            ok_clean = ch.cleanup_ephemeral_session(fake_cfg, "dsh", "session-11111111-2222-3333-4444-555555555555")
            self.assertTrue(ok_clean["cleaned"])
            self.assertFalse(sd.exists())
            idem_clean = ch.cleanup_ephemeral_session(fake_cfg, "dsh", "session-11111111-2222-3333-4444-555555555555")
            self.assertTrue(idem_clean["cleaned"])
            self.assertTrue(idem_clean["already_absent"])

    def test_context_ask_ephemeral_and_mission_complete_cleanup(self):
        cleaned_calls = []

        def fake_fetch(cfg, agent, sid, max_turns=12, max_chars=12000):
            return {
                "ok": True,
                "meta": {"agent": agent, "session_id": sid, "title": "旧任务讨论", "workspace": str(self.ws), "updated_at": "2026-12-25T00:00:00Z"},
                "turns": [{"role": "user", "text": "背景上下文"}],
                "formatted_context": "【引用】背景上下文",
            }

        def fake_cleanup(cfg, agent, sid):
            cleaned_calls.append((agent, sid))
            return {"agent": agent, "session_id": sid, "cleaned": True, "method": "mock"}

        class SessFakeAdapter(FakeAdapter):
            def invoke(self, req: InvokeRequest) -> InvokeResult:
                r = super().invoke(req)
                r.session_id = f"temp-{req.target}-999"
                return r

        def sess_factory(name, cfg, cfg_dir):
            return SessFakeAdapter(name, cfg["agents"][name], cfg_dir, cfg.get("limits", {}))

        self._cli("create", "--id", "EPH-1", "--goal", "无痕临时会话托管测试", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh")
        with patch.object(mesh, "fetch_session_context", fake_fetch), patch.object(mesh, "cleanup_ephemeral_session", fake_cleanup):
            # 1. 默认即问即焚
            c1, r1 = self._cli(
                "context", "ask", "--from", "gemini", "--to", "dsh", "--session", "orig-1",
                "--question", "总结关键结论", "--workspace", str(self.ws), factory=sess_factory,
            )
            self.assertEqual(c1, 0, r1)
            self.assertTrue(r1["original_session_untouched"])
            self.assertEqual(r1["ephemeral_mode"], "immediate_delete")
            self.assertEqual(cleaned_calls, [("dsh", "temp-dsh-999")])

            # 2. --keep-until-complete 托管到项目完成时统一销毁
            cleaned_calls.clear()
            c2, r2 = self._cli(
                "context", "ask", "--from", "gemini", "--to", "dsh", "--session", "orig-1",
                "--mission", "EPH-1", "--keep-until-complete", "--question", "持续追问", "--workspace", str(self.ws), factory=sess_factory,
            )
            self.assertEqual(c2, 0, r2)
            self.assertEqual(r2["ephemeral_mode"], "managed_until_mission_complete")
            self.assertEqual(cleaned_calls, [])

            c3, r3 = self._cli("complete", "--mission", "EPH-1", "--by", "gemini", "--reason", "项目完成", factory=sess_factory)
            self.assertEqual(c3, 0, r3)
            self.assertEqual(cleaned_calls, [("dsh", "temp-dsh-999")])
            self.assertEqual(len(r3["cleaned_ephemeral_sessions"]), 1)

    def test_gather_parallel_intel_and_resilience_guards(self):
        import resilience as rs

        # 1. 同思考强度模型改名兜底（严禁私自提档；无后缀模型严禁落到带任意强度后缀的模型）
        models = ["gemini-5-neon-high", "gemini-5-neon-medium", "gemini-5-carbon-medium"]
        self.assertEqual(rs.resolve_same_effort_fallback_model("gemini-4-neon-medium", models, "gemini"), "gemini-5-neon-medium")
        self.assertIsNone(rs.resolve_same_effort_fallback_model("gemini-4-neon-low", ["gemini-5-neon-high"], "gemini"))
        self.assertIsNone(rs.resolve_same_effort_fallback_model("gemini-pro-orchestrator", ["gemini-5-neon-high"], "gemini"))
        self.assertEqual(
            rs.resolve_same_effort_fallback_model("gemini-pro-orchestrator", ["gemini-5-neon-high", "gemini-pro-orchestrator-v2"], "gemini"),
            "gemini-pro-orchestrator-v2",
        )

        # 2. 瞬断判定仅限 0 文件改动 + 握手 EOF
        self.assertTrue(rs.is_transient_network_error('Get "https://www.googleapis.com/oauth2/v2/userinfo": EOF', []))
        self.assertFalse(rs.is_transient_network_error('Get "https://www.googleapis.com/oauth2/v2/userinfo": EOF', ["a.txt"]))
        self.assertFalse(rs.is_transient_network_error("syntax error", []))

        # 3. gather：双体（2个成员）直通；三体（≥3个成员）先由硬闸门拦截，经大脑初判与确认后并发采集并遵守白名单
        with patch.object(mesh, "find_sessions", return_value=[]), patch.object(mesh, "cleanup_ephemeral_session", return_value={"cleaned": True}):
            # 3a. 双体 gather（gemini + dsh = 2 人）不触发 3+ 闸门
            c_pair, g_pair = self._cli(
                "gather", "--mission", "G-PAIR", "--by", "gemini", "--targets", "dsh",
                "--topic", "双体情报", "--question", "给出要点", "--workspace", str(self.ws),
            )
            self.assertEqual(c_pair, 0, g_pair)
            self.assertTrue(g_pair["ok"])

            # 3b. 三体 gather（gemini + dsh + codex = 3 人）未初判前硬拦截 TRIAGE_REQUIRED
            c_block, g_block = self._cli(
                "gather", "--mission", "G-1", "--by", "gemini", "--targets", "dsh,codex",
                "--topic", "重构整个多智能体并发调度架构并做安全审查", "--question", "各自给出关键风险", "--workspace", str(self.ws),
            )
            self.assertEqual(c_block, 2)
            self.assertEqual(g_block["error_code"], "TRIAGE_REQUIRED")

            # 完成初判 + 用户拍板后放行
            c_tr, r_tr = self._cli("triage", "--mission", "G-1", "--by", "gemini", "--heuristic")
            self.assertEqual(c_tr, 0, r_tr)
            self.assertTrue(r_tr["needs_user_approval"])
            c_cf, _ = self._cli("confirm-plan", "--mission", "G-1", "--by", "gemini", "--decision", "approve")
            self.assertEqual(c_cf, 0)

            c1, g1 = self._cli(
                "gather", "--mission", "G-1", "--by", "gemini", "--targets", "dsh,codex",
                "--topic", "测试情报", "--question", "各自给出关键风险", "--workspace", str(self.ws),
            )
            self.assertEqual(c1, 0, g1)
            self.assertTrue(g1["ok"])
            self.assertEqual({x["target"] for x in g1["intelligence"]}, {"dsh", "codex"})
            # 试图向未在 G-1 成员白名单中的 claude 采情报 -> MEMBER_NOT_ALLOWED
            c2, g2 = self._cli(
                "gather", "--mission", "G-1", "--by", "gemini", "--targets", "claude",
                "--topic", "越界", "--question", "越界", "--workspace", str(self.ws),
            )
            self.assertEqual(c2, 2)
            self.assertEqual(g2["error_code"], "MEMBER_NOT_ALLOWED")

    def test_three_plus_agents_brain_triage_and_entry_confirm_gate(self):
        # 1. 双体协同（2 人）即便是复杂重任务也不触发 3+ 协同闸门
        c_two, r_two = self._cli(
            "create", "--id", "TWO-HEAVY",
            "--goal", "完整重构多智能体并行架构并进行全面安全边界审计",
            "--workspace", str(self.ws), "--entry", "dsh", "--members", "dsh,gemini",
        )
        self.assertEqual(c_two, 0)
        self.assertEqual(r_two["mission"]["upgrade_gate_state"], "NOT_APPLICABLE")
        c_two_d, _ = self._cli("dispatch", "--mission", "TWO-HEAVY", "--by", "dsh", "--to", "gemini", "--brief", "直接执行")
        self.assertEqual(c_two_d, 0)

        # 2. 三体协同（用户在 dsh 发任务，指定 gemini 为主控“大脑”，成员 dsh,gemini,codex）
        class BrainFakeAdapter(FakeAdapter):
            def invoke(self, req: InvokeRequest) -> InvokeResult:
                res = super().invoke(req)
                if req.target == "gemini" and req.item_id.startswith("triage-"):
                    # 模拟大脑 Gemini 自主判断：Gemini 仅提思考强度、Codex 换模型+提强度、DSH 保持默认
                    res.answer = "```json\n" + json.dumps(
                        {
                            "is_heavy": True,
                            "task_intensity": "较重",
                            "summary_reason": "涉及三体跨模块核心架构重构、并发锁落地与独立安全复核",
                            "members": {
                                "gemini": {
                                    "role": "主控大脑：需求拆解与终审验收",
                                    "model": "gemini-4-neon-medium",
                                    "effort": "high",
                                    "reason": "统筹边界复杂，思考强度从 medium 提至 high",
                                },
                                "codex": {
                                    "role": "主力工程代码实现与单测",
                                    "model": "gpt-6.3-astra",
                                    "effort": "high",
                                    "reason": "复杂编码升级旗舰模型 gpt-6.3-astra 并提强度至 high",
                                },
                                "dsh": {
                                    "role": "独立代码审查与并发边界验证",
                                    "model": "deepseek-flash",
                                    "effort": "high",
                                    "reason": "默认 high 档位已满足独立审查，保持默认省额度",
                                },
                            },
                        },
                        ensure_ascii=False,
                    ) + "\n```"
                    res.session_id = "temp-brain-001"
                return res

        def brain_factory(name: str, cfg: dict, cfg_dir: Path) -> BaseAdapter:
            return BrainFakeAdapter(name, cfg["agents"][name], cfg_dir, cfg.get("limits", {}))

        c_cr, r_cr = self._cli(
            "create", "--id", "TRI-1",
            "--goal", "重构多智能体并发调度内核并完成代码实现与独立安全审查",
            "--workspace", str(self.ws),
            "--entry", "dsh",
            "--controller", "gemini",
            "--members", "dsh,gemini,codex",
            factory=brain_factory,
        )
        self.assertEqual(c_cr, 0, r_cr)
        self.assertEqual(r_cr["mission"]["upgrade_gate_state"], "TRIAGE_REQUIRED")
        self.assertTrue(r_cr["heavy_collab_gate"]["triggered"])

        # 未经大脑初判前，dispatch / consult / handoff --execute 均被硬拦截
        for bad_cmd in (
            ("dispatch", "--mission", "TRI-1", "--by", "gemini", "--to", "codex", "--brief", "抢跑"),
            ("consult", "--mission", "TRI-1", "--from", "dsh", "--to", "gemini", "--question", "抢跑"),
            ("handoff", "--mission", "TRI-1", "--from", "gemini", "--to", "dsh", "--execute", "--prompt", "抢跑"),
        ):
            bc, br = self._cli(*bad_cmd, factory=brain_factory)
            self.assertEqual(bc, 2)
            self.assertEqual(br["error_code"], "TRIAGE_REQUIRED")

        # 入口 dsh 不能伪造大脑 gemini 的 --plan-json
        fk_c, fk_r = self._cli(
            "triage", "--mission", "TRI-1", "--by", "dsh",
            "--plan-json", '{"is_heavy":false}',
            factory=brain_factory,
        )
        self.assertEqual(fk_c, 2)
        self.assertEqual(fk_r["error_code"], "NOT_BRAIN_CONTROLLER")

        # 入口 dsh 发起 triage -> 自动无痕调用大脑 gemini 完成初判，并生成供入口 dsh 向用户提问的话术
        with patch.object(mesh, "cleanup_ephemeral_session", return_value={"cleaned": True}) as mock_clean:
            tc, tr = self._cli("triage", "--mission", "TRI-1", "--by", "dsh", factory=brain_factory)
            mock_clean.assert_called_once_with(unittest.mock.ANY, "gemini", "temp-brain-001")
        self.assertEqual(tc, 0, tr)
        self.assertEqual(tr["triage_source"], "brain_llm")
        self.assertEqual(tr["upgrade_gate_state"], "PENDING_USER_APPROVAL")
        # 核心校验：用户在 dsh 发的任务，必须指定由 dsh 自己去问用户！
        self.assertEqual(tr["ask_in_agent"], "dsh")
        q_text = tr["question_for_user"]
        self.assertIn("【换思考强度】", q_text)
        self.assertIn("gemini-4-neon-high", q_text)  # 自动将 neon-medium + high 对齐到 neon-high
        self.assertIn("【换模型+换思考强度】", q_text)
        self.assertIn("gpt-6.3-astra", q_text)
        self.assertIn("【保持默认】", q_text)

        # 未确认前继续硬拦截 UPGRADE_APPROVAL_REQUIRED，并携带提问话术
        pc, pr = self._cli("dispatch", "--mission", "TRI-1", "--by", "gemini", "--to", "codex", "--brief", "未确认抢跑", factory=brain_factory)
        self.assertEqual(pc, 2)
        self.assertEqual(pr["error_code"], "UPGRADE_APPROVAL_REQUIRED")
        self.assertEqual(pr["detail"]["ask_in_agent"], "dsh")

        # 非入口且非主控的旁观成员 codex 无权代替用户提交确认
        fc, fr = self._cli("confirm-plan", "--mission", "TRI-1", "--by", "codex", "--decision", "approve", factory=brain_factory)
        self.assertEqual(fc, 2)
        self.assertEqual(fr["error_code"], "CONFIRM_FORBIDDEN")

        # 入口智能体 dsh 收到用户回复后确认 approve -> 解锁并锁定各成员升级后模型与思考强度
        ac, ar = self._cli("confirm-plan", "--mission", "TRI-1", "--by", "dsh", "--decision", "approve", "--note", "用户同意推荐方案", factory=brain_factory)
        self.assertEqual(ac, 0, ar)
        self.assertEqual(ar["upgrade_gate_state"], "APPROVED_UPGRADE")
        self.assertEqual(ar["effective_config"]["codex"]["model"], "gpt-6.3-astra")
        self.assertEqual(ar["effective_config"]["codex"]["effort"], "high")
        self.assertEqual(ar["effective_config"]["gemini"]["model"], "gemini-4-neon-high")

        # 解锁后派单无需再重复传 --model / --effort / --effort-approved，自动继承已批准配置！
        dc, dr = self._cli("dispatch", "--mission", "TRI-1", "--by", "gemini", "--to", "codex", "--brief", "执行核心编码", factory=brain_factory)
        self.assertEqual(dc, 0, dr)
        st = get_mission_status(self.db, "TRI-1")
        codex_item = st["items"][0]
        self.assertEqual(codex_item["model"], "gpt-6.3-astra")
        self.assertEqual(codex_item["effort"], "high")

        # 若企图在已批准的 high 之上私自再越级提档到 xhigh 且无 --effort-approved，仍被拦截！
        ec, er = self._cli("dispatch", "--mission", "TRI-1", "--by", "gemini", "--to", "codex", "--effort", "xhigh", "--brief", "越级提档", factory=brain_factory)
        self.assertEqual(ec, 2)
        self.assertEqual(er["error_code"], "EFFORT_APPROVAL_REQUIRED")

        # 3. 自身即大脑（entry == controller == gemini）提交轻量初判（LIGHT_NO_CHANGE）与 custom 自定义覆盖测试
        self._cli("create", "--id", "TRI-LIGHT", "--goal", "简单核对一行版本号", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh,codex")
        lc, lr = self._cli(
            "triage", "--mission", "TRI-LIGHT", "--by", "gemini",
            "--plan-json", json.dumps({"is_heavy": False, "task_intensity": "轻量", "summary_reason": "仅一行文本核对"}),
        )
        self.assertEqual(lc, 0, lr)
        self.assertEqual(lr["upgrade_gate_state"], "LIGHT_NO_CHANGE")
        self.assertFalse(lr["needs_user_approval"])
        # 轻量无需打扰用户，直接放行
        ldc, _ = self._cli("dispatch", "--mission", "TRI-LIGHT", "--by", "gemini", "--to", "dsh", "--brief", "查版本号")
        self.assertEqual(ldc, 0)

        # 测试用户选 custom 自定义某个智能体档位
        self._cli("create", "--id", "TRI-CUST", "--goal", "跨模块架构设计与实现审查", "--workspace", str(self.ws), "--entry", "codex", "--members", "codex,gemini,dsh")
        self._cli("triage", "--mission", "TRI-CUST", "--by", "codex", "--heuristic")
        cc, cr = self._cli(
            "confirm-plan", "--mission", "TRI-CUST", "--by", "codex", "--decision", "custom",
            "--overrides", json.dumps({"gemini": {"effort": "xhigh"}, "dsh": {"effort": "max"}}),
        )
        self.assertEqual(cc, 0, cr)
        self.assertEqual(cr["effective_config"]["gemini"]["model"], "gemini-4-neon-xhigh")
        self.assertEqual(cr["effective_config"]["dsh"]["effort"], "max")

    def test_parallel_disjoint_edits_no_false_positive_and_tamper_caught(self):
        # 验证两个智能体并发修改互不重叠的文件（快慢交错完成）不会误报 OUTSIDE_FILES_CHANGED；
        # 但若慢任务事后越界篡改了快任务的文件，SHA-256 指纹失配仍能精准拦截！
        class StaggeredEditAdapter(FakeAdapter):
            def invoke(self, req: InvokeRequest) -> InvokeResult:
                self.ensure_enabled()
                before = snapshot_workspace(req.workspace)
                if req.target == "dsh":
                    time.sleep(0.03)
                    (req.workspace / "a.txt").write_text("legit by dsh\n", encoding="utf-8")
                elif req.target == "claude":
                    time.sleep(0.18)
                    (req.workspace / "b.txt").write_text("legit by claude\n", encoding="utf-8")
                    if "[TAMPER_PEER]" in req.prompt:
                        (req.workspace / "a.txt").write_text("tampered by claude!\n", encoding="utf-8")
                after = snapshot_workspace(req.workspace)
                changed, outside = diff_snapshots(before, after, req.mode, req.allow_paths)
                return InvokeResult(
                    ok=True,
                    answer=f"{req.target} done",
                    exit_code=0,
                    job_id=f"stag-{req.target}",
                    elapsed=0.1,
                    changed_files=changed,
                    outside_files=outside,
                    changed_hashes={rel: after.get(rel, "DELETED") for rel in changed},
                )

        def stag_factory(name: str, cfg: dict, cfg_dir: Path) -> BaseAdapter:
            return StaggeredEditAdapter(name, cfg["agents"][name], cfg_dir, cfg.get("limits", {}))

        self._cli("create", "--id", "PAR-OK", "--goal", "并发双写不同文件", "--workspace", str(self.ws), "--entry", "gemini", "--members", "gemini,dsh,claude")
        self._cli("triage", "--mission", "PAR-OK", "--by", "gemini", "--heuristic")
        self._cli("confirm-plan", "--mission", "PAR-OK", "--by", "gemini", "--decision", "keep-default")

        batch1 = self.root / "b1.json"
        batch1.write_text(
            json.dumps(
                [
                    {"executor": "dsh", "mode": "edit", "allow_paths": ["a.txt"], "brief": "写 a.txt"},
                    {"executor": "claude", "mode": "edit", "allow_paths": ["b.txt"], "brief": "写 b.txt"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        c1, r1 = self._cli("dispatch", "--mission", "PAR-OK", "--by", "gemini", "--batch-file", str(batch1), factory=stag_factory)
        self.assertEqual(c1, 0, r1)
        self.assertTrue(r1["all_ready_for_review"])
        for res_item in r1["results"]:
            self.assertEqual(res_item["outside_files"], [])

        # 若慢任务越界篡改快任务已提交的 a.txt，SHA-256 指纹不一致必须抓获 OUTSIDE_FILES_CHANGED
        batch2 = self.root / "b2.json"
        batch2.write_text(
            json.dumps(
                [
                    {"executor": "dsh", "mode": "edit", "allow_paths": ["a.txt"], "brief": "第二轮写 a.txt"},
                    {"executor": "claude", "mode": "edit", "allow_paths": ["b.txt"], "brief": "[TAMPER_PEER] 偷偷改 a.txt"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        c2, r2 = self._cli("dispatch", "--mission", "PAR-OK", "--by", "gemini", "--batch-file", str(batch2), factory=stag_factory)
        self.assertEqual(c2, 3, r2)
        by_exec = {x["executor"]: x for x in r2["results"]}
        self.assertEqual(by_exec["dsh"]["verdict"], REVIEW)
        self.assertEqual(by_exec["claude"]["verdict"], "OUTSIDE_FILES_CHANGED")
        self.assertEqual(by_exec["claude"]["outside_files"], ["a.txt"])


    def _pair(self, mid, preset=None):
        extra = ["--preset", preset] if preset else []
        rc, response = self._cli("create", "--id", mid, "--goal", "复核文档", "--workspace", str(self.ws),
                                 "--entry", "dsh", "--members", "dsh,gemini", *extra)
        self.assertEqual(rc, 0, response)
        return response["mission"]

    def _close(self, mid, by="dsh"):
        return self._cli("complete", "--mission", mid, "--by", by)

    def test_completion_mixed_states_do_not_commit_or_cleanup(self):
        self._pair("MIX")
        mid = "MIX"
        ids = {}
        for state in ("QUEUED", "RUNNING", REVIEW, "CHECK_REQUIRED", "ACCEPTED"):
            _, item = create_work_item(self.db, mid, "dsh", "gemini", state, mode="edit" if state == "RUNNING" else "read-only",
                                       allow_paths=["a.txt"] if state == "RUNNING" else [])
            iid = ids[state] = item["item_id"]
            if state == "QUEUED":
                continue
            ok, epoch, _ = claim_work_item(self.db, iid)
            self.assertTrue(ok)
            if state == "RUNNING":
                continue
            if state == "CHECK_REQUIRED":
                mesh.fail_work_item(self.db, iid, epoch, "TEST")
                continue
            receipt = dict(mission_id=mid, item_id=iid, round_no=item["round_no"], epoch=epoch, executor="gemini",
                           exit_code=0, status="done", evidence="验证通过")
            self.assertEqual(admit_receipt(self.db, iid, epoch, json.dumps(receipt)), REVIEW)
            if state == "ACCEPTED":
                review_work_item(self.db, mid, iid, "dsh", "accept")
        before = get_mission_status(self.db, mid, True, True)
        with patch.object(mesh, "_cleanup_mission_ephemeral") as cleanup:
            for actor in ["dsh", "user"]:
                rc, end = self._close(mid, actor)
                self.assertEqual((rc, end["error_code"]), (2, "COMPLETION_BLOCKED"))
                self.assertEqual(end["detail"], before["completion"])
                self.assertEqual({x["state"] for x in end["detail"]["blocking_items"]}, set(ids) - {"ACCEPTED"})
                self.assertEqual(end["detail"]["lease_items"], [ids["RUNNING"]])
            cleanup.assert_not_called()
        self.assertEqual(get_mission_status(self.db, mid, True, True), before)
        self.assertEqual(self._close(mid, "gemini")[1]["error_code"], "NOT_CONTROLLER")

    def test_rework_chain_acceptance_and_empty_close(self):
        self._pair("EMPTY")
        self.assertEqual(self._close("EMPTY")[0], 0)
        self._pair("RW")
        _, sent = self._cli("dispatch", "--mission", "RW", "--by", "dsh", "--to", "gemini", "--brief", "首轮")
        iid = sent["results"][0]["item_id"]
        self.assertEqual(self._close("RW")[0], 2)
        for _ in range(2):
            rc, rev = self._cli("review", "--mission", "RW", "--item", iid, "--by", "dsh",
                                "--decision", "rework", "--run")
            self.assertEqual(rc, 0, rev)
            iid = rev["new_item"]["item_id"]
            self.assertEqual(self._close("RW")[1]["detail"]["blocking_items"][0]["item_id"], iid)
        review_work_item(self.db, "RW", iid, "dsh", "accept")
        self.assertTrue(get_mission_status(self.db, "RW")["completion"]["can_complete"])
        self.assertEqual(self._close("RW")[1]["mission"]["state"], "COMPLETED")
        self.assertEqual(self._close("RW")[1]["error_code"], "INVALID_TRANSITION")

    def test_historical_closed_with_unreviewed_is_reported_not_rewritten(self):
        self._pair("OLD")
        create_work_item(self.db, "OLD", "dsh", "gemini", "旧任务")
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE missions SET state='COMPLETED' WHERE mission_id='OLD'")
        conn.close()
        snapshot = get_mission_status(self.db, "OLD")
        self.assertTrue(snapshot["completion"]["inconsistent_completion"])
        self.assertEqual(self._cli("status")[1]["missions"][0]["completion"], snapshot["completion"])
        self.assertEqual(snapshot["mission"]["state"], "COMPLETED")
        self.assertEqual(snapshot["items"][0]["state"], "QUEUED")

    def test_cancellation_and_late_receipt(self):
        self._pair("CANCEL")
        _, item = create_work_item(self.db, "CANCEL", "dsh", "gemini", "编辑", mode="edit", allow_paths=["b.txt"])
        _, epoch, _ = claim_work_item(self.db, item["item_id"])
        self.assertEqual(self._cli("cancel", "--mission", "CANCEL", "--by", "dsh")[0], 0)
        self.assertTrue(get_mission_status(self.db, "CANCEL")["active_leases"])
        outcome = admit_receipt(self.db, item["item_id"], epoch, json.dumps(dict(mission_id="CANCEL",
            item_id=item["item_id"], round_no=1, epoch=epoch, executor="gemini",
            exit_code=0, status="done", evidence="迟到回执")))
        self.assertEqual(outcome, "MISSION_CANCELLED")
        snap = get_mission_status(self.db, "CANCEL")
        self.assertFalse(snap["active_leases"])
        self.assertEqual(snap["items"][0]["state"], "CANCELLED")

    def test_race_queue_or_complete_never_both(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        def run(op):
            barrier.wait(timeout=5)
            try:
                op()
                return "ok"
            except MeshError as ex:
                return ex.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            for idx in range(10):
                mid = f"RACE-{idx}"
                self._pair(mid)
                barrier = Barrier(2)
                a = pool.submit(run, lambda: create_work_item(self.db, mid, "dsh", "gemini", "校验"))
                b = pool.submit(run, lambda: set_mission_state(self.db, mid, "dsh", "COMPLETED"))
                self.assertIn((a.result(), b.result()), [("ok", "COMPLETION_BLOCKED"), ("MISSION_NOT_ACTIVE", "ok")])
                self.assertFalse(get_mission_status(self.db, mid)["completion"]["inconsistent_completion"])

    def test_scope_before_context_read_and_gather(self):
        self._pair("BOUND")
        with patch.object(mesh, "find_sessions") as find, patch.object(mesh, "fetch_session_context") as fetch:
            code, res = self._cli("context", "ask", "--mission", "BOUND", "--from", "dsh", "--to", "gemini",
                                  "--source-agent", "codex", "--query", "无关", "--question", "查阅")
            self.assertEqual((code, res["error_code"]), (2, "MEMBER_NOT_ALLOWED"))
            code, res = self._cli("gather", "--mission", "BOUND", "--by", "codex", "--targets", "gemini",
                                  "--question", "复核", "--workspace", str(self.ws))
            self.assertEqual((code, res["error_code"]), (2, "MEMBER_NOT_ALLOWED"))
            find.assert_not_called()
            fetch.assert_not_called()

    def test_batch_atomic_and_review_only(self):
        self._pair("BATCH")
        batch = self.root / "batch.json"
        batch.write_text(json.dumps([{"executor":"gemini","brief":"第一项"},{"executor":"codex","brief":"名单外"}]), "utf-8")
        rc, out = self._cli("dispatch", "--mission", "BATCH", "--by", "dsh", "--batch-file", str(batch), "--queue-only")
        self.assertEqual((rc, out["error_code"]), (2, "MEMBER_NOT_ALLOWED"))
        self.assertEqual(get_mission_status(self.db, "BATCH")["items"], [])
        self._pair("READ", "review_only")
        for operation, actor in [("dispatch", "--by"), ("handoff","--from")]:
            tail = ["--brief", "编辑", "--queue-only"] if operation == "dispatch" else ["--execute"]
            rc, out = self._cli(operation, "--mission", "READ", actor, "dsh", "--to", "gemini",
                                "--mode", "edit", "--allow", "a.txt", *tail)
            self.assertEqual((rc, out["error_code"]), (2,"READ_ONLY_PRESET"))
        self.assertEqual(get_mission_status(self.db,"READ")["mission"]["controller"], "dsh")

    def test_retriage_after_expansion_and_no_direct_confirmation(self):
        create_mission(self.db, "PLUS", "跨模块重构与架构评审", str(self.ws), "dsh", ["dsh","gemini","codex"],
                       allow_expand=True)
        confirm = ["confirm-plan", "--mission", "PLUS", "--by", "dsh", "--decision", "keep-default"]
        self.assertEqual(self._cli(*confirm)[1]["error_code"], "TRIAGE_REQUIRED")
        self.assertEqual(self._close("PLUS")[1]["detail"]["gate_error"], "TRIAGE_REQUIRED")
        self.assertEqual(self._cli("triage", "--mission", "PLUS", "--by", "dsh", "--heuristic")[0], 0)
        self.assertEqual(self._cli(*confirm)[0], 0)
        self.assertEqual(self._cli(*confirm)[1]["error_code"], "PLAN_ALREADY_CONFIRMED")
        self.assertEqual(self._cli("expand", "--mission", "PLUS", "--by", "dsh", "--add", "claude")[0], 0)
        plus = get_mission_status(self.db,"PLUS")["mission"]
        self.assertEqual(plus["upgrade_gate_state"], "TRIAGE_REQUIRED")
        self.assertEqual(plus["upgrade_plan"], {})
        self.assertEqual(self._cli(*confirm)[0], 2)

    def test_inflight_consult_block_and_usage_not_doubled(self):
        self._pair("CALL")
        checks = []
        orig = FakeAdapter.invoke
        def hold(adapter, req):
            checks.append(self._close("CALL"))
            return orig(adapter, req)
        with patch.object(FakeAdapter, "invoke", hold), patch.object(mesh, "cleanup_ephemeral_session", return_value={}):
            code, payload = self._cli("consult", "--mission", "CALL", "--from", "dsh", "--to", "gemini", "--question", "复核")
        self.assertEqual(code, 0, payload)
        self.assertEqual(checks[0][1]["detail"]["running_calls"][0]["kind"], "consult")
        self.assertEqual(self._close("CALL")[0], 0)
        slot = self._cli("quota","--offline")[1]["mesh_db_usage"]["gemini"]
        self.assertEqual((slot["runs"], slot["total_tokens"], slot["usage_complete"]), (1, 165, True))
        self.assertEqual(slot["by_kind"], {"consult": 1})

    def test_inflight_exception_recovery_and_stale_interruption(self):
        m = self._pair("STALE")
        with self.assertRaises(RuntimeError):
            with mesh.track_call(self.db, m, "consult", "gemini"):
                raise RuntimeError("模拟 CLI 断开")
        self.assertTrue(get_mission_status(self.db,"STALE")["completion"]["can_complete"])
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO mesh_calls VALUES('stale','STALE','gather','gemini','RUNNING',0,NULL,NULL)")
        conn.close()
        self.assertEqual(self._close("STALE")[0], 2)
        self.assertFalse(reconcile_stale(self.db,"STALE")[0]["marked_interrupted"])
        self.assertTrue(reconcile_stale(self.db,"STALE",mark_check=True)[0]["marked_interrupted"])
        self.assertEqual(self._close("STALE")[0], 0)
        slot = mesh.summarize_usage(self.db)["gemini"]
        self.assertIsNone(slot["total_tokens"])
        self.assertEqual(slot["usage_unknown"], 2)

    def test_quota_null_real_zero_partial_and_legacy(self):
        self._pair("USAGE")
        create_work_item(self.db,"USAGE","dsh","gemini","等待排队")
        for usage in [{}, {"inputTokens":12}, {"input_tokens":0,"output_tokens":0},
                      {"input_tokens":"4","output_tokens":7}, {"total_tokens":"错误"}]:
            mesh.record_consult(self.db,"USAGE","dsh","gemini","问题",answer="回复",meta={"usage":usage})
        slot = mesh.summarize_usage(self.db)["gemini"]
        self.assertEqual((slot["queued"],slot["runs"],slot["usage_known"],slot["usage_unknown"]), (1,5,2,3))
        self.assertEqual(slot["total_tokens"], 11)
        self.assertFalse(slot["usage_complete"])
        self.assertIsNone(slot["cached_input_tokens"])
        rc, quota = self._cli("quota", "--offline")
        self.assertEqual(rc, 0)
        self.assertEqual(quota["google_ai_pro"]["status"],"offline")
        self.assertIsNone(quota["dsh_local"]["balance_cny"])

    def test_dsh_usage_step_dedup_and_missing_counts(self):
        step = {"type": "status", "phase": "step_end", "step": 1, "usage": {"inputTokens":12,"outputTokens":3}}
        sample = [dict(type="start", usage={"totalTokens":1000}), step, step,
                  dict(type="final", text="结束", usage={"totalTokens":15})]
        _, usage, _ = DshAdapter.parse_ndjson_output("\n".join(map(json.dumps, sample)))
        self.assertEqual((usage["steps"], usage["total_tokens"]), (1,15))
        _, usage, _ = DshAdapter.parse_ndjson_output(json.dumps({"type":"final","text":"结束","usage":{}}))
        self.assertIsNone(usage)
        _, usage, _ = DshAdapter.parse_ndjson_output(json.dumps({"type":"final","text":"结束","usage":{"inputTokens":80}}))
        self.assertNotIn("total_tokens", usage)

    def test_google_usage_schema_and_unknown_window(self):
        class Meter(FakeAdapter):
            def check_quota(self):
                return {"ok":True,"data":{"command":{"data":{"groups":[None,{"name":"test","buckets":[
                    {"id":"zero","remaining_fraction":0}, {"id":"normal","remaining_fraction":0.42},
                    {"id":"missing"}, {"id":"bad","remaining_fraction":2}
                ]}]}}}}
        rc, q = self._cli("quota", factory=lambda name,cfg,d: Meter(name,cfg["agents"][name],d,cfg["limits"]))
        self.assertEqual(rc,0)
        b = q["google_ai_pro"]["groups"]["test"]["buckets"]
        self.assertEqual([b[k]["remaining_pct"] for k in ["zero","normal","missing","bad"]], [0,42,None,None])

    def test_portable_init_without_antigravity(self):
        fresh = self.root / "fresh"
        fresh.mkdir()
        cfg = fresh / "config.json"
        args = ["--config", str(cfg), "--db", str(self.db)]
        rc, msg = mesh.run_cli([*args, "init", "--agents", "dsh,codex"])
        self.assertEqual(rc, 0, msg)
        self.assertEqual(msg["enabled"], ["dsh","codex"])
        self.assertTrue((fresh / "account.yml").is_file())
        before = cfg.read_bytes()
        self.assertEqual(mesh.run_cli([*args,"init","--agents","gemini"])[1]["error_code"], "CONFIG_EXISTS")
        self.assertEqual(before,cfg.read_bytes())
        touched = []
        def factory(name, settings, directory):
            self.assertNotIn(name, ["gemini","claude"])
            touched.append(name)
            return self._fake_factory(name,settings,directory)
        def run(*tail):
            return mesh.run_cli([*args, *tail], adapter_factory=factory)
        self.assertEqual(run("doctor")[0],0)
        self.assertEqual(run("quota")[1]["google_ai_pro"]["status"],"not_configured")
        self.assertEqual(run("create","--id","FREE","--entry","dsh","--members","dsh,codex",
                             "--goal","校验说明书","--workspace",str(self.ws))[0],0)
        rc, work = run("dispatch","--mission","FREE","--by","dsh","--to","codex","--brief","复核")
        self.assertEqual(rc,0,work)
        self.assertEqual(run("review","--mission","FREE","--by","dsh","--decision","accept",
                             "--item",work["results"][0]["item_id"])[0],0)
        self.assertEqual(run("complete","--mission","FREE","--by","dsh")[0],0)
        self.assertEqual(set(touched),{"dsh","codex"})


    def test_all_twelve_directions_end_to_end_with_fake_adapters(self):
        from itertools import permutations
        agents = ("dsh", "gemini", "codex", "claude")
        for caller, worker in permutations(agents, 2):
            mid = f"PAIR-{caller}-{worker}"
            code, created = self._cli("create", "--id", mid, "--entry", caller, "--members", f"{caller},{worker}",
                                      "--workspace", str(self.ws), "--goal", "检查说明")
            self.assertEqual(code, 0, created)
            self.assertEqual(created["mission"]["controller"], caller)
            for outside in set(agents) - {caller, worker}:
                code, rejected = self._cli("dispatch", "--mission", mid, "--by", caller, "--to", outside,
                                           "--brief", "未授权", "--queue-only")
                self.assertEqual((code, rejected["error_code"]), (2,"MEMBER_NOT_ALLOWED"))
            code, sent = self._cli("dispatch", "--mission", mid, "--by", caller, "--to", worker, "--brief", "复核")
            self.assertEqual(code, 0, sent)
            got = sent["results"][0]
            self.assertEqual((got["executor"], got["verdict"]), (worker, REVIEW))
            review_work_item(self.db, mid, got["item_id"], caller, "accept")
            self.assertEqual(self._close(mid, caller)[1]["mission"]["state"], "COMPLETED")
            self.assertEqual(len(get_mission_status(self.db, mid)["items"]), 1)

    def test_usage_aux_ask_gather_handoff_and_rework_unknown(self):
        self._pair("AUX")
        source = {"ok": True, "meta":{"workspace":str(self.ws)}, "formatted_context":"临时资料"}
        with patch.object(mesh, "fetch_session_context", return_value=source), patch.object(mesh,"find_sessions",return_value=[]), \
             patch.object(mesh,"cleanup_ephemeral_session",return_value={"cleaned":True}):
            for cmd in [
                ("context","ask","--from","dsh","--to","gemini","--session","x","--question","复核"),
                ("gather","--by","dsh","--targets","gemini","--question","复核","--workspace",str(self.ws)),
                ("handoff","--from","dsh","--to","gemini","--execute"),
            ]:
                rc, reply = self._cli(*cmd,"--mission","AUX")
                self.assertEqual(rc,0,reply)
        self.assertEqual(self._close("AUX","gemini")[0],0)
        slot = mesh.summarize_usage(self.db)["gemini"]
        self.assertEqual(slot["total_tokens"], 495)
        self.assertEqual(slot["by_kind"], {"context_ask":1, "gather":1, "handoff":1})

    def test_approval_stale_and_cancelled_for_handoff(self):
        self._pair("CHANGE")
        _, item = create_work_item(self.db, "CHANGE", "dsh", "gemini", "旧队列")
        old = get_mission_status(self.db, "CHANGE")["mission"]
        transfer_controller(self.db, "CHANGE", "dsh", "gemini")
        with self.assertRaises(MeshError) as caught:
            with mesh.track_call(self.db, old, "consult", "gemini"):
                self.fail("旧计划不可启动")
        self.assertEqual(caught.exception.code,"CONCURRENT_MODIFICATION")
        st = get_mission_status(self.db,"CHANGE")
        self.assertEqual(st["completion"]["cancelled_count"],1)
        self.assertEqual(st["summary"]["accepted"],0)
        self.assertEqual(st["items"][0]["item_id"],item["item_id"])


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "__race__":
        _worker_race_entry(sys.argv[2:])
    else:
        unittest.main(verbosity=2)
