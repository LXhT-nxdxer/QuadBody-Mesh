"""去中心化多智能体协作内核统一 CLI 入口（纯本地程序，无常驻服务，通信 0 额外模型消耗）。

任何对等智能体（Gemini / DSH / Codex / 未来扩展成员）或人类控制台均可直接调用本入口：
- doctor   : 检查所有已注册适配器健康状态、禁用护栏与已知本地额度
- plan     : 根据目标、预设与额度状态输出自主分工计划（不调模型）
- create   : 创建任务单，锁定用户最高优先级的参与范围与初始主控
- dispatch : 派发单个或批量并行子任务（自动加锁、快照检查、防递归、回执准入）
- consult  : 智能体间独立点对点咨询（记入共享消息总线，带防环路保护）
- handoff  : 动态转移主控权（可选 --execute 直接拉起新主控接管执行）
- expand   : 在允许扩编任务中动态增加成员
- review   : 主控验收通过（accept）或打回返工（rework）
- status   : 查询任务状态、子任务回执、文件锁、消息记录与审计事件
- pause / resume / cancel / complete : 任务生命周期干预
- tree / console : 只读导出任务树、打开本机可视化控制台
- reconcile: 巡检或标记超时失联的 RUNNING 任务（绝不自动重发）
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import time
import uuid

from adapters import AdapterError, InvokeRequest, check_call_guard, create_adapter, stop_process_tree
from context_hub import cleanup_ephemeral_session, fetch_session_context, find_sessions
from mesh_store import (
    REVIEW,
    MeshError,
    admit_receipt,
    cancel_running_items,
    claim_work_item,
    confirm_upgrade_plan,
    create_mission,
    create_work_batch,
    expand_team,
    fail_work_item,
    filter_concurrent_peer_changes,
    get_mission_status,
    list_ephemeral_sessions,
    list_missions,
    mark_ephemeral_cleaned,
    reconcile_stale,
    record_consult,
    record_triage_assessment,
    register_ephemeral_session,
    review_work_item,
    set_mission_state,
    summarize_usage,
    transfer_controller,
    track_call,
    normalize_rel_path,
)
from policy import (
    build_brain_triage_prompt,
    build_local_heuristic_triage,
    normalize_and_format_triage_plan,
    parse_json_object_loose,
    read_local_dsh_quota,
    recommend_plan,
    resolve_confirmed_effective_config,
)
from resilience import run_self_heal

BASE_DIR = Path(__file__).resolve().parent


def init_config(args) -> tuple[int, dict]:
    """从随附模板初始化本机，已有配置原样保留，不运行安装器或客户端。"""
    dest = (args.config or BASE_DIR / "config.json").resolve()
    doc = json.loads((BASE_DIR / "config.example.json").read_text("utf-8-sig"))
    names = list(dict.fromkeys(a.strip().lower() for a in args.agents.split(",") if a.strip()))
    if not names or not set(names) <= doc["agents"].keys():
        raise MeshError("INVALID_MEMBERS", "请指定至少一个有效成员", {"available": list(doc["agents"])})
    if dest.exists():
        raise MeshError("CONFIG_EXISTS", "已有配置，已保留原文件")
    if not dest.parent.is_dir():
        raise MeshError("CONFIG_DIR_NOT_FOUND", "请先创建目标目录")
    for name, profile in doc["agents"].items():
        profile["enabled"] = name in names
    templates = [("presets.json", "presets.json")]
    if "dsh" in names:
        templates.append(("account.example.yml", "account.yml"))
    created = []
    for src, filename in templates:
        target = dest.with_name(filename)
        if not target.exists() and target != dest:
            with target.open("xb") as f:
                f.write((BASE_DIR / src).read_bytes())
            created.append(filename)
    with dest.open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return 0, {"ok": True, "enabled": names, "created": [*created, dest.name], "live_tested": False}


def load_runtime(config_path: Path | None = None, db_override: Path | None = None):
    cfg_file = (config_path or (BASE_DIR / "config.json")).resolve()
    cfg = json.loads(cfg_file.read_text("utf-8-sig"))
    presets_file = cfg_file.with_name("presets.json")
    presets = json.loads(presets_file.read_text("utf-8")) if presets_file.is_file() else {"presets": {}}
    if db_override:
        db_path = db_override.resolve()
    else:
        raw_db = cfg.get("db_path", "mesh.sqlite3")
        db_path = Path(raw_db) if Path(raw_db).is_absolute() else (cfg_file.parent / raw_db).resolve()
    return cfg, presets, db_path, cfg_file.parent


def _resolve_actor_identity(declared: str) -> str:
    """在子进程委派上下文内防身份伪造：优先校验 MESH_ACTIVE_ACTOR。"""
    actor = declared.strip().lower()
    active = os.environ.get("MESH_ACTIVE_ACTOR", "").strip().lower()
    if active and actor != active:
        raise MeshError("ACTOR_SPOOFING_BLOCKED", f"当前运行上下文绑定身份为 {active}，禁止冒充 {actor}")
    return actor


def _read_text_arg(inline: str | None, file_path: str | None, label: str) -> str:
    if file_path:
        return Path(file_path).read_text("utf-8-sig").strip()
    if inline is not None:
        return inline.strip()
    raise MeshError("MISSING_TEXT", f"必须提供 {label} 或对应文件参数")


def _extract_effort_from_model(model: str | None) -> str | None:
    if not model:
        return None
    low = model.strip().lower()
    for suffix in ("xhigh", "high", "medium", "low", "max", "none"):
        if low.endswith("-" + suffix):
            return suffix
    return None


def _enforce_effort_approval(
    cfg: dict,
    agent_name: str,
    model: str | None,
    effort: str | None,
    approved: bool = False,
) -> None:
    """硬护栏：修改默认思考强度前必须经用户审批（由 --effort-approved 显式确认）。"""
    policy_cfg = cfg.get("effort_policy", {})
    if not policy_cfg.get("require_user_approval_on_change", False):
        return
    agent_cfg = cfg.get("agents", {}).get(agent_name.strip().lower(), {})
    default_effort = (
        agent_cfg.get("default_effort")
        or _extract_effort_from_model(agent_cfg.get("default_model"))
        or "medium"
    ).strip().lower()
    requested_effort = (effort or _extract_effort_from_model(model) or default_effort).strip().lower()
    model_effort = _extract_effort_from_model(model)
    if agent_cfg.get("driver") == "agy" and effort and model_effort and model_effort != requested_effort:
        raise MeshError("MODEL_EFFORT_MISMATCH", "模型后缀与请求强度不一致")
    if requested_effort != default_effort and not approved:
        raise MeshError(
            "EFFORT_APPROVAL_REQUIRED",
            (
                f"智能体 {agent_name} 默认思考强度为 {default_effort}，拟调整为 {requested_effort}。"
                "按规则必须先向用户提交审批申请（写明：任务强度、拟换档位、理由），获用户批准后再附 --effort-approved 执行。"
            ),
            detail={
                "agent": agent_name,
                "default_effort": default_effort,
                "requested_effort": requested_effort,
                "required_application_fields": ["任务强度", "拟换档位", "理由"],
            },
        )


def _heavy_gate_settings(cfg: dict) -> tuple[bool, int]:
    g = cfg.get("heavy_collaboration_gate", {})
    return bool(g.get("enabled", True)), int(g.get("min_members", 3))


def _enforce_heavy_collab_gate(cfg: dict, mission: dict) -> None:
    """硬闸门：超过 2 个（≥3）智能体协同时，必须先经指定大脑初判；若任务较重须由入口智能体向用户提问确认后才放行。"""
    enabled, min_members = _heavy_gate_settings(cfg)
    if not enabled or len(mission.get("allowed_members", [])) < min_members:
        return
    gstate = mission.get("upgrade_gate_state") or "TRIAGE_REQUIRED"
    mid = mission["mission_id"]
    entry = mission["entry_agent"]
    brain = mission["controller"]
    if gstate in ("NOT_APPLICABLE", "TRIAGE_REQUIRED"):
        raise MeshError(
            "TRIAGE_REQUIRED",
            (
                f"当前任务 {mid} 参与协同智能体为 {mission['allowed_members']}（共 {len(mission['allowed_members'])} 个，≥{min_members}）。"
                f"按规则必须先由指定主控大脑（{brain}）执行初步轻重、分工与模型/思考强度判断："
                f"请先运行 `mesh.py triage --mission {mid} --by {entry}`。"
            ),
            detail={
                "mission_id": mid,
                "entry_agent": entry,
                "controller_brain": brain,
                "allowed_members": mission["allowed_members"],
                "upgrade_gate_state": "TRIAGE_REQUIRED",
                "next_command": f"mesh.py triage --mission {mid} --by {entry}",
            },
        )
    if gstate == "PENDING_USER_APPROVAL":
        plan = mission.get("upgrade_plan") or {}
        raise MeshError(
            "UPGRADE_APPROVAL_REQUIRED",
            (
                f"主控大脑（{brain}）初步判定任务 {mid} 较重并建议调整模型/思考强度。"
                f"请用户所在入口智能体【{entry}】先在当前聊天窗口向用户发出提问（见 detail.question_for_user），"
                f"获用户确认后再执行 `mesh.py confirm-plan --mission {mid} --by {entry} --decision <approve|keep-default|custom>` 解锁。"
            ),
            detail={
                "mission_id": mid,
                "ask_in_agent": entry,
                "controller_brain": brain,
                "upgrade_gate_state": gstate,
                "question_for_user": plan.get("question_for_user", ""),
                "proposed_members": plan.get("members", {}),
                "next_command": f"mesh.py confirm-plan --mission {mid} --by {entry} --decision approve",
            },
        )


def _resolve_member_execution_params(
    cfg: dict,
    mission: dict,
    target: str,
    cli_model: str | None,
    cli_effort: str | None,
    cli_approved: bool,
) -> tuple[str | None, str | None, str]:
    """统一校验 3+ 协同硬闸门、自动继承用户已拍板的成员模型/思考强度，并校验单次思考强度审批。"""
    _enforce_heavy_collab_gate(cfg, mission)
    eff_map = ((mission.get("upgrade_plan") or {}).get("effective_config")) or {}
    t_cfg = eff_map.get(target) if isinstance(eff_map.get(target), dict) else None

    use_model = cli_model or (t_cfg.get("model") if t_cfg else None)
    use_effort = cli_effort or _extract_effort_from_model(cli_model) or (t_cfg.get("effort") if t_cfg else None)
    if not cli_model and cli_effort and use_model and cfg["agents"][target].get("driver") == "agy":
        if _extract_effort_from_model(use_model):
            use_model = use_model.rsplit("-", 1)[0] + "-" + cli_effort
    role_desc = (t_cfg.get("role") if t_cfg else "") or mission.get("roles", {}).get(target, "")

    is_approved = bool(cli_approved)
    if not is_approved and t_cfg and t_cfg.get("approved"):
        approved_effort = str(t_cfg.get("effort") or "").strip().lower()
        req_effort = (
            cli_effort
            or _extract_effort_from_model(cli_model)
            or approved_effort
        ).strip().lower()
        if req_effort == approved_effort:
            is_approved = True

    _enforce_effort_approval(cfg, target, use_model, use_effort, approved=is_approved)
    return use_model, use_effort, role_desc


def _execute_item(
    db_path: Path,
    cfg: dict,
    cfg_dir: Path,
    mission: dict,
    item: dict,
    is_handoff: bool = False,
    adapter_factory=create_adapter,
) -> dict:
    """认领、执行、快照校验、回执准入/失败落库的完整单任务闭环。"""
    limits = cfg.get("limits", {})
    ok, epoch_or_reason, detail = claim_work_item(
        db_path,
        item["item_id"],
        pid=os.getpid(),
        lease_ttl_seconds=limits.get("lease_ttl_seconds", 300),
    )
    if not ok:
        return {
            "item_id": item["item_id"],
            "executor": item["executor"],
            "claimed": False,
            "reason": epoch_or_reason,
            "detail": detail,
        }

    epoch = int(epoch_or_reason)
    started_ns = time.time_ns()
    try:
        adapter = adapter_factory(item["executor"], cfg, cfg_dir)
        adapter.ensure_enabled()
        req = InvokeRequest(
            mission_id=mission["mission_id"],
            item_id=item["item_id"],
            caller=item["assigned_by"],
            target=item["executor"],
            mode=item["mode"],
            workspace=Path(mission["workspace"]),
            prompt=item["brief"],
            allow_paths=item["allow_paths"],
            model=item.get("model"),
            effort=item.get("effort"),
            timeout=limits.get("default_timeout", 180),
            is_handoff=is_handoff,
        )
        res = adapter.invoke(req)
    except Exception as ex:
        code = ex.code if hasattr(ex, "code") else type(ex).__name__
        fail_work_item(db_path, item["item_id"], epoch, f"{code}: {ex}")
        return {
            "item_id": item["item_id"],
            "executor": item["executor"],
            "claimed": True,
            "epoch": epoch,
            "verdict": "CHECK_REQUIRED",
            "error": str(ex),
        }

    # 排除同一工作区内并发兄弟 edit 任务在其各自合法授权路径下产生的改动（SHA-256 精确指纹比对）
    eff_changed, eff_outside = filter_concurrent_peer_changes(
        db_path=db_path,
        workspace=mission["workspace"],
        my_item_id=item["item_id"],
        started_ns=started_ns,
        changed_files=res.changed_files,
        outside_files=res.outside_files,
        observed_hashes=getattr(res, "changed_hashes", None),
    )

    if not res.ok:
        verdict = fail_work_item(
            db_path,
            item["item_id"],
            epoch,
            f"{res.error_code or 'EXECUTION_FAILED'}: {res.error_detail or ''}",
            changed_files=eff_changed,
            outside_files=eff_outside,
            job_id=res.job_id,
            elapsed=res.elapsed,
            usage=res.usage,
        )
        return {
            "item_id": item["item_id"],
            "executor": item["executor"],
            "claimed": True,
            "epoch": epoch,
            "verdict": verdict,
            "job_id": res.job_id,
            "elapsed": res.elapsed,
            "usage": res.usage,
            "changed_files": eff_changed,
            "outside_files": eff_outside,
            "error_code": res.error_code,
            "error_detail": res.error_detail,
        }

    receipt_payload = {
        "mission_id": mission["mission_id"],
        "item_id": item["item_id"],
        "round_no": item["round_no"],
        "epoch": epoch,
        "executor": item["executor"],
        "exit_code": res.exit_code,
        "status": "done",
        "evidence": res.answer,
        "changed_files": eff_changed,
        "outside_files": eff_outside,
    }
    own_hashes = {k: v for k, v in (getattr(res, "changed_hashes", None) or {}).items() if k in eff_changed}
    verdict = admit_receipt(
        db_path,
        item["item_id"],
        epoch,
        json.dumps(receipt_payload, ensure_ascii=False),
        changed_files=eff_changed,
        outside_files=eff_outside,
        changed_hashes=own_hashes,
        job_id=res.job_id,
        elapsed=res.elapsed,
        usage=res.usage,
    )
    if verdict not in (REVIEW, "OUTSIDE_FILES_CHANGED", "CONTROLLER_CHANGED", "MISSION_CANCELLED"):
        fail_work_item(
            db_path,
            item["item_id"],
            epoch,
            f"ADMIT_REJECTED:{verdict}",
            changed_files=eff_changed,
            outside_files=eff_outside,
            job_id=res.job_id,
            elapsed=res.elapsed,
            usage=res.usage,
        )
    return {
        "item_id": item["item_id"],
        "executor": item["executor"],
        "claimed": True,
        "epoch": epoch,
        "verdict": verdict,
        "job_id": res.job_id,
        "elapsed": res.elapsed,
        "usage": res.usage,
        "changed_files": eff_changed,
        "outside_files": eff_outside,
        "answer": res.answer,
        "session_id": res.session_id,
    }


def cmd_doctor(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    agents_report = {}
    for name, settings in cfg.get("agents", {}).items():
        if not settings.get("enabled"):
            agents_report[name] = {"enabled": False, "ready": False, "skipped": True}
            continue
        ad = adapter_factory(name, cfg, cfg_dir)
        info = ad.health()
        if args.check_quota and name == "gemini" and hasattr(ad, "check_quota"):
            info["quota"] = ad.check_quota()
        agents_report[name] = info
    return 0, {
        "db_path": str(db_path),
        "limits": cfg.get("limits", {}),
        "presets": list(presets.get("presets", {}).keys()),
        "agents": agents_report,
        "local_dsh_quota": read_local_dsh_quota(cfg),
    }


def cmd_plan(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    goal = _read_text_arg(args.goal, args.goal_file, "--goal")
    members = [m.strip() for m in args.members.split(",") if m.strip()] if args.members else None
    plan = recommend_plan(
        goal=goal,
        entry_agent=args.entry,
        config=cfg,
        presets_doc=presets,
        requested_members=members,
        requested_controller=args.controller,
        preset_name=args.preset,
        allow_expand=args.allow_expand,
    )
    return 0, plan


def cmd_create(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    goal = _read_text_arg(args.goal, args.goal_file, "--goal")
    entry = _resolve_actor_identity(args.entry)
    req_members = [m.strip().lower() for m in args.members.split(",") if m.strip()] if args.members else None
    plan = recommend_plan(
        goal=goal,
        entry_agent=entry,
        config=cfg,
        presets_doc=presets,
        requested_members=req_members,
        requested_controller=args.controller,
        preset_name=args.preset,
        allow_expand=args.allow_expand,
    )
    roles = dict(plan["roles"])
    if args.roles:
        custom_roles = json.loads(args.roles)
        if not isinstance(custom_roles, dict):
            raise MeshError("INVALID_ROLES", "--roles 必须是 JSON 对象")
        roles.update({k.strip().lower(): str(v) for k, v in custom_roles.items()})
    members = req_members if req_members else plan["allowed_members"]
    controller = (args.controller or plan["controller"]).strip().lower()
    gate_enabled, gate_min = _heavy_gate_settings(cfg)
    state_flag, mission = create_mission(
        db_path=db_path,
        mission_id=args.id,
        goal=goal,
        workspace=args.workspace,
        entry_agent=entry,
        allowed_members=members,
        controller=controller,
        title=args.title,
        preset=plan["preset"],
        allow_expand=args.allow_expand,
        roles=roles,
        heavy_gate_min_members=gate_min,
        heavy_gate_enabled=gate_enabled,
    )
    out: dict = {"status": state_flag, "mission": mission, "plan_warnings": plan["warnings"]}
    if mission.get("upgrade_gate_state") == "TRIAGE_REQUIRED":
        if getattr(args, "auto_triage", False):
            _, triage_res = _execute_triage(
                mission=mission,
                by_actor=entry,
                cfg=cfg,
                db_path=db_path,
                cfg_dir=cfg_dir,
                plan_json_raw=None,
                use_heuristic=False,
                adapter_factory=adapter_factory,
            )
            out["triage"] = triage_res
            out["mission"] = get_mission_status(db_path, mission["mission_id"])["mission"]
        else:
            out["heavy_collab_gate"] = {
                "triggered": True,
                "member_count": len(mission["allowed_members"]),
                "upgrade_gate_state": mission["upgrade_gate_state"],
                "entry_agent": entry,
                "brain_controller": controller,
                "next_action": (
                    f"检测到 {len(mission['allowed_members'])} 个智能体协同（≥{gate_min}），"
                    f"请先执行 `mesh.py triage --mission {mission['mission_id']} --by {entry}` 由指定大脑（{controller}）完成初步评估；"
                    f"若判定较重，须由入口智能体【{entry}】在当前对话向用户提问确认后再派单。"
                ),
            }
    return 0, out


def _execute_triage(
    mission: dict,
    by_actor: str,
    cfg: dict,
    db_path: Path,
    cfg_dir: Path,
    plan_json_raw: str | None = None,
    use_heuristic: bool = False,
    adapter_factory=create_adapter,
) -> tuple[int, dict]:
    """执行 3+ 智能体任务的大脑初判：支持直传当前大脑 JSON、本地启发式或自动无痕调用指定大脑模型。"""
    mid = mission["mission_id"]
    entry = mission["entry_agent"]
    brain = mission["controller"]
    if by_actor not in ("user", entry, brain):
        raise MeshError(
            "TRIAGE_FORBIDDEN",
            f"仅入口智能体（{entry}）、指定主控大脑（{brain}）或 user 可触发初判，拒绝 {by_actor}",
        )

    if mission["state"] != "ACTIVE":
        raise MeshError("MISSION_NOT_ACTIVE", "任务已关闭或暂停")
    brain_call_meta = None
    if plan_json_raw:
        if by_actor not in ("user", brain):
            raise MeshError(
                "NOT_BRAIN_CONTROLLER",
                f"本任务指定的主控大脑为 {brain}，入口 {by_actor} 不能替代大脑直接写入初判方案；请省略 --plan-json/--plan-file 由内核调用大脑 {brain} 初判。",
            )
        raw_plan = parse_json_object_loose(plan_json_raw)
        triage_source = "self_brain_json"
    elif use_heuristic:
        raw_plan = build_local_heuristic_triage(mission, cfg)
        triage_source = "local_heuristic"
    else:
        ad = adapter_factory(brain, cfg, cfg_dir)
        ad.ensure_enabled()
        caller_tag = "console" if by_actor == brain else by_actor
        check_call_guard(caller_tag, brain, max_call_depth=cfg.get("limits", {}).get("max_call_depth", 2), is_handoff=False)
        prompt = build_brain_triage_prompt(mission, cfg)
        req = InvokeRequest(
            mission_id=mid,
            item_id="triage-" + uuid.uuid4().hex[:8],
            caller=caller_tag,
            target=brain,
            mode="read-only",
            workspace=Path(mission["workspace"]),
            prompt=prompt,
            timeout=cfg.get("limits", {}).get("default_timeout", 180),
            is_handoff=False,
        )
        with track_call(db_path, mission, "triage", brain) as call:
            res = ad.invoke(req)
            call["result"] = res
            cleanup_info = cleanup_ephemeral_session(cfg, brain, res.session_id)
            brain_call_meta = {
                "brain": brain,
                "job_id": res.job_id,
                "elapsed": res.elapsed,
                "usage": res.usage,
                "ephemeral_cleanup": cleanup_info,
            }
            if not res.ok or res.outside_files:
                return 3, {
                    "ok": False,
                    "mission_id": mid,
                    "brain_controller": brain,
                    "error_code": "OUTSIDE_FILES_CHANGED" if res.outside_files else (res.error_code or "BRAIN_TRIAGE_FAILED"),
                    "error_detail": res.error_detail,
                    "outside_files": res.outside_files,
                    "brain_call": brain_call_meta,
                }
            raw_plan = parse_json_object_loose(res.answer)
            triage_source = "brain_llm"

    payload, needs_approval, proposed_roles = normalize_and_format_triage_plan(
        mission, raw_plan, cfg, assessed_by=brain
    )
    payload["triage_source"] = triage_source
    updated = record_triage_assessment(
        db_path=db_path,
        mission_id=mid,
        assessed_by=brain,
        plan_payload=payload,
        needs_user_approval=needs_approval,
        proposed_roles=proposed_roles,
        expected_version=mission["version"],
    )
    return 0, {
        "ok": True,
        "mission_id": mid,
        "triage_source": triage_source,
        "entry_agent": entry,
        "brain_controller": brain,
        "upgrade_gate_state": updated["upgrade_gate_state"],
        "needs_user_approval": needs_approval,
        "ask_in_agent": entry if needs_approval else None,
        "question_for_user": payload.get("question_for_user", ""),
        "assessment": payload,
        "brain_call": brain_call_meta,
    }


def cmd_triage(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    by_actor = _resolve_actor_identity(args.by)
    snap = get_mission_status(db_path, args.mission)
    mission = snap["mission"]
    plan_raw = None
    if args.plan_file:
        plan_raw = Path(args.plan_file).read_text("utf-8-sig").strip()
    elif args.plan_json:
        plan_raw = args.plan_json.strip()
    return _execute_triage(
        mission=mission,
        by_actor=by_actor,
        cfg=cfg,
        db_path=db_path,
        cfg_dir=cfg_dir,
        plan_json_raw=plan_raw,
        use_heuristic=bool(args.heuristic),
        adapter_factory=adapter_factory,
    )


def cmd_confirm_plan(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    by_actor = _resolve_actor_identity(args.by)
    snap = get_mission_status(db_path, args.mission)
    mission = snap["mission"]
    overrides = None
    if args.overrides_file:
        overrides = json.loads(Path(args.overrides_file).read_text("utf-8-sig"))
    elif args.overrides:
        overrides = json.loads(args.overrides)
    if overrides is not None and not isinstance(overrides, dict):
        raise MeshError("INVALID_OVERRIDES", "--overrides 必须是按智能体名索引的 JSON 对象")
    effective_cfg, roles = resolve_confirmed_effective_config(
        mission, cfg, args.decision, overrides=overrides
    )
    updated = confirm_upgrade_plan(
        db_path=db_path,
        mission_id=args.mission,
        by_agent=by_actor,
        decision=args.decision,
        effective_config=effective_cfg,
        updated_roles=roles,
        expected_version=mission["version"],
        note=args.note or "",
    )
    return 0, {
        "ok": True,
        "mission_id": args.mission,
        "confirmed_by": by_actor,
        "decision": args.decision,
        "upgrade_gate_state": updated["upgrade_gate_state"],
        "effective_config": effective_cfg,
        "mission": updated,
    }


def cmd_dispatch(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    by_actor = _resolve_actor_identity(args.by)
    snapshot = get_mission_status(db_path, args.mission)
    mission = snapshot["mission"]
    _enforce_heavy_collab_gate(cfg, mission)
    limits = cfg.get("limits", {})
    max_depth = limits.get("max_call_depth", 2)

    specs: list[dict] = []
    if args.batch_file:
        batch = json.loads(Path(args.batch_file).read_text("utf-8-sig"))
        if not isinstance(batch, list) or not batch:
            raise MeshError("INVALID_BATCH", "--batch-file 必须是非空 JSON 数组")
        specs = batch
    elif args.item_id:
        # 执行已有 QUEUED 子任务（例如返工生成的子任务）
        existing = [x for x in snapshot["items"] if x["item_id"] == args.item_id]
        if not existing:
            raise MeshError("ITEM_NOT_FOUND", f"找不到子任务 {args.item_id}")
        item = existing[0]
        if mission["controller"] != by_actor:
            raise MeshError("NOT_CONTROLLER", f"当前主控为 {mission['controller']}，{by_actor} 无权触发执行")
        res = _execute_item(db_path, cfg, cfg_dir, mission, item, adapter_factory=adapter_factory)
        code = 0 if res.get("verdict") == REVIEW else 3
        return code, {"mission_id": args.mission, "results": [res]}
    else:
        if not args.to:
            raise MeshError("MISSING_TARGET", "请指定 --to、--item-id 或 --batch-file")
        brief = _read_text_arg(args.brief, args.brief_file, "--brief")
        specs = [
            {
                "executor": args.to,
                "mode": args.mode,
                "brief": brief,
                "allow_paths": args.allow or [],
                "round_no": args.round,
                "model": args.model,
                "effort": args.effort,
                "role_desc": args.role or "",
                "depends_on": args.depends_on or [],
            }
        ]

    orders = []
    for sp in specs:
        if not isinstance(sp, dict) or not isinstance(sp.get("executor"), str) or not isinstance(sp.get("brief"), str):
            raise MeshError("INVALID_BATCH", "每个子任务都需提供 executor、brief 字符串")
        for field in ("allow_paths", "depends_on"):
            values = sp.get(field) or []
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise MeshError("INVALID_BATCH", f"{field} 必须是字符串数组")
        if any(sp.get(f) is not None and not isinstance(sp[f], str) for f in ("effort", "model", "mode")):
            raise MeshError("INVALID_BATCH", "effort、model 和 mode 必须是字符串")
        target = sp["executor"].strip().lower()
        # 派单前提前核验启用护栏、3+ 协同硬闸门、自动套用已确认模型/强度、思考强度审批护栏与防环路
        ad = adapter_factory(target, cfg, cfg_dir)
        ad.ensure_enabled()
        use_model, use_effort, approved_role = _resolve_member_execution_params(
            cfg,
            mission,
            target,
            sp.get("model"),
            sp.get("effort"),
            sp.get("effort_approved") is True or args.effort_approved,
        )
        injected = check_call_guard(by_actor, target, max_call_depth=max_depth, is_handoff=False)
        chain = [c for c in injected["MESH_CALL_CHAIN"].split(",") if c]
        orders.append(dict(
            mission_id=args.mission,
            assigned_by=by_actor,
            executor=target,
            brief=sp["brief"],
            mode=sp.get("mode", "read-only"),
            allow_paths=sp.get("allow_paths") or [],
            round_no=sp.get("round_no"),
            role_desc=sp.get("role_desc") or approved_role,
            model=use_model,
            effort=use_effort,
            depends_on=sp.get("depends_on") or [],
            call_chain=chain,
            max_call_depth=max_depth,
        ))
    created_items = create_work_batch(db_path, orders, mission["version"])

    if args.queue_only:
        return 0, {"mission_id": args.mission, "queued": created_items}

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(4, max(1, len(created_items)))) as pool:
        futs = [pool.submit(_execute_item, db_path, cfg, cfg_dir, mission, it, False, adapter_factory) for it in created_items]
        for fut in futs:
            results.append(fut.result())

    all_ready = all(r.get("verdict") == REVIEW for r in results)
    return (0 if all_ready else 3), {"mission_id": args.mission, "all_ready_for_review": all_ready, "results": results}


def cmd_consult(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    sender = _resolve_actor_identity(args.sender)
    target = args.to.strip().lower()
    question = _read_text_arg(args.question, args.question_file, "--question")
    snap = get_mission_status(db_path, args.mission)
    mission = snap["mission"]
    if mission["state"] != "ACTIVE":
        raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {mission['state']}，禁止咨询")
    if sender not in mission["allowed_members"] or target not in mission["allowed_members"]:
        raise MeshError("MEMBER_NOT_ALLOWED", f"咨询双方（{sender} -> {target}）必须在允许成员 {mission['allowed_members']} 内")

    ad = adapter_factory(target, cfg, cfg_dir)
    ad.ensure_enabled()
    use_model, use_effort, _ = _resolve_member_execution_params(
        cfg, mission, target, args.model, args.effort, bool(args.effort_approved)
    )
    # 先校验环路与深度
    check_call_guard(sender, target, max_call_depth=cfg.get("limits", {}).get("max_call_depth", 2), is_handoff=False)

    req = InvokeRequest(
        mission_id=args.mission,
        item_id="consult-" + uuid.uuid4().hex[:8],
        caller=sender,
        target=target,
        mode="read-only",
        workspace=Path(mission["workspace"]),
        prompt=f"【对等咨询】来自 {sender} 的咨询问题（只读答复，勿改文件）：\n{question}",
        model=use_model,
        effort=use_effort,
        timeout=cfg.get("limits", {}).get("default_timeout", 180),
        is_handoff=False,
    )
    with track_call(db_path, mission, "consult", target) as call:
        res = ad.invoke(req)
        call["result"] = res
        # 咨询默认无痕销毁新开临时会话，避免在目标客户端留下杂乱记录
        cleanup_info = None
        if not getattr(args, "keep_session", False):
            cleanup_info = cleanup_ephemeral_session(cfg, target, res.session_id)
        if not res.ok or res.outside_files:
            return 3, {
                "ok": False,
                "mission_id": args.mission,
                "from": sender,
                "to": target,
                "error_code": "OUTSIDE_FILES_CHANGED" if res.outside_files else res.error_code,
                "error_detail": res.error_detail,
                "outside_files": res.outside_files,
                "ephemeral_cleanup": cleanup_info,
            }
        rec = record_consult(
            db_path,
            args.mission,
            sender,
            target,
            question,
            answer=res.answer,
            meta={"mesh_call_id": call["call_id"], "job_id": res.job_id, "elapsed": res.elapsed, "usage": res.usage, "ephemeral_cleaned": bool(cleanup_info and cleanup_info.get("cleaned"))},
        )
    return 0, {
        "ok": True,
        "mission_id": args.mission,
        "from": sender,
        "to": target,
        "answer": res.answer,
        "job_id": res.job_id,
        "elapsed": res.elapsed,
        "usage": res.usage,
        "ephemeral_cleanup": cleanup_info,
        **rec,
    }


def cmd_handoff(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    sender = _resolve_actor_identity(args.sender)
    target = args.to.strip().lower()
    # 校验目标启用状态；若附带 --execute，提前在转移主控前校验 3+ 协同硬闸门与思考强度审批
    ad = adapter_factory(target, cfg, cfg_dir)
    ad.ensure_enabled()
    use_model = args.model
    use_effort = args.effort
    if args.execute:
        pre_mission = get_mission_status(db_path, args.mission)["mission"]
        if args.mode == "edit":
            if pre_mission["preset"] == "review_only":
                raise MeshError("READ_ONLY_PRESET", "只读预设禁止移交编辑任务")
            if not args.allow:
                raise MeshError("ALLOW_PATHS_REQUIRED", "移交编辑任务也需要指定 --allow")
            args.allow = [normalize_rel_path(p) for p in args.allow]
        use_model, use_effort, _ = _resolve_member_execution_params(
            cfg, pre_mission, target, args.model, args.effort, bool(args.effort_approved)
        )
    mission = transfer_controller(db_path, args.mission, sender, target, reason=args.reason or "")
    out: dict = {"mission": mission, "executed": False}
    if args.execute:
        prompt = _read_text_arg(args.prompt, args.prompt_file, "--prompt") if (args.prompt or args.prompt_file) else (
            f"你已从 {sender} 接管任务 {mission['mission_id']} 的主控权。\n"
            f"原始目标：{mission['goal']}\n移交说明：{args.reason or '请主导本任务并按需协调允许成员完成'}\n"
            f"允许成员：{mission['allowed_members']}。"
        )
        req = InvokeRequest(
            mission_id=mission["mission_id"],
            item_id="handoff-" + uuid.uuid4().hex[:8],
            caller=sender,
            target=target,
            mode=args.mode,
            workspace=Path(mission["workspace"]),
            prompt=prompt,
            allow_paths=args.allow or [],
            model=use_model,
            effort=use_effort,
            timeout=cfg.get("limits", {}).get("default_timeout", 180),
            is_handoff=True,
        )
        with track_call(db_path, mission, "handoff", target) as call:
            res = ad.invoke(req)
            call["result"] = res
        out["executed"] = True
        out["result"] = {
            "ok": res.ok and not res.outside_files,
            "answer": res.answer,
            "job_id": res.job_id,
            "elapsed": res.elapsed,
            "usage": res.usage,
            "changed_files": res.changed_files,
            "outside_files": res.outside_files,
            "error_code": res.error_code,
            "error_detail": res.error_detail,
        }
        return (0 if out["result"]["ok"] else 3), out
    return 0, out


def cmd_expand(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    by_actor = _resolve_actor_identity(args.by)
    enabled = {name for name, c in cfg.get("agents", {}).items() if c.get("enabled")}
    gate_enabled, gate_min = _heavy_gate_settings(cfg)
    mission = expand_team(
        db_path,
        args.mission,
        by_actor,
        args.add,
        role_desc=args.role or "",
        reason=args.reason or "",
        enabled_members=enabled,
        heavy_gate_min_members=gate_min,
        heavy_gate_enabled=gate_enabled,
    )
    out: dict = {"mission": mission}
    if mission.get("upgrade_gate_state") == "TRIAGE_REQUIRED":
        out["heavy_collab_gate"] = {
            "triggered": True,
            "member_count": len(mission["allowed_members"]),
            "upgrade_gate_state": "TRIAGE_REQUIRED",
            "entry_agent": mission["entry_agent"],
            "brain_controller": mission["controller"],
            "next_action": f"扩编后协同成员达 {len(mission['allowed_members'])} 个（≥{gate_min}），请先执行 `mesh.py triage --mission {mission['mission_id']} --by {mission['entry_agent']}` 完成评估。",
        }
    return 0, out


def cmd_quota(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    """统一读取多源真实订阅额度、DSH 本地账本余额与本内核 SQLite 累计真实 Token（0 对话消耗）。"""
    agy_quota = {"ok": False, "skipped": True}
    agy_member = next((name for name, agent in cfg.get("agents", {}).items()
                       if agent.get("enabled") and agent.get("driver") == "agy"), None)
    if not args.offline and agy_member:
        try:
            gem = adapter_factory(agy_member, cfg, cfg_dir)
            if hasattr(gem, "check_quota"):
                agy_quota = gem.check_quota()
        except Exception as ex:
            agy_quota = {"ok": False, "error": str(ex)}

    parsed_groups = {}
    if agy_quota.get("ok") and isinstance(agy_quota.get("data"), dict):
        obj = agy_quota["data"]
        for key in ("command", "data"):
            if isinstance(obj.get(key), dict):
                obj = obj[key]
        groups = obj.get("groups")
        for g in groups if isinstance(groups, list) else []:
            if not isinstance(g, dict) or not g.get("name"):
                continue
            buckets = {}
            raw = g.get("buckets")
            for b in raw if isinstance(raw, list) else []:
                if not isinstance(b, dict):
                    continue
                win = b.get("window") or b.get("id")
                if not isinstance(win, str) or not win:
                    continue
                frac = b.get("remaining_fraction")
                buckets[win] = {
                    "remaining_pct": round(frac * 100, 2) if type(frac) in (int, float) and 0 <= frac <= 1 else None,
                    "reset_time": b.get("reset_time"),
                    "description": b.get("description"),
                }
            if buckets:
                parsed_groups[str(g["name"])] = {"description": g.get("description"), "buckets": buckets}

    return 0, {
        "ok": True,
        "google_ai_pro": {
            "ok": bool(agy_quota.get("ok") and parsed_groups),
            "status": ("offline" if args.offline else "not_configured" if not agy_member else
                       "available" if parsed_groups else "unavailable"),
            "error": agy_quota.get("error"),
            "groups": parsed_groups,
        },
        "dsh_local": read_local_dsh_quota(cfg),
        "mesh_db_usage": summarize_usage(db_path),
        "usage_scope": "仅统计内核已记录的执行；缺少回执用量显示 null，部分覆盖不等于完整账单",
        "agent_guards": {
            name: {
                "enabled": bool(c.get("enabled", False)),
                "disabled_reason": c.get("disabled_reason"),
                "default_model": c.get("default_model"),
                "default_effort": c.get("default_effort"),
            }
            for name, c in cfg.get("agents", {}).items()
        },
    }


def cmd_review(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    by_actor = _resolve_actor_identity(args.by)
    rework_brief = Path(args.rework_brief_file).read_text("utf-8-sig").strip() if args.rework_brief_file else args.rework_brief
    if args.decision == "rework" and args.run:
        _enforce_heavy_collab_gate(cfg, get_mission_status(db_path, args.mission)["mission"])
    res = review_work_item(
        db_path=db_path,
        mission_id=args.mission,
        item_id=args.item,
        by_agent=by_actor,
        decision=args.decision,
        note=args.note or "",
        rework_brief=rework_brief,
        max_rework=cfg.get("limits", {}).get("max_rework", 2),
    )
    if args.decision == "rework" and args.run:
        snap = get_mission_status(db_path, args.mission)
        exec_res = _execute_item(db_path, cfg, cfg_dir, snap["mission"], res["new_item"], adapter_factory=adapter_factory)
        res["execution"] = exec_res
        return (0 if exec_res.get("verdict") == REVIEW else 3), res
    return 0, res


def cmd_status(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    if not args.mission:
        return 0, {"missions": list_missions(db_path)}
    return 0, get_mission_status(db_path, args.mission, include_messages=args.messages, include_events=args.events)


def _kill_pid_best_effort(pid: int | None) -> bool:
    if not pid or pid == os.getpid():
        return False
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        try:
            import subprocess
            proc = subprocess.run([str(taskkill), "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=5, check=False)
            return proc.returncode == 0
        except Exception:
            return False
    try:
        os.kill(pid, 15)
        return True
    except OSError:
        return False


def _cleanup_mission_ephemeral(db_path: Path, cfg: dict, mission_id: str | None = None) -> list[dict]:
    """销毁指定任务（或全部活跃托管项）登记的无痕临时会话记录。"""
    rows = list_ephemeral_sessions(db_path, mission_id=mission_id, only_active=True)
    report: list[dict] = []
    for r in rows:
        info = cleanup_ephemeral_session(cfg, r["agent"], r["session_id"])
        if info.get("cleaned"):
            mark_ephemeral_cleaned(db_path, r["id"], detail=info)
        report.append({"record_id": r["id"], "mission_id": r["mission_id"], **info})
    return report


def cmd_state_change(new_state: str):
    def _handler(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
        by_actor = _resolve_actor_identity(args.by)
        killed = []
        if new_state == "CANCELLED" and getattr(args, "kill_running", False):
            running = cancel_running_items(db_path, args.mission, by_actor, reason=args.reason or "CANCELLED_WITH_KILL")
            for r in running:
                killed.append({"item_id": r["item_id"], "pid": r["pid"], "terminated": _kill_pid_best_effort(r["pid"])})
        m = set_mission_state(db_path, args.mission, by_actor, new_state, reason=args.reason or "")
        out: dict = {"mission": m}
        if killed:
            out["cancelled_running"] = killed
        # 项目完成或取消时自动无痕销毁该任务登记的所有临时引用会话
        if new_state in ("COMPLETED", "CANCELLED"):
            cleaned = _cleanup_mission_ephemeral(db_path, cfg, mission_id=args.mission)
            if cleaned:
                out["cleaned_ephemeral_sessions"] = cleaned
        return 0, out

    return _handler


def cmd_context(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    """跨智能体历史对话检索（find）、只读提取上下文（fetch）、无痕新开引用追问（ask）。"""
    action = args.context_action
    if action == "find":
        hits = find_sessions(
            cfg,
            query=args.query or "",
            agent=args.agent,
            workspace=args.workspace or "",
            limit=args.limit,
            include_internal=bool(getattr(args, "include_internal", False)),
        )
        return 0, {"ok": True, "agent": args.agent, "query": args.query or "", "count": len(hits), "sessions": hits}

    if action == "fetch":
        sid = args.session
        ag = args.agent.strip().lower()
        if not sid:
            if not args.query:
                raise MeshError("MISSING_SESSION_OR_QUERY", "请指定 --session 或 --query")
            hits = find_sessions(cfg, query=args.query, agent=ag, workspace=args.workspace or "", limit=1)
            if not hits:
                return 2, {"ok": False, "error_code": "SESSION_NOT_FOUND", "error": f"未在 {ag} 中找到匹配「{args.query}」的历史对话"}
            sid = hits[0]["session_id"]
            ag = hits[0]["agent"]
        data = fetch_session_context(cfg, ag, sid, max_turns=args.max_turns, max_chars=args.max_chars)
        return (0 if data["ok"] else 2), data

    if action == "ask":
        sender = _resolve_actor_identity(args.sender)
        target = args.to.strip().lower()
        source_agent = (args.source_agent or target).strip().lower()
        question = _read_text_arg(args.question, args.question_file, "--question")

        # 若绑定了任务单，提前核验任务状态、成员白名单与 3+ 协同硬闸门；再校验目标适配器、思考强度审批与防环路
        if source_agent not in cfg.get("agents", {}) or not cfg["agents"][source_agent].get("enabled"):
            raise MeshError("SOURCE_DISABLED", "请明确使用已启用的历史来源")
        use_model = args.model
        use_effort = args.effort
        ad = adapter_factory(target, cfg, cfg_dir)
        ad.ensure_enabled()
        if args.mission:
            snap = get_mission_status(db_path, args.mission)
            m = snap["mission"]
            if m["state"] != "ACTIVE":
                raise MeshError("MISSION_NOT_ACTIVE", f"任务 {args.mission} 状态为 {m['state']}，禁止绑定无痕追问")
            if any(agent not in m["allowed_members"] for agent in (sender, target, source_agent)):
                raise MeshError(
                    "MEMBER_NOT_ALLOWED",
                    f"来源 {source_agent} 和追问双方（{sender} -> {target}）必须在任务 {args.mission} 允许成员 {m['allowed_members']} 内",
                )
            use_model, use_effort, _ = _resolve_member_execution_params(
                cfg, m, target, args.model, args.effort, bool(args.effort_approved)
            )
        else:
            _enforce_effort_approval(cfg, target, use_model, use_effort, approved=bool(args.effort_approved))
        check_call_guard(sender, target, max_call_depth=cfg.get("limits", {}).get("max_call_depth", 2), is_handoff=False)

        # 1. 只读检索并提取原对话上下文（绝不触碰原对话）
        sid = args.session
        if not sid:
            if not args.query:
                raise MeshError("MISSING_SESSION_OR_QUERY", "context ask 必须指定 --session 或 --query")
            hits = find_sessions(cfg, query=args.query, agent=source_agent, workspace=args.workspace or "", limit=1)
            if not hits:
                return 2, {"ok": False, "error_code": "SESSION_NOT_FOUND", "error": f"未在 {source_agent} 中找到匹配「{args.query}」的历史对话"}
            sid = hits[0]["session_id"]
            source_agent = hits[0]["agent"]

        ctx_data = fetch_session_context(cfg, source_agent, sid, max_turns=args.max_turns, max_chars=args.max_chars)
        if not ctx_data["ok"]:
            return 2, {"ok": False, "error_code": "CONTEXT_EMPTY", "error": f"无法从 {source_agent}/{sid} 提取有效上下文"}

        ws_path = Path(args.workspace or ctx_data["meta"].get("workspace") or os.getcwd())
        if not ws_path.is_dir():
            ws_path = Path(os.getcwd())

        # 3. 新开一个临时对话，把原对话上下文引用进去提问（不在原对话提问！）
        combined_prompt = (
            f"【无痕跨对话情报采集 · 发起方：{sender}】\n"
            "以下是从历史对话中只读引用的任务上下文（原对话本身未被修改；请仅基于此背景与只读观察回答问题，不要修改任何文件）：\n\n"
            f"{ctx_data['formatted_context']}\n\n"
            f"【请结合上述引用上下文回答】\n{question}"
        )
        mission_tag = args.mission or ("CTX-" + uuid.uuid4().hex[:8])
        req = InvokeRequest(
            mission_id=mission_tag,
            item_id="ctxask-" + uuid.uuid4().hex[:8],
            caller=sender,
            target=target,
            mode="read-only",
            workspace=ws_path,
            prompt=combined_prompt,
            model=use_model,
            effort=use_effort,
            timeout=cfg.get("limits", {}).get("default_timeout", 180),
            is_handoff=False,
        )
        with track_call(db_path, m if args.mission else None, "context_ask", target) as call:
            res = ad.invoke(req)
            call["result"] = res

            # 4. 无痕清理：默认即问即焚；若开启 --keep-until-complete 则登记到任务表待项目完成时自动销毁
            cleanup_info = None
            registered_ephemeral_id = None
            if args.keep_until_complete and args.mission:
                if res.session_id and target != "codex":
                    registered_ephemeral_id = register_ephemeral_session(
                        db_path, args.mission, target, res.session_id, source_agent=source_agent, source_session_id=sid
                    )
                elif target == "codex":
                    cleanup_info = cleanup_ephemeral_session(cfg, target, res.session_id)
            else:
                cleanup_info = cleanup_ephemeral_session(cfg, target, res.session_id)

            if args.mission:
                try:
                    record_consult(
                        db_path,
                        args.mission,
                        sender,
                        target,
                        f"[引用 {source_agent}/{sid}] {question}",
                        answer=res.answer if res.ok else f"ERROR: {res.error_detail}",
                        meta={"mesh_call_id": call["call_id"],
                            "source_agent": source_agent,
                            "source_session_id": sid,
                            "job_id": res.job_id,
                            "elapsed": res.elapsed,
                            "usage": res.usage,
                            "ephemeral_cleaned": bool(cleanup_info and cleanup_info.get("cleaned")),
                        },
                    )
                except MeshError:
                    pass

        return (0 if (res.ok and not res.outside_files) else 3), {
            "ok": res.ok and not res.outside_files,
            "from": sender,
            "to": target,
            "referenced_session": ctx_data["meta"],
            "original_session_untouched": True,
            "answer": res.answer,
            "job_id": res.job_id,
            "elapsed": res.elapsed,
            "usage": res.usage,
            "outside_files": res.outside_files,
            "error_code": "OUTSIDE_FILES_CHANGED" if res.outside_files else res.error_code,
            "error_detail": res.error_detail,
            "ephemeral_mode": "managed_until_mission_complete" if (args.keep_until_complete and args.mission) else "immediate_delete",
            "ephemeral_record_id": registered_ephemeral_id,
            "ephemeral_cleanup": cleanup_info,
        }

    raise MeshError("UNKNOWN_CONTEXT_ACTION", f"未知 context 子命令：{action}")


def cmd_gather(args, cfg, presets, db_path, cfg_dir, adapter_factory=create_adapter) -> tuple[int, dict]:
    """一键多体并发对话收集任务情报（先本地0消耗查各目标历史上下文，再新开无痕临时会话并发提问，用完即焚）。"""
    by_actor = _resolve_actor_identity(args.by)
    targets = list(dict.fromkeys(t.strip().lower() for t in args.targets.split(",") if t.strip() and t.strip().lower() != by_actor))
    if not targets:
        raise MeshError("EMPTY_TARGETS", "请通过 --targets 指定至少一个其他目标智能体（逗号分隔）")
    question = _read_text_arg(args.question, args.question_file, "--question")
    topic = (args.topic or question[:80]).strip()
    ws_path = Path(args.workspace).resolve()
    if not ws_path.is_dir():
        raise MeshError("INVALID_WORKSPACE", f"工作区目录不存在：{ws_path}")

    # 先校验全部目标适配器可用性与防环路，避免前置失败后在库中留下空任务单
    limits = cfg.get("limits", {})
    max_depth = limits.get("max_call_depth", 2)
    for t in targets:
        ad = adapter_factory(t, cfg, cfg_dir)
        ad.ensure_enabled()
        check_call_guard(by_actor, t, max_call_depth=max_depth, is_handoff=False)

    # 自动建单或核对已有任务单，确保用户指定的参与范围拥有最高优先级
    mission_id = args.mission or ("GATHER-" + uuid.uuid4().hex[:8].upper())
    members = list(dict.fromkeys([by_actor, *targets]))
    gate_enabled, gate_min = _heavy_gate_settings(cfg)
    try:
        snap = get_mission_status(db_path, mission_id)
        mission = snap["mission"]
        if mission["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务 {mission_id} 状态为 {mission['state']}")
        for t in [by_actor, *targets]:
            if t not in mission["allowed_members"]:
                raise MeshError("MEMBER_NOT_ALLOWED", f"目标 {t} 不在任务 {mission_id} 允许成员 {mission['allowed_members']} 内")
    except MeshError as ex:
        if ex.code != "MISSION_NOT_FOUND":
            raise
        _, mission = create_mission(
            db_path=db_path,
            mission_id=mission_id,
            goal=f"[情报协作] {topic}",
            workspace=str(ws_path),
            entry_agent=by_actor,
            allowed_members=members,
            controller=by_actor,
            preset=args.preset or "autonomous",
            allow_expand=bool(args.allow_expand),
            heavy_gate_min_members=gate_min,
            heavy_gate_enabled=gate_enabled,
        )

    # 3+ 智能体协同时，未完成大脑初判与用户确认前严禁抢跑并发采集消耗额度
    _enforce_heavy_collab_gate(cfg, mission)
    target_models: dict[str, tuple[str | None, str | None]] = {}
    for t in targets:
        tm, te, _ = _resolve_member_execution_params(cfg, mission, t, None, None, False)
        target_models[t] = (tm, te)

    def _query_one(target: str) -> dict:
        try:
            ref_meta = None
            ref_block = ""
            if not args.no_context:
                hits = find_sessions(cfg, query=topic, agent=target, workspace=str(ws_path) if args.match_workspace else "", limit=1)
                if not hits and args.match_workspace:
                    hits = find_sessions(cfg, query=topic, agent=target, workspace="", limit=1)
                if hits:
                    fetched = fetch_session_context(cfg, hits[0]["agent"], hits[0]["session_id"], max_turns=8, max_chars=6000)
                    if fetched["ok"]:
                        ref_meta = fetched["meta"]
                        ref_block = f"\n\n{fetched['formatted_context']}\n"

            prompt = (
                f"【多体情报采集 · 主控 {by_actor} 向 {target} 收集任务情报】\n"
                f"任务主题：{topic}\n"
                "本轮为只读情报对话，严禁修改任何文件；你处于新开的临时会话中，原历史会话不受影响。"
                f"{ref_block}\n"
                f"【需要你提供的情报】\n{question}"
            )
            ad = adapter_factory(target, cfg, cfg_dir)
            use_m, use_e = target_models.get(target, (None, None))
            req = InvokeRequest(
                mission_id=mission_id,
                item_id=f"gather-{target}-" + uuid.uuid4().hex[:6],
                caller=by_actor,
                target=target,
                mode="read-only",
                workspace=ws_path,
                prompt=prompt,
                model=use_m,
                effort=use_e,
                timeout=limits.get("default_timeout", 180),
                is_handoff=False,
            )
            with track_call(db_path, mission, "gather", target) as call:
                res = ad.invoke(req)
                call["result"] = res

                cleanup_info = None
                reg_id = None
                if args.keep_until_complete:
                    if res.session_id and target != "codex":
                        reg_id = register_ephemeral_session(
                            db_path,
                            mission_id,
                            target,
                            res.session_id,
                            source_agent=ref_meta["agent"] if ref_meta else "",
                            source_session_id=ref_meta["session_id"] if ref_meta else "",
                        )
                    elif target == "codex":
                        cleanup_info = cleanup_ephemeral_session(cfg, target, res.session_id)
                else:
                    cleanup_info = cleanup_ephemeral_session(cfg, target, res.session_id)

                if res.ok and not res.outside_files:
                    record_consult(
                        db_path,
                        mission_id,
                        by_actor,
                        target,
                        f"[gather:{topic}] {question}",
                        answer=res.answer,
                        meta={"mesh_call_id": call["call_id"],
                            "job_id": res.job_id,
                            "elapsed": res.elapsed,
                            "usage": res.usage,
                            "referenced_session_id": ref_meta["session_id"] if ref_meta else None,
                            "ephemeral_cleaned": bool(cleanup_info and cleanup_info.get("cleaned")),
                        },
                    )
            return {
                "target": target,
                "ok": res.ok and not res.outside_files,
                "referenced_session": ref_meta,
                "answer": res.answer,
                "job_id": res.job_id,
                "elapsed": res.elapsed,
                "usage": res.usage,
                "outside_files": res.outside_files,
                "error_code": "OUTSIDE_FILES_CHANGED" if res.outside_files else res.error_code,
                "error_detail": res.error_detail,
                "ephemeral_record_id": reg_id,
                "ephemeral_cleanup": cleanup_info,
            }
        except Exception as ex:
            return {
                "target": target,
                "ok": False,
                "referenced_session": None,
                "answer": "",
                "job_id": "",
                "elapsed": 0.0,
                "usage": None,
                "outside_files": [],
                "error_code": getattr(ex, "code", type(ex).__name__),
                "error_detail": str(ex),
                "ephemeral_record_id": None,
                "ephemeral_cleanup": None,
            }

    intel: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
        futs = [pool.submit(_query_one, t) for t in targets]
        for fut in futs:
            intel.append(fut.result())

    all_ok = all(item["ok"] for item in intel)
    return (0 if all_ok else 3), {
        "ok": all_ok,
        "mission_id": mission_id,
        "by": by_actor,
        "targets": targets,
        "topic": topic,
        "ephemeral_mode": "managed_until_mission_complete" if args.keep_until_complete else "immediate_delete",
        "intelligence": intel,
    }


def cmd_self_heal(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    cfg_file = (args.config or (BASE_DIR / "config.json")).resolve()
    report = run_self_heal(cfg_file, dry_run=bool(args.dry_run), sync_skills=bool(args.sync_skills))
    # 附加检查三家历史会话库只读可达性
    latest_cfg = json.loads(cfg_file.read_text("utf-8"))
    report["context_stores"] = {
        ag: {"sample_count": len(find_sessions(latest_cfg, query="", agent=ag, limit=3))}
        for ag in ("gemini", "dsh", "codex")
    }
    return (0 if report["ok"] else 2), report


def cmd_cleanup_ephemeral(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    cleaned = _cleanup_mission_ephemeral(db_path, cfg, mission_id=args.mission)
    return 0, {"ok": True, "cleaned_count": len(cleaned), "results": cleaned}


def cmd_reconcile(args, cfg, presets, db_path, cfg_dir) -> tuple[int, dict]:
    warn_s = args.warn_seconds if args.warn_seconds is not None else cfg.get("limits", {}).get("warn_running_seconds", 240)
    stale = reconcile_stale(db_path, mission_id=args.mission, warn_seconds=warn_s, mark_check=args.mark_check)
    return 0, {"stale_count": len(stale), "stale_items": stale}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="去中心化多智能体协作内核 CLI")
    p.add_argument("--config", type=Path, help="配置文件路径（默认脚本同目录下的 config.json）")
    p.add_argument("--db", type=Path, help="SQLite 数据库路径覆盖")
    sub = p.add_subparsers(dest="command", required=True)

    for name, label in [("tree", "输出任务进度树 JSON"), ("console", "启动本机只读任务树")]:
        sp = sub.add_parser(name, help=label)
        sp.add_argument("--mission", help="仅显示指定的任务 ID")
        sp.add_argument("--demo", action="store_true", help="只使用内置示例，不接触任务库")
        if name == "console":
            sp.add_argument("--port", type=int, default=0, help="回环端口，默认自动分配")
            sp.add_argument("--open", action="store_true", help="用浏览器打开本机任务树")
            sp.add_argument("--idle-minutes", type=int, default=0, help="无人访问时退出，默认 0 不自动退出")

    sp = sub.add_parser("init", help="从模板创建本机配置，不覆盖已有文件")
    sp.add_argument("--agents", required=True, help="要启用的成员，例如 dsh,codex")

    sp = sub.add_parser("doctor", help="检查适配器、护栏与本地额度")
    sp.add_argument("--check-quota", action="store_true", help="调用 agy usage --json 查最新订阅额度")

    sp = sub.add_parser("quota", help="统一查询多源真实订阅额度、DSH 余额与内核 Token 统计")
    sp.add_argument("--offline", action="store_true", help="仅读本地 DSH 与 SQLite 数据，不联网请求 agy usage")

    sp = sub.add_parser("plan", help="本地自主分工推荐（0 模型消耗）")
    sp.add_argument("--goal")
    sp.add_argument("--goal-file")
    sp.add_argument("--entry", required=True)
    sp.add_argument("--members", help="逗号分隔的用户指定参与成员")
    sp.add_argument("--controller")
    sp.add_argument("--preset")
    sp.add_argument("--allow-expand", action="store_true")

    sp = sub.add_parser("create", help="创建任务单并锁定用户范围")
    sp.add_argument("--id", required=True)
    sp.add_argument("--goal")
    sp.add_argument("--goal-file")
    sp.add_argument("--workspace", required=True)
    sp.add_argument("--entry", required=True)
    sp.add_argument("--controller")
    sp.add_argument("--members", help="逗号分隔的允许参与成员")
    sp.add_argument("--allow-expand", action="store_true")
    sp.add_argument("--preset")
    sp.add_argument("--title")
    sp.add_argument("--roles", help="JSON 格式自定义分工")
    sp.add_argument("--auto-triage", action="store_true", help="若为 3+ 协同任务，建单后立即调用指定主控大脑完成初步评估")

    sp = sub.add_parser("triage", help="由指定主控大脑对 3+ 智能体协同任务做一轮初步轻重、分工与模型/思考强度评估")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--by", required=True, help="发起评估的入口智能体或主控大脑")
    sp.add_argument("--plan-json", help="当发起方本身即为主控大脑时，直接提交自身评估 JSON（省去嵌套子进程调用）")
    sp.add_argument("--plan-file", help="从文件读取主控大脑自身评估 JSON")
    sp.add_argument("--heuristic", action="store_true", help="使用本地零消耗启发式规则做初判（离线测试或快速评估用）")

    sp = sub.add_parser("confirm-plan", help="由入口智能体记录用户对模型/思考强度升级方案的回复并解锁 3+ 协同硬闸门")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--by", required=True, help="用户所在入口智能体（或 user / 主控）")
    sp.add_argument("--decision", required=True, choices=("approve", "keep-default", "custom"))
    sp.add_argument("--overrides", help="decision=custom 时按智能体覆盖的 JSON，如 '{\"gemini\":{\"effort\":\"xhigh\"}}'")
    sp.add_argument("--overrides-file", help="从文件读取自定义覆盖 JSON")
    sp.add_argument("--note", default="", help="用户原话备注")

    sp = sub.add_parser("dispatch", help="派发并执行子任务")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--by", required=True, help="发起派单的当前主控")
    sp.add_argument("--to", help="目标执行成员")
    sp.add_argument("--item-id", help="执行已入队的指定子任务（如返工项）")
    sp.add_argument("--batch-file", help="批量并行子任务 JSON 文件")
    sp.add_argument("--mode", choices=("read-only", "edit"), default="read-only")
    sp.add_argument("--brief")
    sp.add_argument("--brief-file")
    sp.add_argument("--allow", action="append", default=[], help="edit 模式允许修改的相对路径（可多次）")
    sp.add_argument("--round", type=int)
    sp.add_argument("--model")
    sp.add_argument("--effort")
    sp.add_argument("--effort-approved", action="store_true", help="声明本次思考强度变更已获用户审批")
    sp.add_argument("--role")
    sp.add_argument("--depends-on", action="append", default=[])
    sp.add_argument("--queue-only", action="store_true", help="仅入队不立即执行")

    sp = sub.add_parser("consult", help="智能体间独立只读咨询（默认尝试清理临时会话）")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--from", dest="sender", required=True)
    sp.add_argument("--to", required=True)
    sp.add_argument("--question")
    sp.add_argument("--question-file")
    sp.add_argument("--model")
    sp.add_argument("--effort")
    sp.add_argument("--effort-approved", action="store_true", help="声明本次思考强度变更已获用户审批")
    sp.add_argument("--keep-session", action="store_true", help="保留目标端临时会话不自动清理")

    sp = sub.add_parser("context", help="跨智能体历史对话检索、只读上下文提取与临时引用追问")
    csub = sp.add_subparsers(dest="context_action", required=True)

    cf = csub.add_parser("find", help="0 模型消耗跨智能体检索历史对话")
    cf.add_argument("--query", default="", help="标题/工作区/正文关键词")
    cf.add_argument("--agent", default="all", choices=("all", "gemini", "dsh", "codex", "claude"))
    cf.add_argument("--workspace", default="", help="按工作区路径关键词过滤")
    cf.add_argument("--limit", type=int, default=8)
    cf.add_argument("--include-internal", action="store_true", help="是否包含协作内核内部子任务会话")

    ce = csub.add_parser("fetch", help="0 模型消耗只读提取指定历史对话干净上下文")
    ce.add_argument("--agent", required=True, choices=("gemini", "dsh", "codex", "claude"))
    ce.add_argument("--session", help="精确历史会话 ID")
    ce.add_argument("--query", help="若未传 --session，按关键词自动选最匹配对话")
    ce.add_argument("--workspace", default="")
    ce.add_argument("--max-turns", type=int, default=12)
    ce.add_argument("--max-chars", type=int, default=12000)

    ca = csub.add_parser("ask", help="新开临时会话引用原对话上下文提问（不改原对话，默认即问即焚）")
    ca.add_argument("--from", dest="sender", required=True)
    ca.add_argument("--to", required=True)
    ca.add_argument("--source-agent", help="被引用原对话所属智能体（默认同 --to）")
    ca.add_argument("--session", help="被引用原对话 ID")
    ca.add_argument("--query", help="按关键词自动定位原对话")
    ca.add_argument("--question")
    ca.add_argument("--question-file")
    ca.add_argument("--mission", help="可选绑定任务单以记入消息总线或托管至项目完成销毁")
    ca.add_argument("--workspace", default="")
    ca.add_argument("--max-turns", type=int, default=12)
    ca.add_argument("--max-chars", type=int, default=12000)
    ca.add_argument("--model")
    ca.add_argument("--effort")
    ca.add_argument("--effort-approved", action="store_true")
    ca.add_argument("--keep-until-complete", action="store_true", help="将新开临时会话托管到项目 complete/cancel 时统一销毁")

    sp = sub.add_parser("gather", help="一键并发与多个目标智能体对话收集任务情报（可能引用相关历史，结束后尝试清理临时会话）")
    sp.add_argument("--mission", help="任务编号（省略则自动生成）")
    sp.add_argument("--by", required=True, help="发起收集的主控智能体")
    sp.add_argument("--targets", required=True, help="逗号分隔的目标智能体列表，如 dsh,codex")
    sp.add_argument("--topic", help="任务主题/检索关键词")
    sp.add_argument("--question")
    sp.add_argument("--question-file")
    sp.add_argument("--workspace", required=True)
    sp.add_argument("--no-context", action="store_true", help="跳过本地历史会话预检索")
    sp.add_argument("--match-workspace", action="store_true", help="优先匹配同一工作区的历史对话")
    sp.add_argument("--keep-until-complete", action="store_true", help="临时会话托管到项目完成时销毁（默认采集完立即销毁）")
    sp.add_argument("--allow-expand", action="store_true")
    sp.add_argument("--preset")

    sp = sub.add_parser("self-heal", help="一键抗更新自检自愈（修复升级路径、检查会话库与同步多端 Skill）")
    sp.add_argument("--dry-run", action="store_true", help="仅体检不落盘修改")
    sp.add_argument("--sync-skills", action="store_true", help="一键同步 quadbody-mesh Skill 到全部本地入口")

    sp = sub.add_parser("cleanup-ephemeral", help="立即销毁已登记的无痕临时会话记录")
    sp.add_argument("--mission", help="仅清理指定任务（省略则清理全部）")

    sp = sub.add_parser("handoff", help="动态转移主控权")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--from", dest="sender", required=True)
    sp.add_argument("--to", required=True)
    sp.add_argument("--reason", default="")
    sp.add_argument("--execute", action="store_true", help="移交后立即拉起新主控执行")
    sp.add_argument("--prompt")
    sp.add_argument("--prompt-file")
    sp.add_argument("--mode", choices=("read-only", "edit"), default="read-only")
    sp.add_argument("--allow", action="append", default=[])
    sp.add_argument("--model")
    sp.add_argument("--effort")
    sp.add_argument("--effort-approved", action="store_true", help="声明本次思考强度变更已获用户审批")

    sp = sub.add_parser("expand", help="动态扩充团队成员（需 allow_expand=true）")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--by", required=True)
    sp.add_argument("--add", required=True)
    sp.add_argument("--role", default="")
    sp.add_argument("--reason", default="")

    sp = sub.add_parser("review", help="主控验收或打回返工")
    sp.add_argument("--mission", required=True)
    sp.add_argument("--item", required=True)
    sp.add_argument("--by", required=True)
    sp.add_argument("--decision", choices=("accept", "rework"), required=True)
    sp.add_argument("--note", default="")
    sp.add_argument("--rework-brief")
    sp.add_argument("--rework-brief-file")
    sp.add_argument("--run", action="store_true", help="decision=rework 时立即派发执行新返工任务")

    sp = sub.add_parser("status", help="查看任务状态与记录")
    sp.add_argument("--mission")
    sp.add_argument("--messages", action="store_true")
    sp.add_argument("--events", action="store_true")

    for name in ("pause", "resume", "cancel", "complete"):
        sp = sub.add_parser(name, help=f"将任务置为 {name}")
        sp.add_argument("--mission", required=True)
        sp.add_argument("--by", required=True)
        sp.add_argument("--reason", default="")
        if name == "cancel":
            sp.add_argument("--kill-running", action="store_true", help="同时取消并尝试终止仍在 RUNNING 的子任务")

    sp = sub.add_parser("reconcile", help="巡检或标记超时失联 RUNNING 任务")
    sp.add_argument("--mission")
    sp.add_argument("--warn-seconds", type=int)
    sp.add_argument("--mark-check", action="store_true")
    return p


def run_cli(argv: list[str] | None = None, adapter_factory=create_adapter) -> tuple[int, dict]:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in ("tree", "console"):
            # 只读入口不初始化任务库，不探测模型；离线示例甚至无需配置文件。
            db_path = BASE_DIR / "mesh.sqlite3"
            if not args.demo:
                if args.db:
                    db_path = args.db.resolve()
                elif args.config or (BASE_DIR / "config.json").is_file():
                    _, _, db_path, _ = load_runtime(args.config)
            from mesh_graph import read_dashboard
            import sqlite3
            try:
                if args.command == "tree":
                    return 0, read_dashboard(db_path, args.mission, args.demo)
                from mesh_web import serve
                return serve(db_path, args.port, args.demo, args.mission, args.open, args.idle_minutes)
            except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as ex:
                return 2, {"ok": False, "error_code": "TREE_UNAVAILABLE", "error": str(ex)}
        if args.command == "init":
            return init_config(args)
        cfg, presets, db_path, cfg_dir = load_runtime(args.config, args.db)
        if not isinstance(cfg, dict) or not isinstance(cfg.get("agents"), dict):
            raise ValueError("配置缺少 agents")
    except MeshError as ex:
        return 2, {"ok": False, "error_code": ex.code, "error": ex.message, "detail": ex.detail}
    except FileNotFoundError:
        return 2, {"ok": False, "error_code": "CONFIG_NOT_FOUND", "error": "配置缺失，请检查路径或先运行 mesh.py init --agents dsh,codex"}
    except (OSError, ValueError, AttributeError, KeyError) as ex:
        return 2, {"ok": False, "error_code": "INVALID_CONFIG", "error": str(ex)}
    handlers = {
        "doctor": lambda: cmd_doctor(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "quota": lambda: cmd_quota(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "self-heal": lambda: cmd_self_heal(args, cfg, presets, db_path, cfg_dir),
        "cleanup-ephemeral": lambda: cmd_cleanup_ephemeral(args, cfg, presets, db_path, cfg_dir),
        "context": lambda: cmd_context(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "gather": lambda: cmd_gather(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "plan": lambda: cmd_plan(args, cfg, presets, db_path, cfg_dir),
        "create": lambda: cmd_create(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "triage": lambda: cmd_triage(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "confirm-plan": lambda: cmd_confirm_plan(args, cfg, presets, db_path, cfg_dir),
        "dispatch": lambda: cmd_dispatch(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "consult": lambda: cmd_consult(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "handoff": lambda: cmd_handoff(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "expand": lambda: cmd_expand(args, cfg, presets, db_path, cfg_dir),
        "review": lambda: cmd_review(args, cfg, presets, db_path, cfg_dir, adapter_factory=adapter_factory),
        "status": lambda: cmd_status(args, cfg, presets, db_path, cfg_dir),
        "pause": lambda: cmd_state_change("PAUSED")(args, cfg, presets, db_path, cfg_dir),
        "resume": lambda: cmd_state_change("ACTIVE")(args, cfg, presets, db_path, cfg_dir),
        "cancel": lambda: cmd_state_change("CANCELLED")(args, cfg, presets, db_path, cfg_dir),
        "complete": lambda: cmd_state_change("COMPLETED")(args, cfg, presets, db_path, cfg_dir),
        "reconcile": lambda: cmd_reconcile(args, cfg, presets, db_path, cfg_dir),
    }
    try:
        return handlers[args.command]()
    except (MeshError, AdapterError) as ex:
        return 2, {"ok": False, "error_code": ex.code, "error": ex.message, "detail": ex.detail}
    except ValueError as ex:
        return 2, {"ok": False, "error_code": "VALUE_ERROR", "error": str(ex)}


def main() -> int:
    code, payload = run_cli()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
