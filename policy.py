"""纯本地零模型消耗的自主分工、成员选择与额度感知策略器。

优先级原则：
1. 用户显式指定的成员范围与主控权始终拥有最高优先级。
2. 硬禁用的成员（如用户因额度耗尽关闭的 codex、未显式授权的 claude）严禁自动选入。
3. 小型简单任务默认单兵执行，不为凑人数而组队；中等/复杂/需独立审查的任务自动推荐协作团队与具体职责。
"""
from __future__ import annotations

import json
from pathlib import Path


TASK_KEYWORDS = {
    "aesthetic": ("界面", "ui", "ux", "视觉", "配色", "排版", "审美", "动效", "页面布局", "设计稿"),
    "review": ("审查", "复核", "审计", "检查", "验收", "边界", "安全", "漏洞", "评审"),
    "research": ("调研", "对比", "选型", "资料", "github", "文档", "检索", "总结"),
    "coding": ("实现", "开发", "编写", "代码", "重构", "修复", "bug", "接口", "模块", "测试", "脚本"),
    "planning": ("规划", "架构", "设计", "拆单", "路线", "方案"),
}


def classify_goal(goal: str) -> list[str]:
    low = goal.lower()
    tags = [tag for tag, words in TASK_KEYWORDS.items() if any(w in low for w in words)]
    return tags or ["general"]


def estimate_complexity(goal: str, tags: list[str]) -> str:
    text = goal.strip()
    if len(text) <= 35 and len(tags) <= 1 and "review" not in tags:
        return "simple"
    if len(tags) >= 2 or len(text) >= 90 or any(k in text for k in ("并行", "双向", "完整", "系统", "架构", "多智能体")):
        return "complex"
    return "medium"


def read_local_dsh_quota(config: dict) -> dict:
    """只读读取本机 DSH 用量快照与按日账本（不调用任何模型，脱敏返回公开余额与统计）。"""
    q_cfg = config.get("quota_sources", {})
    snap_path = q_cfg.get("dsh_snapshots")
    ledger_path = q_cfg.get("dsh_ledger")
    result: dict = {
        "available": False,
        "source": snap_path,
        "balance_cny": None,
        "currency": None,
        "accrued_cny": None,
        "updated_at_ms": None,
        "recent_days": [],
    }
    if config.get("agents", {}).get("dsh", {}).get("enabled") is False:
        result["status"] = "disabled"
        return result
    result["status"] = "unavailable" if snap_path else "not_configured"
    if snap_path and Path(snap_path).is_file():
        try:
            raw = json.loads(Path(snap_path).read_text("utf-8"))
            providers = raw.get("providers") if isinstance(raw, dict) else {}
            spend = raw.get("spendWatch") if isinstance(raw, dict) else {}
            ds = providers.get("deepseek-official") if isinstance(providers, dict) else {}
            bal = ds.get("balance") if isinstance(ds, dict) else {}
            value = bal.get("totalBalance") if isinstance(bal, dict) else None
            amount = None if isinstance(value, bool) or value is None else float(value)
            if amount is not None and not -float("inf") < amount < float("inf"):
                amount = None
            result.update(
                {
                    "available": amount is not None,
                    "status": "snapshot" if amount is not None else "unavailable",
                    "provider_count": len(providers) if isinstance(providers, (dict, list)) else 0,
                    "has_spend_watch": bool(spend),
                    "balance_cny": amount,
                    "currency": bal.get("currency") if isinstance(bal, dict) else None,
                    "updated_at_ms": (bal.get("updatedAt") if isinstance(bal, dict) else None) or (ds.get("updatedAt") if isinstance(ds, dict) else None),
                    "accrued_cny": round(float(spend["accruedCny"]), 4) if isinstance(spend, dict) and spend.get("accruedCny") is not None else None,
                }
            )
        except Exception as ex:
            result["error"] = type(ex).__name__
    if ledger_path and Path(ledger_path).is_file():
        try:
            ldata = json.loads(Path(ledger_path).read_text("utf-8"))
            days = ldata.get("days") if isinstance(ldata, dict) else {}
            if isinstance(days, dict):
                recent = []
                for day_key in sorted(days.keys())[-7:]:
                    rows = days.get(day_key)
                    if not isinstance(rows, dict):
                        continue
                    stats = [v for models in rows.values() if isinstance(models, dict)
                             for v in models.values() if isinstance(v, dict)]

                    def sum_field(key, kind=int):
                        values = []
                        for stat in stats:
                            if stat.get(key) is None or isinstance(stat[key], bool):
                                return None
                            try:
                                n = kind(stat[key])
                            except (TypeError, ValueError, OverflowError):
                                return None
                            if not 0 <= n < float("inf"):
                                return None
                            values.append(n)
                        return round(sum(values), 6) if values else None

                    recent.append({"date": day_key, "input_tokens": sum_field("inputTokens"),
                                   "output_tokens": sum_field("outputTokens"), "calls": sum_field("calls"),
                                   "cost": sum_field("cost", float)})
                result["recent_days"] = recent
        except Exception as ex:
            result["ledger_error"] = type(ex).__name__
    return result


