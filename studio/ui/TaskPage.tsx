import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowLeftRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Cpu,
  Crown,
  ExternalLink,
  FileText,
  Folder,
  Gauge,
  GitBranch,
  History,
  Info,
  ListChecks,
  Loader2,
  Lock,
  MoreHorizontal,
  Network,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Users,
  X,
  XCircle,
} from 'lucide-react';
import {
  type Action,
  type Agent,
  type ApprovalDecision,
  type Draft,
  type Id,
  type Item,
  type Member,
  type PendingApproval,
  type Task,
  type TaskProps,
  counts,
  effortLabel,
  excludedMembers,
  families,
  levels,
  modelFamily,
  names,
  needs,
  pickConfig,
  tasksUsage,
} from './contract';
import './task.css';

type TabKey = 'overview' | 'tree' | 'git' | 'events' | 'usage';
type FrameTabKey = 'tree' | 'git' | 'events';
type TopPanel = 'append' | 'handoff' | 'resume' | 'complete' | 'cancel' | null;

const DEFAULT_FALLBACK_CRITERIA = '按任务目标逐项核对，给出可检查的结果，说明未完成事项。';

// 状态视觉与语义定义（统一采用 图标 + 文字）
function TaskStateBadge({ state }: { state: string }) {
  switch (state) {
    case 'PENDING_APPROVAL':
      return (
        <span className="tp-badge tp-badge-pending">
          <Clock size={12} aria-hidden="true" />
          <span>待审批</span>
        </span>
      );
    case 'ACTIVE':
      return (
        <span className="tp-badge tp-badge-active">
          <Loader2 size={12} className="tp-spin" aria-hidden="true" />
          <span>进行中</span>
        </span>
      );
    case 'PAUSED':
      return (
        <span className="tp-badge tp-badge-paused">
          <Pause size={12} aria-hidden="true" />
          <span>已暂停</span>
        </span>
      );
    case 'CHECK_REQUIRED':
      return (
        <span className="tp-badge tp-badge-check">
          <ShieldAlert size={12} aria-hidden="true" />
          <span>需核查</span>
        </span>
      );
    case 'COMPLETED':
      return (
        <span className="tp-badge tp-badge-done">
          <CheckCircle2 size={12} aria-hidden="true" />
          <span>已完结</span>
        </span>
      );
    case 'CANCELLED':
      return (
        <span className="tp-badge tp-badge-muted">
          <XCircle size={12} aria-hidden="true" />
          <span>已取消</span>
        </span>
      );
    default:
      return (
        <span className="tp-badge tp-badge-muted">
          <Info size={12} aria-hidden="true" />
          <span>{state}</span>
        </span>
      );
  }
}

function ItemStateBadge({ state, hasDeps }: { state: string; hasDeps?: boolean }) {
  switch (state) {
    case 'QUEUED':
      return (
        <span className="tp-badge tp-badge-muted">
          <Clock size={12} aria-hidden="true" />
          <span>{hasDeps ? '排队 · 等前置' : '已排队'}</span>
        </span>
      );
    case 'RUNNING':
      return (
        <span className="tp-badge tp-badge-active">
          <Loader2 size={12} className="tp-spin" aria-hidden="true" />
          <span>执行中</span>
        </span>
      );
    case 'READY_FOR_REVIEW':
      return (
        <span className="tp-badge tp-badge-review">
          <AlertTriangle size={12} aria-hidden="true" />
          <span>待验收</span>
        </span>
      );
    case 'CHECK_REQUIRED':
      return (
        <span className="tp-badge tp-badge-check">
          <ShieldAlert size={12} aria-hidden="true" />
          <span>需核查</span>
        </span>
      );
    case 'ACCEPTED':
      return (
        <span className="tp-badge tp-badge-done">
          <CheckCircle2 size={12} aria-hidden="true" />
          <span>已验收</span>
        </span>
      );
    case 'REWORK_REQUESTED':
      return (
        <span className="tp-badge tp-badge-muted">
          <RotateCcw size={12} aria-hidden="true" />
          <span>已返工</span>
        </span>
      );
    case 'CANCELLED':
      return (
        <span className="tp-badge tp-badge-muted">
          <XCircle size={12} aria-hidden="true" />
          <span>已取消</span>
        </span>
      );
    default:
      return (
        <span className="tp-badge tp-badge-muted">
          <Info size={12} aria-hidden="true" />
          <span>{state}</span>
        </span>
      );
  }
}

function MemberChip({ id, suffix }: { id: Id; suffix?: string }) {
  return (
    <span className="tp-member-chip" data-member={id}>
      <span className="tp-member-dot" aria-hidden="true" />
      <span>{names[id]}</span>
      {suffix ? <span>· {suffix}</span> : null}
    </span>
  );
}

function LibraryBadge({ library }: { library: 'demo' | 'live' }) {
  if (library === 'demo') {
    return <span className="tp-lib-demo">演练 · 不调用模型</span>;
  }
  return (
    <span className="tp-lib-live">
      <span className="tp-live-dot" aria-hidden="true" />
      <span>本机</span>
    </span>
  );
}

function CostTag({ library }: { library: 'demo' | 'live' }) {
  if (library === 'demo') {
    return <span className="tp-lib-demo">演练不计费</span>;
  }
  return <span className="tp-cost-unknown">费用未知</span>;
}

// 严格区分 0 与未上报（null）
function TokenValue({ tokens, withUnit }: { tokens: number | null; withUnit?: boolean }) {
  if (tokens === null) {
    return (
      <span className="tp-unreported" title="未上报" aria-label="未上报">
        —
      </span>
    );
  }
  const text = tokens === 0 ? '0' : tokens.toLocaleString('zh-CN');
  return <span>{withUnit ? `${text} Token` : text}</span>;
}

function formatTime(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return '—';
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatElapsed(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec)) return '—';
  const whole = Math.max(0, Math.round(sec));
  if (whole < 60) return `${whole} 秒`;
  const mins = Math.floor(whole / 60);
  const rem = whole % 60;
  if (mins < 60) return rem > 0 ? `${mins} 分 ${rem} 秒` : `${mins} 分`;
  const hrs = Math.floor(mins / 60);
  const remMin = mins % 60;
  return remMin > 0 ? `${hrs} 小时 ${remMin} 分` : `${hrs} 小时`;
}

function splitCriteria(criteria: string): string[] {
  return criteria
    .split(/\r?\n/)
    .map(s => s.replace(/^[-*•\d.)\s]+/, '').trim())
    .filter(Boolean);
}

function isCustomCriteria(criteria: string): boolean {
  const trimmed = criteria.trim();
  return Boolean(trimmed) && trimmed !== DEFAULT_FALLBACK_CRITERIA;
}

function cloneMembers(members: Member[]): Member[] {
  return members.map(m => ({ id: m.id, role: m.role, model: m.model, effort: m.effort }));
}

function pickInitialTab(task: Task): TabKey {
  if (task.state === 'PENDING_APPROVAL') return 'overview';
  if (needs(task)) return 'overview';
  if (task.state === 'ACTIVE') return 'tree';
  return 'overview';
}

function getErrorText(err: unknown): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  if (typeof err === 'string' && err.trim()) return err.trim();
  return '操作未能完成，已保留当前表单内容，请确认状态后重试。';
}

// 计算验收当前项对下游排队节点的影响
function getDownstreamImpact(task: Task, item: Item) {
  const acceptedIds = new Set(task.items.filter(x => x.state === 'ACCEPTED').map(x => x.id));
  const triggeredNow = task.items.filter(
    other =>
      other.state === 'QUEUED' &&
      other.deps.includes(item.id) &&
      other.deps.every(dep => dep === item.id || acceptedIds.has(dep)),
  );
  const waitingMore = task.items.filter(
    other =>
      other.state === 'QUEUED' &&
      other.deps.includes(item.id) &&
      !triggeredNow.some(t => t.id === other.id),
  );
  const activeItems = task.items.filter(i => !['REWORK_REQUESTED', 'CANCELLED'].includes(i.state));
  const hasControllerItem = activeItems.some(i => i.actor === task.controller);
  const otherNonControllerPending = activeItems.some(
    i => i.id !== item.id && i.actor !== task.controller && i.state !== 'ACCEPTED',
  );
  const maySpawnController =
    triggeredNow.length === 0 &&
    item.actor !== task.controller &&
    !hasControllerItem &&
    !otherNonControllerPending;

  return { triggeredNow, waitingMore, maySpawnController };
}

function getAgentDefaultMember(m: Member, agent?: Agent): Member {
  if (!agent) return { id: m.id, role: m.role, model: m.model, effort: m.effort };
  return {
    id: m.id,
    role: m.role,
    model: agent.model || m.model,
    effort: agent.effort || m.effort,
  };
}

function memberMatchesDefault(m: Member, agent?: Agent): boolean {
  if (!agent) return true;
  return m.model === agent.model && m.effort === agent.effort;
}

// 反重力侧栏精简只读视图（不允许 act、不嵌 iframe、不展示敏感路径或正文）
function CompactTaskView(props: TaskProps) {
  const { task, data, dark, online, openInBrowser } = props;
  const c = useMemo(() => counts(task), [task]);
  const usage = useMemo(() => tasksUsage([task]), [task]);
  const isTerminal = task.state === 'COMPLETED' || task.state === 'CANCELLED';

  const agentMap = useMemo(() => new Map<Id, Agent>(data.agents.map(a => [a.id, a])), [data.agents]);
  const diffCount = useMemo(
    () => task.members.filter(m => !memberMatchesDefault(m, agentMap.get(m.id))).length,
    [task.members, agentMap],
  );

  const memberSummary = useMemo(() => {
    const activeItems = task.items.filter(i => !['REWORK_REQUESTED', 'CANCELLED'].includes(i.state));
    return task.members.map(m => {
      const owned = activeItems.filter(i => i.actor === m.id);
      const priority =
        owned.find(i => i.state === 'CHECK_REQUIRED') ||
        owned.find(i => i.state === 'READY_FOR_REVIEW') ||
        owned.find(i => i.state === 'RUNNING') ||
        owned.find(i => i.state === 'QUEUED') ||
        owned[owned.length - 1];
      return { member: m, item: priority };
    });
  }, [task.items, task.members]);

  const nextStepText = useMemo(() => {
    if (task.state === 'PENDING_APPROVAL') {
      return data.library === 'live'
        ? '方案待确认：仅可在完整浏览器中确认并启动本机真实调用（费用未知）。'
        : '演练方案待确认：前往浏览器确认后即可启动本地演练，不调用真实模型。';
    }
    if (task.state === 'CHECK_REQUIRED' || c.check > 0) {
      return `存在 ${c.check || 1} 项异常待核查，请前往浏览器查看详情并安排返工（异常项不可直接验收）。`;
    }
    if (task.state === 'PAUSED') {
      return c.running > 0
        ? `已暂停后续派单（仍有 ${c.running} 项在途调用执行中），请前往浏览器恢复后再继续。`
        : '任务已暂停后续派单，请前往浏览器恢复后再继续。';
    }
    if (task.state === 'ACTIVE') {
      if (c.review > 0) {
        return `有 ${c.review} 项产出待确认（后端自动验收尚待接入），请前往浏览器确认或返工。`;
      }
      if (task.canComplete) return '全部执行项已验收，可前往浏览器手动完结任务或追加派单。';
      if (c.running > 0) {
        return `正在推进中（${c.running} 项执行中，${c.queued} 项排队），可打开横向任务树实时查看。`;
      }
      return '当前无在途调用，可在浏览器中追加派单、移交首脑或完结任务。';
    }
    if (task.state === 'COMPLETED') {
      return '任务已完结并归档，可在浏览器中查看完整结果与横向任务树。';
    }
    return '任务已取消并终结，可在浏览器中查看历史记录。';
  }, [task.state, task.canComplete, data.library, c]);

  const primaryLabel = isTerminal ? '去浏览器查看' : '去浏览器确认';

  return (
    <div
      className="tp-root"
      data-dark={dark ? 'true' : 'false'}
      data-reduce-motion={data.prefs.reduceMotion ? 'true' : 'false'}
    >
      <div className="tp-compact-body">
        {!online ? (
          <div className="tp-banner tp-banner-warn" role="status">
            <div className="tp-banner-left">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>本机服务未连接，摘要可能不是最新状态。</span>
            </div>
          </div>
        ) : null}

        <section className="tp-card">
          <div className="tp-title-line">
            <h1 className="tp-title">{task.title || '未命名任务'}</h1>
          </div>
          <div className="tp-meta-line" style={{ marginTop: 8 }}>
            <TaskStateBadge state={task.state} />
            <LibraryBadge library={data.library} />
            <CostTag library={data.library} />
          </div>
          <div className="tp-meta-line" style={{ marginTop: 8 }}>
            <span>{names[task.controller]} 首脑</span>
            <span className="tp-meta-dot">·</span>
            <span>{task.members.length} 位成员</span>
            <span className="tp-meta-dot">·</span>
            <span>{task.mode === 'edit' ? '受控编辑（仅首脑）' : '只读'}</span>
          </div>
          <div className="tp-meta-line" style={{ marginTop: 4 }}>
            <span>{task.id}</span>
            <span className="tp-meta-dot">·</span>
            <span>更新于 {formatTime(task.updated)}</span>
          </div>
        </section>

        <section className={needs(task) ? 'tp-approval-card' : 'tp-card'}>
          <h2 className="tp-card-title">
            {task.state === 'PENDING_APPROVAL' ? (
              <ShieldCheck size={16} aria-hidden="true" />
            ) : c.check > 0 ? (
              <ShieldAlert size={16} aria-hidden="true" />
            ) : (
              <ListChecks size={16} aria-hidden="true" />
            )}
            <span>{task.state === 'PENDING_APPROVAL' ? '待你决定' : '当前状态'}</span>
          </h2>
          <p className="tp-pre-text" style={{ fontSize: 13 }}>
            {nextStepText}
          </p>

          {task.state === 'PENDING_APPROVAL' ? (
            <div className="tp-rules-compact">
              <Info size={14} aria-hidden="true" />
              <span>
                {diffCount > 0
                  ? `${diffCount}/${task.members.length} 位成员的档位与默认不同，请在浏览器中核对后确认。`
                  : `全部 ${task.members.length} 位成员采用本机默认档位，仅浏览器确认后启动。`}
              </span>
            </div>
          ) : null}

          <div className="tp-compact-actions">
            <button
              type="button"
              className="tp-btn tp-btn-primary"
              onClick={() => openInBrowser(task)}
            >
              <ExternalLink size={15} aria-hidden="true" />
              <span>{primaryLabel}</span>
            </button>
            <button type="button" className="tp-btn" onClick={() => openInBrowser(task, true)}>
              <Network size={15} aria-hidden="true" />
              <span>打开横向任务树</span>
            </button>
          </div>
        </section>

        {task.state !== 'PENDING_APPROVAL' ? (
          <section className="tp-card">
            <div className="tp-card-head" style={{ marginBottom: 8 }}>
              <h2 className="tp-card-title">
                <Gauge size={16} aria-hidden="true" />
                <span>进度摘要</span>
              </h2>
              <span className="tp-mono-sub">
                {c.accepted}/{c.total} 已验收
              </span>
            </div>

            {c.total > 0 ? (
              <div className="tp-seg-bar" style={{ width: '100%', marginBottom: 10 }} aria-hidden="true">
                {task.items
                  .filter(i => !['REWORK_REQUESTED', 'CANCELLED'].includes(i.state))
                  .map(i => (
                    <span
                      key={i.id}
                      className={`tp-seg ${
                        i.state === 'ACCEPTED'
                          ? 'tp-seg-accepted'
                          : i.state === 'RUNNING'
                            ? 'tp-seg-running'
                            : i.state === 'READY_FOR_REVIEW'
                              ? 'tp-seg-review'
                              : i.state === 'CHECK_REQUIRED'
                                ? 'tp-seg-check'
                                : ''
                      }`}
                    />
                  ))}
              </div>
            ) : null}

            <div className="tp-stats-row">
              {c.running > 0 ? (
                <span className="tp-stat-pill">
                  执行中 <strong>{c.running}</strong>
                </span>
              ) : null}
              {c.review > 0 ? (
                <span className="tp-stat-pill">
                  待验收 <strong>{c.review}</strong>
                </span>
              ) : null}
              {c.check > 0 ? (
                <span className="tp-stat-pill">
                  需核查 <strong>{c.check}</strong>
                </span>
              ) : null}
              <span className="tp-stat-pill">
                Token：
                <strong>
                  <TokenValue tokens={usage.tokens} />
                </strong>
              </span>
            </div>
          </section>
        ) : null}

        <section className="tp-card">
          <div className="tp-card-head" style={{ marginBottom: 8 }}>
            <h2 className="tp-card-title">
              <Users size={16} aria-hidden="true" />
              <span>协作团队</span>
            </h2>
            <span className="tp-mono-sub">{task.members.length} 位</span>
          </div>
          <div className="tp-side-members">
            {memberSummary.map(({ member, item }) => (
              <div key={member.id} className="tp-side-member" data-member={member.id}>
                <div className="tp-member-row-top">
                  <div className="tp-member-row-left">
                    <MemberChip id={member.id} />
                    {member.id === task.controller ? (
                      <span className="tp-tag tp-tag-controller">首脑</span>
                    ) : null}
                    <span className="tp-tag">{member.role}</span>
                  </div>
                  {item && task.state !== 'PENDING_APPROVAL' ? (
                    <ItemStateBadge state={item.state} hasDeps={item.deps.length > 0} />
                  ) : null}
                </div>
                <div className="tp-mono-sub">
                  {member.model} · {effortLabel(member.effort)}
                  {item ? ` · R${item.round}` : ''}
                </div>
              </div>
            ))}
          </div>
        </section>

        <div className="tp-compact-note">
          <Lock size={13} aria-hidden="true" />
          <span>
            {isTerminal
              ? '侧栏为脱敏只读摘要，完整档案与横向任务树请在浏览器中查看。'
              : '侧栏为脱敏只读视图，所有确认与变更请前往浏览器完成。'}
          </span>
        </div>
      </div>
    </div>
  );
}

