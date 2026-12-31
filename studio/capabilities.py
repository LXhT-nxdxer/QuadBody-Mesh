"""协作权限能力声明与拒绝降级。

这里描述的是当前工作台适配器，不是底层客户端的理论全部能力。禁止仅凭 CLI
参数存在便宣称已实现审批转接、运行时拦截或完全访问；新增能力需要独立测试。
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType


class CapabilityError(ValueError):
    """某一请求无法按原样执行。不得捕获后改用默认权限继续执行。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Capability:
    driver: str
    legacy_modes: tuple[str, ...]
    leader_approval_modes: tuple[str, ...]
    worker_full_access: bool
    approval_relay: bool
    runtime_interception: bool
    verified_reasons: tuple[str, ...]
    cli_indications: tuple[str, ...]


# 空列表意味着工作台未集成，而非服务端能力不存在。
# AGY 的 plan 是客户端模式而非系统级只读隔离；不得将 legacy_modes 误称为安全边界。
_CAPABILITIES = MappingProxyType({
    'codex': Capability(
        'codex', ('read-only', 'edit'), ('request', 'assist', 'full'), True, True, False,
        ('审批接口已接入 AppServerTransport 与 ApprovalBroker；旧适配器仍沿用原沙箱策略。',),
        ('本机 CLI 帮助列出 danger-full-access 和 on-request；真实客户端端到端执行尚未验证。',)),
    'dsh': Capability(
        'dsh', ('read-only', 'edit'), (), False, False, False,
        ('当前 headless 适配器使用 read-only 或 workspace-write，并使用审批策略 never。',),
        ('本机 CLI 帮助列出 ask 和 never；运行中转交审批和完整权限尚未证实。',)),
    'gemini': Capability(
        'agy', ('read-only', 'edit'), (), False, False, False,
        ('当前适配器使用 plan 或 accept-edits；plan 不是系统级只读沙箱。',),
        ('本机 agy 帮助列出跳过工具权限询问的参数；不等于操作系统完全权限。',)),
    'claude': Capability(
        'agy', ('read-only', 'edit'), (), False, False, False,
        ('当前适配器使用 plan 或 accept-edits；plan 不是系统级只读沙箱。',),
        ('本机 agy 帮助列出跳过工具权限询问的参数；不等于操作系统完全权限。',)),
})

MEMBERS = tuple(_CAPABILITIES)
LEADER_MODES = ('request', 'assist', 'full')


def describe(member: str, config=None) -> dict:
    """返回可序列化且无法反向修改内部声明的公开能力摘要，不泄露路径或账户。"""
    cap = _CAPABILITIES.get(member) if isinstance(member, str) else None
    if member == "claude" and config and config.get("agents", {}).get("claude", {}).get("driver") == "claude-code":
        cap = Capability("claude-code", ("read-only", "edit"), (), False, False, False,
                         ("原生 CLI 通过工具列表和文件快照核查，非系统级隔离。",), ())
    if cap is None:
        raise CapabilityError('UNKNOWN_MEMBER', '未识别的智能体。')
    return {
        'member': member,
        'driver': cap.driver,
        'legacyModes': list(cap.legacy_modes),
        'leaderApprovalModes': list(cap.leader_approval_modes),
        'workerFullAccess': cap.worker_full_access,
        'approvalRelay': cap.approval_relay,
        'runtimeInterception': cap.runtime_interception,
        'reasons': list(cap.verified_reasons),
        'cliIndications': list(cap.cli_indications),
    }


def negotiate(*, leader: str, workers: list[str], leader_mode: str) -> dict:
    """对真实任务做严格准入，返回决策但绝不发起调用、修改设置或静默降档。

    leader_modes/request/assist/full 表示用户希望的审批体验，不直接映射旧只读/编辑。
    workers 不包含首脑；首脑是否是任务执行者不由这一检查隐式推断。
    即便 workers 为空，首脑模式也必须经由适配器真实支持才能成功。
    """
    if not isinstance(leader, str) or leader not in _CAPABILITIES:
        raise CapabilityError('UNKNOWN_MEMBER', '请选择可识别的首脑。')
    if not isinstance(leader_mode, str) or leader_mode not in LEADER_MODES:
        raise CapabilityError('INVALID_MODE', '请选择有效的首脑审批方式。')
    if not isinstance(workers, list) or len(workers) > len(MEMBERS) - 1:
        raise CapabilityError('INVALID_MEMBERS', '请检查子智能体列表。')
    if any(not isinstance(w, str) or w not in _CAPABILITIES for w in workers):
        raise CapabilityError('UNKNOWN_MEMBER', '子智能体列表包含未知成员。')
    if leader in workers or len(workers) != len(set(workers)):
        raise CapabilityError('INVALID_MEMBERS', '子智能体不能重复或与首脑重复。')
    cap = _CAPABILITIES[leader]
    problems = []
    if leader_mode not in cap.leader_approval_modes:
        problems.append('首脑所选审批档位尚未接入并验证。')
    # 请求/帮我批准必须有真实的审批事件桥。仅将 ask 传给进程不构成可交互审批。
    if leader_mode in ('request', 'assist') and not cap.approval_relay:
        problems.append('首脑审批申请的转交通道尚未接入并验证。')
    for worker in workers:
        if not _CAPABILITIES[worker].worker_full_access:
            problems.append(f'{worker} 的子智能体完全权限尚未接入并验证。')
    if problems:
        raise CapabilityError('UNSUPPORTED_CONFIGURATION', ' '.join(problems))
    return {
        'leader': leader,
        'leaderMode': leader_mode,
        'workers': list(workers),
        'supported': True,
        'runtimeInterception': all(_CAPABILITIES[w].runtime_interception for w in workers),
    }