def recommend_plan(
    goal: str,
    entry_agent: str,
    config: dict,
    presets_doc: dict,
    requested_members: list[str] | None = None,
    requested_controller: str | None = None,
    preset_name: str | None = None,
    allow_expand: bool = False,
) -> dict:
    """根据任务描述、用户约束、预设与额度护栏生成本地分工计划。"""
    agents_cfg = config.get("agents", {})
    presets = presets_doc.get("presets", {})
    chosen_preset = preset_name or presets_doc.get("default_preset", "gemini_dsh_pair")
    preset = presets.get(chosen_preset) or presets.get("autonomous") or {}

    entry = entry_agent.strip().lower()
    tags = classify_goal(goal)
    complexity = estimate_complexity(goal, tags)

    enabled_agents = [name for name, cfg in agents_cfg.items() if cfg.get("enabled")]
    disabled_agents = {
        name: cfg.get("disabled_reason", "disabled")
        for name, cfg in agents_cfg.items()
        if not cfg.get("enabled")
    }

    warnings: list[str] = []
    # 1. 决定参与成员（用户显式指定最高优先，同时尊重禁用护栏并给出告警）
    if requested_members:
        cleaned = list(dict.fromkeys(m.strip().lower() for m in requested_members if m and m.strip()))
        members = []
        for m in cleaned:
            if m not in agents_cfg:
                warnings.append(f"未知智能体 {m}，已忽略")
            elif not agents_cfg[m].get("enabled"):
                warnings.append(f"智能体 {m} 当前已禁用（原因：{disabled_agents.get(m)}），不会实际调用")
            else:
                members.append(m)
        if not members:
            raise ValueError("用户指定的成员均不可用或已被额度护栏禁用")
        rationale = "遵循用户显式指定的参与范围（最高优先级）"
    else:
        if chosen_preset == "autonomous" and complexity == "simple" and entry in enabled_agents:
            members = [entry]
            rationale = f"任务复杂度评估为 simple，遵循按需协作原则由入口 {entry} 单独完成，避免多余开销"
        else:
            preset_members = [m for m in preset.get("default_members", []) if m in enabled_agents]
            members = list(dict.fromkeys(([entry] if entry in enabled_agents else []) + preset_members))
            if not members:
                members = enabled_agents[:2]
            if "aesthetic" in tags and "claude" in disabled_agents:
                warnings.append("检测到视觉/审美关键词，但 Claude 默认禁用；如需审美定调请显式开启")
            rationale = (
                f"任务标签 {tags}、复杂度 {complexity}，按预设 {chosen_preset} 与当前启用/额度状态自动选定成员 {members}"
            )

    # 2. 决定主控（用户指定 > 预设偏好 > 入口智能体）
    if requested_controller:
        controller = requested_controller.strip().lower()
        if controller not in members:
            raise ValueError(f"指定的主控 {controller} 不在可用参与成员 {members} 中")
    else:
        pref = preset.get("preferred_controller", "entry")
        if pref != "entry" and pref in members:
            controller = pref
        elif entry in members:
            controller = entry
        else:
            controller = members[0]

    # 3. 分配具体职责与模型/模式建议
    preset_roles = preset.get("roles", {})
    roles: dict[str, str] = {}
    assignments: list[dict] = []
    effort_change_requests: list[dict] = []
    mode_default = preset.get("default_mode", "read-only" if "review" in tags and "coding" not in tags else "edit")
    intensity_zh = {"simple": "简单", "medium": "中等", "complex": "复杂"}.get(complexity, complexity)

    for idx, member in enumerate(members):
        cfg = agents_cfg[member]
        role = preset_roles.get(member) or "、".join(cfg.get("capabilities", ["协作执行"]))
        if member == controller and len(members) > 1:
            role = f"主控：{role}"
        roles[member] = role
        default_model = cfg.get("default_model")
        default_effort = cfg.get("default_effort", "medium")
        # 严格保持默认思考强度，不得静默改档；如任务强度建议调档，生成待用户审批的申请单
        suggested_effort = default_effort
        if complexity == "complex" and default_effort in ("low", "medium"):
            suggested_effort = "high"
            effort_change_requests.append(
                {
                    "agent": member,
                    "current_effort": default_effort,
                    "task_intensity": intensity_zh,
                    "target_effort": suggested_effort,
                    "reason": f"任务评估为「{intensity_zh}」（标签：{', '.join(tags)}），默认 {default_effort} 档位可能在深层边界推演上不足，建议临时提档至 {suggested_effort}。",
                    "requires_user_approval": True,
                }
            )
        elif complexity == "simple" and default_effort in ("high", "xhigh", "max"):
            suggested_effort = "low"
            effort_change_requests.append(
                {
                    "agent": member,
                    "current_effort": default_effort,
                    "task_intensity": intensity_zh,
                    "target_effort": suggested_effort,
                    "reason": f"任务评估为「{intensity_zh}」，默认 {default_effort} 档位偏高，建议降档至 {suggested_effort} 以节约耗时与额度。",
                    "requires_user_approval": True,
                }
            )
        assignments.append(
            {
                "agent": member,
                "is_controller": member == controller,
                "role": role,
                "suggested_mode": "read-only" if (mode_default == "read-only" or ("review" in tags and idx > 0)) else mode_default,
                "model": default_model,
                "effort": default_effort,
                "proposed_effort": suggested_effort if suggested_effort != default_effort else None,
            }
        )

    return {
        "goal": goal,
        "tags": tags,
        "complexity": complexity,
        "task_intensity_zh": intensity_zh,
        "preset": chosen_preset,
        "entry_agent": entry,
        "controller": controller,
        "allowed_members": members,
        "allow_expand": allow_expand,
        "roles": roles,
        "assignments": assignments,
        "effort_change_requests": effort_change_requests,
        "disabled_agents": disabled_agents,
        "warnings": warnings,
        "rationale": rationale,
        "local_quota_hint": {
            "dsh": read_local_dsh_quota(config) if "dsh" in members else None,
        },
    }