// 启动前审批卡（精炼呈现事实、支持按需调整模型与强度、绝不伪造三档权限）
interface ApprovalCardProps {
  task: Task;
  library: 'demo' | 'live';
  agents: Agent[];
  draftMembers: Member[];
  customizing: boolean;
  isStale: boolean;
  baseVersion: number;
  canMutate: boolean;
  submitting: boolean;
  cancelConfirm: boolean;
  inlineError: string;
  onToggleCustom: () => void;
  onChangeMember: (id: Id, family: string, effort: string) => void;
  onResetDefault: () => void;
  onApprove: () => void;
  onOpenCancel: () => void;
  onCloseCancel: () => void;
  onConfirmCancel: () => void;
  onBackToCompose: () => void;
  onRunAnalysis: () => void;
  onApplyTriage: () => void;
  onRefreshSync: () => void;
}

function ApprovalCard(props: ApprovalCardProps) {
  const {
    task,
    library,
    agents,
    draftMembers,
    customizing,
    isStale,
    baseVersion,
    canMutate,
    submitting,
    cancelConfirm,
    inlineError,
    onToggleCustom,
    onChangeMember,
    onResetDefault,
    onApprove,
    onOpenCancel,
    onCloseCancel,
    onConfirmCancel,
    onBackToCompose,
    onRunAnalysis,
    onApplyTriage,
    onRefreshSync,
  } = props;

  const [goalExpanded, setGoalExpanded] = useState(false);
  const [goalExpandable, setGoalExpandable] = useState(false);
  const [showAllMembers, setShowAllMembers] = useState(false);
  const [showRefinedGoal, setShowRefinedGoal] = useState(true);
  const [triageDismissed, setTriageDismissed] = useState(false);
  const [triageApplied, setTriageApplied] = useState(false);
  const goalRef = useRef<HTMLParagraphElement | null>(null);
  const analysis = task.analysis ?? null;
  const analysisRunning = analysis?.status === 'running';
  const triage = analysis?.status === 'ready' ? analysis.triage : null;

  useEffect(() => {
    if (analysis?.updatedAt) {
      setTriageDismissed(false);
      setTriageApplied(false);
    }
  }, [analysis?.updatedAt]);

  const agentMap = useMemo(() => new Map<Id, Agent>(agents.map(a => [a.id, a])), [agents]);
  const goalExcludedIds = useMemo(() => excludedMembers(task.goal), [task.goal]);
  const goalExcludedSet = useMemo(() => new Set<Id>(goalExcludedIds), [goalExcludedIds]);
  const conflictMembers = useMemo(
    () => draftMembers.filter(m => goalExcludedSet.has(m.id)),
    [draftMembers, goalExcludedSet],
  );

  const diffMembers = useMemo(
    () => draftMembers.filter(m => !memberMatchesDefault(m, agentMap.get(m.id))),
    [draftMembers, agentMap],
  );
  const matchedMembers = useMemo(
    () => draftMembers.filter(m => memberMatchesDefault(m, agentMap.get(m.id))),
    [draftMembers, agentMap],
  );
  const allMatchDefault = diffMembers.length === 0;
  const actionsDisabled = !canMutate || isStale || submitting;

  useEffect(() => {
    if (goalExpanded) return;
    const el = goalRef.current;
    if (!el) return;
    const checkOverflow = () => {
      setGoalExpandable(el.scrollHeight > el.clientHeight + 2);
    };
    checkOverflow();
    window.addEventListener('resize', checkOverflow);
    return () => window.removeEventListener('resize', checkOverflow);
  }, [task.goal, goalExpanded]);

  const approveButtonLabel =
    library === 'live'
      ? `确认并开始 · ${draftMembers.length} 成员 · 费用未知`
      : '确认并开始';

  const renderMemberRow = (m: Member) => {
    const agent = agentMap.get(m.id);
    const isController = m.id === task.controller;
    const isDiff = !memberMatchesDefault(m, agent);
    const modelDiff = Boolean(agent && m.model !== agent.model);
    const effortDiff = Boolean(agent && m.effort !== agent.effort);
    const isExcludedConflict = goalExcludedSet.has(m.id);
    const familyList = agent ? families(agent) : [];
    const currentFamily = agent ? modelFamily(agent, m.model) : m.model;
    const effectiveFamilies =
      currentFamily && !familyList.includes(currentFamily)
        ? [currentFamily, ...familyList]
        : familyList;
    const levelList = agent ? levels(agent, currentFamily) : [];
    const effectiveLevels =
      m.effort && !levelList.includes(m.effort) ? [m.effort, ...levelList] : levelList;

    return (
      <div key={m.id} className="tp-member-row" data-member={m.id}>
        <div className="tp-member-row-top">
          <div className="tp-member-row-left">
            <MemberChip id={m.id} />
            <span className={`tp-tag ${isController ? 'tp-tag-controller' : ''}`}>
              {isController ? '首脑 · 整合' : '并行只读'}
            </span>
            <span className="tp-tag">分工：{m.role}</span>
            {isDiff ? <span className="tp-tag tp-tag-diff">与默认不同</span> : null}
            {isExcludedConflict ? (
              <span className="tp-tag tp-tag-diff">
                <AlertTriangle size={12} aria-hidden="true" />
                <span>描述要求排除</span>
              </span>
            ) : null}
            {agent && !agent.available ? (
              <span className="tp-badge tp-badge-check" title={agent.reason || agent.status}>
                <AlertTriangle size={12} aria-hidden="true" />
                <span>{agent.status || '不可用'}</span>
              </span>
            ) : null}
          </div>
        </div>

        <div className="tp-diff-grid">
          <div className="tp-diff-cell">
            <span className="tp-diff-label">本机默认</span>
            <span className="tp-diff-val">
              {agent ? `${agent.model} · ${effortLabel(agent.effort)}` : '未读取到默认配置'}
            </span>
          </div>
          <div className={`tp-diff-cell ${isDiff ? 'tp-diff-cell-changed' : ''}`}>
            <span className="tp-diff-label">本次方案</span>
            <span className="tp-diff-val">
              <span className={modelDiff ? 'tp-diff-highlight' : undefined}>{m.model}</span>
              {' · '}
              <span className={effortDiff ? 'tp-diff-highlight' : undefined}>
                {effortLabel(m.effort)}
              </span>
            </span>
          </div>
        </div>

        {agent && !agent.available && agent.reason ? (
          <div className="tp-inline-error">
            <AlertTriangle size={14} aria-hidden="true" />
            <span>成员状态：{agent.reason}</span>
          </div>
        ) : null}

        {customizing ? (
          <div className="tp-custom-controls">
            <div className="tp-field">
              <label className="tp-label" htmlFor={`tp-model-${m.id}`}>
                模型
              </label>
              <select
                id={`tp-model-${m.id}`}
                className="tp-select"
                value={currentFamily}
                disabled={actionsDisabled || !agent || effectiveFamilies.length === 0}
                onChange={e => onChangeMember(m.id, e.target.value, m.effort)}
              >
                {effectiveFamilies.length > 0 ? (
                  effectiveFamilies.map(fam => (
                    <option key={fam} value={fam}>
                      {fam}
                    </option>
                  ))
                ) : (
                  <option value={m.model}>{m.model}</option>
                )}
              </select>
            </div>
            <div className="tp-field">
              <label className="tp-label" htmlFor={`tp-effort-${m.id}`}>
                思考强度
              </label>
              <select
                id={`tp-effort-${m.id}`}
                className="tp-select"
                value={m.effort}
                disabled={actionsDisabled || !agent || effectiveLevels.length === 0}
                onChange={e => onChangeMember(m.id, currentFamily, e.target.value)}
              >
                {effectiveLevels.length > 0 ? (
                  effectiveLevels.map(lv => (
                    <option key={lv} value={lv}>
                      {effortLabel(lv)}
                    </option>
                  ))
                ) : (
                  <option value={m.effort}>{effortLabel(m.effort)}</option>
                )}
              </select>
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <section
      className={`tp-approval-card ${isStale ? 'tp-stale' : ''}`}
      aria-label="启动前确认"
    >
      <div className="tp-card-head" style={{ marginBottom: 0 }}>
        <div className="tp-title-line">
          <h2 className="tp-card-title">
            <ShieldCheck size={17} aria-hidden="true" />
            <span>确认执行方案</span>
          </h2>
          {library === 'live' ? (
            <>
              <span className="tp-badge tp-badge-review">
                <Cpu size={12} aria-hidden="true" />
                <span>本机真实调用</span>
              </span>
              <span className="tp-cost-unknown">费用未知</span>
            </>
          ) : (
            <span className="tp-lib-demo">演练 · 不调用模型</span>
          )}
        </div>
        <span className="tp-mono-sub">v{task.version}</span>
      </div>

      {isStale ? (
        <div className="tp-banner tp-banner-warn" role="alert">
          <div className="tp-banner-left">
            <AlertTriangle size={15} aria-hidden="true" />
            <span>
              <strong>方案已更新</strong>（基于 v{baseVersion}，最新为 v{task.version}）。旧操作已锁定，刷新后再确认（已调参数保留）。
            </span>
          </div>
          <button type="button" className="tp-btn tp-btn-primary tp-btn-sm" onClick={onRefreshSync}>
            <RefreshCw size={13} aria-hidden="true" />
            <span>刷新</span>
          </button>
        </div>
      ) : null}

      <div
        className={isStale ? 'tp-stale-dim' : undefined}
        style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
      >
        <div className="tp-approve-summary">
          <div className="tp-approve-summary-head">
            <span className="tp-approve-summary-title">任务目标</span>
            {goalExpandable || goalExpanded ? (
              <button
                type="button"
                className="tp-btn tp-btn-ghost tp-btn-sm"
                aria-expanded={goalExpanded}
                onClick={() => setGoalExpanded(v => !v)}
              >
                <span>{goalExpanded ? '收起' : '展开全文'}</span>
              </button>
            ) : null}
          </div>

          <p
            ref={goalRef}
            className={`tp-approve-goal ${goalExpanded ? '' : 'tp-approve-goal-clamp'}`}
          >
            {task.goal || '未填写任务描述'}
          </p>

          <div className="tp-approve-facts">
            <span className="tp-fact-item">
              <span className="tp-fact-key">项目位置</span>
              <span className="tp-fact-val tp-fact-mono" title={task.workspace || '未指定'}>
                {task.workspace || '未指定'}
              </span>
            </span>
            <span className="tp-fact-item">
              <span className="tp-fact-key">生效权限</span>
              <span className="tp-fact-val">
                {task.mode === 'edit'
                  ? `受控编辑（仅首脑 · ${task.allow.length} 文件）`
                  : '只读'}
              </span>
            </span>
            <span className="tp-fact-item">
              <span className="tp-fact-key">首脑</span>
              <span className="tp-fact-val">{names[task.controller]}</span>
            </span>
            <span className="tp-fact-item">
              <span className="tp-fact-key">费用</span>
              <span className="tp-fact-val">{library === 'live' ? '费用未知' : '演练不计费'}</span>
            </span>
          </div>

          {task.mode === 'edit' && task.allow.length > 0 ? (
            <div className="tp-approve-allow">
              <span className="tp-fact-key">可改白名单：</span>
              <div className="tp-files-list">
                {task.allow.map(p => (
                  <span key={p} className="tp-path-chip">
                    {p}
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </div>

        {conflictMembers.length > 0 ? (
          <div className="tp-banner tp-banner-warn" role="status">
            <div className="tp-banner-left">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>
                <strong>描述要求排除：</strong>
                任务描述包含排除 {conflictMembers.map(m => names[m.id]).join('、')} 的表述，当前名单仍保留该成员，请核对后再确认。
              </span>
            </div>
          </div>
        ) : null}

        <div className="tp-rules-compact">
          <Info size={14} aria-hidden="true" />
          <span>
            {task.flow === 'leader_plan'
              ? `首脑（${names[task.controller]}）按「${task.leaderMode === 'request' ? '逐项请求' : task.leaderMode === 'assist' ? '辅助确认' : '完全授权'}」规划并验收；需人工确认的操作将在本页顶部弹出实时审批卡片。`
              : `首脑（${names[task.controller]}）负责最终整合，其余成员并行只读；确认开始后按已选模型与权限启动。`}
          </span>
        </div>

        {/* 前置需求解析 + 首脑初判推荐模型与分工 */}
        <div className="tp-analysis-box">
          <div className="tp-analysis-head">
            <div className="tp-analysis-title-row">
              <Sparkles size={14} aria-hidden="true" />
              <strong>需求解析与首脑初判</strong>
              <span className="tp-tag">
                {task.analyst
                  ? `${names[task.analyst]} 解析 → ${names[task.controller]} 首脑初判`
                  : `${names[task.controller]} 首脑直接初判`}
              </span>
              {analysisRunning ? (
                <span className="tp-badge tp-badge-review">
                  <Loader2 size={12} className="tp-spin" aria-hidden="true" />
                  <span>
                    {analysis?.stage === 'analyzing'
                      ? `1/2 正在由 ${task.analyst ? names[task.analyst] : '解析成员'} 翻译补充需求…`
                      : `2/2 正在由首脑 ${names[task.controller]} 评估模型与分工…`}
                  </span>
                </span>
              ) : analysis?.status === 'ready' && triage ? (
                <span
                  className={
                    triage.needsModelUpgrade ? 'tp-badge tp-badge-check' : 'tp-badge tp-badge-done'
                  }
                >
                  <span>
                    {triage.needsModelUpgrade
                      ? `建议升级模型 · ${triage.taskIntensity}`
                      : `默认档位可用 · ${triage.taskIntensity}`}
                  </span>
                </span>
              ) : analysis?.status === 'failed' ? (
                <span className="tp-badge tp-badge-check">
                  <span>初判未完成</span>
                </span>
              ) : null}
            </div>
            <button
              type="button"
              className="tp-btn tp-btn-sm"
              disabled={actionsDisabled || analysisRunning}
              onClick={onRunAnalysis}
            >
              {analysisRunning ? (
                <Loader2 size={13} className="tp-spin" aria-hidden="true" />
              ) : (
                <Sparkles size={13} aria-hidden="true" />
              )}
              <span>
                {analysisRunning
                  ? '分析中…'
                  : analysis?.status === 'ready'
                    ? '重新解析与评估'
                    : '运行需求解析与首脑初判'}
              </span>
            </button>
          </div>

          {!analysis || analysis.status === 'idle' ? (
            <p className="tp-analysis-hint">
              可点击右上角先由{task.analyst ? ` ${names[task.analyst]} 翻译补充需求，再交由` : ''}首脑{' '}
              {names[task.controller]} 评估任务轻重、推荐模型/思考强度与分工；也可直接核对下方配置后点击「确认并开始」。
            </p>
          ) : null}

          {analysis?.status === 'failed' && analysis.error ? (
            <div className="tp-inline-error" role="alert">
              <AlertTriangle size={14} aria-hidden="true" />
              <span>{analysis.error}（可重试，或直接按下方配置确认开始）</span>
            </div>
          ) : null}

          {analysis?.refinedGoal ? (
            <div className="tp-refined-box">
              <div className="tp-refined-head">
                <span>
                  需求解析补充说明（{analysis.analyst ? names[analysis.analyst] : '系统'}
                  {analysis.simulated ? ' · 演练模拟' : ''}）
                </span>
                <button
                  type="button"
                  className="tp-btn tp-btn-ghost tp-btn-sm"
                  onClick={() => setShowRefinedGoal(v => !v)}
                >
                  <span>{showRefinedGoal ? '收起' : '展开'}</span>
                </button>
              </div>
              {showRefinedGoal ? (
                <pre className="tp-refined-text">{analysis.refinedGoal}</pre>
              ) : null}
            </div>
          ) : null}

          {triage && !triageDismissed ? (
            <div
              className={`tp-triage-card ${triage.needsModelUpgrade ? 'tp-triage-card--upgrade' : ''}`}
              role="region"
              aria-label="首脑模型与分工建议"
            >
              <div className="tp-triage-card-head">
                <div className="tp-triage-card-title">
                  {triage.needsModelUpgrade ? (
                    <AlertTriangle size={15} aria-hidden="true" />
                  ) : (
                    <CheckCircle2 size={15} aria-hidden="true" />
                  )}
                  <strong>
                    {triage.needsModelUpgrade
                      ? `首脑（${names[task.controller]}）建议更换模型 / 思考强度并确认分工`
                      : `首脑（${names[task.controller]}）已完成分工评估，默认档位已够用`}
                  </strong>
                </div>
                {triageApplied ? (
                  <span className="tp-tag tp-tag-controller">已采纳到下方方案</span>
                ) : null}
              </div>
              <p className="tp-triage-reason">{triage.summaryReason}</p>
              <div className="tp-triage-list">
                {triage.members.map(rec => {
                  const cur = draftMembers.find(m => m.id === rec.id);
                  return (
                    <div key={rec.id} className="tp-triage-row">
                      <span className="tp-triage-member">
                        <MemberChip id={rec.id} />
                      </span>
                      <span className="tp-triage-role" title={rec.role}>
                        分工：{rec.role}
                      </span>
                      <span className="tp-triage-model">
                        {cur ? `${cur.model} (${effortLabel(cur.effort)})` : ''}
                        {' → '}
                        <strong className={rec.changed ? 'tp-diff-highlight' : undefined}>
                          {rec.model} ({effortLabel(rec.effort)})
                        </strong>
                      </span>
                      <span className="tp-triage-why" title={rec.reason}>
                        {rec.reason}
                      </span>
                    </div>
                  );
                })}
              </div>
              <div className="tp-btn-group">
                <button
                  type="button"
                  className="tp-btn tp-btn-primary tp-btn-sm"
                  disabled={actionsDisabled}
                  onClick={() => {
                    onApplyTriage();
                    setTriageApplied(true);
                  }}
                >
                  <Check size={13} aria-hidden="true" />
                  <span>{triageApplied ? '已应用推荐（可继续微调）' : '一键采纳首脑推荐'}</span>
                </button>
                <button
                  type="button"
                  className="tp-btn tp-btn-sm"
                  disabled={actionsDisabled}
                  onClick={() => setTriageDismissed(true)}
                >
                  <span>保持当前配置</span>
                </button>
              </div>
            </div>
          ) : null}
        </div>

        {/* 成员与档位对比（一致时默认折叠成一行，有差异时展开差异成员） */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {customizing ? (
            <>
              <div className="tp-card-head" style={{ marginBottom: 0 }}>
                <span className="tp-sub-title" style={{ margin: 0 }}>
                  <SlidersHorizontal size={14} aria-hidden="true" />
                  <span>调整模型与思考强度（成员与分工锁定）</span>
                </span>
                <span className="tp-mono-sub">
                  {diffMembers.length > 0
                    ? `${diffMembers.length}/${draftMembers.length} 位与默认不同`
                    : `全部与默认一致`}
                </span>
              </div>
              <div className="tp-member-list">{draftMembers.map(renderMemberRow)}</div>
            </>
          ) : allMatchDefault ? (
            <>
              <button
                type="button"
                className="tp-diff-collapse-btn"
                aria-expanded={showAllMembers}
                onClick={() => setShowAllMembers(v => !v)}
              >
                <span className="tp-diff-collapse-main">
                  <SlidersHorizontal size={14} aria-hidden="true" />
                  <span>
                    {draftMembers.length} 位成员均采用本机默认档位 {showAllMembers ? '▾' : '▸'}
                  </span>
                </span>
                <span className="tp-mono-sub">
                  {draftMembers.map(m => names[m.id]).join(' · ')}
                </span>
              </button>
              {showAllMembers ? (
                <div className="tp-member-list">{draftMembers.map(renderMemberRow)}</div>
              ) : null}
            </>
          ) : (
            <>
              <div className="tp-card-head" style={{ marginBottom: 0 }}>
                <span className="tp-sub-title" style={{ margin: 0 }}>
                  <SlidersHorizontal size={14} aria-hidden="true" />
                  <span>与默认不同的成员（{diffMembers.length}/{draftMembers.length}）</span>
                </span>
              </div>
              <div className="tp-member-list">{diffMembers.map(renderMemberRow)}</div>
              {matchedMembers.length > 0 ? (
                <>
                  <button
                    type="button"
                    className="tp-diff-collapse-btn"
                    aria-expanded={showAllMembers}
                    onClick={() => setShowAllMembers(v => !v)}
                  >
                    <span className="tp-diff-collapse-main">
                      <span>
                        其余 {matchedMembers.length} 位成员与默认一致 {showAllMembers ? '▾' : '▸'}
                      </span>
                    </span>
                    <span className="tp-mono-sub">
                      {matchedMembers.map(m => names[m.id]).join(' · ')}
                    </span>
                  </button>
                  {showAllMembers ? (
                    <div className="tp-member-list">{matchedMembers.map(renderMemberRow)}</div>
                  ) : null}
                </>
              ) : null}
            </>
          )}
        </div>

        {inlineError ? (
          <div className="tp-inline-error" role="alert">
            <AlertTriangle size={14} aria-hidden="true" />
            <span>{inlineError}</span>
          </div>
        ) : null}

        {cancelConfirm ? (
          <div className="tp-confirm-box tp-confirm-box-danger" role="region" aria-label="确认取消任务">
            <div className="tp-confirm-title">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>确认取消此待审批任务？</span>
            </div>
            <p className="tp-confirm-desc">
              取消后任务转为只读记录，不会发起任何模型调用，也无法再启动。
            </p>
            <div className="tp-btn-group">
              <button
                type="button"
                className="tp-btn tp-btn-danger-solid"
                disabled={actionsDisabled}
                onClick={onConfirmCancel}
              >
                {submitting ? (
                  <Loader2 size={14} className="tp-spin" aria-hidden="true" />
                ) : (
                  <XCircle size={14} aria-hidden="true" />
                )}
                <span>确认取消</span>
              </button>
              <button
                type="button"
                className="tp-btn"
                disabled={actionsDisabled}
                onClick={onCloseCancel}
              >
                <span>返回</span>
              </button>
            </div>
          </div>
        ) : null}

        <div className="tp-approval-actions">
          <div className="tp-btn-group">
            <button
              type="button"
              className="tp-btn"
              disabled={actionsDisabled}
              title="返回新建任务页修改目标、成员或权限"
              onClick={onBackToCompose}
            >
              <ArrowLeft size={14} aria-hidden="true" />
              <span>返回上一步</span>
            </button>
            <button
              type="button"
              className="tp-btn"
              disabled={actionsDisabled || allMatchDefault}
              title={allMatchDefault ? '当前已与默认一致' : '恢复为本机默认模型与强度'}
              onClick={onResetDefault}
            >
              <RotateCcw size={14} aria-hidden="true" />
              <span>恢复默认</span>
            </button>
            <button
              type="button"
              className="tp-btn"
              disabled={actionsDisabled}
              aria-expanded={customizing}
              onClick={onToggleCustom}
            >
              <SlidersHorizontal size={14} aria-hidden="true" />
              <span>{customizing ? '收起调参' : '调整模型'}</span>
            </button>
            <button
              type="button"
              className="tp-btn tp-btn-danger"
              disabled={actionsDisabled}
              onClick={onOpenCancel}
            >
              <XCircle size={14} aria-hidden="true" />
              <span>取消</span>
            </button>
          </div>

          <button
            type="button"
            className="tp-btn tp-btn-primary"
            disabled={actionsDisabled}
            onClick={onApprove}
          >
            {submitting ? (
              <Loader2 size={15} className="tp-spin" aria-hidden="true" />
            ) : (
              <Play size={15} aria-hidden="true" />
            )}
            <span>{approveButtonLabel}</span>
          </button>
        </div>
      </div>
    </section>
  );
}

// 精简化执行节点行/卡（轻量直观呈现结果与动作，绝不假称已自动验收，保留全部动作语义）
interface ItemRowProps {
  task: Task;
  item: Item;
  library: 'demo' | 'live';
  itemTitleMap: Map<string, string>;
  itemStateMap: Map<string, string>;
  parallelRunningCount: number;
  expanded: boolean;
  highlighted: boolean;
  acceptOpen: boolean;
  reworkOpen: boolean;
  reworkNote: string;
  reworkConfirmStep: boolean;
  canMutate: boolean;
  isStale: boolean;
  submitting: boolean;
  inlineError: string;
  onToggleExpand: () => void;
  onOpenAccept: () => void;
  onCloseAccept: () => void;
  onConfirmAccept: () => void;
  onOpenRework: () => void;
  onCloseRework: () => void;
  onChangeReworkNote: (note: string) => void;
  onAdvanceReworkConfirm: () => void;
  onBackReworkEdit: () => void;
  onConfirmRework: () => void;
  onRefreshSync: () => void;
  cardRef: (el: HTMLElement | null) => void;
}

function ItemRow(props: ItemRowProps) {
  const {
    task,
    item,
    library,
    itemTitleMap,
    itemStateMap,
    parallelRunningCount,
    expanded,
    highlighted,
    acceptOpen,
    reworkOpen,
    reworkNote,
    reworkConfirmStep,
    canMutate,
    isStale,
    submitting,
    inlineError,
    onToggleExpand,
    onOpenAccept,
    onCloseAccept,
    onConfirmAccept,
    onOpenRework,
    onCloseRework,
    onChangeReworkNote,
    onAdvanceReworkConfirm,
    onBackReworkEdit,
    onConfirmRework,
    onRefreshSync,
    cardRef,
  } = props;

  const [fullResult, setFullResult] = useState(false);

  const isTerminal = task.state === 'COMPLETED' || task.state === 'CANCELLED';
  const isPaused = task.state === 'PAUSED';
  const isController = item.actor === task.controller;
  const actionsDisabled = !canMutate || isStale || submitting;
  const impact = useMemo(() => getDownstreamImpact(task, item), [task, item]);
  const longResult = item.result.length > 420;

  return (
    <article
      ref={cardRef}
      className={`tp-item-row ${highlighted ? 'tp-item-highlight' : ''}`}
      data-member={item.actor}
    >
      <div className="tp-item-head">
        <div className="tp-item-head-left">
          <MemberChip id={item.actor} />
          {isController ? <span className="tp-tag tp-tag-controller">首脑</span> : null}
          <span className="tp-tag">R{item.round}</span>
          <h3 className="tp-item-title">{item.title}</h3>
          <ItemStateBadge state={item.state} hasDeps={item.deps.length > 0} />
          {item.state === 'RUNNING' && parallelRunningCount > 1 ? (
            <span className="tp-tag tp-tag-controller">并行 {parallelRunningCount} 路</span>
          ) : null}
        </div>

        <div className="tp-item-head-actions">
          {/* 待验收与需核查的快捷动作直接放在右侧，减轻浏览与点击负担 */}
          {!isTerminal && item.state === 'READY_FOR_REVIEW' && !acceptOpen && !reworkOpen ? (
            <>
              <button
                type="button"
                className="tp-btn tp-btn-primary tp-btn-sm"
                disabled={actionsDisabled || isPaused}
                title={
                  isPaused
                    ? '任务已暂停，需恢复运行后才能验收'
                    : '后端自动验收尚未接入，确认验收以推进下一步（不会自动完结任务）'
                }
                onClick={onOpenAccept}
              >
                <Check size={13} aria-hidden="true" />
                <span>确认验收</span>
              </button>
              <button
                type="button"
                className="tp-btn tp-btn-sm"
                disabled={actionsDisabled || isPaused}
                title={isPaused ? '任务已暂停，请先恢复运行' : '填写说明并退回返工'}
                onClick={onOpenRework}
              >
                <RotateCcw size={13} aria-hidden="true" />
                <span>返工</span>
              </button>
            </>
          ) : null}

          {!isTerminal && item.state === 'CHECK_REQUIRED' && !reworkOpen ? (
            <button
              type="button"
              className="tp-btn tp-btn-warn tp-btn-sm"
              disabled={actionsDisabled || isPaused}
              title={isPaused ? '任务已暂停，请先恢复运行' : '异常项不可直接验收，请核对后返工'}
              onClick={onOpenRework}
            >
              <RotateCcw size={13} aria-hidden="true" />
              <span>核对并返工</span>
            </button>
          ) : null}

          <button
            type="button"
            className="tp-btn tp-btn-ghost tp-btn-sm"
            aria-expanded={expanded}
            onClick={onToggleExpand}
          >
            {expanded ? (
              <ChevronUp size={14} aria-hidden="true" />
            ) : (
              <ChevronDown size={14} aria-hidden="true" />
            )}
            <span>{expanded ? '收起' : '结果'}</span>
          </button>
        </div>
      </div>

      <div className="tp-item-meta">
        <span className="tp-meta-item">
          <Cpu size={12} aria-hidden="true" />
          <span>
            {item.model} · {effortLabel(item.effort)}
          </span>
        </span>
        <span className="tp-meta-item">
          <Lock size={12} aria-hidden="true" />
          <span>{item.mode === 'edit' ? '编辑权限' : '只读'}</span>
        </span>
        <span className="tp-meta-item">
          <Clock size={12} aria-hidden="true" />
          <span>{formatElapsed(item.elapsed)}</span>
        </span>
        <span className="tp-meta-item">
          <Gauge size={12} aria-hidden="true" />
          <span>
            <TokenValue tokens={item.tokens} withUnit />
          </span>
        </span>
        {item.files.length > 0 ? (
          <span className="tp-meta-item">
            <FileText size={12} aria-hidden="true" />
            <span>改动 {item.files.length} 文件</span>
          </span>
        ) : null}
        {item.prior ? <span className="tp-tag">返工轮次</span> : null}
        {item.state === 'ACCEPTED' ? (
          <span className="tp-meta-item">
            <CheckCircle2 size={12} aria-hidden="true" />
            <span>已锁定</span>
          </span>
        ) : null}
        {item.state === 'CHECK_REQUIRED' ? (
          <span className="tp-meta-danger">异常项不可直接验收</span>
        ) : null}
      </div>

      {item.deps.length > 0 ? (
        <div className="tp-deps-row">
          <span>前置：</span>
          {item.deps.map(depId => {
            const depState = itemStateMap.get(depId);
            const done = depState === 'ACCEPTED';
            return (
              <span key={depId} className={`tp-tag ${done ? '' : 'tp-tag-diff'}`}>
                {done ? <Check size={11} aria-hidden="true" /> : <Clock size={11} aria-hidden="true" />}
                <span>{itemTitleMap.get(depId) || depId}</span>
              </span>
            );
          })}
        </div>
      ) : null}

      {expanded ? (
        <div className="tp-item-detail">
          {item.error ? (
            <div className="tp-error-box" role="alert">
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600 }}>
                <ShieldAlert size={14} aria-hidden="true" />
                <span>异常原因</span>
              </div>
              <div>{item.error}</div>
              {item.state === 'CHECK_REQUIRED' ? (
                <div style={{ fontSize: 12 }}>
                  异常项不允许直接验收，请核对产出与变更文件后安排返工。
                </div>
              ) : null}
            </div>
          ) : null}

          {item.result ? (
            <div>
              <div className="tp-result-head">
                <span className="tp-label">产出结果</span>
                {longResult ? (
                  <button
                    type="button"
                    className="tp-btn tp-btn-ghost tp-btn-sm"
                    onClick={() => setFullResult(v => !v)}
                  >
                    <span>{fullResult ? '收起长文本' : '展开全文'}</span>
                  </button>
                ) : null}
              </div>
              <div className={`tp-result-box ${fullResult ? 'tp-result-box-expanded' : ''}`}>
                {item.result}
              </div>
            </div>
          ) : item.state === 'RUNNING' ? (
            <div className="tp-meta-line">节点正在执行，本轮完成后展示产出。</div>
          ) : item.state === 'QUEUED' ? (
            <div className="tp-meta-line">节点已排队，前置项确认验收后将启动。</div>
          ) : null}

          {item.files.length > 0 ? (
            <div className="tp-files-block">
              <span className="tp-label">变更文件（{item.files.length}）</span>
              <div className="tp-files-list">
                {item.files.map(file => (
                  <span key={file} className="tp-path-chip">
                    <FileText size={12} aria-hidden="true" />
                    <span>{file}</span>
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 轻量内联验收确认条（简明说明下游触发与不自动完结语义） */}
      {acceptOpen && item.state === 'READY_FOR_REVIEW' && !isTerminal && !isPaused ? (
        <div className="tp-inline-confirm tp-inline-confirm-info" role="region" aria-label="确认验收节点">
          <div className="tp-inline-confirm-copy">
            <strong>确认验收「{item.title}」？</strong>
            <span>
              {impact.triggeredNow.length > 0
                ? `确认后将启动下游：${impact.triggeredNow.map(d => `${names[d.actor]} · ${d.title}`).join('、')}${library === 'live' ? '（本机真实调用，费用未知）' : ''}。`
                : impact.maySpawnController
                  ? `前置项均已就绪，确认后可能进入首脑（${names[task.controller]}）整合${library === 'live' ? '（费用未知）' : ''}。`
                  : impact.waitingMore.length > 0
                    ? `确认本项后仍需等待其余前置验收。`
                    : '确认后本项将锁定为已验收；单项验收不会自动完结任务。'}
            </span>
          </div>

          {isStale ? (
            <div className="tp-banner tp-banner-warn" role="alert">
              <div className="tp-banner-left">
                <AlertTriangle size={14} aria-hidden="true" />
                <span>任务已有更新，请刷新后再确认。</span>
              </div>
              <button type="button" className="tp-btn tp-btn-primary tp-btn-sm" onClick={onRefreshSync}>
                <RefreshCw size={12} aria-hidden="true" />
                <span>刷新</span>
              </button>
            </div>
          ) : null}

          {inlineError ? (
            <div className="tp-inline-error" role="alert">
              <AlertTriangle size={14} aria-hidden="true" />
              <span>{inlineError}</span>
            </div>
          ) : null}

          <div className="tp-btn-group">
            <button
              type="button"
              className="tp-btn tp-btn-primary tp-btn-sm"
              disabled={actionsDisabled}
              onClick={onConfirmAccept}
            >
              {submitting ? (
                <Loader2 size={13} className="tp-spin" aria-hidden="true" />
              ) : (
                <Check size={13} aria-hidden="true" />
              )}
              <span>确认验收</span>
            </button>
            <button type="button" className="tp-btn tp-btn-sm" disabled={submitting} onClick={onCloseAccept}>
              <span>取消</span>
            </button>
          </div>
        </div>
      ) : null}

      {/* 轻量内联返工表单 + 二次确认 */}
      {reworkOpen &&
      (item.state === 'READY_FOR_REVIEW' || item.state === 'CHECK_REQUIRED') &&
      !isTerminal &&
      !isPaused ? (
        <div className="tp-confirm-box" role="region" aria-label="发起返工">
          <div className="tp-confirm-title">
            <RotateCcw size={14} aria-hidden="true" />
            <span>
              {item.state === 'CHECK_REQUIRED'
                ? `核对异常并让 ${names[item.actor]} 返工`
                : `让 ${names[item.actor]} 返工「${item.title}」`}
            </span>
          </div>

          <div className="tp-field">
            <label className="tp-label" htmlFor={`tp-rework-note-${item.id}`}>
              返工说明（必填）
            </label>
            <textarea
              id={`tp-rework-note-${item.id}`}
              className="tp-textarea"
              placeholder="请明确说明需要修正的问题或补充要求…"
              value={reworkNote}
              disabled={submitting || reworkConfirmStep}
              onChange={e => onChangeReworkNote(e.target.value)}
            />
          </div>

          {isStale ? (
            <div className="tp-banner tp-banner-warn" role="alert">
              <div className="tp-banner-left">
                <AlertTriangle size={14} aria-hidden="true" />
                <span>任务已有更新，旧返工提交已锁定，刷新后可继续（说明已保留）。</span>
              </div>
              <button type="button" className="tp-btn tp-btn-primary tp-btn-sm" onClick={onRefreshSync}>
                <RefreshCw size={12} aria-hidden="true" />
                <span>刷新</span>
              </button>
            </div>
          ) : null}

          {inlineError ? (
            <div className="tp-inline-error" role="alert">
              <AlertTriangle size={14} aria-hidden="true" />
              <span>{inlineError}</span>
            </div>
          ) : null}

          {!reworkConfirmStep ? (
            <div className="tp-btn-group">
              <button
                type="button"
                className="tp-btn tp-btn-primary tp-btn-sm"
                disabled={actionsDisabled || reworkNote.trim().length === 0}
                onClick={onAdvanceReworkConfirm}
              >
                <RotateCcw size={13} aria-hidden="true" />
                <span>下一步：确认返工</span>
              </button>
              <button type="button" className="tp-btn tp-btn-sm" disabled={submitting} onClick={onCloseRework}>
                <span>收起</span>
              </button>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <p className="tp-confirm-desc">
                <strong>确认发起第 {item.round + 1} 轮返工？</strong>将按原档位（{item.model} ·{' '}
                {effortLabel(item.effort)}）重新派单给 {names[item.actor]}。
                {library === 'live' ? '这将触发本机真实调用，费用未知。' : '演练库不调用真实模型。'}
              </p>
              <div className="tp-btn-group">
                <button
                  type="button"
                  className="tp-btn tp-btn-primary tp-btn-sm"
                  disabled={actionsDisabled || reworkNote.trim().length === 0}
                  onClick={onConfirmRework}
                >
                  {submitting ? (
                    <Loader2 size={13} className="tp-spin" aria-hidden="true" />
                  ) : (
                    <Check size={13} aria-hidden="true" />
                  )}
                  <span>确认返工</span>
                </button>
                <button type="button" className="tp-btn tp-btn-sm" disabled={submitting} onClick={onBackReworkEdit}>
                  <span>返回修改</span>
                </button>
              </div>
            </div>
          )}
        </div>
      ) : null}
    </article>
  );
}

// 右侧精简摘要侧栏（合并为单一素净卡片，以细线分隔，仅在概览页签展示）
function SchemeSidebar({
  task,
  library,
  agents,
  onOpenUsage,
}: {
  task: Task;
  library: 'demo' | 'live';
  agents: Agent[];
  onOpenUsage: () => void;
}) {
  const [showCriteria, setShowCriteria] = useState(false);
  const customCriteria = useMemo(() => isCustomCriteria(task.criteria), [task.criteria]);
  const criteriaList = useMemo(() => splitCriteria(task.criteria), [task.criteria]);
  const usage = useMemo(() => tasksUsage([task]), [task]);
  const agentMap = useMemo(() => new Map<Id, Agent>(agents.map(a => [a.id, a])), [agents]);

  return (
    <aside className="tp-side-col" aria-label="任务方案摘要">
      <div className="tp-side-sheet">
        {/* 区块 1：首脑与成员 */}
        <section className="tp-side-sec">
          <div className="tp-card-head" style={{ marginBottom: 9 }}>
            <h2 className="tp-sub-title" style={{ margin: 0 }}>
              <Users size={14} aria-hidden="true" />
              <span>团队方案</span>
            </h2>
            <LibraryBadge library={library} />
          </div>
          <div className="tp-side-members">
            {task.members.map(m => {
              const agent = agentMap.get(m.id);
              const isController = m.id === task.controller;
              return (
                <div key={m.id} className="tp-side-member" data-member={m.id}>
                  <div className="tp-member-row-top">
                    <div className="tp-member-row-left">
                      <MemberChip id={m.id} />
                      {isController ? (
                        <span className="tp-tag tp-tag-controller">
                          <Crown size={11} aria-hidden="true" />
                          <span>首脑</span>
                        </span>
                      ) : (
                        <span className="tp-tag">只读</span>
                      )}
                    </div>
                    <span className="tp-mono-sub">{m.role}</span>
                  </div>
                  <div className="tp-mono-sub">
                    {m.model} · {effortLabel(m.effort)}
                  </div>
                  {agent && !agent.available ? (
                    <div style={{ fontSize: 12, color: 'var(--tp-danger)' }}>
                      状态：{agent.status || '不可用'}
                      {agent.reason ? `（${agent.reason}）` : ''}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </section>

        {/* 区块 2：项目位置与权限现状 */}
        <section className="tp-side-sec">
          <h2 className="tp-sub-title">
            <Folder size={14} aria-hidden="true" />
            <span>位置与权限</span>
          </h2>
          <div className="tp-kv-list">
            <div className="tp-kv-item">
              <span className="tp-kv-key">项目位置</span>
              <span className="tp-path-chip">{task.workspace || '未指定'}</span>
            </div>
            <div className="tp-kv-item">
              <span className="tp-kv-key">当前生效权限</span>
              <span className="tp-kv-val">
                {task.mode === 'edit' ? '受控编辑（仅首脑按白名单修改）' : '只读（不改项目文件）'}
              </span>
              <span className="tp-meta-line" style={{ marginTop: 1 }}>
                三档权限与完全访问待后端接入。
              </span>
            </div>
            {task.mode === 'edit' ? (
              <div className="tp-kv-item">
                <span className="tp-kv-key">白名单文件（{task.allow.length}）</span>
                {task.allow.length > 0 ? (
                  <div className="tp-files-list">
                    {task.allow.map(p => (
                      <span key={p} className="tp-path-chip">
                        {p}
                      </span>
                    ))}
                  </div>
                ) : (
                  <span className="tp-meta-line" style={{ margin: 0 }}>
                    未配置白名单路径
                  </span>
                )}
                <span className="tp-meta-line" style={{ marginTop: 1 }}>
                  白名单属于任务约束与越界检查，非系统硬隔离。
                </span>
              </div>
            ) : null}
          </div>
        </section>

        {/* 区块 3：用量概览 */}
        <section className="tp-side-sec">
          <div className="tp-card-head" style={{ marginBottom: 8 }}>
            <h2 className="tp-sub-title" style={{ margin: 0 }}>
              <Gauge size={14} aria-hidden="true" />
              <span>用量摘要</span>
            </h2>
            <CostTag library={library} />
          </div>
          <div className="tp-kv-list" style={{ gap: 5 }}>
            <div className="tp-side-stat-row">
              <span className="tp-kv-key">已知 Token</span>
              <strong>
                <TokenValue tokens={usage.tokens} />
              </strong>
            </div>
            <div className="tp-side-stat-row">
              <span className="tp-kv-key">已上报节点</span>
              <span className="tp-mono-sub">
                {usage.known}/{usage.total}
              </span>
            </div>
          </div>
          <button
            type="button"
            className="tp-btn tp-btn-sm"
            style={{ width: '100%', marginTop: 10 }}
            onClick={onOpenUsage}
          >
            <span>查看用量与额度</span>
          </button>
        </section>

        {/* 区块 4：仅历史任务包含自定义验收条件时按需折叠展示 */}
        {customCriteria && criteriaList.length > 0 ? (
          <section className="tp-side-sec">
            <button
              type="button"
              className="tp-side-collapse-head"
              aria-expanded={showCriteria}
              onClick={() => setShowCriteria(v => !v)}
            >
              <span className="tp-sub-title" style={{ margin: 0 }}>
                <ListChecks size={14} aria-hidden="true" />
                <span>附加核对标准（{criteriaList.length}）</span>
              </span>
              {showCriteria ? (
                <ChevronUp size={14} aria-hidden="true" />
              ) : (
                <ChevronDown size={14} aria-hidden="true" />
              )}
            </button>
            {showCriteria ? (
              <ul className="tp-criteria-list" style={{ marginTop: 8 }}>
                {criteriaList.map((line, idx) => (
                  <li key={idx}>{line}</li>
                ))}
              </ul>
            ) : null}
          </section>
        ) : null}
      </div>
    </aside>
  );
}

// 用量页签（保留 0 / 未上报 / 订阅额度 / 费用未知 四态语义）
function UsagePanel({ task, props }: { task: Task; props: TaskProps }) {
  const { data, busy, online, refreshQuota } = props;
  const [refreshingQuota, setRefreshingQuota] = useState(false);
  const [quotaError, setQuotaError] = useState('');

  const usage = useMemo(() => tasksUsage([task]), [task]);

  const memberStats = useMemo(() => {
    return task.members.map(m => {
      const owned = task.items.filter(
        i =>
          i.actor === m.id &&
          !['QUEUED', 'RUNNING'].includes(i.state) &&
          (i.state !== 'CANCELLED' || i.tokens != null),
      );
      const knownItems = owned.filter(i => i.tokens != null);
      const tokens =
        knownItems.length > 0 ? knownItems.reduce((sum, i) => sum + (i.tokens || 0), 0) : null;
      const elapsedKnown = owned.filter(i => i.elapsed != null);
      const elapsed =
        elapsedKnown.length > 0
          ? elapsedKnown.reduce((sum, i) => sum + (i.elapsed || 0), 0)
          : null;
      return {
        member: m,
        finishedCount: owned.length,
        knownCount: knownItems.length,
        tokens,
        elapsed,
      };
    });
  }, [task.items, task.members]);

  const reportedMembersCount = memberStats.filter(s => s.tokens !== null).length;

  const taskMemberIds = useMemo(() => new Set<Id>(task.members.map(m => m.id)), [task.members]);
  const relevantQuota = useMemo(() => {
    const matched = data.quota.filter(q => taskMemberIds.has(q.id));
    return matched.length > 0 ? matched : data.quota;
  }, [data.quota, taskMemberIds]);

  const handleRefreshQuota = async () => {
    setQuotaError('');
    setRefreshingQuota(true);
    try {
      await refreshQuota();
    } catch (err) {
      setQuotaError(getErrorText(err));
    } finally {
      setRefreshingQuota(false);
    }
  };

  return (
    <div className="tp-usage-wrap">
      <div className="tp-usage-kpis">
        <div className="tp-kpi-card">
          <span className="tp-kpi-label">已知 Token</span>
          <div className="tp-kpi-val">
            <TokenValue tokens={usage.tokens} />
          </div>
          <span className="tp-kpi-sub">
            {reportedMembersCount}/{task.members.length} 成员 · {usage.known}/{usage.total} 节点已上报
          </span>
        </div>

        <div className="tp-kpi-card">
          <span className="tp-kpi-label">调用费用</span>
          <div className="tp-kpi-val">
            <CostTag library={data.library} />
          </div>
          <span className="tp-kpi-sub">
            {data.library === 'live'
              ? '以各本机工具订阅或接口账单为准，不将未知显示为 0。'
              : '演练库不调用真实模型，不产生费用。'}
          </span>
        </div>

        <div className="tp-kpi-card">
          <span className="tp-kpi-label">执行记录</span>
          <div className="tp-kpi-val">{task.items.length}</div>
          <span className="tp-kpi-sub">含全部轮次与历史返工节点</span>
        </div>
      </div>

      <section className="tp-card">
        <div className="tp-card-head">
          <h2 className="tp-card-title">
            <Gauge size={16} aria-hidden="true" />
            <span>成员订阅额度</span>
          </h2>
          <button
            type="button"
            className="tp-btn tp-btn-sm"
            disabled={!online || busy || refreshingQuota || data.library !== 'live'}
            title={data.library !== 'live' ? '演练库不探测真实额度' : '手动刷新本机订阅额度'}
            onClick={() => {
              void handleRefreshQuota();
            }}
          >
            <RefreshCw size={13} className={refreshingQuota ? 'tp-spin' : undefined} aria-hidden="true" />
            <span>刷新额度</span>
          </button>
        </div>

        {quotaError ? (
          <div className="tp-inline-error" style={{ marginBottom: 10 }} role="alert">
            <AlertTriangle size={14} aria-hidden="true" />
            <span>{quotaError}</span>
          </div>
        ) : null}

        {relevantQuota.length > 0 ? (
          <div className="tp-quota-grid">
            {relevantQuota.map((q, idx) => {
              const pct =
                q.remainingPercent !== null
                  ? Math.max(0, Math.min(100, q.remainingPercent))
                  : null;
              return (
                <div key={`${q.id}-${q.label}-${idx}`} className="tp-quota-card">
                  <div className="tp-member-row-top">
                    <MemberChip id={q.id} />
                    <span className="tp-tag">额度</span>
                  </div>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>{q.label || '订阅额度'}</div>
                  {pct !== null ? (
                    <>
                      <div className="tp-quota-bar-track" aria-label={`剩余额度 ${pct}%`}>
                        <div className="tp-quota-bar-fill" style={{ width: `${pct}%` }} />
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                        <span>剩余 {pct}%</span>
                        <span>{q.value || '—'}</span>
                      </div>
                    </>
                  ) : (
                    <div style={{ fontSize: 13 }}>
                      {q.value ? (
                        <span>{q.value}</span>
                      ) : (
                        <span className="tp-unreported" title="未上报" aria-label="未上报">
                          —
                        </span>
                      )}
                    </div>
                  )}
                  <div className="tp-meta-line" style={{ marginTop: 0 }}>
                    <span>来源：{q.source || '未上报'}</span>
                    <span className="tp-meta-dot">·</span>
                    <span>更新：{q.updated ? formatTime(q.updated) : '未上报'}</span>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <p className="tp-meta-line" style={{ margin: 0 }}>
            当前暂无上报的成员订阅额度数据。
          </p>
        )}
      </section>

      <section className="tp-card">
        <div className="tp-card-head">
          <h2 className="tp-card-title">
            <Users size={16} aria-hidden="true" />
            <span>按成员汇总</span>
          </h2>
        </div>
        <div className="tp-table-scroll">
          <table className="tp-table">
            <thead>
              <tr>
                <th>成员</th>
                <th>模型与强度</th>
                <th>上报节点</th>
                <th>累计耗时</th>
                <th>已知 Token</th>
                <th>费用</th>
              </tr>
            </thead>
            <tbody>
              {memberStats.map(s => (
                <tr key={s.member.id}>
                  <td>
                    <MemberChip id={s.member.id} />
                  </td>
                  <td className="tp-mono-sub">
                    {s.member.model} · {effortLabel(s.member.effort)}
                  </td>
                  <td>
                    {s.knownCount}/{s.finishedCount}
                  </td>
                  <td>{formatElapsed(s.elapsed)}</td>
                  <td>
                    <TokenValue tokens={s.tokens} />
                  </td>
                  <td>
                    <CostTag library={data.library} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="tp-card">
        <div className="tp-card-head">
          <h2 className="tp-card-title">
            <FileText size={16} aria-hidden="true" />
            <span>节点明细</span>
          </h2>
        </div>
        {task.items.length > 0 ? (
          <div className="tp-table-scroll">
            <table className="tp-table">
              <thead>
                <tr>
                  <th>节点</th>
                  <th>成员</th>
                  <th>状态</th>
                  <th>耗时</th>
                  <th>Token</th>
                  <th>费用</th>
                </tr>
              </thead>
              <tbody>
                {task.items.map(item => (
                  <tr key={item.id}>
                    <td>
                      <span className="tp-tag" style={{ marginRight: 6 }}>
                        R{item.round}
                      </span>
                      <span>{item.title}</span>
                    </td>
                    <td>
                      <MemberChip id={item.actor} />
                    </td>
                    <td>
                      <ItemStateBadge state={item.state} hasDeps={item.deps.length > 0} />
                    </td>
                    <td>{formatElapsed(item.elapsed)}</td>
                    <td>
                      <TokenValue tokens={item.tokens} />
                    </td>
                    <td>
                      <CostTag library={data.library} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="tp-meta-line" style={{ margin: 0 }}>
            暂无执行节点记录。
          </p>
        )}
      </section>
    </div>
  );
}

// 浏览器完整任务详情视图
function FullTaskView(props: TaskProps) {
  const { task, data, busy, online, dark, act, refresh, openInBrowser, treeUrl } = props;

  // 页签状态：仅在切换 task.id 时按规则初始化，轮询绝不跳页
  const [activeTab, setActiveTab] = useState<TabKey>(() => pickInitialTab(task));

  // 已访问过的 iframe 视图持久化挂载（切换页签不销毁、不白闪，完整保留横向任务树状态）
  const [mountedFrames, setMountedFrames] = useState<Record<FrameTabKey, boolean>>(() => {
    const initial = pickInitialTab(task);
    return {
      tree: initial === 'tree' && task.state !== 'PENDING_APPROVAL',
      git: false,
      events: false,
    };
  });

  // 审批草稿与版本锁定
  const [draftMembers, setDraftMembers] = useState<Member[]>(() => cloneMembers(task.members));
  const [approvalDirty, setApprovalDirty] = useState(false);
  const [customizing, setCustomizing] = useState(false);
  const [approvalCancelConfirm, setApprovalCancelConfirm] = useState(false);
  const [approvalBaseVersion, setApprovalBaseVersion] = useState<number>(task.version);

  // 运行期操作状态与版本锁定
  const [topPanel, setTopPanel] = useState<TopPanel>(null);
  const [opVersion, setOpVersion] = useState<number | null>(null);
  const [appendTo, setAppendTo] = useState<Id>(() => task.members[0]?.id ?? task.controller);
  const [appendBrief, setAppendBrief] = useState('');
  const [appendConfirmStep, setAppendConfirmStep] = useState(false);
  const [handoffTo, setHandoffTo] = useState<Id | ''>('');
  const [handoffConfirmStep, setHandoffConfirmStep] = useState(false);

  // 节点展开、验收确认与返工草稿（按 item.id 持久保存，轮询不丢输入）
  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({});
  const [showHistory, setShowHistory] = useState(false);
  const [showInputCard, setShowInputCard] = useState(false);
  const [acceptOpenId, setAcceptOpenId] = useState<string | null>(null);
  const [reworkOpenId, setReworkOpenId] = useState<string | null>(null);
  const [reworkNotes, setReworkNotes] = useState<Record<string, string>>({});
  const [reworkConfirmId, setReworkConfirmId] = useState<string | null>(null);

  const [highlightId, setHighlightId] = useState<string | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [localBusy, setLocalBusy] = useState(false);
  const [actionError, setActionError] = useState('');
  const [tabsFadeRight, setTabsFadeRight] = useState(true);

  const bodyRef = useRef<HTMLDivElement | null>(null);
  const tabsRef = useRef<HTMLDivElement | null>(null);
  const tabBtnRefs = useRef<Partial<Record<TabKey, HTMLButtonElement | null>>>({});
  const itemRefs = useRef<Record<string, HTMLElement | null>>({});
  const moreDesktopRef = useRef<HTMLDivElement | null>(null);
  const moreMobileRef = useRef<HTMLDivElement | null>(null);
  const scrollTimerRef = useRef<number | null>(null);
  const prevTaskIdRef = useRef<string>(task.id);

  const isPending = task.state === 'PENDING_APPROVAL';
  const isTerminal = task.state === 'COMPLETED' || task.state === 'CANCELLED';
  const isPaused = task.state === 'PAUSED';
  const isActive = task.state === 'ACTIVE';

  // 仅当切换为另一条任务时重置页面状态（轮询同 task.id 时绝不重置）
  useEffect(() => {
    if (prevTaskIdRef.current === task.id) return;
    prevTaskIdRef.current = task.id;
    const initTab = pickInitialTab(task);
    setActiveTab(initTab);
    setMountedFrames({
      tree: initTab === 'tree' && task.state !== 'PENDING_APPROVAL',
      git: false,
      events: false,
    });
    setDraftMembers(cloneMembers(task.members));
    setApprovalDirty(false);
    setCustomizing(false);
    setApprovalCancelConfirm(false);
    setApprovalBaseVersion(task.version);
    setTopPanel(null);
    setOpVersion(null);
    setAppendTo(task.members[0]?.id ?? task.controller);
    setAppendBrief('');
    setAppendConfirmStep(false);
    setHandoffTo('');
    setHandoffConfirmStep(false);
    setExpandedMap({});
    setShowHistory(false);
    setShowInputCard(false);
    setAcceptOpenId(null);
    setReworkOpenId(null);
    setReworkNotes({});
    setReworkConfirmId(null);
    setHighlightId(null);
    setMoreOpen(false);
    setActionError('');
  }, [task.id]);

  // 访问任务树/Git/事件流时按需懒加载对应 iframe，加载后保留不卸载
  const selectTab = (next: TabKey) => {
    if (isPending && (next === 'tree' || next === 'git' || next === 'events')) return;
    setActiveTab(next);
    if (next === 'tree' || next === 'git' || next === 'events') {
      setMountedFrames(prev => (prev[next] ? prev : { ...prev, [next]: true }));
    }
  };

  useEffect(() => {
    return () => {
      if (scrollTimerRef.current !== null) {
        window.clearTimeout(scrollTimerRef.current);
      }
    };
  }, []);

  // 点击外部或按 Escape 关闭「更多」菜单
  useEffect(() => {
    if (!moreOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (moreDesktopRef.current?.contains(target) || moreMobileRef.current?.contains(target)) {
        return;
      }
      setMoreOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMoreOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [moreOpen]);

  const c = useMemo(() => counts(task), [task]);
  const agentMap = useMemo(() => new Map<Id, Agent>(data.agents.map(a => [a.id, a])), [data.agents]);

  const isApprovalStale = isPending && task.version !== approvalBaseVersion;
  const isOperating = topPanel !== null || acceptOpenId !== null || reworkOpenId !== null;
  const isOpStale = !isPending && isOperating && opVersion !== null && task.version !== opVersion;
  const canMutate = online && !busy && !localBusy;

  // 有序执行节点：需核查 -> 待验收 -> 执行中 -> 已排队 -> 已验收；历史单独折叠
  const { orderedActiveItems, historyItems, itemTitleMap, itemStateMap, firstCheckItem, firstReviewItem } =
    useMemo(() => {
      const titleMap = new Map<string, string>();
      const stateMap = new Map<string, string>();
      for (const i of task.items) {
        titleMap.set(i.id, i.title);
        stateMap.set(i.id, i.state);
      }
      const active = task.items.filter(i => !['REWORK_REQUESTED', 'CANCELLED'].includes(i.state));
      const history = task.items.filter(i => ['REWORK_REQUESTED', 'CANCELLED'].includes(i.state));
      const rank = (s: string) =>
        s === 'CHECK_REQUIRED'
          ? 0
          : s === 'READY_FOR_REVIEW'
            ? 1
            : s === 'RUNNING'
              ? 2
              : s === 'QUEUED'
                ? 3
                : 4;
      const ordered = [...active].sort((a, b) => rank(a.state) - rank(b.state));
      return {
        orderedActiveItems: ordered,
        historyItems: history,
        itemTitleMap: titleMap,
        itemStateMap: stateMap,
        firstCheckItem: ordered.find(i => i.state === 'CHECK_REQUIRED'),
        firstReviewItem: ordered.find(i => i.state === 'READY_FOR_REVIEW'),
      };
    }, [task.items]);

  const canAppend = isActive && c.running === 0 && c.queued === 0;
  const handoffCandidates = useMemo(
    () => task.members.filter(m => m.id !== task.controller),
    [task.members, task.controller],
  );
  const hasUnfinishedWork = c.running > 0 || c.queued > 0 || c.review > 0 || c.check > 0;
  const canHandoff = isActive && !hasUnfinishedWork && handoffCandidates.length > 0;

  // 异常与待验收默认展开结果，其余保持精炼收起态，用户随时可点击展开
  const isItemExpanded = (item: Item) => {
    if (Object.prototype.hasOwnProperty.call(expandedMap, item.id)) {
      return Boolean(expandedMap[item.id]);
    }
    return item.state === 'CHECK_REQUIRED' || item.state === 'READY_FOR_REVIEW';
  };

  const jumpToItem = (item: Item, openReworkDirectly?: boolean) => {
    setActiveTab('overview');
    setExpandedMap(prev => ({ ...prev, [item.id]: true }));
    setHighlightId(item.id);
    if (openReworkDirectly && !isPaused && !isTerminal) {
      setAcceptOpenId(null);
      setReworkOpenId(item.id);
      setReworkConfirmId(null);
      setOpVersion(prev => prev ?? task.version);
    }
    if (scrollTimerRef.current !== null) {
      window.clearTimeout(scrollTimerRef.current);
    }
    scrollTimerRef.current = window.setTimeout(() => {
      const el = itemRefs.current[item.id];
      el?.scrollIntoView({
        behavior: data.prefs.reduceMotion ? 'auto' : 'smooth',
        block: 'start',
      });
    }, 60);
  };

  const openTopPanel = (panel: TopPanel) => {
    setActionError('');
    setMoreOpen(false);
    if (panel === null) {
      setTopPanel(null);
      setAppendConfirmStep(false);
      setHandoffConfirmStep(false);
      if (acceptOpenId === null && reworkOpenId === null) setOpVersion(null);
      return;
    }
    setActiveTab('overview');
    setTopPanel(panel);
    setAppendConfirmStep(false);
    setHandoffConfirmStep(false);
    setOpVersion(prev => prev ?? task.version);

    if (panel === 'append') {
      const validIds = new Set(task.members.map(m => m.id));
      if (!validIds.has(appendTo)) {
        setAppendTo(task.members[0]?.id ?? task.controller);
      }
    }
    if (panel === 'handoff') {
      const validHandoff = handoffCandidates.some(m => m.id === handoffTo);
      if (!validHandoff) {
        setHandoffTo(handoffCandidates[0]?.id ?? '');
      }
    }
    if (scrollTimerRef.current !== null) {
      window.clearTimeout(scrollTimerRef.current);
    }
    scrollTimerRef.current = window.setTimeout(() => {
      bodyRef.current?.scrollTo({
        top: 0,
        behavior: data.prefs.reduceMotion ? 'auto' : 'smooth',
      });
    }, 40);
  };

  const handleRefreshApproval = () => {
    setActionError('');
    refresh();
    setApprovalBaseVersion(task.version);
    if (!approvalDirty) {
      setDraftMembers(cloneMembers(task.members));
    }
  };

  const handleRefreshOperation = () => {
    setActionError('');
    refresh();
    let stillAcceptOpen = acceptOpenId;
    if (stillAcceptOpen) {
      const target = task.items.find(i => i.id === stillAcceptOpen);
      if (!target || target.state !== 'READY_FOR_REVIEW' || isTerminal) {
        stillAcceptOpen = null;
        setAcceptOpenId(null);
      }
    }
    let stillReworkOpen = reworkOpenId;
    if (stillReworkOpen) {
      const target = task.items.find(i => i.id === stillReworkOpen);
      if (!target || !['READY_FOR_REVIEW', 'CHECK_REQUIRED'].includes(target.state) || isTerminal) {
        stillReworkOpen = null;
        setReworkOpenId(null);
        setReworkConfirmId(null);
      }
    }
    let stillTop = topPanel;
    if (stillTop && isTerminal) {
      stillTop = null;
      setTopPanel(null);
      setAppendConfirmStep(false);
      setHandoffConfirmStep(false);
    }
    if (stillTop === null && stillAcceptOpen === null && stillReworkOpen === null) {
      setOpVersion(null);
    } else {
      setOpVersion(task.version);
    }
  };

  const runAct = async (
    action: Action,
    fields?: {
      item?: string;
      note?: string;
      to?: Id;
      brief?: string;
      members?: Member[];
      requestId?: string | number;
      decision?: ApprovalDecision;
      analyst?: Id | null;
    },
    onSuccess?: () => void,
  ) => {
    setActionError('');
    setLocalBusy(true);
    try {
      await act(task, action, fields);
      onSuccess?.();
    } catch (err) {
      setActionError(getErrorText(err));
    } finally {
      setLocalBusy(false);
    }
  };

  const handleChangeMember = (id: Id, family: string, effort: string) => {
    const agent = agentMap.get(id);
    if (!agent || agent.models.length === 0) return;
    const cfg = pickConfig(agent, family, effort);
    setApprovalDirty(true);
    setActionError('');
    setDraftMembers(prev =>
      prev.map(m => (m.id === id ? { ...m, model: cfg.model, effort: cfg.effort } : m)),
    );
  };

  const handleResetDefault = () => {
    setActionError('');
    setApprovalDirty(true);
    setDraftMembers(prev => prev.map(m => getAgentDefaultMember(m, agentMap.get(m.id))));
  };

  const handleApprove = () => {
    const membersPayload: Member[] = draftMembers.map(m => ({
      id: m.id,
      role: m.role,
      model: m.model,
      effort: m.effort,
    }));
    void runAct('approve', { members: membersPayload }, () => {
      setApprovalDirty(false);
      setCustomizing(false);
      setApprovalCancelConfirm(false);
      setActiveTab('tree');
      setMountedFrames(prev => ({ ...prev, tree: true }));
    });
  };

  const handleBackToCompose = () => {
    const draft: Draft = {
      title: task.title,
      goal: task.goal,
      criteria: task.criteria,
      workspace: task.workspace,
      mode: task.mode,
      allow: [...task.allow],
      controller: task.controller,
      members: draftMembers.map(m => ({
        id: m.id,
        role: m.role,
        model: m.model,
        effort: m.effort,
      })),
      flow: task.flow,
      ...(task.flow === 'leader_plan' && task.leaderMode ? { leaderMode: task.leaderMode } : {}),
      ...(task.analyst ? { analyst: task.analyst } : {}),
    };
    void runAct('delete', undefined, () => {
      if (props.reopenDraft) {
        props.reopenDraft(draft);
      } else {
        props.navigate('compose');
      }
    });
  };

  const handleRunAnalysis = () => {
    void runAct('analyze', { analyst: task.analyst ?? null }, () => {
      setApprovalBaseVersion(task.version + 1);
    });
  };

  const handleApplyTriage = () => {
    const triage = task.analysis?.triage;
    if (!triage) return;
    const recMap = new Map(triage.members.map(m => [m.id, m]));
    setApprovalDirty(true);
    setActionError('');
    setDraftMembers(prev =>
      prev.map(m => {
        const rec = recMap.get(m.id);
        return rec ? { ...m, role: rec.role, model: rec.model, effort: rec.effort } : m;
      }),
    );
  };

  useEffect(() => {
    if (isPending && task.analysis && (task.analysis.status === 'running' || task.analysis.status === 'ready' || task.analysis.status === 'failed')) {
      setApprovalBaseVersion(task.version);
    }
  }, [isPending, task.version, task.analysis?.status, task.analysis?.updatedAt]);

  const handleConfirmCancelApproval = () => {
    void runAct('cancel', undefined, () => {
      setApprovalCancelConfirm(false);
    });
  };

  const handlePause = () => {
    void runAct('pause');
  };

  const handleConfirmResume = () => {
    void runAct('resume', undefined, () => {
      setTopPanel(null);
      setOpVersion(null);
    });
  };

  const handleConfirmComplete = () => {
    void runAct('complete', undefined, () => {
      setTopPanel(null);
      setOpVersion(null);
    });
  };

  const handleConfirmCancelRunning = () => {
    void runAct('cancel', undefined, () => {
      setTopPanel(null);
      setOpVersion(null);
    });
  };

  const handleConfirmAppend = () => {
    const trimmed = appendBrief.trim();
    if (!trimmed) return;
    void runAct('append', { to: appendTo, brief: trimmed }, () => {
      setAppendBrief('');
      setAppendConfirmStep(false);
      setTopPanel(null);
      setOpVersion(null);
    });
  };

  const handleConfirmHandoff = () => {
    if (!handoffTo) return;
    void runAct('handoff', { to: handoffTo }, () => {
      setHandoffConfirmStep(false);
      setTopPanel(null);
      setOpVersion(null);
    });
  };

  const handleConfirmAcceptItem = (item: Item) => {
    void runAct('accept', { item: item.id }, () => {
      setAcceptOpenId(null);
      if (topPanel === null && reworkOpenId === null) setOpVersion(null);
    });
  };

  const handleConfirmReworkItem = (item: Item) => {
    const note = (reworkNotes[item.id] ?? '').trim();
    if (!note) return;
    void runAct('rework', { item: item.id, note }, () => {
      setReworkOpenId(null);
      setReworkConfirmId(null);
      setReworkNotes(prev => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      if (topPanel === null && acceptOpenId === null) setOpVersion(null);
    });
  };

  const pendingApprovals: PendingApproval[] = task.pendingApprovals ?? [];
  const pendingIdsKey = pendingApprovals.map(r => String(r.id)).join(',');
  const [approvalArmed, setApprovalArmed] = useState(false);

  // 采纳 Claude 审美评审：新审批请求出现或 ID 变化时，「批准执行」延迟 800ms 解锁防误触
  useEffect(() => {
    if (!pendingIdsKey) {
      setApprovalArmed(false);
      return;
    }
    setApprovalArmed(false);
    const timer = window.setTimeout(() => setApprovalArmed(true), 800);
    return () => window.clearTimeout(timer);
  }, [pendingIdsKey]);

  const handleDecideApproval = (req: PendingApproval, decision: ApprovalDecision) => {
    void runAct('decide_approval', { requestId: req.id, decision });
  };

  const effectiveTab: TabKey =
    isPending && (activeTab === 'tree' || activeTab === 'git' || activeTab === 'events')
      ? 'overview'
      : activeTab;

  const isIframeTab =
    effectiveTab === 'tree' || effectiveTab === 'git' || effectiveTab === 'events';

  const updateTabsFade = () => {
    const el = tabsRef.current;
    if (!el) return;
    setTabsFadeRight(el.scrollWidth - el.clientWidth - el.scrollLeft > 4);
  };

  useEffect(() => {
    const list = tabsRef.current;
    const btn = tabBtnRefs.current[effectiveTab];
    if (list && btn && list.scrollWidth > list.clientWidth + 2) {
      const targetLeft = Math.max(0, btn.offsetLeft - (list.clientWidth - btn.offsetWidth) / 2);
      list.scrollTo({
        left: targetLeft,
        behavior: data.prefs.reduceMotion ? 'auto' : 'smooth',
      });
    }
    const raf = window.requestAnimationFrame(updateTabsFade);
    window.addEventListener('resize', updateTabsFade);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener('resize', updateTabsFade);
    };
  }, [effectiveTab, isPending, data.prefs.reduceMotion]);

  // 计算顶部操作条唯一主按钮（按状态切换，长度简洁稳定）
  const primaryAction = useMemo(() => {
    if (isPending || isTerminal) return null;
    if (c.check > 0 && firstCheckItem) {
      return {
        label: `核查 (${c.check})`,
        tone: 'warn' as const,
        icon: 'check' as const,
        disabled: false,
        onClick: () => jumpToItem(firstCheckItem, false),
      };
    }
    if (isPaused) {
      return {
        label: '恢复运行',
        tone: 'primary' as const,
        icon: 'play' as const,
        disabled: !canMutate || isOpStale,
        onClick: () => openTopPanel('resume'),
      };
    }
    if (isActive && c.review > 0 && firstReviewItem) {
      return {
        label: `待确认 (${c.review})`,
        tone: 'primary' as const,
        icon: 'accept' as const,
        disabled: false,
        onClick: () => jumpToItem(firstReviewItem, false),
      };
    }
    if (isActive && task.canComplete) {
      return {
        label: '完结任务',
        tone: 'primary' as const,
        icon: 'complete' as const,
        disabled: !canMutate || isOpStale,
        onClick: () => openTopPanel('complete'),
      };
    }
    if (isActive && effectiveTab !== 'tree') {
      return {
        label: '横向任务树',
        tone: 'primary' as const,
        icon: 'tree' as const,
        disabled: false,
        onClick: () => selectTab('tree'),
      };
    }
    return null;
  }, [
    isPending,
    isTerminal,
    isPaused,
    isActive,
    c.check,
    c.review,
    firstCheckItem,
    firstReviewItem,
    task.canComplete,
    canMutate,
    isOpStale,
    effectiveTab,
  ]);

  // 「更多」菜单（保留全部操作动作：暂停、追加、移交、完结、刷新、新窗口任务树、取消）
  const renderMoreMenu = (mobile: boolean) => (
    <div className="tp-more-wrap" ref={mobile ? moreMobileRef : moreDesktopRef}>
      <button
        type="button"
        className="tp-btn"
        aria-haspopup="menu"
        aria-expanded={moreOpen}
        aria-label="更多操作"
        onClick={() => setMoreOpen(v => !v)}
      >
        <MoreHorizontal size={15} aria-hidden="true" />
        <span>更多</span>
      </button>
      {moreOpen ? (
        <div className="tp-more-menu" role="menu">
          {!isTerminal && isActive ? (
            <button
              type="button"
              className="tp-menu-item"
              role="menuitem"
              disabled={!canMutate || isOpStale}
              onClick={() => {
                setMoreOpen(false);
                handlePause();
              }}
            >
              <Pause size={15} aria-hidden="true" />
              <span>暂停后续派单（在途调用会跑完）</span>
            </button>
          ) : null}
          {!isPending && !isTerminal ? (
            <>
              <button
                type="button"
                className="tp-menu-item"
                role="menuitem"
                disabled={!canMutate || isOpStale || !canAppend}
                title={
                  !isActive
                    ? '仅进行中任务可追加派单'
                    : c.running > 0 || c.queued > 0
                      ? '当前有排队或在途节点，完成后才可追加'
                      : '向原成员追加新一轮工作'
                }
                onClick={() => openTopPanel('append')}
              >
                <Plus size={15} aria-hidden="true" />
                <span>追加派单</span>
              </button>
              <button
                type="button"
                className="tp-menu-item"
                role="menuitem"
                disabled={!canMutate || isOpStale || !canHandoff}
                title={
                  !isActive
                    ? '仅进行中任务可移交首脑'
                    : hasUnfinishedWork
                      ? '存在未完成或待验收工作，完成后才可移交首脑'
                      : handoffCandidates.length === 0
                        ? '没有其他原成员可移交'
                        : '移交首脑给其他原成员（不触发模型付费）'
                }
                onClick={() => openTopPanel('handoff')}
              >
                <ArrowLeftRight size={15} aria-hidden="true" />
                <span>移交首脑</span>
              </button>
              {task.canComplete ? (
                <button
                  type="button"
                  className="tp-menu-item"
                  role="menuitem"
                  disabled={!canMutate || isOpStale}
                  onClick={() => openTopPanel('complete')}
                >
                  <CheckCircle2 size={15} aria-hidden="true" />
                  <span>完结任务</span>
                </button>
              ) : null}
              <div className="tp-menu-sep" />
            </>
          ) : null}
          <button
            type="button"
            className="tp-menu-item"
            role="menuitem"
            onClick={() => {
              setMoreOpen(false);
              refresh();
            }}
          >
            <RefreshCw size={15} aria-hidden="true" />
            <span>刷新任务状态</span>
          </button>
          {!isPending ? (
            <button
              type="button"
              className="tp-menu-item"
              role="menuitem"
              onClick={() => {
                setMoreOpen(false);
                openInBrowser(task, true);
              }}
            >
              <ExternalLink size={15} aria-hidden="true" />
              <span>在新窗口打开横向任务树</span>
            </button>
          ) : null}
          {!isTerminal ? (
            <>
              <div className="tp-menu-sep" />
              <button
                type="button"
                className="tp-menu-item tp-menu-item-danger"
                role="menuitem"
                disabled={!canMutate || isOpStale}
                onClick={() => openTopPanel('cancel')}
              >
                <XCircle size={15} aria-hidden="true" />
                <span>取消任务</span>
              </button>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );

  const renderPrimaryButton = (mobile = false) => {
    if (!primaryAction) return null;
    const cls = primaryAction.tone === 'warn' ? 'tp-btn tp-btn-warn' : 'tp-btn tp-btn-primary';
    const label =
      mobile && primaryAction.icon === 'accept' ? `下一项待确认 (${c.review})` : primaryAction.label;
    return (
      <button
        type="button"
        className={cls}
        disabled={primaryAction.disabled}
        onClick={primaryAction.onClick}
      >
        {primaryAction.icon === 'check' ? (
          <ShieldAlert size={14} aria-hidden="true" />
        ) : primaryAction.icon === 'play' ? (
          <Play size={14} aria-hidden="true" />
        ) : primaryAction.icon === 'accept' ? (
          <CheckCircle2 size={14} aria-hidden="true" />
        ) : primaryAction.icon === 'complete' ? (
          <Check size={14} aria-hidden="true" />
        ) : (
          <Network size={14} aria-hidden="true" />
        )}
        <span>{label}</span>
      </button>
    );
  };

  const renderItemRow = (item: Item) => {
    const isThisReworkOpen = reworkOpenId === item.id;
    const isThisAcceptOpen = acceptOpenId === item.id;
    const note = reworkNotes[item.id] ?? '';
    return (
      <ItemRow
        key={item.id}
        task={task}
        item={item}
        library={data.library}
        itemTitleMap={itemTitleMap}
        itemStateMap={itemStateMap}
        parallelRunningCount={c.running}
        expanded={isItemExpanded(item)}
        highlighted={highlightId === item.id}
        acceptOpen={isThisAcceptOpen}
        reworkOpen={isThisReworkOpen}
        reworkNote={note}
        reworkConfirmStep={reworkConfirmId === item.id}
        canMutate={canMutate}
        isStale={isOpStale}
        submitting={localBusy}
        inlineError={isThisAcceptOpen || isThisReworkOpen ? actionError : ''}
        cardRef={el => {
          itemRefs.current[item.id] = el;
        }}
        onToggleExpand={() =>
          setExpandedMap(prev => ({
            ...prev,
            [item.id]: !isItemExpanded(item),
          }))
        }
        onOpenAccept={() => {
          setActionError('');
          setReworkOpenId(null);
          setReworkConfirmId(null);
          setAcceptOpenId(item.id);
          setExpandedMap(prev => ({ ...prev, [item.id]: true }));
          setOpVersion(prev => prev ?? task.version);
        }}
        onCloseAccept={() => {
          setActionError('');
          setAcceptOpenId(null);
          if (topPanel === null && reworkOpenId === null) setOpVersion(null);
        }}
        onConfirmAccept={() => handleConfirmAcceptItem(item)}
        onOpenRework={() => {
          setActionError('');
          setAcceptOpenId(null);
          setReworkOpenId(item.id);
          setReworkConfirmId(null);
          setExpandedMap(prev => ({ ...prev, [item.id]: true }));
          setOpVersion(prev => prev ?? task.version);
        }}
        onCloseRework={() => {
          setActionError('');
          setReworkOpenId(null);
          setReworkConfirmId(null);
          if (topPanel === null && acceptOpenId === null) setOpVersion(null);
        }}
        onChangeReworkNote={val => {
          setActionError('');
          setReworkNotes(prev => ({ ...prev, [item.id]: val }));
        }}
        onAdvanceReworkConfirm={() => {
          setActionError('');
          if (note.trim().length > 0) setReworkConfirmId(item.id);
        }}
        onBackReworkEdit={() => {
          setActionError('');
          setReworkConfirmId(null);
        }}
        onConfirmRework={() => handleConfirmReworkItem(item)}
        onRefreshSync={handleRefreshOperation}
      />
    );
  };

  const attentionCount = c.review + c.check;
  const hasAnyMountedFrame =
    !isPending && (mountedFrames.tree || mountedFrames.git || mountedFrames.events);

  return (
    <div
      className="tp-root"
      data-dark={dark ? 'true' : 'false'}
      data-reduce-motion={data.prefs.reduceMotion ? 'true' : 'false'}
    >
      {/* 顶部任务头 + 固定 5 页签栏（待审批到执行中页签数量不变，零跳动） */}
      <header className="tp-top">
        <div className="tp-head-row">
          <div className="tp-title-block">
            <div className="tp-title-line">
              <h1 className="tp-title">{task.title || '未命名任务'}</h1>
              <TaskStateBadge state={task.state} />
              <LibraryBadge library={data.library} />
            </div>
            <div className="tp-meta-line">
              <span>{names[task.controller]} 首脑</span>
              <span className="tp-meta-dot">·</span>
              <span>{task.members.length} 位成员</span>
              <span className="tp-meta-dot">·</span>
              <span>{task.mode === 'edit' ? '受控编辑（仅首脑）' : '只读'}</span>
              <span className="tp-meta-dot">·</span>
              <span>{formatTime(task.updated)} 更新</span>
              <span className="tp-meta-dot">·</span>
              <span className="tp-meta-id">{task.id}</span>
            </div>
          </div>

          {/* 桌面端紧凑操作条：唯一主按钮 + 简短「暂停」+ 更多 */}
          <div className="tp-action-bar tp-action-bar-desktop" aria-label="任务操作">
            {!isPending ? (
              <>
                {renderPrimaryButton(false)}
                {!isTerminal && isActive ? (
                  <button
                    type="button"
                    className="tp-btn"
                    title="暂停后续派单（已在运行的调用会自然跑完）"
                    disabled={!canMutate || isOpStale}
                    onClick={handlePause}
                  >
                    <Pause size={14} aria-hidden="true" />
                    <span>暂停</span>
                  </button>
                ) : null}
                {renderMoreMenu(false)}
              </>
            ) : null}
          </div>
        </div>

        {/* 始终保留 5 个页签：待审批时后 3 个禁用并提示「确认开始后可查看」 */}
        <div className="tp-nav-bar">
          <div className="tp-tabs-wrap" data-fade-right={tabsFadeRight ? 'true' : 'false'}>
            <div
              ref={tabsRef}
              className="tp-tabs"
              role="tablist"
              aria-label="任务详情视图"
              onScroll={updateTabsFade}
            >
              <button
                ref={el => {
                  tabBtnRefs.current.overview = el;
                }}
                type="button"
                role="tab"
                className="tp-tab"
                aria-selected={effectiveTab === 'overview'}
                onClick={() => selectTab('overview')}
              >
                <FileText size={14} aria-hidden="true" />
                <span>概览</span>
                {attentionCount > 0 && !isTerminal ? (
                  <span
                    className={`tp-tab-count ${c.check > 0 ? 'tp-tab-count-danger' : ''}`}
                    title={c.check > 0 ? `${c.check} 项需核查` : `${c.review} 项待验收`}
                  >
                    {attentionCount}
                  </span>
                ) : null}
              </button>

              <button
                ref={el => {
                  tabBtnRefs.current.tree = el;
                }}
                type="button"
                role="tab"
                className="tp-tab"
                disabled={isPending}
                title={isPending ? '确认开始后可查看横向任务树' : '查看实时横向任务树'}
                aria-selected={effectiveTab === 'tree'}
                onClick={() => selectTab('tree')}
              >
                <Network size={14} aria-hidden="true" />
                <span>任务树</span>
              </button>

              <button
                ref={el => {
                  tabBtnRefs.current.git = el;
                }}
                type="button"
                role="tab"
                className="tp-tab"
                disabled={isPending}
                title={isPending ? '确认开始后可查看 Git 轨迹' : '查看 Git 轨迹'}
                aria-selected={effectiveTab === 'git'}
                onClick={() => selectTab('git')}
              >
                <GitBranch size={14} aria-hidden="true" />
                <span>Git 轨迹</span>
              </button>

              <button
                ref={el => {
                  tabBtnRefs.current.events = el;
                }}
                type="button"
                role="tab"
                className="tp-tab"
                disabled={isPending}
                title={isPending ? '确认开始后可查看事件流' : '查看事件流'}
                aria-selected={effectiveTab === 'events'}
                onClick={() => selectTab('events')}
              >
                <ScrollText size={14} aria-hidden="true" />
                <span>事件流</span>
              </button>

              <button
                ref={el => {
                  tabBtnRefs.current.usage = el;
                }}
                type="button"
                role="tab"
                className="tp-tab"
                aria-selected={effectiveTab === 'usage'}
                onClick={() => selectTab('usage')}
              >
                <Gauge size={14} aria-hidden="true" />
                <span>用量</span>
              </button>
            </div>
          </div>

          <button
            type="button"
            className="tp-btn tp-btn-ghost tp-ext-icon-btn"
            disabled={isPending}
            aria-label="在新窗口打开横向任务树"
            title={isPending ? '确认开始后可打开独立任务树' : '在新窗口打开独立横向任务树'}
            onClick={() => openInBrowser(task, true)}
          >
            <ExternalLink size={15} aria-hidden="true" />
          </button>
        </div>
      </header>

      {/* 上下文状态横幅 */}
      {!online || isOpStale || task.warning ? (
        <div className="tp-banners">
          {!online ? (
            <div className="tp-banner tp-banner-warn" role="alert">
              <div className="tp-banner-left">
                <AlertTriangle size={15} aria-hidden="true" />
                <span>本机服务当前离线，操作已暂停；恢复后请刷新同步。</span>
              </div>
              <button type="button" className="tp-btn tp-btn-sm" onClick={refresh}>
                <RefreshCw size={13} aria-hidden="true" />
                <span>刷新</span>
              </button>
            </div>
          ) : null}

          {isOpStale ? (
            <div className="tp-banner tp-banner-warn" role="alert">
              <div className="tp-banner-left">
                <AlertTriangle size={15} aria-hidden="true" />
                <span>
                  <strong>任务已更新</strong>（v{opVersion} → v{task.version}），旧操作已锁定；刷新后可继续（草稿已保留）。
                </span>
              </div>
              <button
                type="button"
                className="tp-btn tp-btn-primary tp-btn-sm"
                onClick={handleRefreshOperation}
              >
                <RefreshCw size={13} aria-hidden="true" />
                <span>刷新</span>
              </button>
            </div>
          ) : null}

          {task.warning ? (
            <div className="tp-banner tp-banner-warn" role="status">
              <div className="tp-banner-left">
                <Info size={15} aria-hidden="true" />
                <span>{task.warning}</span>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 运行时实时审批请求卡片：无论停留在概览还是横向任务树，收到审批事件立即置顶呈现 */}
      {pendingApprovals.length > 0 ? (
        <section className="tp-live-approvals" aria-label="运行时待审批请求" role="region">
          {pendingApprovals.map(req => {
            const actorLabel = names[req.actor as Id] || req.actor;
            const kindLabel = req.type === 'command' ? '命令执行审批' : '文件变更审批';
            return (
              <div key={String(req.id)} className="tp-live-approval-card" role="alert">
                <div className="tp-live-approval-head">
                  <div className="tp-live-approval-title">
                    <ShieldAlert size={16} aria-hidden="true" />
                    <span className="tp-badge tp-badge-pending">{kindLabel}</span>
                    <strong>{actorLabel} 请求你确认：{req.summary}</strong>
                  </div>
                  <span className="tp-live-approval-meta">
                    {formatTime(req.startedAtMs)} · #{String(req.id)}
                  </span>
                </div>
                {req.detail ? (
                  <pre className="tp-live-approval-detail">{req.detail}</pre>
                ) : null}
                {actionError ? (
                  <div className="tp-inline-error" role="alert">
                    <AlertTriangle size={14} aria-hidden="true" />
                    <span>{actionError}</span>
                  </div>
                ) : null}
                <div className="tp-live-approval-actions">
                  <span className="tp-live-approval-hint">
                    未确认前该操作保持挂起，绝不自动批准。
                  </span>
                  <div className="tp-live-approval-btns">
                    <div className="tp-live-approval-safe">
                      <button
                        type="button"
                        className="tp-btn tp-btn-ghost tp-btn-sm"
                        disabled={!canMutate || localBusy}
                        onClick={() => handleDecideApproval(req, 'cancel')}
                      >
                        <XCircle size={14} aria-hidden="true" />
                        <span>取消本次</span>
                      </button>
                      <button
                        type="button"
                        className="tp-btn tp-btn-sm"
                        disabled={!canMutate || localBusy}
                        onClick={() => handleDecideApproval(req, 'decline')}
                      >
                        <X size={14} aria-hidden="true" />
                        <span>拒绝</span>
                      </button>
                    </div>
                    <button
                      type="button"
                      className="tp-btn tp-btn-primary tp-btn-sm tp-live-approval-accept"
                      disabled={!canMutate || localBusy || !approvalArmed}
                      title={approvalArmed ? '明确批准该次受控操作' : '防误触保护中（约 0.8 秒后可点）'}
                      onClick={() => handleDecideApproval(req, 'accept')}
                    >
                      <Check size={14} aria-hidden="true" />
                      <span>{approvalArmed ? '批准执行' : '核对中…'}</span>
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </section>
      ) : null}

      {/* 持久化横向任务树 / Git / 事件流面板：加载后不卸载，切换页签零白闪、零跳动 */}
      {hasAnyMountedFrame ? (
        <main
          className={`tp-body-frame ${isIframeTab ? '' : 'tp-pane-hidden'}`}
          role="tabpanel"
          aria-hidden={!isIframeTab}
        >
          <div className="tp-frame-shell">
            {/* 固定 38px 顶条：状态变化时不改变下方横向任务树高度 */}
            <div
              className={`tp-frame-status-bar ${
                !isTerminal && c.check > 0
                  ? 'tp-frame-status-danger'
                  : !isTerminal && c.review > 0
                    ? 'tp-frame-status-warn'
                    : ''
              }`}
            >
              <div className="tp-frame-status-left">
                {!isTerminal && c.check > 0 ? (
                  <>
                    <ShieldAlert size={14} aria-hidden="true" />
                    <span>有 {c.check} 项异常需核查并返工（异常项不可直接验收）</span>
                  </>
                ) : !isTerminal && c.review > 0 ? (
                  <>
                    <AlertTriangle size={14} aria-hidden="true" />
                    <span>
                      {isPaused
                        ? `有 ${c.review} 项产出待验收，请先恢复运行后再确认`
                        : `有 ${c.review} 项产出待确认（后端自动验收待接入，确认后推进下一步）`}
                    </span>
                  </>
                ) : !isTerminal && isActive && task.canComplete ? (
                  <>
                    <CheckCircle2 size={14} aria-hidden="true" />
                    <span>全部执行项已验收，可手动完结任务或追加派单</span>
                  </>
                ) : (
                  <>
                    <Network size={14} aria-hidden="true" />
                    <span>
                      横向任务树实时视图 · 已验收 {c.accepted}/{c.total}
                      {c.running > 0 ? ` · ${c.running} 执行中` : ''}
                    </span>
                  </>
                )}
              </div>

              <div className="tp-frame-status-right">
                {!isTerminal && c.check > 0 && firstCheckItem ? (
                  <button
                    type="button"
                    className="tp-btn tp-btn-warn tp-btn-sm"
                    onClick={() => jumpToItem(firstCheckItem, false)}
                  >
                    <span>前往核查</span>
                  </button>
                ) : !isTerminal && c.review > 0 && firstReviewItem ? (
                  <button
                    type="button"
                    className="tp-btn tp-btn-primary tp-btn-sm"
                    onClick={() => jumpToItem(firstReviewItem, false)}
                  >
                    <span>前往确认</span>
                  </button>
                ) : !isTerminal && task.canComplete ? (
                  <button
                    type="button"
                    className="tp-btn tp-btn-primary tp-btn-sm"
                    onClick={() => openTopPanel('complete')}
                  >
                    <span>去完结</span>
                  </button>
                ) : null}
              </div>
            </div>

            <div className="tp-frame-stack">
              {typeof location !== 'undefined' &&
              location.protocol !== 'http:' &&
              location.protocol !== 'https:' ? (
                <div
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 12,
                    height: '100%',
                    padding: 24,
                    textAlign: 'center',
                  }}
                >
                  <Network size={28} aria-hidden="true" />
                  <strong>侧栏沙箱环境不支持直接嵌套本机端口画布</strong>
                  <span className="tp-mono-sub">
                    其余全部功能（新建、需求解析、首脑初判、实时审批、验收返工、删除与用量）均已在侧栏直接可用；点击下方即可在新窗口打开完整横向任务树（支持滚轮缩放）。
                  </span>
                  <div className="tp-btn-group">
                    <button
                      type="button"
                      className="tp-btn tp-btn-primary"
                      onClick={() => openInBrowser(task, true)}
                    >
                      <ExternalLink size={14} aria-hidden="true" />
                      <span>在独立窗口打开任务树</span>
                    </button>
                    <button
                      type="button"
                      className="tp-btn"
                      onClick={() => setActiveTab('overview')}
                    >
                      <span>返回概览与进度清单</span>
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  {mountedFrames.tree ? (
                    <iframe
                      className={`tp-iframe ${effectiveTab === 'tree' ? 'tp-iframe-active' : 'tp-iframe-hidden'}`}
                      title={`${task.title} - 横向任务树`}
                      src={treeUrl(task, 'tree')}
                    />
                  ) : null}
                  {mountedFrames.git ? (
                    <iframe
                      className={`tp-iframe ${effectiveTab === 'git' ? 'tp-iframe-active' : 'tp-iframe-hidden'}`}
                      title={`${task.title} - Git 轨迹`}
                      src={treeUrl(task, 'git')}
                    />
                  ) : null}
                  {mountedFrames.events ? (
                    <iframe
                      className={`tp-iframe ${effectiveTab === 'events' ? 'tp-iframe-active' : 'tp-iframe-hidden'}`}
                      title={`${task.title} - 事件流`}
                      src={treeUrl(task, 'events')}
                    />
                  ) : null}
                </>
              )}
            </div>
          </div>
        </main>
      ) : null}

      {/* 用量页签 */}
      {effectiveTab === 'usage' ? (
        <main className="tp-body" ref={bodyRef} role="tabpanel">
          <UsagePanel task={task} props={props} />
        </main>
      ) : null}

      {/* 概览页签 */}
      {effectiveTab === 'overview' ? (
        <main className="tp-body" ref={bodyRef} role="tabpanel">
          <div className="tp-overview-grid">
            <div className="tp-main-col">
              {isPending ? (
                <ApprovalCard
                  key={task.id}
                  task={task}
                  library={data.library}
                  agents={data.agents}
                  draftMembers={draftMembers}
                  customizing={customizing}
                  isStale={isApprovalStale}
                  baseVersion={approvalBaseVersion}
                  canMutate={canMutate}
                  submitting={localBusy}
                  cancelConfirm={approvalCancelConfirm}
                  inlineError={actionError}
                  onToggleCustom={() => setCustomizing(v => !v)}
                  onChangeMember={handleChangeMember}
                  onResetDefault={handleResetDefault}
                  onApprove={handleApprove}
                  onOpenCancel={() => {
                    setActionError('');
                    setApprovalCancelConfirm(true);
                  }}
                  onCloseCancel={() => {
                    setActionError('');
                    setApprovalCancelConfirm(false);
                  }}
                  onConfirmCancel={handleConfirmCancelApproval}
                  onBackToCompose={handleBackToCompose}
                  onRunAnalysis={handleRunAnalysis}
                  onApplyTriage={handleApplyTriage}
                  onRefreshSync={handleRefreshApproval}
                />
              ) : (
                <>
                  {/* 顶部内联操作抽屉：追加 / 移交 / 恢复 / 完结 / 取消 */}
                  {topPanel === 'append' ? (
                    <section className={`tp-op-drawer ${isOpStale ? 'tp-stale' : ''}`} aria-label="追加派单">
                      <div className="tp-card-head" style={{ marginBottom: 0 }}>
                        <h2 className="tp-card-title">
                          <Plus size={16} aria-hidden="true" />
                          <span>向原成员追加派单</span>
                        </h2>
                        <button
                          type="button"
                          className="tp-btn tp-btn-ghost tp-btn-sm"
                          disabled={localBusy}
                          onClick={() => openTopPanel(null)}
                        >
                          <X size={14} aria-hidden="true" />
                          <span>关闭</span>
                        </button>
                      </div>

                      {!canAppend ? (
                        <div className="tp-banner tp-banner-warn">
                          <div className="tp-banner-left">
                            <AlertTriangle size={15} aria-hidden="true" />
                            <span>仅进行中且无排队/在途调用时可追加，输入内容已保留。</span>
                          </div>
                        </div>
                      ) : null}

                      <div className="tp-field">
                        <label className="tp-label" htmlFor="tp-append-to">
                          指派给（任务原成员）
                        </label>
                        <select
                          id="tp-append-to"
                          className="tp-select"
                          value={appendTo}
                          disabled={localBusy || appendConfirmStep || isOpStale}
                          onChange={e => {
                            setActionError('');
                            setAppendTo(e.target.value as Id);
                          }}
                        >
                          {task.members.map(m => (
                            <option key={m.id} value={m.id}>
                              {names[m.id]}（{m.role} · {m.id === task.controller ? '首脑' : '只读'} · {m.model}）
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="tp-field">
                        <label className="tp-label" htmlFor="tp-append-brief">
                          追加说明（必填）
                        </label>
                        <textarea
                          id="tp-append-brief"
                          className="tp-textarea"
                          placeholder="描述需要追加的工作内容与目标…"
                          value={appendBrief}
                          disabled={localBusy || appendConfirmStep || isOpStale}
                          onChange={e => {
                            setActionError('');
                            setAppendBrief(e.target.value);
                          }}
                        />
                      </div>

                      {actionError ? (
                        <div className="tp-inline-error" role="alert">
                          <AlertTriangle size={14} aria-hidden="true" />
                          <span>{actionError}</span>
                        </div>
                      ) : null}

                      {!appendConfirmStep ? (
                        <div className="tp-btn-group">
                          <button
                            type="button"
                            className="tp-btn tp-btn-primary"
                            disabled={!canMutate || isOpStale || !canAppend || appendBrief.trim().length === 0}
                            onClick={() => setAppendConfirmStep(true)}
                          >
                            <span>下一步：确认派单</span>
                          </button>
                          <button type="button" className="tp-btn" disabled={localBusy} onClick={() => openTopPanel(null)}>
                            <span>取消</span>
                          </button>
                        </div>
                      ) : (
                        <div className="tp-confirm-box">
                          <div className="tp-confirm-title">
                            <AlertTriangle size={15} aria-hidden="true" />
                            <span>确认向 {names[appendTo]} 追加派单？</span>
                          </div>
                          <p className="tp-confirm-desc">
                            {data.library === 'live'
                              ? '提交后将向本机发起真实模型调用，费用未知；追加不会自动完结任务。'
                              : '当前为演练库，将新增本地演练节点，不调用真实模型。'}
                          </p>
                          <div className="tp-btn-group">
                            <button
                              type="button"
                              className="tp-btn tp-btn-primary"
                              disabled={!canMutate || isOpStale || !canAppend || appendBrief.trim().length === 0}
                              onClick={handleConfirmAppend}
                            >
                              {localBusy ? (
                                <Loader2 size={14} className="tp-spin" aria-hidden="true" />
                              ) : (
                                <Check size={14} aria-hidden="true" />
                              )}
                              <span>确认追加</span>
                            </button>
                            <button
                              type="button"
                              className="tp-btn"
                              disabled={localBusy}
                              onClick={() => setAppendConfirmStep(false)}
                            >
                              <span>返回修改</span>
                            </button>
                          </div>
                        </div>
                      )}
                    </section>
                  ) : null}

                  {topPanel === 'handoff' ? (
                    <section className={`tp-op-drawer ${isOpStale ? 'tp-stale' : ''}`} aria-label="移交首脑">
                      <div className="tp-card-head" style={{ marginBottom: 0 }}>
                        <h2 className="tp-card-title">
                          <ArrowLeftRight size={16} aria-hidden="true" />
                          <span>移交首脑</span>
                        </h2>
                        <button
                          type="button"
                          className="tp-btn tp-btn-ghost tp-btn-sm"
                          disabled={localBusy}
                          onClick={() => openTopPanel(null)}
                        >
                          <X size={14} aria-hidden="true" />
                          <span>关闭</span>
                        </button>
                      </div>

                      <div className="tp-banner tp-banner-info">
                        <div className="tp-banner-left">
                          <Info size={15} aria-hidden="true" />
                          <span>
                            当前首脑为 <strong>{names[task.controller]}</strong>。移交本身<strong>不触发模型调用或费用</strong>。
                            {task.mode === 'edit' ? '编辑模式下，文件白名单编辑权随首脑权一并转移。' : ''}
                          </span>
                        </div>
                      </div>

                      {!canHandoff ? (
                        <div className="tp-banner tp-banner-warn">
                          <div className="tp-banner-left">
                            <AlertTriangle size={15} aria-hidden="true" />
                            <span>需进行中、无未完成或待验收工作，且存在其他原成员时才可移交。</span>
                          </div>
                        </div>
                      ) : (
                        <div className="tp-radio-grid" role="radiogroup" aria-label="选择新首脑成员">
                          {handoffCandidates.map(m => {
                            const selected = handoffTo === m.id;
                            return (
                              <label
                                key={m.id}
                                className="tp-radio-card"
                                data-selected={selected ? 'true' : 'false'}
                              >
                                <input
                                  type="radio"
                                  name="tp-handoff-target"
                                  value={m.id}
                                  checked={selected}
                                  disabled={localBusy || handoffConfirmStep || isOpStale}
                                  onChange={() => {
                                    setActionError('');
                                    setHandoffTo(m.id);
                                  }}
                                />
                                <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
                                  <MemberChip id={m.id} />
                                  <span className="tp-mono-sub">{m.role}</span>
                                  <span className="tp-mono-sub">
                                    {m.model} · {effortLabel(m.effort)}
                                  </span>
                                </div>
                              </label>
                            );
                          })}
                        </div>
                      )}

                      {actionError ? (
                        <div className="tp-inline-error" role="alert">
                          <AlertTriangle size={14} aria-hidden="true" />
                          <span>{actionError}</span>
                        </div>
                      ) : null}

                      {!handoffConfirmStep ? (
                        <div className="tp-btn-group">
                          <button
                            type="button"
                            className="tp-btn tp-btn-primary"
                            disabled={!canMutate || isOpStale || !canHandoff || !handoffTo}
                            onClick={() => setHandoffConfirmStep(true)}
                          >
                            <span>下一步：确认移交</span>
                          </button>
                          <button type="button" className="tp-btn" disabled={localBusy} onClick={() => openTopPanel(null)}>
                            <span>取消</span>
                          </button>
                        </div>
                      ) : (
                        <div className="tp-confirm-box tp-confirm-box-info">
                          <div className="tp-confirm-title">
                            <ArrowLeftRight size={15} aria-hidden="true" />
                            <span>
                              确认将首脑从 {names[task.controller]} 移交给 {handoffTo ? names[handoffTo] : ''}？
                            </span>
                          </div>
                          <p className="tp-confirm-desc">
                            移交不触发任何模型调用；后续如需执行新工作，请手动追加派单。
                          </p>
                          <div className="tp-btn-group">
                            <button
                              type="button"
                              className="tp-btn tp-btn-primary"
                              disabled={!canMutate || isOpStale || !canHandoff || !handoffTo}
                              onClick={handleConfirmHandoff}
                            >
                              {localBusy ? (
                                <Loader2 size={14} className="tp-spin" aria-hidden="true" />
                              ) : (
                                <Check size={14} aria-hidden="true" />
                              )}
                              <span>确认移交</span>
                            </button>
                            <button
                              type="button"
                              className="tp-btn"
                              disabled={localBusy}
                              onClick={() => setHandoffConfirmStep(false)}
                            >
                              <span>返回重选</span>
                            </button>
                          </div>
                        </div>
                      )}
                    </section>
                  ) : null}

                  {topPanel === 'resume' ? (
                    <section className={`tp-op-drawer ${isOpStale ? 'tp-stale' : ''}`} aria-label="确认恢复运行">
                      <div className="tp-confirm-title">
                        <Play size={15} aria-hidden="true" />
                        <span>确认恢复任务运行？</span>
                      </div>
                      <p className="tp-confirm-desc">
                        恢复后重新允许派单与节点确认。
                        {c.queued > 0
                          ? `当前有 ${c.queued} 项排队节点，满足依赖后将开始执行${data.library === 'live' ? '（本机真实调用，费用未知）' : '（演练库不调用真实模型）'}。`
                          : ''}
                      </p>
                      {actionError ? (
                        <div className="tp-inline-error" role="alert">
                          <AlertTriangle size={14} aria-hidden="true" />
                          <span>{actionError}</span>
                        </div>
                      ) : null}
                      <div className="tp-btn-group">
                        <button
                          type="button"
                          className="tp-btn tp-btn-primary"
                          disabled={!canMutate || isOpStale || !isPaused}
                          onClick={handleConfirmResume}
                        >
                          {localBusy ? (
                            <Loader2 size={14} className="tp-spin" aria-hidden="true" />
                          ) : (
                            <Play size={14} aria-hidden="true" />
                          )}
                          <span>确认恢复</span>
                        </button>
                        <button type="button" className="tp-btn" disabled={localBusy} onClick={() => openTopPanel(null)}>
                          <span>取消</span>
                        </button>
                      </div>
                    </section>
                  ) : null}

                  {topPanel === 'complete' ? (
                    <section className={`tp-op-drawer ${isOpStale ? 'tp-stale' : ''}`} aria-label="确认完结任务">
                      <div className="tp-confirm-title">
                        <CheckCircle2 size={15} aria-hidden="true" />
                        <span>确认手动完结此任务？</span>
                      </div>
                      <p className="tp-confirm-desc">
                        完结后转为只读归档，不可再追加、移交或返工；此操作不触发模型调用。
                      </p>
                      {actionError ? (
                        <div className="tp-inline-error" role="alert">
                          <AlertTriangle size={14} aria-hidden="true" />
                          <span>{actionError}</span>
                        </div>
                      ) : null}
                      <div className="tp-btn-group">
                        <button
                          type="button"
                          className="tp-btn tp-btn-primary"
                          disabled={!canMutate || isOpStale || !task.canComplete}
                          onClick={handleConfirmComplete}
                        >
                          {localBusy ? (
                            <Loader2 size={14} className="tp-spin" aria-hidden="true" />
                          ) : (
                            <Check size={14} aria-hidden="true" />
                          )}
                          <span>确认完结</span>
                        </button>
                        <button type="button" className="tp-btn" disabled={localBusy} onClick={() => openTopPanel(null)}>
                          <span>取消</span>
                        </button>
                      </div>
                    </section>
                  ) : null}

                  {topPanel === 'cancel' ? (
                    <section
                      className={`tp-op-drawer tp-op-drawer-danger ${isOpStale ? 'tp-stale' : ''}`}
                      aria-label="确认取消任务"
                    >
                      <div className="tp-confirm-title" style={{ color: 'var(--tp-danger)' }}>
                        <AlertTriangle size={15} aria-hidden="true" />
                        <span>确认取消整个任务？</span>
                      </div>
                      <p className="tp-confirm-desc">
                        取消后任务立即终结为只读状态，排队项不再派发
                        {c.running > 0 ? `（当前仍有 ${c.running} 项在途调用无法强行中断，但结果不再流转）` : ''}。此操作不可撤销。
                      </p>
                      {actionError ? (
                        <div className="tp-inline-error" role="alert">
                          <AlertTriangle size={14} aria-hidden="true" />
                          <span>{actionError}</span>
                        </div>
                      ) : null}
                      <div className="tp-btn-group">
                        <button
                          type="button"
                          className="tp-btn tp-btn-danger-solid"
                          disabled={!canMutate || isOpStale || isTerminal}
                          onClick={handleConfirmCancelRunning}
                        >
                          {localBusy ? (
                            <Loader2 size={14} className="tp-spin" aria-hidden="true" />
                          ) : (
                            <XCircle size={14} aria-hidden="true" />
                          )}
                          <span>确认取消任务</span>
                        </button>
                        <button type="button" className="tp-btn" disabled={localBusy} onClick={() => openTopPanel(null)}>
                          <span>放弃</span>
                        </button>
                      </div>
                    </section>
                  ) : null}

                  {/* 关键状态提示 */}
                  {!isTerminal && c.check > 0 && firstCheckItem ? (
                    <div className="tp-banner tp-banner-danger" role="alert">
                      <div className="tp-banner-left">
                        <ShieldAlert size={16} aria-hidden="true" />
                        <div>
                          <div>
                            <strong>需核查：</strong>
                            {names[firstCheckItem.actor]} · {firstCheckItem.title}（R{firstCheckItem.round}）
                            {c.check > 1 ? ` 等 ${c.check} 项` : ''}
                          </div>
                          <div style={{ fontSize: 12, marginTop: 2 }}>
                            {firstCheckItem.error || '执行结果或约束存在异常，请核对后安排返工（不可直接验收）。'}
                          </div>
                        </div>
                      </div>
                      <button
                        type="button"
                        className="tp-btn tp-btn-warn tp-btn-sm"
                        onClick={() => jumpToItem(firstCheckItem, true)}
                      >
                        <span>去返工</span>
                      </button>
                    </div>
                  ) : null}

                  {isPaused ? (
                    <div className="tp-banner tp-banner-warn" role="status">
                      <div className="tp-banner-left">
                        <Pause size={15} aria-hidden="true" />
                        <span>
                          已暂停后续派单{c.running > 0 ? `（${c.running} 项在途调用会自然跑完）` : ''}；恢复运行后方可继续派单或验收。
                        </span>
                      </div>
                    </div>
                  ) : null}

                  {isActive && task.canComplete ? (
                    <div className="tp-banner tp-banner-success" role="status">
                      <div className="tp-banner-left">
                        <CheckCircle2 size={15} aria-hidden="true" style={{ color: 'var(--tp-success)' }} />
                        <span>
                          全部执行项已验收就绪，可手动点击「完结任务」归档，或继续追加派单 / 移交首脑。
                        </span>
                      </div>
                    </div>
                  ) : null}

                  {/* 单面整合执行进展清单（简洁清晰，不割裂为多组厚卡片） */}
                  <section className="tp-items-sheet" aria-label="执行进展">
                    <div className="tp-items-sheet-head">
                      <div className="tp-title-line">
                        <h2 className="tp-card-title">
                          <ListChecks size={16} aria-hidden="true" />
                          <span>执行进展</span>
                        </h2>
                        <span className="tp-progress-pill">
                          {c.accepted}/{c.total} 已验收
                        </span>
                        {c.running > 0 ? <span className="tp-tag tp-tag-controller">{c.running} 执行中</span> : null}
                        {c.queued > 0 ? <span className="tp-tag">{c.queued} 排队</span> : null}
                      </div>

                      <div className="tp-overview-progress">
                        {c.total > 0 ? (
                          <div className="tp-seg-bar" aria-hidden="true">
                            {orderedActiveItems.map(i => (
                              <span
                                key={i.id}
                                className={`tp-seg ${
                                  i.state === 'ACCEPTED'
                                    ? 'tp-seg-accepted'
                                    : i.state === 'RUNNING'
                                      ? 'tp-seg-running'
                                      : i.state === 'READY_FOR_REVIEW'
                                        ? 'tp-seg-review'
                                        : i.state === 'CHECK_REQUIRED'
                                          ? 'tp-seg-check'
                                          : ''
                                }`}
                              />
                            ))}
                          </div>
                        ) : null}
                        <button
                          type="button"
                          className="tp-btn tp-btn-ghost tp-btn-sm"
                          onClick={() => selectTab('tree')}
                        >
                          <Network size={14} aria-hidden="true" />
                          <span>横向任务树</span>
                        </button>
                      </div>
                    </div>

                    {/* 诚实说明：简化呈现但不伪称后端已自动验收 */}
                    {!isTerminal && c.review > 0 ? (
                      <div className="tp-review-honest-strip" role="status">
                        <Info size={13} aria-hidden="true" />
                        <span>
                          当前有 {c.review} 项产出待验收：后端自动验收尚未接入，仍需点击「确认验收」以推进下游（单项确认不会自动完结任务）。
                        </span>
                      </div>
                    ) : null}

                    {orderedActiveItems.length === 0 ? (
                      <div className="tp-items-empty">当前暂无有效执行节点。</div>
                    ) : (
                      <div className="tp-item-list">
                        {orderedActiveItems.map(renderItemRow)}
                      </div>
                    )}
                  </section>

                  {/* 历史返工与已取消轮次（默认折叠） */}
                  {historyItems.length > 0 ? (
                    <section className="tp-collapse-card" aria-label="历史轮次记录">
                      <button
                        type="button"
                        className="tp-collapse-trigger"
                        aria-expanded={showHistory}
                        onClick={() => setShowHistory(v => !v)}
                      >
                        <span className="tp-collapse-title">
                          <History size={14} aria-hidden="true" />
                          <span>历史返工与已取消轮次（{historyItems.length}）</span>
                        </span>
                        {showHistory ? (
                          <ChevronUp size={15} aria-hidden="true" />
                        ) : (
                          <ChevronDown size={15} aria-hidden="true" />
                        )}
                      </button>
                      {showHistory ? (
                        <div className="tp-item-list tp-item-list-sub">
                          {historyItems.map(renderItemRow)}
                        </div>
                      ) : null}
                    </section>
                  ) : null}

                  {/* 原始任务描述（折叠回看） */}
                  <section className="tp-collapse-card">
                    <button
                      type="button"
                      className="tp-collapse-trigger"
                      aria-expanded={showInputCard}
                      onClick={() => setShowInputCard(v => !v)}
                    >
                      <span className="tp-collapse-title">
                        <FileText size={14} aria-hidden="true" />
                        <span>原始任务描述</span>
                      </span>
                      {showInputCard ? (
                        <ChevronUp size={15} aria-hidden="true" />
                      ) : (
                        <ChevronDown size={15} aria-hidden="true" />
                      )}
                    </button>
                    {showInputCard ? (
                      <div className="tp-collapse-body">
                        <p className="tp-pre-text">{task.goal || '未填写任务描述'}</p>
                      </div>
                    ) : null}
                  </section>
                </>
              )}
            </div>

            {/* 仅在概览页签展示右侧统一摘要栏 */}
            <SchemeSidebar
              task={task}
              library={data.library}
              agents={data.agents}
              onOpenUsage={() => selectTab('usage')}
            />
          </div>
        </main>
      ) : null}

      {/* 窄屏（<720px）底部固定操作条 */}
      {!isPending && !isTerminal ? (
        <div className="tp-action-bar-mobile" aria-label="快捷操作条">
          {renderPrimaryButton(true) ?? (
            <button
              type="button"
              className="tp-btn"
              style={{ flex: '1 1 auto' }}
              title="暂停后续派单（在途调用会跑完）"
              disabled={!canMutate || isOpStale || !isActive}
              onClick={handlePause}
            >
              <Pause size={15} aria-hidden="true" />
              <span>暂停</span>
            </button>
          )}
          {renderMoreMenu(true)}
        </div>
      ) : null}
    </div>
  );
}

export default function TaskPage(props: TaskProps) {
  if (props.compact) {
    return <CompactTaskView {...props} />;
  }
  return <FullTaskView {...props} />;
}
