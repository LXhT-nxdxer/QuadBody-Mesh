"""抗软件更新自愈中心：零硬编码版本路径发现、模型改名同档兜底、握手瞬断判定与多端 Skill 同步。

核心保证：
1. 无论微软商店自动升级 OpenAI.Codex / CodexPrimaryRuntime，还是 agy / DSH 更新路径，
   均能动态自动发现最新版本，避免历史路径失效导致智能体断联。
2. 模型改名/下线兜底严格限制在“同模型族 + 同思考强度后缀”内，绝不静默提档绕过用户思考强度审批制。
3. 瞬断重试仅限 0 文件改动的网络握手/TLS EOF 错误，且最多 1 次。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import urllib.request

_MODELS_CACHE: dict[str, tuple[float, list[str]]] = {}
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

TRANSIENT_ERROR_MARKERS = (
    ": eof",
    "unexpected eof",
    "connection reset",
    "tls handshake timeout",
    "broken pipe",
    "i/o timeout",
    "temporary failure in name resolution",
    "oauth2.googleapis.com/token",
    "googleapis.com/oauth2/v2/userinfo",
)

MODEL_ERROR_MARKERS = (
    "unknown model",
    "model not found",
    "invalid model",
    "unsupported model",
    "not available",
)


def detect_system_proxy_env(env: dict[str, str]) -> dict[str, str]:
    """动态读取 Windows WinINet 系统代理并仅透传给子进程，绝不修改全局环境变量。"""
    out: dict[str, str] = {}
    if not any(env.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")):
        proxies = urllib.request.getproxies()
        http_p = proxies.get("http")
        https_p = proxies.get("https") or http_p
        if http_p:
            out["HTTP_PROXY"] = http_p
            out["http_proxy"] = http_p
        if https_p:
            out["HTTPS_PROXY"] = https_p
            out["https_proxy"] = https_p
        if out and not env.get("NO_PROXY") and not env.get("no_proxy"):
            out["NO_PROXY"] = "localhost,127.0.0.1,::1"
            out["no_proxy"] = "localhost,127.0.0.1,::1"
    return out


def discover_appx_binary(package_pattern: str, rel_subpath: str, workspace: Path | None = None) -> str | None:
    """通过 Get-AppxPackage 自动发现微软商店最新版可执行文件（绕过 WindowsApps 不可列目录权限限制）。"""
    if os.name != "nt":
        return None
    ws = workspace.resolve() if workspace else None
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not ps.is_file():
        return None
    try:
        res = subprocess.run(
            [
                str(ps),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                f"Get-AppxPackage {package_pattern} | Sort-Object Version | ForEach-Object {{ $_.InstallLocation }}",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            creationflags=NO_WINDOW_FLAGS,
        )
    except Exception:
        return None
    if res.returncode != 0:
        return None
    valid: list[Path] = []
    for line in res.stdout.splitlines():
        loc = line.strip()
        if not loc:
            continue
        cand = Path(loc) / rel_subpath
        if cand.is_absolute() and cand.is_file():
            if ws is None or not cand.resolve().is_relative_to(ws):
                valid.append(cand)
    return str(valid[-1]) if valid else None


def discover_agy_binary(agent_cfg: dict) -> Path | None:
    raw = agent_cfg.get("binary", "")
    if raw and Path(raw).is_file():
        return Path(raw)
    default_bin = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
    if default_bin.is_file():
        return default_bin
    which_bin = shutil.which("agy")
    if which_bin and Path(which_bin).is_file():
        return Path(which_bin)
    return None


def discover_codex_binary(agent_cfg: dict, workspace: Path | None = None) -> Path | None:
    ws = workspace.resolve() if workspace else None
    raw = agent_cfg.get("binary", "")
    if raw:
        p = Path(raw)
        if p.is_absolute() and p.is_file() and (ws is None or not p.resolve().is_relative_to(ws)):
            return p
    found = discover_appx_binary("OpenAI.Codex*", r"app\resources\codex.exe", ws)
    if found:
        return Path(found)
    which_bin = shutil.which("codex")
    if which_bin and Path(which_bin).is_file():
        p = Path(which_bin)
        if ws is None or not p.resolve().is_relative_to(ws):
            return p
    return None


def discover_dsh_node(agent_cfg: dict, workspace: Path | None = None) -> str | None:
    ws = workspace.resolve() if workspace else None
    configured = agent_cfg.get("node", "")
    if configured:
        p = Path(configured)
        if p.is_absolute() and p.is_file() and (ws is None or not p.resolve().is_relative_to(ws)):
            return str(p)
    found = discover_appx_binary("OpenAI.CodexPrimaryRuntime*", r"dependencies\node\bin\node.exe", ws)
    if found:
        return found
    fallback = agent_cfg.get("fallback_node", "")
    if fallback:
        fp = Path(fallback)
        if fp.is_absolute() and fp.is_file() and (ws is None or not fp.resolve().is_relative_to(ws)):
            return str(fp)
    which_node = shutil.which("node")
    if which_node and Path(which_node).is_file():
        p = Path(which_node)
        if ws is None or not p.resolve().is_relative_to(ws):
            return str(p)
    return None


def discover_dsh_home(config: dict) -> Path | None:
    env_home = os.environ.get("DSH_HOME", "").strip()
    if env_home and Path(env_home).is_dir():
        return Path(env_home)
    snap = config.get("quota_sources", {}).get("dsh_snapshots", "")
    if snap:
        cand = Path(snap).resolve().parent.parent
        if cand.is_dir():
            return cand
    home_dot = Path.home() / ".dsh"
    if home_dot.is_dir():
        return home_dot
    return None


def discover_dsh_entry(agent_cfg: dict, config: dict) -> Path | None:
    raw = agent_cfg.get("entry", "")
    if raw and Path(raw).is_file():
        return Path(raw)
    dsh_home = discover_dsh_home(config)
    if dsh_home:
        # 典型目录结构：DeepSeek_Harness/插件/dsh -> DeepSeek_Harness/npm/npm-global/node_modules/@deepseek-ai/dsh/lib/bin.js
        cand = dsh_home.parent.parent / "npm" / "npm-global" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
        if cand.is_file():
            return cand
    return None


def discover_codex_home(config: dict) -> Path | None:
    raw = config.get("agents", {}).get("codex", {}).get("codex_home", "")
    if raw and Path(raw).is_dir():
        return Path(raw)
    env_h = os.environ.get("CODEX_HOME", "").strip()
    if env_h and Path(env_h).is_dir():
        return Path(env_h)
    home_dot = Path.home() / ".codex"
    if home_dot.is_dir():
        return home_dot
    return None


def is_transient_network_error(error_text: str, changed_files: list[str] | None = None) -> bool:
    """仅当工作区零改动且属于明确的网络握手/EOF 瞬断错误时返回 True。"""
    if changed_files:
        return False
    low = (error_text or "").lower()
    return any(marker in low for marker in TRANSIENT_ERROR_MARKERS)


def is_model_unavailable_error(error_text: str) -> bool:
    low = (error_text or "").lower()
    return any(marker in low for marker in MODEL_ERROR_MARKERS)


def list_live_agy_models(agy_binary: Path, ttl_seconds: int = 600) -> list[str]:
    """带 10 分钟缓存读取 agy models 最新可用模型 ID 列表。"""
    key = str(agy_binary)
    now = time.monotonic()
    cached = _MODELS_CACHE.get(key)
    if cached and (now - cached[0]) < ttl_seconds:
        return cached[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTIGRAVITY_", "CODEX_THREAD_"))}
    env.update(detect_system_proxy_env(env))
    try:
        proc = subprocess.run(
            [str(agy_binary), "models"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            check=False,
            creationflags=NO_WINDOW_FLAGS,
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    models = []
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        mid = s.split("\t")[0].split()[0].strip()
        if mid and not mid.lower().startswith("fetching"):
            models.append(mid)
    if models:
        _MODELS_CACHE[key] = (now, models)
    return models


def resolve_same_effort_fallback_model(
    requested_model: str,
    available_models: list[str],
    agent_name: str,
) -> str | None:
    """当某模型改名或下线时，在同族且严格同思考强度后缀内寻找替代模型（绝不私自提档）。"""
    if not requested_model or not available_models:
        return None
    req = requested_model.strip().lower()
    if req in [m.lower() for m in available_models]:
        return next(m for m in available_models if m.lower() == req)

    efforts = ("xhigh", "high", "medium", "low")
    req_effort = next((e for e in efforts if req.endswith("-" + e)), None)

    def _matches_effort_tier(ml: str) -> bool:
        if req_effort:
            return ml.endswith("-" + req_effort)
        # 无强度后缀的模型（如 orchestrator）严禁落入带任意强度后缀的模型
        return not any(ml.endswith("-" + e) for e in efforts)

    family_keywords = []
    for kw in ("neon", "carbon", "helium", "hydrogen", "sonnet", "opus", "orchestrator"):
        if kw in req:
            family_keywords.append(kw)
    prefix = "claude-" if agent_name == "claude" else "gemini-"

    # 1. 同族 + 严格同思考强度后缀
    for m in available_models:
        ml = m.lower()
        if not ml.startswith(prefix) or not _matches_effort_tier(ml):
            continue
        if family_keywords and any(kw in ml for kw in family_keywords):
            return m
    # 2. 同品牌前缀 + 严格同思考强度后缀（降级到同档其他可用型号，不提档）
    for m in available_models:
        ml = m.lower()
        if ml.startswith(prefix) and _matches_effort_tier(ml):
            return m
    return None


def get_skill_sync_targets(config: dict, kernel_dir: Path) -> list[dict]:
    """列出全部本地智能体入口的 quadbody-mesh Skill 路径。"""
    src = (kernel_dir / "skills" / "quadbody-mesh" / "SKILL.md").resolve()
    targets = [
        {"name": "project_source", "path": src, "is_source": True},
        {"name": "global_agents", "path": Path.home() / ".agents" / "skills" / "quadbody-mesh" / "SKILL.md", "is_source": False},
    ]
    dsh_home = discover_dsh_home(config)
    if dsh_home:
        targets.append({"name": "dsh_skills", "path": dsh_home / "skills" / "quadbody-mesh" / "SKILL.md", "is_source": False})
    codex_home = discover_codex_home(config)
    if codex_home:
        targets.append({"name": "codex_skills", "path": codex_home / "skills" / "quadbody-mesh" / "SKILL.md", "is_source": False})
    return targets


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def run_self_heal(config_path: Path, dry_run: bool = False, sync_skills: bool = False) -> dict:
    """一键自检并自愈因软件升级导致的过期路径与多端 Skill 不同步问题（0 模型消耗）。"""
    cfg_file = config_path.resolve()
    kernel_dir = cfg_file.parent
    cfg = json.loads(cfg_file.read_text("utf-8"))
    agents = cfg.get("agents", {})
    changes: list[dict] = []
    checks: dict[str, dict] = {}

    # 1. Gemini & Claude (agy.exe)
    for name in ("gemini", "claude"):
        if not agents.get(name, {}).get("enabled") or agents[name].get("driver") == "claude-code":
            continue
        old_bin = agents[name].get("binary", "")
        found = discover_agy_binary(agents[name])
        checks[name] = {"enabled": bool(agents[name].get("enabled")), "configured": old_bin, "resolved": str(found) if found else None, "ok": bool(found)}
        if found and str(found) != old_bin:
            changes.append({"agent": name, "field": "binary", "old": old_bin, "new": str(found)})
            agents[name]["binary"] = str(found)

    # 2. Codex (Appx 自动更新发现)
    if agents.get("codex", {}).get("enabled"):
        old_bin = agents["codex"].get("binary", "")
        found = discover_codex_binary(agents["codex"], kernel_dir)
        checks["codex"] = {"enabled": bool(agents["codex"].get("enabled")), "configured": old_bin, "resolved": str(found) if found else None, "ok": bool(found)}
        if found and str(found) != old_bin:
            changes.append({"agent": "codex", "field": "binary", "old": old_bin, "new": str(found)})
            agents["codex"]["binary"] = str(found)

    # 3. DSH Node & Entry
    if agents.get("dsh", {}).get("enabled"):
        old_node = agents["dsh"].get("node", "")
        old_entry = agents["dsh"].get("entry", "")
        found_node = discover_dsh_node(agents["dsh"], kernel_dir)
        found_entry = discover_dsh_entry(agents["dsh"], cfg)
        checks["dsh"] = {
            "enabled": bool(agents["dsh"].get("enabled")),
            "node_configured": old_node,
            "node_resolved": found_node,
            "entry_configured": old_entry,
            "entry_resolved": str(found_entry) if found_entry else None,
            "ok": bool(found_node and found_entry),
        }
        if found_node and found_node != old_node:
            changes.append({"agent": "dsh", "field": "node", "old": old_node, "new": found_node})
            agents["dsh"]["node"] = found_node
        if found_entry and str(found_entry) != old_entry:
            changes.append({"agent": "dsh", "field": "entry", "old": old_entry, "new": str(found_entry)})
            agents["dsh"]["entry"] = str(found_entry)

    config_updated = False
    if changes and not dry_run:
        tmp = cfg_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cfg_file)
        config_updated = True

    # 4. 多端 Skill 同步检查
    skill_targets = get_skill_sync_targets(cfg, kernel_dir)
    src_path = skill_targets[0]["path"]
    src_hash = _sha256_file(src_path)
    skill_report: list[dict] = []
    for t in skill_targets:
        p = t["path"]
        h = _sha256_file(p)
        synced = False
        if not t["is_source"] and sync_skills and not dry_run and src_path.is_file() and h != src_hash:
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, p)
            h = _sha256_file(p)
            synced = True
        skill_report.append(
            {
                "name": t["name"],
                "path": str(p),
                "exists": p.is_file(),
                "matches_source": bool(src_hash and h == src_hash),
                "synced_now": synced,
            }
        )

    return {
        "ok": all(v.get("ok") for v in checks.values()),
        "dry_run": dry_run,
        "config_updated": config_updated,
        "healed_changes": changes,
        "agent_checks": checks,
        "skills": skill_report,
        "proxy_detected": detect_system_proxy_env({}),
    }