AGY_EFFORT_SUFFIXES = ("xhigh", "high", "medium", "low", "max")


def _split_agy_model_family(model_id: str | None) -> tuple[str, str | None]:
    if not model_id:
        return "", None
    m = model_id.strip()
    low = m.lower()
    if low.startswith("gemini-pro-orchestrator"):
        return low, None
    for suf in AGY_EFFORT_SUFFIXES:
        if low.endswith("-" + suf):
            return m[: -(len(suf) + 1)], suf
    return m, None


def parse_json_object_loose(raw_text: str) -> dict:
    """从大脑智能体输出中稳健提取顶层 JSON 对象（兼容 ```json 代码块包裹）。"""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("大脑返回内容为空，无法解析评估 JSON")
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    # 剥离 markdown 代码围栏或截取首尾花括号
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        snippet = text[start : end + 1]
        obj = json.loads(snippet)
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"无法从大脑输出中解析合法 JSON 对象：{text[:240]}")


def build_brain_triage_prompt(mission: dict, config: dict) -> str:
    """构造发给指定主控“大脑”的一轮初步评估提示词（判断轻重 + 分工 + 各成员模型与思考强度）。"""
    agents_cfg = config.get("agents", {})
    catalog_lines: list[str] = []
    for member in mission["allowed_members"]:
        acfg = agents_cfg.get(member, {})
        catalog_lines.append(
            f"- {member}: 默认模型={acfg.get('default_model')}，默认思考强度={acfg.get('default_effort')}，"
            f"擅长能力={acfg.get('capabilities', [])}，"
            f"可选模型={acfg.get('available_models') or [acfg.get('default_model')]}，"
            f"可选思考强度={acfg.get('available_efforts') or [acfg.get('default_effort')]}"
        )
    # 额度与余额仅供本机用户查看，不向外部评估模型发送个人账单。
    quota_note = "请兼顾质量与额度效率；需要调档时说明理由，等待用户决定。"
    return (
        f"你是本次 3+ 智能体协同任务的指定主控大脑（{mission['controller']}）。\n"
        f"用户在入口智能体【{mission['entry_agent']}】下达了以下任务，尚未正式派单执行，请你先做一轮初步评估（只读，严禁调用文件写入工具）：\n\n"
        f"【任务目标】\n{mission['goal']}\n\n"
        f"【参与协同成员及本机真实可用模型/思考强度目录】\n"
        + "\n".join(catalog_lines)
        + f"\n（额度提示：{quota_note}）\n\n"
        "【评估准则】\n"
        "1. 判断任务轻重：只有极简单的单点问答/轻量信息拼合才判为轻量（is_heavy=false）；只要任务一般偏重或较重（如跨模块开发/重构、复杂架构拆解、并发/安全边界、多体编码+审查等，一般重就要换），请判为 is_heavy=true。\n"
        "2. 自主合理安排分工与模型/思考强度：请为每个参与成员分配具体职责（role），并自主决定该成员是「仅换模型」「仅提思考强度」「模型和思考强度都换」还是「保持默认」（例如核心规划/攻坚编程可升模型或提强度，辅助采集可保持默认省额度）。所选 model 与 effort 必须严格取自上面该成员的可选列表（注意 agy 模型如 gemini-4-neon-high 后缀须与 effort 一致；DSH 最高档为 max）。\n"
        "3. 只输出一个合法 JSON 对象，禁止输出任何额外说明或 Markdown 以外的闲聊，格式严格如下：\n"
        "{\n"
        '  "is_heavy": true,\n'
        '  "task_intensity": "较重",\n'
        '  "summary_reason": "一句话核心判断理由",\n'
        '  "members": {\n'
        + ",\n".join(
            f'    "{m}": {{"role": "具体分工", "model": "{agents_cfg.get(m, {}).get("default_model")}", "effort": "{agents_cfg.get(m, {}).get("default_effort")}", "reason": "模型与强度选择理由"}}'
            for m in mission["allowed_members"]
        )
        + "\n  }\n}\n"
    )


