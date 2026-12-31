"""操控台的两套任务库、个人偏好与只读用量。演练不发现或调用客户端。"""
from __future__ import annotations

import copy
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

import adapters
import mesh
import policy

from .engine import open_read, Engine, StudioError

ROOT = Path(__file__).resolve().parent.parent
ROLES = {
    "claude": "关键设计与审美评审",
    "gemini": "需求拆解与协作规划",
    "codex": "工程实现与验证",
    "dsh": "独立复核与补充建议",
}
LIBS = ("demo", "live")
_AGY = re.compile(r"-(low|medium|high|xhigh|max)$")
_MODEL = re.compile(r"[A-Za-z0-9][\w.:/+@-]{0,127}")
_ID = re.compile(r"studio-[0-9a-f]{16}")


def require(condition, code="BAD_REQUEST", message="请求格式不正确。"):
    if not condition:
        raise StudioError(code, message)


def save_json(path, obj):
    """同目录替换，不在进程日志中输出偏好与会话信息。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix("." + secrets.token_hex(8) + ".tmp")
    raw = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf8")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _ready(name, cfg, folder, demo):
    a = cfg.get("agents", {}).get(name, {})
    if not a.get("enabled"):
        return False, "受限", "请先在内核配置中启用该成员。"
    if demo:
        return True, "可用", "演练成员 · 只使用模拟回执"
    try:
        # 仅检测本机入口和基础文件，不为了打开页面而启动模型、登录或查询额度。
        driver = adapters.create_adapter(name, cfg, folder)
        if isinstance(driver, adapters.AgyAdapter):
            ready = driver._binary().is_file()
        else:
            health = driver.health()
            ready = bool(health.get("ready") or health.get("binary_exists"))
        if ready:
            return True, "可用", "已找到本机入口，未验证登录和模型权限。"
    except (adapters.AdapterError, OSError, ValueError):
        pass
    if name == "dsh":
        return False, "受限", "请核对 DSH 入口、Node 和本机账户配置。"
    return False, "未安装", "未找到本机入口。配置好客户端后重启操控台。"


def catalog(cfg, folder, demo):
    result = {}
    for name, role in ROLES.items():
        a = cfg.get("agents", {}).get(name) or {}
        driver = a.get("driver", "")
        available, status, reason = _ready(name, cfg, folder, demo)
        models = [x for x in a.get("available_models") or [a.get("default_model")]
                  if isinstance(x, str) and _MODEL.fullmatch(x)]
        efforts = [x for x in a.get("available_efforts") or [a.get("default_effort")]
                   if isinstance(x, str) and re.fullmatch(r"[a-z0-9_-]{1,30}", x)]
        if driver == "agy":
            # 固定档位使用真实后缀；无后缀的调度模型由驱动显式传 --effort。
            models = [m for m in models if not _AGY.search(m) or m.rsplit("-", 1)[-1] in efforts]
        model = a.get("default_model")
        model = model if model in models else next(iter(models), "")
        effort = a.get("default_effort")
        effort = effort if effort in efforts else next(iter(efforts), "")
        if driver == "agy" and _AGY.search(model):
            effort = model.rsplit("-", 1)[1]
        if not model or not effort:
            available, status, reason = False, "受限", "缺少可执行的模型或推理档位。"
        result[name] = dict(id=name, role=role, model=model, effort=effort, driver=driver,
                            available=available, status=status, reason=reason,
                            models=models, efforts=efforts)
    return result


def valid_choice(choice, agent):
    model, effort = choice.get("model"), choice.get("effort")
    return (model in agent["models"] and effort in agent["efforts"] and
            (agent["driver"] != "agy" or not _AGY.search(model) or model.endswith("-" + effort)))


def _entry(a, enabled=False):
    return dict(id=a["id"], enabled=enabled, model=a["model"], effort=a["effort"])


def _prefs(raw, agents, *, strict=False, first=False):
    require(isinstance(raw, list) and all(isinstance(x, dict) for x in raw))
    lookup = {a["id"]: a for a in raw if isinstance(a.get("id"), str)}
    if strict:
        require(len(raw) == len(agents) and set(lookup) == set(agents))
    settings = []
    for name, agent in agents.items():
        choice = lookup.get(name, _entry(agent, agent["available"] and first))
        enabled = choice.get("enabled") is True
        if strict:
            require(type(choice.get("enabled")) is bool)
            require(not enabled or agent["available"], "UNAVAILABLE", "请先检查所选成员的本机入口。")
            require((not agent["available"] and not enabled) or valid_choice(choice, agent),
                    "INVALID_MODEL", "所选模型或强度不可用，请刷新。")
        if valid_choice(choice, agent):
            settings.append(_entry(choice, enabled and agent["available"]))
        else:
            # 客户端配置变化时，不静默切换到其他可计费模型。
            settings.append(_entry(agent, False))
    return settings


def _library_count(db_path):
    if not db_path.is_file():
        return 0
    with closing(open_read(db_path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='missions'").fetchone():
            return 0
        return db.execute("SELECT count(*) FROM missions").fetchone()[0]


def _finite_pct(x):
    return round(100 * x, 2) if type(x) in (int, float) and 0 <= x <= 1 else None


def quota_data(cfg, folder):
    """只取手动查询的数值与来源，不向前端回传 CLI 原文、账户或路径。"""
    items = []
    enabled = {k for k, v in cfg["agents"].items() if v.get("enabled")}
    agy = next((n for n in ("gemini", "claude") if n in enabled and cfg["agents"][n].get("driver") == "agy"), None)
    if agy:
        try:
            result = adapters.create_adapter(agy, cfg, folder).check_quota()
            data = result.get("data", {}) if result.get("ok") else {}
            for key in ("command", "data"):
                if isinstance(data.get(key), dict):
                    data = data[key]
            for group in data.get("groups", []):
                name = str(group.get("name", ""))
                if not re.fullmatch(r"[\w .()/+-]{1,64}", name):
                    continue
                agent = "claude" if "claude" in name.lower() else "gemini"
                if agent == "claude" and cfg["agents"].get(agent, {}).get("driver") == "claude-code":
                    continue
                # 未单独归属的桶保留官方名称，不给每个成员重复计算额度。
                for bucket in group.get("buckets", []):
                    window = str(bucket.get("window") or bucket.get("id") or "")
                    if not re.fullmatch(r"[\w ./+-]{1,48}", window):
                        continue
                    pct = _finite_pct(bucket.get("remaining_fraction"))
                    items.append(dict(id=agent, label=name + " · " + window,
                                      source="Antigravity · agy usage", remainingPercent=pct,
                                      value="未上报" if pct is None else f"剩余 {pct:g}%",
                                      updated=int(time.time() * 1000)))
        except Exception:
            pass
        if not items:
            items.append(dict(id=agy, label="订阅额度", source="Antigravity · agy usage",
                              remainingPercent=None, value="未获取，请检查登录", updated=None))
    if "dsh" in enabled:
        d = policy.read_local_dsh_quota(cfg)
        val, stamp = d.get("balance_cny"), d.get("updated_at_ms")
        items.append(dict(id="dsh", label="余额", source="DSH 本机快照",
                          value=f"¥ {val:.2f}" if val is not None else "未上报",
                          remainingPercent=None, updated=stamp if type(stamp) is int else None))
    if "codex" in enabled:
        items.append(dict(id="codex", label="订阅额度", source="Codex 本机客户端",
                          remainingPercent=None, value="未上报", updated=None))
    return items


class Runtime:
    def __init__(self, home: Path, root: Path = ROOT, *, engine=Engine, config_dir=None):
        self.home, self.root = Path(home).resolve(), Path(root).resolve()
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self._quota_lock = threading.Lock()
        self.prefs_file = self.home / "prefs.json"
        self.demo_project = str(Path(self.home.anchor) / "QuadBody" / "Demo")
        example = self.root / "config.example.json"
        # 独立副本可显式复用已安装内核的配置；不搜索磁盘、不复制个人配置。
        self.live_folder = Path(config_dir).resolve() if config_dir is not None else self.root
        real = self.live_folder / "config.json"
        require(config_dir is None or real.is_file(), "SETUP_REQUIRED", "指定的配置目录没有 config.json。")
        folders = {"live": self.live_folder, "demo": self.root}
        live_cfg, _, live_db, _ = mesh.load_runtime(real if real.is_file() else example)
        demo_cfg, _, _, _ = mesh.load_runtime(example)
        self.cfg = {"demo": demo_cfg, "live": live_cfg}
        self.paths = {"live": live_db, "demo": self.home / "demo.sqlite3"}
        require(self.paths["live"] != self.paths["demo"], "CONFLICT", "本机库与演练库必须分离。")
        self.catalog = {k: catalog(c, folders[k], k == "demo") for k, c in self.cfg.items()}
        # 两套驱动分开探测；只向网页返回目录摘要，不暴露本机路径。
        self._claude_profiles = {}
        self._claude_choices = {}
        original = live_cfg.get("agents", {}).get("claude", {})
        preferred = original.get("driver")
        self._source_default = preferred if real.is_file() else "auto"
        if preferred in ("agy", "claude-code"):
            profiles = {
                "agy": demo_cfg["agents"].get("claude", {}),
                "claude-code": dict(driver="claude-code", binary="", default_model="sonnet",
                                    available_models=["sonnet", "opus"], default_effort="medium",
                                    available_efforts=["low", "medium", "high"]),
            }
            profiles[preferred] = original
            for driver, profile in profiles.items():
                if profile.get("driver") != driver:
                    continue
                candidate = dict(profile, enabled=original.get("enabled", False))
                if "capabilities" in original:
                    candidate["capabilities"] = original["capabilities"]
                self._claude_profiles[driver] = candidate
                if driver == preferred:
                    entry = self.catalog["live"]["claude"]
                else:
                    entry = catalog({"agents": {"claude": candidate}}, self.live_folder, False)["claude"]
                self._claude_choices[driver] = dict(entry, enabled=False)
            # 两者均可用时保留既有入口；不要在一次调用失败后切到另一账户重试。
            auto = next((d for d in (preferred, "claude-code", "agy")
                         if self._claude_choices.get(d, {}).get("available")), preferred)
            self._claude_choices["auto"] = self._claude_choices[auto]
        self._load()
        self.quota = []
        self.engines = {k: engine(self.paths[k], self.effective(k), folders[k],
                                  state_dir=self.home, demo=k == "demo") for k in LIBS}
        self._seed()

    def _claude_catalog(self, source):
        require(isinstance(source, str) and source in self._claude_choices,
                "INVALID_DRIVER", "请选择有效的 Claude 接入方式。")
        entry = dict(self._claude_choices[source], sources=self._claude_choices)
        return {**self.catalog["live"], "claude": entry}

    def _apply_source(self, source, agents):
        self.claude_source = source
        self.catalog["live"] = agents
        driver = agents["claude"]["driver"]
        self.cfg["live"]["agents"]["claude"] = self._claude_profiles[driver]

    def _load(self):
        data = json.loads(self.prefs_file.read_text("utf8")) if self.prefs_file.exists() else {}
        require(isinstance(data, dict))
        self.claude_source = None
        invalid_source = False
        if self._claude_choices:
            source = data.get("claudeSource", self._source_default)
            invalid_source = not isinstance(source, str) or source not in self._claude_choices
            if invalid_source:
                source = self._source_default
            self._apply_source(source, self._claude_catalog(source))
        self.version = int(data.get("version", 0))
        self.common = dict(theme=data.get("theme", "system"), library=data.get("library", "demo"),
                           reduceMotion=data.get("reduceMotion", False), shareTitles=data.get("shareTitles") is True)
        require(self.common["library"] in LIBS and self.common["theme"] in ("system", "light", "dark"))
        self.setup = {"demo": True, "live": data.get("setup") is True}
        self.settings = {k: _prefs(data.get(k, []), self.catalog[k], first=k not in data) for k in LIBS}

        if invalid_source:
            # 未知旧入口只用于恢复界面，不自动启用可计费调用。
            for member in self.settings["live"]:
                if member["id"] == "claude":
                    member["enabled"] = False

    def _seed(self):
        actors = [dict(id=a, role=m["role"], model=m["model"], effort=m["effort"])
                  for a, m in self.catalog["demo"].items() if a in ("codex", "dsh")]
        if not self.engines["demo"].tasks() and all(v["enabled"] for v in self.settings["demo"]):
            self.engines["demo"].command("create", dict(
                title="第一次协作 · 检查项目说明", goal="先由 DSH 检查项目说明，再由 Codex 汇总修改建议。",
                criteria="给出一条问题和一条可执行建议。\n只读，不改动文件。",
                workspace=self.demo_project, controller="codex", members=actors,
                mode="read-only", allow=[]), "demo-welcome-v1")

    def effective(self, lib):
        cfg = copy.deepcopy(self.cfg[lib])
        limits = cfg.setdefault("limits", {})
        normal = limits.get("default_timeout", 180)
        # 普通命令行的出厂值 180 秒偏短。尊重另行指定的短限时及专用配置。
        timeout = limits.get("studio_timeout", 1200 if normal == 180 else normal)
        require(type(timeout) is int and 1 <= timeout <= 43200,
                "INVALID_TIMEOUT", "请将操控台单次等待时间设为 1 至 43200 秒。")
        limits["default_timeout"] = timeout
        limits["lease_ttl_seconds"] = max(timeout + 180, limits.get("lease_ttl_seconds", 300))
        for a in self.settings[lib]:
            name = a["id"]
            if name not in cfg["agents"]:
                continue
            item = cfg["agents"][name]
            item["available"] = self.catalog[lib][name]["available"]
            item["enabled"] = bool(item["available"] and a["enabled"] and self.setup[lib])
            item["available_models"] = self.catalog[lib][name]["models"]
            # 分析阶段读取运行时默认值，不应在选定 Opus 后仍按 Sonnet 计费调用。
            if lib == "live" and name == "claude" and item["enabled"]:
                item.update(default_model=a["model"], default_effort=a["effort"])
            # 其他驱动保持原始默认值；DSH 用它来判断是否需要临时参数。
        return cfg

    def snapshot(self, lib):
        with self.lock:
            opts = self.settings[lib]
            tasks = self.engines[lib].tasks()
            if lib == "demo":
                for task in tasks:
                    task["workspace"] = "演练项目（隔离）"
            return dict(library=lib, tasks=tasks, agents=[{**self.catalog[lib][o["id"]], **o} for o in opts],
                        setup=self.setup[lib], prefs={**self.common, "agents": opts,
                            **({"claudeSource": self.claude_source} if lib == "live" and self.claude_source else {})},
                        prefVersion=self.version, quota=self.quota if lib == "live" else [],
                        defaultWorkspace="演练项目（隔离）" if lib == "demo" else "",
                        legacyCount=max(0, _library_count(self.paths[lib]) - len(tasks)))

    def preferences(self, lib, data, expected):
        with self.lock:
            require(type(expected) is int and expected == self.version, "STALE_VERSION",
                    "偏好已在另一窗口更新。请重新打开设置后核对。")
            require(isinstance(data, dict) and data.get("theme") in ("system", "light", "dark")
                    and data.get("library") in LIBS and type(data.get("reduceMotion")) is bool)
            agents = self.catalog[lib]
            source = self.claude_source
            if lib == "live" and self._claude_choices:
                source = data.get("claudeSource", source)
                agents = self._claude_catalog(source)
                if agents["claude"]["driver"] != self.catalog[lib]["claude"]["driver"]:
                    require(not self.engines[lib].busy(), "BUSY", "请等当前任务结束后再切换 Claude 入口。")
            opts = _prefs(data.get("agents"), agents, strict=True)
            settings = {**self.settings, lib: opts}
            common = {k: data[k] for k in ("library", "theme", "reduceMotion")}
            require(type(data.get("shareTitles", False)) is bool)
            common["shareTitles"] = data.get("shareTitles", False)
            setup = {**self.setup, lib: True}
            version = self.version + 1
            save_json(self.prefs_file, dict(**settings, **common, setup=setup["live"], version=version,
                                            claudeSource=source))
            if lib == "live" and self._claude_choices:
                self._apply_source(source, agents)
            self.common, self.version, self.settings, self.setup = common, version, settings, setup
            self.engines[lib].update_config(self.effective(lib))
            if lib == "live":
                self.quota = []
            return dict(version=version)

    def refresh_quota(self, lib):
        require(lib == "live" and self.setup[lib], "NOT_ENABLED", "请先确认本机成员。")
        require(self._quota_lock.acquire(False), "BUSY", "正在更新额度。")
        try:
            with self.lock:
                cfg, version = self.effective("live"), self.version
            values = quota_data(cfg, self.live_folder)
            with self.lock:
                if version == self.version:
                    self.quota = values
                return dict(items=len(values))
        finally:
            self._quota_lock.release()

    def command(self, lib, op, payload, request_id, expected):
        with self.lock:
            require(self.setup[lib], "SETUP_REQUIRED", "请先在设置里核对本机成员并保存。")
            if lib == "demo" and op == "create":
                payload = {**payload, "workspace": self.demo_project}
            return self.engines[lib].command(op, payload, request_id, expected)

    def approval_version(self, lib) -> int:
        return self.engines[lib].approval_version()

    def busy(self):
        return any(engine.busy() for engine in self.engines.values())

    def close(self):
        for engine in self.engines.values():
            engine.close()
