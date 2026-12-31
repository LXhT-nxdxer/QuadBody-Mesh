import { useMemo, useState } from 'react';
import type { CSSProperties, FormEvent } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  BarChart3,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  ExternalLink,
  FlaskConical,
  Gauge,
  HelpCircle,
  Info,
  Keyboard,
  Layers,
  ListChecks,
  Lock,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  XCircle,
} from 'lucide-react';
import type { Agent, ClaudeSource, Id, Library, Preferences, Quota, StudioProps, Task } from './contract';
import {
  counts,
  effortLabel,
  families,
  ids,
  levels,
  modelFamily,
  names,
  pickConfig,
  tasksUsage,
} from './contract';
import './panels.css';

/** 成员色 CSS 变量映射（仅用于成员芯片与左侧细条） */
export function agentAccentVar(id: Id): string {
  switch (id) {
    case 'claude':
      return 'var(--qbs-agent-claude)';
    case 'gemini':
      return 'var(--qbs-agent-gemini)';
    case 'codex':
      return 'var(--qbs-agent-codex)';
    case 'dsh':
      return 'var(--qbs-agent-dsh)';
  }
}

/** Token 数值格式化：null 返回 null，0 返回 "0"，绝不将未知当作 0 */
export function formatTokens(n: number | null): string | null {
  if (n == null || !Number.isFinite(n)) return null;
  return Math.round(n).toLocaleString('zh-CN');
}

/** 毫秒时间戳格式化（简短时间） */
export function formatShortTime(ms: number | null): string | null {
  if (ms == null || !Number.isFinite(ms) || ms <= 0) return null;
  const d = new Date(ms);
  const now = new Date();
  const pad = (v: number) => String(v).padStart(2, '0');
  const md = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.getFullYear() !== now.getFullYear()) {
    return `${d.getFullYear()}-${md} ${hm}`;
  }
  return `${md} ${hm}`;
}