def build_local_heuristic_triage(mission: dict, config: dict) -> dict:
    """本地零模型消耗启发式初判（供离线测试或 --heuristic 快速评估使用，遵循‘一般重就要换’）。"""
    goal = mission["goal"]
    tags = classify_goal(goal)
    comp = estimate_complexity(goal, tags)
    # 3+ 智能体协同时，“一般重就要换”：medium（含 coding/planning/review/aesthetic）与 complex 均视为较重
    is_heavy = comp == "complex" or (comp == "medium" and any(t in tags for t in ("coding", "planning", "review", "aesthetic")))
    intensity_zh = "复杂/高强度" if comp == "complex" else ("中等偏重" if is_heavy else "轻量")
    agents_cfg = config.get("agents", {})
    ctrl = mission["controller"]
    members_out: dict[str, dict] = {}

    for m in mission["allowed_members"]:
        acfg = agents_cfg.get(m, {})
        def_m = acfg.get("default_model") or ""
        def_e = acfg.get("default_effort") or "medium"
        avail_m = acfg.get("available_models") or ([def_m] if def_m else [])
        avail_e = acfg.get("available_efforts") or [def_e]
        role = mission.get("roles", {}).get(m) or "、".join(acfg.get("capabilities", ["协作执行"]))
        if m == ctrl:
            role = f"主控大脑：{role}" if not role.startswith("主控") else role

        rec_m, rec_e = def_m, def_e
        reason = "任务轻量或作为辅助角色，保持默认档位兼顾响应速度与额度。"
        if is_heavy:
            if m == "gemini":
                rec_e = "high" if "high" in avail_e else def_e
                fam, _ = _split_agy_model_family(def_m)
                cand = f"{fam}-{rec_e}" if fam else def_m
                rec_m = cand if cand in avail_m else def_m
                reason = "承担需求拆解/统筹验收，提升思考强度至 high 保障边界推演。"
            elif m == "codex":
                rec_m = "gpt-6.3-astra" if "gpt-6.3-astra" in avail_m else def_m
                rec_e = "high" if "high" in avail_e else def_e
                reason = "承担主力工程实现，升级旗舰编码模型并提思考强度至 high。"
            elif m == "claude":
                rec_e = "high" if "high" in avail_e else def_e
                fam, _ = _split_agy_model_family(def_m)
                cand = f"{fam}-{rec_e}" if fam else def_m
                rec_m = cand if cand in avail_m else def_m
                reason = "关键审美与交互把关，提思考强度至 high。"
            elif m == "dsh":
                if comp == "complex" and m == ctrl and "max" in avail_e:
                    rec_e = "max"
                    reason = "作为复杂任务主控，将 DSH 推理强度提至 max。"
                else:
                    rec_e = def_e
                    reason = "默认 high 推理强度已适合独立复核/并行采集，保持默认省额度。"
            else:
                if "high" in avail_e and def_e in ("low", "medium"):
                    rec_e = "high"
                    reason = "任务较重，建议提升思考强度至 high。"
        members_out[m] = {
            "role": role,
            "model": rec_m,
            "effort": rec_e,
            "reason": reason,
        }

    return {
        "is_heavy": is_heavy,
        "task_intensity": intensity_zh,
        "summary_reason": (
            f"参与智能体达 {len(mission['allowed_members'])} 个，任务涉及 {', '.join(tags)}（复杂度：{comp}），建议关键角色升级模型或思考强度。"
            if is_heavy
            else f"任务属于轻量范畴（标签：{', '.join(tags)}），使用各智能体默认模型与思考强度即可完成。"
        ),
        "members": members_out,
    }


def _normalize_single_member_choice(
    member: str,
    agent_cfg: dict,
    req_model: str | None,
    req_effort: str | None,
) -> tuple[str, str, str]:
    """校验并对齐单个智能体的 (model, effort)，同时精确识别变更类型。"""
    def_m = str(agent_cfg.get("default_model") or "")
    def_e = str(agent_cfg.get("default_effort") or "medium").lower()
    avail_m = list(agent_cfg.get("available_models") or ([] if not def_m else [def_m]))
    avail_e = [str(x).lower() for x in (agent_cfg.get("available_efforts") or [def_e])]
    driver = agent_cfg.get("driver", "")

    m = str(req_model or def_m).strip()
    e = str(req_effort or "").strip().lower()

    # DSH 常见别名容错：xhigh -> max，medium -> high
    if driver == "dsh" and e not in avail_e:
        if e == "xhigh" and "max" in avail_e:
            e = "max"
        elif e == "medium" and "high" in avail_e:
            e = "high"

    if driver == "agy":
        fam_m, suf_m = _split_agy_model_family(m)
        if not e:
            e = suf_m if (suf_m and suf_m in avail_e) else def_e
        if e not in avail_e:
            e = suf_m if (suf_m and suf_m in avail_e) else def_e
        # 若请求改了 effort，而 m 仍是默认带旧后缀的模型，则自动联动切换后缀
        if fam_m and not fam_m.startswith("gemini-pro-orchestrator"):
            cand = f"{fam_m}-{e}"
            if not avail_m or cand in avail_m:
                m = cand
        if avail_m and m not in avail_m:
            # 尝试在默认族上应用目标 effort
            def_fam, _ = _split_agy_model_family(def_m)
            cand_def = f"{def_fam}-{e}" if def_fam else def_m
            m = cand_def if cand_def in avail_m else def_m
            _, final_suf = _split_agy_model_family(m)
            if final_suf and final_suf in avail_e:
                e = final_suf
    else:
        if not e or e not in avail_e:
            e = def_e
        if avail_m and m not in avail_m:
            m = def_m

    # 判断属于：换模型、换思考强度、两者都换、还是保持默认
    if driver == "agy":
        def_fam, _ = _split_agy_model_family(def_m)
        cur_fam, _ = _split_agy_model_family(m)
        model_changed = (cur_fam.lower() != def_fam.lower())
    else:
        model_changed = (m.lower() != def_m.lower())
    effort_changed = (e.lower() != def_e.lower())

    if model_changed and effort_changed:
        change_type = "model_and_effort"
    elif model_changed:
        change_type = "model_only"
    elif effort_changed:
        change_type = "effort_only"
    else:
        change_type = "keep_default"
    return m, e, change_type