/** 毫秒时间戳完整格式化（用于悬停提示） */
export function formatFullTime(ms: number | null): string {
  if (ms == null || !Number.isFinite(ms) || ms <= 0) return '时间未上报';
  const d = new Date(ms);
  const pad = (v: number) => String(v).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

/** 耗时格式化（单位：秒） */
export function formatElapsed(sec: number | null): string | null {
  if (sec == null || !Number.isFinite(sec) || sec < 0) return null;
  if (sec < 60) return `${Math.round(sec)} 秒`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return s > 0 ? `${m} 分 ${s} 秒` : `${m} 分钟`;
}

export type TaskBadgeTone = 'warn' | 'danger' | 'primary' | 'success' | 'muted';

export interface TaskBadgeInfo {
  label: string;
  tone: TaskBadgeTone;
  kind: 'approval' | 'check' | 'review' | 'complete' | 'paused' | 'active' | 'done' | 'cancelled';
}

/** 计算任务状态展示（图标 + 文字），待验收绝不等同于已完成 */
export function getTaskBadge(task: Task): TaskBadgeInfo {
  if (task.state === 'CANCELLED') {
    return { label: '已取消', tone: 'muted', kind: 'cancelled' };
  }
  if (task.state === 'COMPLETED') {
    return { label: '已完成', tone: 'success', kind: 'done' };
  }
  const c = counts(task);
  const liveApprovals = task.pendingApprovals?.length ?? task.pendingApprovalCount ?? 0;
  if (liveApprovals > 0) {
    return {
      label: `${liveApprovals} 待实时审批`,
      tone: 'warn',
      kind: 'approval',
    };
  }
  if (task.state === 'CHECK_REQUIRED' || c.check > 0) {
    return {
      label: c.check > 0 ? `${c.check} 需核查` : '需核查',
      tone: 'danger',
      kind: 'check',
    };
  }
  if (task.state === 'PENDING_APPROVAL') {
    return { label: '待审批', tone: 'warn', kind: 'approval' };
  }
  if (c.review > 0) {
    return { label: `${c.review} 待验收`, tone: 'warn', kind: 'review' };
  }
  if (task.canComplete) {
    return { label: '可完结', tone: 'primary', kind: 'complete' };
  }
  if (task.state === 'PAUSED') {
    return { label: '已暂停', tone: 'muted', kind: 'paused' };
  }
  if (task.state === 'ACTIVE') {
    return { label: '进行中', tone: 'primary', kind: 'active' };
  }
  return { label: task.state || '未知状态', tone: 'muted', kind: 'paused' };
}

/** 渲染任务状态对应图标 */
export function TaskBadgeIcon({ kind, size = 13 }: { kind: TaskBadgeInfo['kind']; size?: number }) {
  switch (kind) {
    case 'approval':
      return <Clock size={size} aria-hidden="true" />;
    case 'check':
      return <AlertTriangle size={size} aria-hidden="true" />;
    case 'review':
      return <ListChecks size={size} aria-hidden="true" />;
    case 'complete':
      return <ShieldCheck size={size} aria-hidden="true" />;
    case 'paused':
      return <PauseCircle size={size} aria-hidden="true" />;
    case 'active':
      return <PlayCircle size={size} aria-hidden="true" />;
    case 'done':
      return <CheckCircle2 size={size} aria-hidden="true" />;
    case 'cancelled':
      return <XCircle size={size} aria-hidden="true" />;
  }
}

/** 子项状态中文标签 */
function getItemStateLabel(state: string): string {
  const map: Record<string, string> = {
    ACCEPTED: '已验收',
    READY_FOR_REVIEW: '待验收',
    RUNNING: '执行中',
    QUEUED: '排队中',
    CHECK_REQUIRED: '需核查',
    REWORK_REQUESTED: '已返工',
    CANCELLED: '已取消',
  };
  return map[state] || state;
}

/** 成员环境状态芯片（五态：可用 / 未安装 / 未登录 / 受限 / 未知） */
function getAgentStatusMeta(agent?: Agent): {
  label: string;
  tone: 'ok' | 'warn' | 'danger' | 'muted';
  kind: 'ok' | 'warn' | 'danger' | 'muted';
} {
  if (!agent) {
    return { label: '未知', tone: 'muted', kind: 'muted' };
  }
  const raw = (agent.status || '').trim();
  const norm = raw.toLowerCase();
  if (
    raw === '可用' ||
    norm === 'available' ||
    norm === 'ready' ||
    norm === 'ok' ||
    (agent.available && !raw)
  ) {
    return { label: '可用', tone: 'ok', kind: 'ok' };
  }
  if (
    raw === '未安装' ||
    norm === 'not_installed' ||
    norm === 'not-installed' ||
    norm === 'missing' ||
    norm === 'uninstalled'
  ) {
    return { label: '未安装', tone: 'muted', kind: 'muted' };
  }
  if (
    raw === '未登录' ||
    norm === 'not_logged_in' ||
    norm === 'not-logged-in' ||
    norm === 'unauthenticated' ||
    norm === 'login_required' ||
    norm === 'logged_out'
  ) {
    return { label: '未登录', tone: 'warn', kind: 'warn' };
  }
  if (
    raw === '受限' ||
    norm === 'limited' ||
    norm === 'restricted' ||
    norm === 'rate_limited' ||
    norm === 'quota_exceeded' ||
    norm === 'blocked'
  ) {
    return { label: '受限', tone: 'danger', kind: 'danger' };
  }
  if (raw === '未知' || norm === 'unknown' || !raw) {
    return { label: '未知', tone: 'muted', kind: 'muted' };
  }
  return {
    label: raw,
    tone: agent.available ? 'ok' : 'muted',
    kind: agent.available ? 'ok' : 'muted',
  };
}

const CLAUDE_SOURCE_OPTIONS: { value: ClaudeSource; label: string }[] = [
  { value: 'auto', label: '自动检测' },
  { value: 'claude-code', label: 'Claude Code（原生）' },
  { value: 'agy', label: 'Antigravity' },
];

function normalizeClaudeSource(src?: string): ClaudeSource {
  if (src === 'claude-code' || src === 'agy' || src === 'auto') return src;
  return 'auto';
}

function resolvePreviewAgent(
  id: Id,
  agent: Agent | undefined,
  isLive: boolean,
  claudeSource: ClaudeSource,
): Agent | undefined {
  if (id !== 'claude' || !isLive || !agent) return agent;
  return agent.sources?.[claudeSource] || agent;
}

function formatClaudeDriver(driver?: string): string | null {
  const norm = (driver || '').trim().toLowerCase();
  if (norm === 'claude-code' || norm === 'claude') return 'Claude Code（原生）';
  if (norm === 'agy' || norm === 'antigravity') return 'Antigravity';
  return null;
}

function syncAgentConfig(
  agent: Agent | undefined,
  rawModel: string,
  rawEffort: string,
): { model: string; effort: string } {
  if (!agent || agent.models.length === 0) {
    return { model: rawModel, effort: rawEffort };
  }
  const validFams = families(agent);
  const preferredModel = rawModel || agent.model || '';
  const fam = preferredModel ? modelFamily(agent, preferredModel) : '';
  if (fam && validFams.includes(fam)) {
    return pickConfig(agent, fam, rawEffort || agent.effort);
  }
  const fallbackFam = agent.model ? modelFamily(agent, agent.model) : validFams[0] || '';
  if (fallbackFam && validFams.includes(fallbackFam)) {
    return pickConfig(agent, fallbackFam, agent.effort);
  }
  if (validFams[0]) {
    return pickConfig(agent, validFams[0], agent.effort);
  }
  return { model: rawModel, effort: rawEffort };
}

/** 依据当前快照构造偏好表单初始状态（仅在挂载或用户手动重置时调用） */
function createInitialPrefs(prefs: Preferences, agents: Agent[], isLive: boolean): Preferences {
  const agentMap = new Map(agents.map((a) => [a.id, a]));
  const prefMap = new Map(prefs.agents.map((a) => [a.id, a]));
  const claudeSource: ClaudeSource | undefined = isLive
    ? normalizeClaudeSource(prefs.claudeSource)
    : prefs.claudeSource;
  const resolvedClaudeSource = normalizeClaudeSource(claudeSource);
  return {
    agents: ids.map((id) => {
      const saved = prefMap.get(id);
      const live = resolvePreviewAgent(id, agentMap.get(id), isLive, resolvedClaudeSource);
      const rawModel = saved?.model || live?.model || '';
      const rawEffort = saved?.effort || live?.effort || '';
      if (isLive && id === 'claude') {
        const synced = syncAgentConfig(live, rawModel, rawEffort);
        const enabled = Boolean(live?.available) && (saved ? saved.enabled : Boolean(live?.enabled));
        return {
          id,
          enabled,
          model: synced.model,
          effort: synced.effort,
        };
      }
      if (live && live.models.length > 0 && rawModel) {
        const fam = modelFamily(live, rawModel);
        const validFams = families(live);
        if (validFams.includes(fam)) {
          const synced = pickConfig(live, fam, rawEffort);
          return {
            id,
            enabled: saved ? saved.enabled : Boolean(live.enabled),
            model: synced.model,
            effort: synced.effort,
          };
        }
      }
      return {
        id,
        enabled: saved ? saved.enabled : Boolean(live?.enabled),
        model: rawModel,
        effort: rawEffort,
      };
    }),
    theme: prefs.theme,
    reduceMotion: prefs.reduceMotion,
    library: prefs.library,
    shareTitles: Boolean(prefs.shareTitles),
    ...(claudeSource !== undefined ? { claudeSource } : {}),
  };
}

/* ================================================================
   1. 偏好设置页（仅浏览器完整模式渲染）
   ================================================================ */
export function PreferencesPanel(props: StudioProps) {
  const { data, busy, online, savePreferences, navigate } = props;
  const isLive = data.library === 'live';

  // 仅挂载时初始化，后台轮询不覆盖未保存编辑
  const [form, setForm] = useState<Preferences>(() =>
    createInitialPrefs(data.prefs, data.agents, data.library === 'live'),
  );
  const [baseVersion, setBaseVersion] = useState<number>(data.prefVersion);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  const agentMap = useMemo(() => new Map(data.agents.map((a) => [a.id, a])), [data.agents]);
  const currentClaudeSource = normalizeClaudeSource(form.claudeSource);
  const hasRemoteUpdate = dirty && data.prefVersion !== baseVersion;

  const getPreviewAgent = (id: Id, claudeSource: ClaudeSource = currentClaudeSource) =>
    resolvePreviewAgent(id, agentMap.get(id), isLive, claudeSource);

  const markDirty = () => {
    if (!dirty) {
      setBaseVersion(data.prefVersion);
      setDirty(true);
    }
  };

  const updateAgent = (
    id: Id,
    patch: Partial<{ enabled: boolean; model: string; effort: string }>,
  ) => {
    const preview = getPreviewAgent(id);
    const safePatch =
      isLive && id === 'claude' && !preview?.available && patch.enabled
        ? { ...patch, enabled: false }
        : patch;
    setForm((prev) => ({
      ...prev,
      agents: prev.agents.map((item) => (item.id === id ? { ...item, ...safePatch } : item)),
    }));
    markDirty();
  };

  const handleClaudeSourceChange = (nextSource: ClaudeSource) => {
    const nextAgent = getPreviewAgent('claude', nextSource);
    const synced = nextAgent
      ? syncAgentConfig(nextAgent, nextAgent.model, nextAgent.effort)
      : { model: '', effort: '' };
    setForm((prev) => ({
      ...prev,
      claudeSource: nextSource,
      agents: prev.agents.map((item) =>
        item.id === 'claude'
          ? {
              ...item,
              enabled: nextAgent?.available ? item.enabled : false,
              model: synced.model,
              effort: synced.effort,
            }
          : item,
      ),
    }));
    markDirty();
  };

  const handleFamilyChange = (id: Id, nextFamily: string) => {
    const agent = getPreviewAgent(id);
    const current = form.agents.find((a) => a.id === id);
    if (agent && agent.models.length > 0 && nextFamily) {
      const picked = pickConfig(agent, nextFamily, current?.effort || agent.effort);
      updateAgent(id, { model: picked.model, effort: picked.effort });
      return;
    }
    updateAgent(id, { model: nextFamily });
  };

  const handleEffortChange = (id: Id, nextEffort: string) => {
    const agent = getPreviewAgent(id);
    const current = form.agents.find((a) => a.id === id);
    if (agent && agent.models.length > 0 && current?.model) {
      const currentFam = modelFamily(agent, current.model);
      if (currentFam) {
        const picked = pickConfig(agent, currentFam, nextEffort);
        updateAgent(id, { model: picked.model, effort: picked.effort });
        return;
      }
    }
    updateAgent(id, { effort: nextEffort });
  };

  const handleResetToSaved = () => {
    setForm(createInitialPrefs(data.prefs, data.agents, isLive));
    setBaseVersion(data.prefVersion);
    setDirty(false);
  };

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (saving || busy) return;
    setSaving(true);
    try {
      const claudeSource: ClaudeSource | undefined = isLive
        ? normalizeClaudeSource(form.claudeSource)
        : form.claudeSource;
      const resolvedClaudeSource = normalizeClaudeSource(claudeSource);
      const payload: Preferences = {
        theme: form.theme,
        reduceMotion: form.reduceMotion,
        library: form.library,
        shareTitles: Boolean(form.shareTitles),
        ...(claudeSource !== undefined ? { claudeSource } : {}),
        agents: ids.map((id) => {
          const entry = form.agents.find((a) => a.id === id) || {
            id,
            enabled: false,
            model: '',
            effort: '',
          };
          const agent = resolvePreviewAgent(id, agentMap.get(id), isLive, resolvedClaudeSource);
          const enabled =
            isLive && id === 'claude' && !agent?.available ? false : entry.enabled;
          if (isLive && id === 'claude') {
            const synced = syncAgentConfig(agent, entry.model, entry.effort);
            return { id, enabled, model: synced.model, effort: synced.effort };
          }
          if (agent && agent.models.length > 0 && entry.model) {
            const fam = modelFamily(agent, entry.model);
            if (families(agent).includes(fam)) {
              const picked = pickConfig(agent, fam, entry.effort);
              return { id, enabled, model: picked.model, effort: picked.effort };
            }
          }
          return {
            id,
            enabled,
            model: entry.model,
            effort: entry.effort,
          };
        }),
      };
      await savePreferences(payload);
      setForm(payload);
      setDirty(false);
    } catch {
      // 错误提示由 app.tsx 统一展示，保留所有用户输入
    } finally {
      setSaving(false);
    }
  };

  const enabledCount = form.agents.filter((a) => {
    if (isLive && a.id === 'claude') {
      return Boolean(getPreviewAgent('claude')?.available) && a.enabled;
    }
    return a.enabled;
  }).length;

  return (
    <div className="qbp-page">
      <header className="qbp-header">
        <div className="qbp-header-main">
          <h1 className="qbp-title">
            <Sliders size={19} aria-hidden="true" />
            <span>偏好设置</span>
            {data.setup ? (
              <span className="qbp-status qbp-status--ok">
                <CheckCircle2 size={12} aria-hidden="true" />
                <span>已配置</span>
              </span>
            ) : (
              <span className="qbp-status qbp-status--warn">
                <ShieldAlert size={12} aria-hidden="true" />
                <span>本机库待首次确认</span>
              </span>
            )}
          </h1>
          <p className="qbp-subtitle">
            管理各智能体的默认启用状态、模型与思考强度。保存仅更新本机偏好，不会自动启动任务。
          </p>
        </div>
        <div className="qbp-header-actions">
          <button type="button" className="qbp-btn" onClick={() => navigate('home')}>
            返回工作台
          </button>
        </div>
      </header>

      {data.library === 'live' && !data.setup && (
        <div className="qbp-notice qbp-notice--warn" role="status">
          <div className="qbp-notice-body">
            <ShieldAlert size={16} className="qbp-notice-icon" aria-hidden="true" />
            <div>
              <strong>首次使用本机库需先保存配置：</strong>
              确认下方成员与默认档位后点击「保存并启用本机建单」。
            </div>
          </div>
        </div>
      )}

      {hasRemoteUpdate && (
        <div className="qbp-notice" role="status">
          <div className="qbp-notice-body">
            <Info size={16} className="qbp-notice-icon" aria-hidden="true" />
            <div>后台配置已刷新，当前未保存修改已保留；可直接保存覆盖或手动载入最新配置。</div>
          </div>
          <button type="button" className="qbp-btn" onClick={handleResetToSaved}>
            载入最新配置
          </button>
        </div>
      )}

      <form className="qbp-form" onSubmit={handleSubmit}>
        <section className="qbp-card" aria-labelledby="qbp-agents-heading">
          <div className="qbp-section-head">
            <div>
              <h2 id="qbp-agents-heading" className="qbp-section-title">
                四体成员默认配置
              </h2>
              <p className="qbp-section-desc">
                已启用 {enabledCount}/{ids.length} 位成员。下拉展示全部本机可用模型族，保存时同步完整模型标识。
              </p>
            </div>
          </div>

          <div className="qbp-agent-grid">
            {ids.map((id) => {
              const agent = getPreviewAgent(id);
              const entry = form.agents.find((a) => a.id === id) || {
                id,
                enabled: false,
                model: '',
                effort: '',
              };
              const isLiveClaude = isLive && id === 'claude';
              const available = Boolean(agent?.available);
              const blockEnable = isLiveClaude && !available;
              const effectiveEnabled = blockEnable ? false : entry.enabled;
              const detectedDriverLabel = isLiveClaude && available ? formatClaudeDriver(agent?.driver) : null;
              const statusMeta = getAgentStatusMeta(agent);
              const rawFamilies = agent ? families(agent) : [];
              const currentFamily =
                agent && entry.model ? modelFamily(agent, entry.model) : entry.model;
              const familyOptions =
                currentFamily && !rawFamilies.includes(currentFamily)
                  ? [currentFamily, ...rawFamilies]
                  : rawFamilies;
              const rawLevels = agent
                ? currentFamily
                  ? levels(agent, currentFamily)
                  : agent.efforts
                : [];
              const effortOptions =
                entry.effort && !rawLevels.includes(entry.effort)
                  ? [entry.effort, ...rawLevels]
                  : rawLevels;
              const cardStyle = { '--qbp-accent': agentAccentVar(id) } as CSSProperties;

              return (
                <div
                  key={id}
                  className={`qbp-agent-card ${!available ? 'qbp-agent-card--unavailable' : ''}`}
                  style={cardStyle}
                >
                  <div className="qbp-agent-top">
                    <div className="qbp-agent-id-group">
                      <span className={`qbp-agent-chip qbp-agent-chip--${id}`}>
                        <span className="qbp-agent-dot" aria-hidden="true" />
                        <span>{names[id]}</span>
                      </span>
                      <span className={`qbp-status qbp-status--${statusMeta.tone}`}>
                        {statusMeta.kind === 'ok' && <CheckCircle2 size={12} aria-hidden="true" />}
                        {statusMeta.kind === 'warn' && <AlertTriangle size={12} aria-hidden="true" />}
                        {statusMeta.kind === 'danger' && <AlertCircle size={12} aria-hidden="true" />}
                        {statusMeta.kind === 'muted' && <HelpCircle size={12} aria-hidden="true" />}
                        <span>{statusMeta.label}</span>
                      </span>
                    </div>

                    <label
                      className={`qbp-switch-label ${blockEnable ? 'qbp-switch-label--disabled' : ''}`}
                    >
                      <input
                        type="checkbox"
                        className="qbp-switch-input"
                        checked={effectiveEnabled}
                        disabled={blockEnable}
                        onChange={(e) => updateAgent(id, { enabled: e.target.checked })}
                      />
                      <span>
                        {blockEnable ? '不可启用' : effectiveEnabled ? '已启用' : '未启用'}
                      </span>
                    </label>
                  </div>

                  <p className="qbp-agent-reason">
                    {agent?.reason
                      ? agent.reason
                      : isLiveClaude
                        ? available
                          ? '已检测到该入口，可启用参与协作。'
                          : '所选入口当前不可用，已禁止启用；可切换其他入口。'
                        : available
                          ? '本机环境已就绪，可参与协作任务。'
                          : '当前环境不可用，已置灰显示。'}
                  </p>

                  {isLiveClaude && agentMap.get('claude')?.sources && (
                    <div className="qbp-field">
                      <div className="qbp-label-row">
                        <label className="qbp-label" htmlFor="qbp-claude-source">
                          调用入口
                        </label>
                        {currentClaudeSource === 'auto' && (
                          <span className="qbp-source-meta">
                            实际驱动：{detectedDriverLabel || '未检测到'}
                          </span>
                        )}
                      </div>
                      <select
                        id="qbp-claude-source"
                        className="qbp-select"
                        value={currentClaudeSource}
                        onChange={(e) =>
                          handleClaudeSourceChange(normalizeClaudeSource(e.target.value))
                        }
                      >
                        {CLAUDE_SOURCE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                      {!available && (
                        <span className="qbp-source-warn">
                          所选入口不可用，已禁止启用；可随时改回其他入口。
                        </span>
                      )}
                    </div>
                  )}

                  <div className="qbp-field-row">
                    <div className="qbp-field">
                      <label className="qbp-label" htmlFor={`qbp-model-${id}`}>
                        默认模型
                      </label>
                      <select
                        id={`qbp-model-${id}`}
                        className="qbp-select"
                        value={currentFamily}
                        disabled={familyOptions.length === 0}
                        onChange={(e) => handleFamilyChange(id, e.target.value)}
                      >
                        {familyOptions.length === 0 ? (
                          <option value="">暂无可选模型</option>
                        ) : (
                          <>
                            {!currentFamily && <option value="">请选择模型</option>}
                            {familyOptions.map((fam) => (
                              <option key={fam} value={fam}>
                                {fam}
                              </option>
                            ))}
                          </>
                        )}
                      </select>
                    </div>

                    <div className="qbp-field">
                      <label className="qbp-label" htmlFor={`qbp-effort-${id}`}>
                        思考强度
                      </label>
                      <select
                        id={`qbp-effort-${id}`}
                        className="qbp-select"
                        value={entry.effort}
                        disabled={effortOptions.length === 0}
                        onChange={(e) => handleEffortChange(id, e.target.value)}
                      >
                        {effortOptions.length === 0 ? (
                          <option value="">默认</option>
                        ) : (
                          effortOptions.map((lv) => (
                            <option key={lv} value={lv}>
                              {effortLabel(lv)}
                            </option>
                          ))
                        )}
                      </select>
                    </div>
                  </div>

                  <div className="qbp-model-id" title="保存时写入配置的完整模型标识">
                    完整标识：{entry.model || '—'}
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        <section className="qbp-card" aria-labelledby="qbp-general-heading">
          <div className="qbp-section-head">
            <div>
              <h2 id="qbp-general-heading" className="qbp-section-title">
                界面与默认库
              </h2>
              <p className="qbp-section-desc">
                演练库与本机库完全隔离；更改默认库不会影响另一库中的历史记录。
              </p>
            </div>
          </div>

          <div className="qbp-pref-grid">
            <div className="qbp-pref-group">
              <span className="qbp-pref-label">主题外观</span>
              <div className="qbp-segmented" role="radiogroup" aria-label="主题外观">
                {(
                  [
                    { value: 'system', label: '跟随系统' },
                    { value: 'light', label: '浅色' },
                    { value: 'dark', label: '深色' },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    role="radio"
                    aria-checked={form.theme === opt.value}
                    className={`qbp-seg-btn ${form.theme === opt.value ? 'qbp-seg-btn--active' : ''}`}
                    onClick={() => {
                      setForm((prev) => ({ ...prev, theme: opt.value }));
                      markDirty();
                    }}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <span className="qbp-pref-hint">也可点击顶栏按钮即时切换浅色与深色。</span>
            </div>

            <div className="qbp-pref-group">
              <span className="qbp-pref-label">默认打开库</span>
              <div className="qbp-segmented" role="radiogroup" aria-label="默认打开库">
                {(
                  [
                    { value: 'demo' as Library, label: '演练库（不调用模型）' },
                    { value: 'live' as Library, label: '本机库' },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    role="radio"
                    aria-checked={form.library === opt.value}
                    className={`qbp-seg-btn ${form.library === opt.value ? 'qbp-seg-btn--active' : ''}`}
                    onClick={() => {
                      setForm((prev) => ({ ...prev, library: opt.value }));
                      markDirty();
                    }}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <span className="qbp-pref-hint">两套库独立保存，随时可在顶栏切换。</span>
            </div>

            <div className="qbp-pref-group">
              <span className="qbp-pref-label">动效偏好</span>
              <label className="qbp-toggle-box">
                <input
                  type="checkbox"
                  className="qbp-switch-input"
                  checked={form.reduceMotion}
                  onChange={(e) => {
                    setForm((prev) => ({ ...prev, reduceMotion: e.target.checked }));
                    markDirty();
                  }}
                />
                <span>减少过渡与旋转动效</span>
              </label>
              <span className="qbp-pref-hint">开启后同步关闭任务树连线流动动画。</span>
            </div>

            <div className="qbp-pref-group">
              <span className="qbp-pref-label">反重力侧栏标题共享</span>
              <label className="qbp-toggle-box">
                <input
                  type="checkbox"
                  className="qbp-switch-input"
                  checked={Boolean(form.shareTitles)}
                  onChange={(e) => {
                    setForm((prev) => ({ ...prev, shareTitles: e.target.checked }));
                    markDirty();
                  }}
                />
                <span>在侧栏显示真实任务标题</span>
              </label>
              <span className="qbp-pref-hint">
                默认关闭（侧栏显示脱敏名称）；开启后仅共享标题，不共享任务正文或路径。
              </span>
            </div>
          </div>
        </section>

        <div className="qbp-form-footer">
          <span className="qbp-dirty-hint">
            {dirty
              ? '当前有未保存的更改。'
              : data.setup
                ? '当前设置与本机已保存偏好一致。'
                : '点击右侧按钮保存以完成本机库首次设置。'}
          </span>
          <div className="qbp-form-actions">
            <button
              type="button"
              className="qbp-btn"
              disabled={!dirty || saving}
              onClick={handleResetToSaved}
            >
              还原修改
            </button>
            <button
              type="submit"
              className="qbp-btn qbp-btn--primary"
              disabled={saving || busy || !online}
            >
              {saving ? '正在保存…' : data.setup ? '保存偏好设置' : '保存并启用本机建单'}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

/* ================================================================
   2. 用量与订阅额度页（仅浏览器完整模式渲染）
   ================================================================ */
export function UsagePanel(props: StudioProps) {
  const { data, busy, online, refreshQuota, navigate } = props;
  const [refreshingQuota, setRefreshingQuota] = useState(false);
  const [expandedTaskIds, setExpandedTaskIds] = useState<Record<string, boolean>>({});

  const totalUsage = useMemo(() => tasksUsage(data.tasks), [data.tasks]);

  const memberStats = useMemo(() => {
    const eligibleItems = data.tasks
      .flatMap((t) => t.items)
      .filter(
        (i) =>
          !['QUEUED', 'RUNNING'].includes(i.state) &&
          (i.state !== 'CANCELLED' || i.tokens != null),
      );

    return ids.map((id) => {
      const items = eligibleItems.filter((i) => i.actor === id);
      const knownTokenItems = items.filter((i) => i.tokens != null);
      const tokens = knownTokenItems.length
        ? knownTokenItems.reduce((sum, i) => sum + (i.tokens || 0), 0)
        : null;
      const knownElapsedItems = items.filter((i) => i.elapsed != null);
      const elapsed = knownElapsedItems.length
        ? knownElapsedItems.reduce((sum, i) => sum + (i.elapsed || 0), 0)
        : null;
      return {
        id,
        tokens,
        known: knownTokenItems.length,
        total: items.length,
        elapsed,
      };
    });
  }, [data.tasks]);

  const sortedTasks = useMemo(
    () => [...data.tasks].sort((a, b) => b.updated - a.updated),
    [data.tasks],
  );

  const handleRefreshQuota = async () => {
    if (data.library !== 'live' || refreshingQuota || busy || !online) return;
    setRefreshingQuota(true);
    try {
      await refreshQuota();
    } catch {
      // 错误提示由 app.tsx 统一展示
    } finally {
      setRefreshingQuota(false);
    }
  };

  const toggleExpand = (taskId: string) => {
    setExpandedTaskIds((prev) => ({ ...prev, [taskId]: !prev[taskId] }));
  };

  const totalTokensStr = formatTokens(totalUsage.tokens);

  return (
    <div className="qbp-page">
      <header className="qbp-header">
        <div className="qbp-header-main">
          <h1 className="qbp-title">
            <BarChart3 size={19} aria-hidden="true" />
            <span>用量与订阅额度</span>
            <span className="qbp-cost-tag">费用未知</span>
          </h1>
          <p className="qbp-subtitle">
            当前视图：{data.library === 'demo' ? '演练库（模拟记录，不产生真实调用）' : '本机库'}
            。仅统计实际回传的已知 Token；未上报显示「—」，不估算账单金额。
          </p>
        </div>
        <div className="qbp-header-actions">
          <button type="button" className="qbp-btn" onClick={() => navigate('home')}>
            返回工作台
          </button>
        </div>
      </header>

      {/* 单条轻量 KPI 汇总栏 */}
      <section className="qbp-kpi-bar" aria-label="总体用量摘要">
        <div className="qbp-kpi-cell">
          <span className="qbp-kpi-label">累计已知 Token</span>
          <span className="qbp-kpi-val">
            {totalTokensStr !== null ? (
              totalTokensStr
            ) : (
              <span className="qbp-unreported" title="未上报">
                —
              </span>
            )}
          </span>
          <span className="qbp-kpi-sub">
            {totalTokensStr !== null ? '按已上报节点累计' : '尚无上报记录'}
          </span>
        </div>

        <div className="qbp-kpi-cell">
          <span className="qbp-kpi-label">上报覆盖</span>
          <span className="qbp-kpi-val">
            {totalUsage.known} / {totalUsage.total}
          </span>
          <span className="qbp-kpi-sub">
            {totalUsage.total > 0
              ? `覆盖率 ${Math.round((totalUsage.known / totalUsage.total) * 100)}%`
              : '暂无已结束子项'}
          </span>
        </div>

        <div className="qbp-kpi-cell">
          <span className="qbp-kpi-label">统计任务数</span>
          <span className="qbp-kpi-val">{data.tasks.length}</span>
          <span className="qbp-kpi-sub">当前库全部任务</span>
        </div>

        <div className="qbp-kpi-cell">
          <span className="qbp-kpi-label">调用费用</span>
          <div style={{ marginTop: 2 }}>
            <span className="qbp-cost-tag">费用未知</span>
          </div>
          <span className="qbp-kpi-sub">以官方账户账单为准</span>
        </div>
      </section>

      {/* 按成员统计 */}
      <section className="qbp-card" aria-labelledby="qbp-member-usage-title">
        <div className="qbp-section-head">
          <div>
            <h2 id="qbp-member-usage-title" className="qbp-section-title">
              按成员统计
            </h2>
            <p className="qbp-section-desc">
              排除排队中、执行中及无用量的已取消项；未上报数据显示「—」。
            </p>
          </div>
        </div>

        <div className="qbp-member-usage-grid">
          {memberStats.map((m) => {
            const tokStr = formatTokens(m.tokens);
            const elapsedStr = formatElapsed(m.elapsed);
            const cardStyle = { '--qbp-accent': agentAccentVar(m.id) } as CSSProperties;
            return (
              <div key={m.id} className="qbp-member-usage-card" style={cardStyle}>
                <div className="qbp-quota-top">
                  <span className={`qbp-agent-chip qbp-agent-chip--${m.id}`}>
                    <span className="qbp-agent-dot" aria-hidden="true" />
                    <span>{names[m.id]}</span>
                  </span>
                  <span className="qbp-cost-tag">费用未知</span>
                </div>

                <div className="qbp-member-usage-val">
                  {tokStr !== null ? (
                    `${tokStr} Token`
                  ) : (
                    <span className="qbp-unreported" title="未上报">
                      —
                    </span>
                  )}
                </div>

                <div className="qbp-member-usage-meta">
                  <span>
                    上报：{m.known}/{m.total} 项
                  </span>
                  <span>
                    耗时：
                    {elapsedStr !== null ? (
                      elapsedStr
                    ) : (
                      <span className="qbp-unreported" title="未上报">
                        —
                      </span>
                    )}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* 订阅额度（仅本机手动刷新） */}
      <section className="qbp-card" aria-labelledby="qbp-quota-title">
        <div className="qbp-section-head">
          <div>
            <h2 id="qbp-quota-title" className="qbp-section-title">
              <Gauge size={16} aria-hidden="true" />
              <span>订阅额度</span>
            </h2>
            <p className="qbp-section-desc">
              {data.library === 'live'
                ? '如实展示本机服务返回的订阅额度、来源与更新时间，空值按未上报处理。'
                : '演练库不探测真实订阅额度；请切换到本机库后手动刷新。'}
            </p>
          </div>

          <button
            type="button"
            className="qbp-btn"
            disabled={data.library !== 'live' || refreshingQuota || busy || !online}
            title={
              data.library !== 'live'
                ? '订阅额度仅支持在本机库手动刷新'
                : '手动刷新本机订阅额度'
            }
            onClick={() => void handleRefreshQuota()}
          >
            <RefreshCw
              size={14}
              className={refreshingQuota ? 'qbp-spin' : undefined}
              aria-hidden="true"
            />
            <span>{refreshingQuota ? '刷新中…' : '手动刷新额度'}</span>
          </button>
        </div>

        {data.library === 'demo' && (
          <div className="qbp-notice" role="status">
            <div className="qbp-notice-body">
              <FlaskConical size={16} className="qbp-notice-icon" aria-hidden="true" />
              <span>演练库不发起真实额度探测。如需核对本机额度，请切至「本机」。</span>
            </div>
          </div>
        )}

        {data.quota.length === 0 ? (
          <p className="qbp-empty-line">
            {data.library === 'live'
              ? '暂无订阅额度记录，点击右上角「手动刷新额度」获取。'
              : '暂无可展示的额度数据。'}
          </p>
        ) : (
          <div className="qbp-quota-grid">
            {data.quota.map((q: Quota, idx: number) => {
              const pct =
                q.remainingPercent != null && Number.isFinite(q.remainingPercent)
                  ? Math.max(0, Math.min(100, q.remainingPercent))
                  : null;
              const updatedShort = formatShortTime(q.updated);
              const cardStyle = { '--qbp-accent': agentAccentVar(q.id) } as CSSProperties;
              return (
                <div key={`${q.id}-${q.label}-${idx}`} className="qbp-quota-card" style={cardStyle}>
                  <div className="qbp-quota-top">
                    <div className="qbp-quota-title-wrap">
                      <span className={`qbp-agent-chip qbp-agent-chip--${q.id}`}>
                        <span className="qbp-agent-dot" aria-hidden="true" />
                        <span>{names[q.id]}</span>
                      </span>
                      {q.label && <span style={{ fontWeight: 600, fontSize: 13 }}>{q.label}</span>}
                    </div>
                    <span className="qbp-quota-tag">额度</span>
                  </div>

                  <div className="qbp-quota-val">
                    {q.value ? (
                      q.value
                    ) : (
                      <span className="qbp-unreported" title="未上报">
                        —
                      </span>
                    )}
                  </div>

                  {pct !== null ? (
                    <div className="qbp-quota-bar-wrap">
                      <div
                        className="qbp-quota-track"
                        role="progressbar"
                        aria-valuenow={Math.round(pct)}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-label={`${names[q.id]} 剩余额度比例`}
                      >
                        <div
                          className={`qbp-quota-fill ${pct <= 15 ? 'qbp-quota-fill--low' : ''}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <span className="qbp-quota-pct">剩余 {Math.round(pct)}%</span>
                    </div>
                  ) : (
                    <div className="qbp-quota-meta">
                      <span>
                        剩余比例：
                        <span className="qbp-unreported" title="未上报">
                          —（未上报）
                        </span>
                      </span>
                    </div>
                  )}

                  <div className="qbp-quota-meta">
                    <span>
                      来源：
                      {q.source ? (
                        q.source
                      ) : (
                        <span className="qbp-unreported" title="未上报">
                          —
                        </span>
                      )}
                    </span>
                    <span title={formatFullTime(q.updated)}>
                      更新：
                      {updatedShort !== null ? (
                        updatedShort
                      ) : (
                        <span className="qbp-unreported" title="未上报">
                          —
                        </span>
                      )}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* 任务用量明细 */}
      <section className="qbp-card" aria-labelledby="qbp-task-usage-title">
        <div className="qbp-section-head">
          <div>
            <h2 id="qbp-task-usage-title" className="qbp-section-title">
              任务用量明细
            </h2>
            <p className="qbp-section-desc">
              点击任务标题进入详情页，可按需展开各节点上报记录。
            </p>
          </div>
        </div>

        {sortedTasks.length === 0 ? (
          <p className="qbp-empty-line">当前库暂无任务记录。</p>
        ) : (
          <div className="qbp-task-table-wrap">
            {sortedTasks.map((t) => {
              const u = tasksUsage([t]);
              const tokStr = formatTokens(u.tokens);
              const badge = getTaskBadge(t);
              const expanded = Boolean(expandedTaskIds[t.id]);
              return (
                <div key={t.id} className="qbp-task-row">
                  <div className="qbp-task-row-head">
                    <div className="qbp-task-row-info">
                      <button
                        type="button"
                        className="qbp-task-link"
                        onClick={() => navigate('detail', t.id)}
                      >
                        {t.title}
                      </button>
                      <div className="qbp-task-sub">
                        <span>{names[t.controller]} 首脑</span>
                        <span>·</span>
                        <span className={`qbp-status qbp-status--${badge.tone}`}>
                          <TaskBadgeIcon kind={badge.kind} size={11} />
                          <span>{badge.label}</span>
                        </span>
                      </div>
                    </div>

                    <div className="qbp-task-metric">
                      {tokStr !== null ? (
                        `${tokStr} Token`
                      ) : (
                        <span className="qbp-unreported" title="未上报">
                          —
                        </span>
                      )}
                    </div>

                    <div className="qbp-task-cov">
                      {u.known}/{u.total} 上报
                    </div>

                    <span className="qbp-cost-tag">费用未知</span>

                    <button
                      type="button"
                      className="qbp-btn"
                      aria-expanded={expanded}
                      onClick={() => toggleExpand(t.id)}
                    >
                      {expanded ? (
                        <ChevronDown size={14} aria-hidden="true" />
                      ) : (
                        <ChevronRight size={14} aria-hidden="true" />
                      )}
                      <span>节点 ({t.items.length})</span>
                    </button>
                  </div>

                  {expanded && (
                    <div className="qbp-items-panel">
                      {t.items.length === 0 ? (
                        <p className="qbp-empty-line">该任务尚未拆分执行子项。</p>
                      ) : (
                        t.items.map((item) => {
                          const itemTok = formatTokens(item.tokens);
                          const itemSec = formatElapsed(item.elapsed);
                          return (
                            <div key={item.id} className="qbp-item-line">
                              <div className="qbp-item-left">
                                <span className={`qbp-agent-chip qbp-agent-chip--${item.actor}`}>
                                  <span className="qbp-agent-dot" aria-hidden="true" />
                                  <span>{names[item.actor]}</span>
                                </span>
                                <span className="qbp-item-title">{item.title}</span>
                              </div>
                              <div className="qbp-item-right">
                                <span>{getItemStateLabel(item.state)}</span>
                                <span>·</span>
                                <span>{item.model || '—'}</span>
                                <span>·</span>
                                <span>
                                  Token：
                                  {itemTok !== null ? (
                                    itemTok
                                  ) : (
                                    <span className="qbp-unreported" title="未上报">
                                      —
                                    </span>
                                  )}
                                </span>
                                <span>·</span>
                                <span>
                                  耗时：
                                  {itemSec !== null ? (
                                    itemSec
                                  ) : (
                                    <span className="qbp-unreported" title="未上报">
                                      —
                                    </span>
                                  )}
                                </span>
                              </div>
                            </div>
                          );
                        })
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}

/* ================================================================
   3. 使用说明页（仅浏览器完整模式渲染，诚实呈现现状与规则）
   ================================================================ */
export function HelpPanel(props: StudioProps) {
  const { data, openInBrowser, navigate, changeLibrary } = props;

  return (
    <div className="qbp-page">
      <header className="qbp-header">
        <div className="qbp-header-main">
          <h1 className="qbp-title">
            <BookOpen size={19} aria-hidden="true" />
            <span>使用说明与规则</span>
          </h1>
          <p className="qbp-subtitle">
            了解演练与本机机制、当前权限接入进度、结果确认规则以及横向任务树入口。
          </p>
        </div>
        <div className="qbp-header-actions">
          <button
            type="button"
            className="qbp-btn qbp-btn--primary"
            onClick={() => openInBrowser(undefined, true)}
          >
            <ExternalLink size={14} aria-hidden="true" />
            <span>
              独立任务树
              {data.legacyCount > 0 ? `（含 ${data.legacyCount} 条旧记录）` : ''}
            </span>
          </button>
          <button type="button" className="qbp-btn" onClick={() => navigate('home')}>
            返回工作台
          </button>
        </div>
      </header>

      <div className="qbp-help-grid">
        <section className="qbp-help-card">
          <h2 className="qbp-help-title">
            <FlaskConical size={16} aria-hidden="true" />
            <span>演练库与本机库</span>
          </h2>
          <ul className="qbp-help-list">
            <li>
              <strong>演练库（顶栏底部灰斜纹）：</strong>
              完全离线模拟，<strong>绝不调用真实模型</strong>，不消耗任何额度。
            </li>
            <li>
              <strong>本机库（蓝色实点）：</strong>
              真实调用已启用成员。首次使用前需在「偏好设置」中确认并保存配置。
            </li>
            <li>两套库完全隔离，切换或保存偏好不会影响另一库中的任务。</li>
          </ul>
          {data.library === 'live' && (
            <div>
              <button type="button" className="qbp-btn" onClick={() => changeLibrary('demo')}>
                切到演练库体验
              </button>
            </div>
          )}
        </section>

        <section className="qbp-help-card">
          <h2 className="qbp-help-title">
            <ShieldCheck size={16} aria-hidden="true" />
            <span>新建任务、分工与权限现状</span>
          </h2>
          <ul className="qbp-help-list">
            <li>
              <strong>精简建单：</strong>
              只需自然语言目标、项目位置、首脑成员与审批方式；不再需要手写验收条件（接口自动附带默认核对标准）。
            </li>
            <li>
              <strong>日常语言分工：</strong>
              成员、模型与思考强度可按需展开，不限制智能体角色；默认「自动安排」表示不预设细化分工，未调用模型预判。
            </li>
            <li>
              <strong>三档权限接入进度：</strong>
              当前生效「只读」与「受控编辑（仅首脑按白名单修改）」；整项目授权、子成员继承与「完全访问」尚在后端适配中，界面明确标示「待接入」。
            </li>
          </ul>
        </section>

        <section className="qbp-help-card">
          <h2 className="qbp-help-title">
            <PauseCircle size={16} aria-hidden="true" />
            <span>推进确认与暂停机制</span>
          </h2>
          <ul className="qbp-help-list">
            <li>
              <strong>结果确认语义：</strong>
              后端自动验收尚未接入，当前仍需手动确认待验收节点才能推进下游，且确认单个节点不会自动完结整个任务。
            </li>
            <li>
              <strong>异常项保护：</strong>
              进入「需核查」的异常节点不可直接确认通过，需核对原因后安排返工。
            </li>
            <li>
              <strong>暂停不打断在途调用：</strong>
              点击「暂停」会停止派发后续排队节点，已在执行中的调用会自然跑完。
            </li>
          </ul>
        </section>

        <section className="qbp-help-card">
          <h2 className="qbp-help-title">
            <Lock size={16} aria-hidden="true" />
            <span>横向任务树与只读档案</span>
          </h2>
          <ul className="qbp-help-list">
            <li>
              <strong>横向任务树：</strong>
              任务启动后可在详情页「任务树」页签实时查看横向协作树，页签切换保留视图不闪烁，也可在新窗口独立打开。
            </li>
            <li>
              <strong>历史只读：</strong>
              已完结、已取消及旧版命令行任务均为只读记录，不会重新触发执行。
              {data.legacyCount > 0 ? ` 当前包含 ${data.legacyCount} 条旧版记录。` : ''}
            </li>
          </ul>
          <div>
            <button
              type="button"
              className="qbp-btn"
              onClick={() => openInBrowser(undefined, true)}
            >
              <ExternalLink size={14} aria-hidden="true" />
              <span>在新窗口打开独立任务树</span>
            </button>
          </div>
        </section>

        <section className="qbp-help-card">
          <h2 className="qbp-help-title">
            <Layers size={16} aria-hidden="true" />
            <span>反重力侧栏（窄窗模式）</span>
          </h2>
          <ul className="qbp-help-list">
            <li>侧栏面向 360–420px 窄窗，提供任务列表、新建草稿、脱敏摘要与浏览器跳转。</li>
            <li>偏好设置、额度刷新、完整横向任务树及最终启动确认均在浏览器操控台完成。</li>
          </ul>
        </section>

        <section className="qbp-help-card">
          <h2 className="qbp-help-title">
            <Keyboard size={16} aria-hidden="true" />
            <span>常用快捷键</span>
          </h2>
          <div className="qbp-shortcut-list">
            <div className="qbp-shortcut-row">
              <span>新建任务（演练库或已完成本机设置）</span>
              <kbd className="qbp-kbd">N</kbd>
            </div>
            <div className="qbp-shortcut-row">
              <span>聚焦左侧搜索框</span>
              <kbd className="qbp-kbd">/</kbd>
            </div>
            <div className="qbp-shortcut-row">
              <span>关闭窄屏导航抽屉</span>
              <kbd className="qbp-kbd">Esc</kbd>
            </div>
          </div>
          <p className="qbp-section-desc">焦点位于输入框或下拉框内时不触发快捷键。</p>
        </section>
      </div>
    </div>
  );
}