CHANGE_TYPE_ZH = {
    "model_and_effort": "换模型+换思考强度",
    "model_only": "换模型",
    "effort_only": "换思考强度",
    "keep_default": "保持默认",
}


def format_entry_agent_question(
    mission: dict,
    task_intensity: str,
    summary_reason: str,
    members_plan: dict[str, dict],
) -> str:
    """生成由用户当前所在入口智能体直接向用户发出的换模型/换思考强度确认提问话术。"""
    lines = [
        f"检测到本次任务由 **{len(mission['allowed_members'])} 个智能体协同**（成员：`{', '.join(mission['allowed_members'])}`；统筹大脑：`{mission['controller']}`）。",
        f"经 `{mission['controller']}` 初步评估，当前任务强度为 **【{task_intensity}】**（{summary_reason}），建议在正式执行前调整模型/思考强度配置：",
        "",
    ]
    for ag in mission["allowed_members"]:
        mp = members_plan[ag]
        tag = CHANGE_TYPE_ZH.get(mp["change_type"], mp["change_type"])
        if mp["change_type"] == "keep_default":
            diff_str = f"`{mp['recommended_model']} ({mp['recommended_effort']})`"
        else:
            diff_str = (
                f"`{mp['default_model']} ({mp['default_effort']})` → "
                f"**`{mp['recommended_model']} ({mp['recommended_effort']})`**"
            )
        lines.append(f"- **{ag}**（分工：{mp['role']}）：【{tag}】{diff_str}｜理由：{mp['reason']}")
    lines.extend(
        [
            "",
            "请问按以下哪种方案开始？",
            "1. **同意推荐方案**（按上述模型与思考强度启动协同）",
            "2. **保持全部默认**（不换模型、不改思考强度，直接执行）",
            "3. **自定义调整**（直接告诉我你想指定哪个智能体的模型或思考强度）",
        ]
    )
    return "\n".join(lines)


def normalize_and_format_triage_plan(
    mission: dict,
    raw_plan: dict,
    config: dict,
    assessed_by: str,
) -> tuple[dict, bool, dict[str, str]]:
    """校验大脑初判 JSON，补齐默认项并生成待入口智能体向用户提问的完整方案对象。"""
    agents_cfg = config.get("agents", {})
    raw_members = raw_plan.get("members") if isinstance(raw_plan.get("members"), dict) else {}
    is_heavy = bool(raw_plan.get("is_heavy", False))
    task_intensity = str(raw_plan.get("task_intensity") or ("较重" if is_heavy else "轻量")).strip()
    summary_reason = str(raw_plan.get("summary_reason") or ("任务复杂度较高，建议升级配置" if is_heavy else "任务较轻量，默认配置即可")).strip()

    normalized_members: dict[str, dict] = {}
    proposed_roles: dict[str, str] = {}
    any_change = False

    for ag in mission["allowed_members"]:
        acfg = agents_cfg.get(ag, {})
        def_m = str(acfg.get("default_model") or "")
        def_e = str(acfg.get("default_effort") or "medium").lower()
        item = raw_members.get(ag) if isinstance(raw_members.get(ag), dict) else {}
        role = str(item.get("role") or mission.get("roles", {}).get(ag) or "、".join(acfg.get("capabilities", ["协作执行"]))).strip()
        rec_m, rec_e, change_type = _normalize_single_member_choice(
            ag,
            acfg,
            item.get("model") or item.get("recommended_model"),
            item.get("effort") or item.get("recommended_effort"),
        )
        if change_type != "keep_default":
            any_change = True
        reason = str(item.get("reason") or ("建议升级以保证复杂任务质量" if change_type != "keep_default" else "保持默认配置")).strip()
        normalized_members[ag] = {
            "agent": ag,
            "role": role,
            "default_model": def_m,
            "default_effort": def_e,
            "recommended_model": rec_m,
            "recommended_effort": rec_e,
            "change_type": change_type,
            "change_label_zh": CHANGE_TYPE_ZH[change_type],
            "reason": reason,
        }
        proposed_roles[ag] = role

    # 若大脑判定 is_heavy=True 但未给出任何成员变动，自动用本地启发式为关键成员补齐升级建议，避免空问
    if is_heavy and not any_change:
        fallback_raw = build_local_heuristic_triage(mission, config)
        if fallback_raw.get("is_heavy"):
            return normalize_and_format_triage_plan(mission, {**fallback_raw, "summary_reason": summary_reason, "task_intensity": task_intensity}, config, assessed_by)

    needs_user_approval = bool(is_heavy or any_change)
    question_text = (
        format_entry_agent_question(mission, task_intensity, summary_reason, normalized_members)
        if needs_user_approval
        else ""
    )
    effective_if_no_approval = (
        {
            ag: {
                "role": mp["role"],
                "model": mp["default_model"],
                "effort": mp["default_effort"],
                "approved": True,
            }
            for ag, mp in normalized_members.items()
        }
        if not needs_user_approval
        else {}
    )
    payload = {
        "assessed_by": assessed_by,
        "entry_agent": mission["entry_agent"],
        "controller_brain": mission["controller"],
        "is_heavy": bool(is_heavy or any_change),
        "task_intensity": task_intensity,
        "summary_reason": summary_reason,
        "any_model_or_effort_change": any_change,
        "needs_user_approval": needs_user_approval,
        "ask_in_agent": mission["entry_agent"] if needs_user_approval else None,
        "question_for_user": question_text,
        "members": normalized_members,
        "effective_config": effective_if_no_approval,
    }
    return payload, needs_user_approval, proposed_roles


def resolve_confirmed_effective_config(
    mission: dict,
    config: dict,
    decision: str,
    overrides: dict | None = None,
) -> tuple[dict[str, dict], dict[str, str]]:
    """根据用户的拍板决策（approve / keep-default / custom）计算最终锁定生效的各成员模型与思考强度。"""
    dec = decision.strip().lower()
    agents_cfg = config.get("agents", {})
    plan = mission.get("upgrade_plan") or {}
    plan_members = plan.get("members") if isinstance(plan.get("members"), dict) else {}
    ovr = overrides if isinstance(overrides, dict) else {}

    effective: dict[str, dict] = {}
    roles: dict[str, str] = {}
    for ag in mission["allowed_members"]:
        acfg = agents_cfg.get(ag, {})
        def_m = str(acfg.get("default_model") or "")
        def_e = str(acfg.get("default_effort") or "medium").lower()
        pm = plan_members.get(ag) if isinstance(plan_members.get(ag), dict) else {}
        role = str(pm.get("role") or mission.get("roles", {}).get(ag) or "、".join(acfg.get("capabilities", ["协作执行"]))).strip()

        if dec == "keep-default":
            chosen_m, chosen_e = def_m, def_e
        elif dec in ("approve", "custom"):
            base_m = pm.get("recommended_model") or def_m
            base_e = pm.get("recommended_effort") or def_e
            if dec == "custom" and isinstance(ovr.get(ag), dict):
                o_item = ovr[ag]
                if o_item.get("role"):
                    role = str(o_item["role"]).strip()
                base_m = o_item.get("model") or base_m
                base_e = o_item.get("effort") or base_e
            chosen_m, chosen_e, _ = _normalize_single_member_choice(ag, acfg, base_m, base_e)
        else:
            raise ValueError(f"未知决策类型：{decision}")

        effective[ag] = {
            "role": role,
            "model": chosen_m,
            "effort": chosen_e,
            "approved": True,
        }
        roles[ag] = role
    return effective, roles
