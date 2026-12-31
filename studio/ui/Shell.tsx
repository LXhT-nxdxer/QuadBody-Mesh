import { useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
  FlaskConical,
  GitBranch,
  HelpCircle,
  Home,
  Menu,
  Moon,
  Plus,
  RefreshCw,
  Search,
  Settings,
  ShieldAlert,
  Sun,
  Trash2,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';
import type { Library, Route, ShellProps, Task } from './contract';
import { counts, names, needs, tasksUsage } from './contract';
import {
  HelpPanel,
  PreferencesPanel,
  TaskBadgeIcon,
  UsagePanel,
  agentAccentVar,
  formatFullTime,
  formatShortTime,
  formatTokens,
  getTaskBadge,
} from './Panels';
import './studio.css';

type SidebarFilter = 'pending' | 'active' | 'all';
type MobileSummaryFilter = 'all' | 'pending' | 'active' | 'review';

const OFFLINE_HINT_CMD = 'quadbody-studio';

/** 待你处理紧急度排序：需核查 > 待审批 > 待验收 > 可完结 */
function pendingUrgency(task: Task): number {
  const c = counts(task);
  if (task.state === 'CHECK_REQUIRED' || c.check > 0) return 0;
  if (task.state === 'PENDING_APPROVAL') return 1;
  if (c.review > 0) return 2;
  if (task.canComplete) return 3;
  return 4;
}

/** 卡片右下角动作引导文案（保留原有状态语义） */
function taskActionHint(task: Task): string {
  const c = counts(task);
  if (task.state === 'CHECK_REQUIRED' || c.check > 0) return '立即核查';
  if (task.state === 'PENDING_APPROVAL') return '审阅并批准';
  if (c.review > 0) return '查看结果';
  if (task.canComplete) return '去完结';
  if (task.state === 'COMPLETED' || task.state === 'CANCELLED') return '查看记录';
  return '查看进度';
}

/** 品牌几何标识（纯 SVG，无外部依赖） */
function BrandMark() {
  return (
    <svg width="24" height="24" viewBox="0 0 28 28" fill="none" aria-hidden="true">
      <rect width="28" height="28" rx="8" fill="var(--primary)" />
      <circle cx="9.5" cy="9.5" r="2.2" fill="#FFFFFF" />
      <circle cx="18.5" cy="9.5" r="2.2" fill="#FFFFFF" fillOpacity="0.86" />
      <circle cx="9.5" cy="18.5" r="2.2" fill="#FFFFFF" fillOpacity="0.86" />
      <circle cx="18.5" cy="18.5" r="2.2" fill="#FFFFFF" />
      <path
        d="M9.5 9.5H18.5M9.5 9.5V18.5M18.5 9.5L9.5 18.5M9.5 18.5H18.5"
        stroke="#FFFFFF"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeOpacity="0.9"
      />
    </svg>
  );
}

export default function Shell(props: ShellProps) {
  const {
    data,
    compact,
    busy,
    online,
    error,
    notice,
    route,
    task,
    dark,
    navigate,
    changeLibrary,
    toggleTheme,
    refresh,
    dismiss,
    act,
    openInBrowser,
    children,
  } = props;

  const isDemo = data.library === 'demo';
  const needLiveSetup = data.library === 'live' && !data.setup;
  const canCreateTask = !needLiveSetup;

  const [query, setQuery] = useState('');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [showCompleted, setShowCompleted] = useState(false);
  const [copiedCmd, setCopiedCmd] = useState(false);
  const [mobileFilter, setMobileFilter] = useState<MobileSummaryFilter>('all');
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const deleteTimerRef = useRef<number | null>(null);

  const canDeleteTask = (t: Task) =>
    !compact &&
    online &&
    (t.state === 'COMPLETED' || t.state === 'CANCELLED' || t.state === 'PENDING_APPROVAL');

  const handleDeleteClick = (e: React.MouseEvent, t: Task) => {
    e.stopPropagation();
    if (busy || !canDeleteTask(t)) return;
    if (confirmDeleteId === t.id) {
      if (deleteTimerRef.current !== null) window.clearTimeout(deleteTimerRef.current);
      setConfirmDeleteId(null);
      void act(t, 'delete').catch(() => {});
      return;
    }
    setConfirmDeleteId(t.id);
    if (deleteTimerRef.current !== null) window.clearTimeout(deleteTimerRef.current);
    deleteTimerRef.current = window.setTimeout(() => {
      setConfirmDeleteId((cur) => (cur === t.id ? null : cur));
    }, 4000);
  };

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  const pendingTasks = useMemo(
    () =>
      data.tasks
        .filter((t) => needs(t))
        .sort((a, b) => pendingUrgency(a) - pendingUrgency(b) || b.updated - a.updated),
    [data.tasks],
  );

  const activeTasks = useMemo(
    () =>
      data.tasks
        .filter((t) => !needs(t) && (t.state === 'ACTIVE' || t.state === 'PAUSED'))
        .sort(
          (a, b) =>
            (a.state === 'PAUSED' ? 1 : 0) - (b.state === 'PAUSED' ? 1 : 0) ||
            b.updated - a.updated,
        ),
    [data.tasks],
  );

  const completedTasks = useMemo(
    () =>
      data.tasks
        .filter((t) => !needs(t) && t.state !== 'ACTIVE' && t.state !== 'PAUSED')
        .sort((a, b) => b.updated - a.updated),
    [data.tasks],
  );

  // 无待处理且无进行中时默认展开已完成，避免工作台大面积空白
  const showCompletedSection =
    showCompleted || (pendingTasks.length === 0 && activeTasks.length === 0);

  // 侧栏筛选：默认待处理，无待处理时自动切到全部
  const [filter, setFilter] = useState<SidebarFilter>(() =>
    data.tasks.some(needs) ? 'pending' : 'all',
  );
  const prevLibraryRef = useRef<Library>(data.library);
  const prevPendingCountRef = useRef<number>(pendingTasks.length);
  const prevTotalCountRef = useRef<number>(data.tasks.length);

  useEffect(() => {
    if (prevLibraryRef.current !== data.library) {
      prevLibraryRef.current = data.library;
      setQuery('');
      setMobileFilter('all');
      setFilter(pendingTasks.length > 0 ? 'pending' : 'all');
    } else if (
      filter === 'pending' &&
      pendingTasks.length === 0 &&
      (prevPendingCountRef.current > 0 ||
        (prevTotalCountRef.current === 0 && data.tasks.length > 0))
    ) {
      setFilter('all');
    }
    prevPendingCountRef.current = pendingTasks.length;
    prevTotalCountRef.current = data.tasks.length;
  }, [data.library, data.tasks.length, filter, pendingTasks.length]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  // 全局快捷键：N 新建、/ 搜索、Esc 关闭抽屉（输入区内不触发）
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable ||
          Boolean(target.closest('[contenteditable="true"]')))
      ) {
        return;
      }
      if (e.key === 'Escape') {
        if (drawerOpen) {
          e.preventDefault();
          setDrawerOpen(false);
        }
        return;
      }
      if (e.key === '/') {
        if (searchInputRef.current) {
          e.preventDefault();
          if (!compact) {
            setDrawerOpen(true);
          }
          window.requestAnimationFrame(() => {
            searchInputRef.current?.focus();
          });
        }
        return;
      }
      if (e.key === 'n' || e.key === 'N') {
        if (canCreateTask) {
          e.preventDefault();
          setDrawerOpen(false);
          navigate('compose');
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [canCreateTask, compact, drawerOpen, navigate]);

  const sidebarActiveCount = useMemo(
    () => data.tasks.filter((t) => t.state === 'ACTIVE' || t.state === 'PAUSED').length,
    [data.tasks],
  );

  const filteredTasks = useMemo(() => {
    const kw = query.trim().toLowerCase();
    const base =
      filter === 'pending'
        ? pendingTasks
        : filter === 'active'
          ? data.tasks
              .filter((t) => t.state === 'ACTIVE' || t.state === 'PAUSED')
              .sort((a, b) => b.updated - a.updated)
          : [...data.tasks].sort((a, b) => {
              const pa = needs(a) ? 0 : a.state === 'ACTIVE' || a.state === 'PAUSED' ? 1 : 2;
              const pb = needs(b) ? 0 : b.state === 'ACTIVE' || b.state === 'PAUSED' ? 1 : 2;
              if (pa !== pb) return pa - pb;
              if (pa === 0) return pendingUrgency(a) - pendingUrgency(b) || b.updated - a.updated;
              return b.updated - a.updated;
            });

    if (!kw) return base;
    return base.filter(
      (t) => t.title.toLowerCase().includes(kw) || t.id.toLowerCase().includes(kw),
    );
  }, [data.tasks, filter, pendingTasks, query]);

  const usageSummary = useMemo(() => tasksUsage(data.tasks), [data.tasks]);
  const usageTokensStr = formatTokens(usageSummary.tokens);

  const totalItemsSummary = useMemo(() => {
    return data.tasks.reduce(
      (acc, t) => {
        const c = counts(t);
        acc.accepted += c.accepted;
        acc.total += c.total;
        acc.review += c.review;
        return acc;
      },
      { accepted: 0, total: 0, review: 0 },
    );
  }, [data.tasks]);

  const reviewFilterTasks = useMemo(
    () =>
      data.tasks
        .filter((t) => {
          const c = counts(t);
          return c.review > 0 || c.total > 0;
        })
        .sort((a, b) => counts(b).review - counts(a).review || b.updated - a.updated),
    [data.tasks],
  );

  const go = (nextRoute: Route, id?: string) => {
    setDrawerOpen(false);
    navigate(nextRoute, id);
  };

  const handleCopyOfflineCmd = async () => {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(OFFLINE_HINT_CMD);
        setCopiedCmd(true);
        if (copyTimerRef.current !== null) {
          window.clearTimeout(copyTimerRef.current);
        }
        copyTimerRef.current = window.setTimeout(() => {
          setCopiedCmd(false);
        }, 2000);
      }
    } catch {
      // 剪贴板不可用时静默降级
    }
  };

  /** 浮层通知与错误提示（fixed 定位，绝不把页面内容往下推跳） */
  const renderToastOverlay = () => {
    if (!error && !notice) return null;
    return (
      <div className="qbs-toast-stack" aria-live="polite">
        {error && (
          <div className="qbs-banner qbs-banner--error" role="alert">
            <div className="qbs-banner-body">
              <AlertCircle size={15} className="qbs-banner-icon" aria-hidden="true" />
              <span>{error}</span>
            </div>
            <button
              type="button"
              className="qbs-banner-close"
              aria-label="关闭错误提示"
              onClick={dismiss}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        )}
        {notice && (
          <div className="qbs-banner qbs-banner--notice" role="status">
            <div className="qbs-banner-body">
              <CheckCircle2 size={15} className="qbs-banner-icon" aria-hidden="true" />
              <span>{notice}</span>
            </div>
            <button
              type="button"
              className="qbs-banner-close"
              aria-label="关闭通知"
              onClick={dismiss}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        )}
      </div>
    );
  };

  /** 服务未连接提示卡 */
  const renderOfflineCard = () => (
    <div className="qbs-callout qbs-callout--danger" role="alert">
      <div className="qbs-callout-main">
        <WifiOff size={18} className="qbs-callout-icon" aria-hidden="true" />
        <div>
          <h2 className="qbs-callout-title">本机操控台服务未连接</h2>
          <p className="qbs-callout-desc">
            请确认本机 QuadBody Mesh 操控台服务已启动，然后点击「重新连接」恢复同步。
          </p>
          <div className="qbs-cmd-row">
            <code className="qbs-cmd-code">{OFFLINE_HINT_CMD}</code>
            <button
              type="button"
              className="qbs-btn qbs-btn--sm"
              onClick={() => void handleCopyOfflineCmd()}
            >
              {copiedCmd ? (
                <Check size={13} aria-hidden="true" />
              ) : (
                <Copy size={13} aria-hidden="true" />
              )}
              <span>{copiedCmd ? '已复制' : '复制命令'}</span>
            </button>
          </div>
        </div>
      </div>
      <div className="qbs-callout-actions">
        <button type="button" className="qbs-btn" onClick={refresh} disabled={busy}>
          <RefreshCw size={14} className={busy ? 'qbs-spin' : undefined} aria-hidden="true" />
          <span>重新连接</span>
        </button>
      </div>
    </div>
  );

  /** 工作台单张任务卡（精炼层次、左侧成员色条、保留核心语义） */
  const renderWorkbenchCard = (t: Task) => {
    const c = counts(t);
    const badge = getTaskBadge(t);
    const pct = c.total > 0 ? Math.round((c.accepted / c.total) * 100) : 0;
    const updatedShort = formatShortTime(t.updated);
    const cardStyle = { '--qbs-card-accent': agentAccentVar(t.controller) } as CSSProperties;

    return (
      <button
        key={t.id}
        type="button"
        className="qbs-task-card"
        style={cardStyle}
        title={`${t.title} (${t.id})`}
        onClick={() => go('detail', t.id)}
      >
        <div className="qbs-task-card-top">
          <div className="qbs-task-card-title-wrap">
            <span className="qbs-task-card-title">{t.title}</span>
          </div>
          <span className={`qbs-badge qbs-badge--${badge.tone}`}>
            <TaskBadgeIcon kind={badge.kind} size={12} />
            <span>{badge.label}</span>
          </span>
        </div>

        {t.goal && <p className="qbs-task-card-goal">{t.goal}</p>}

        {t.warning && (
          <div className="qbs-task-card-warn">
            <AlertTriangle size={13} aria-hidden="true" />
            <span>{t.warning}</span>
          </div>
        )}

        <div className="qbs-task-card-members">
          {t.members.map((m) => (
            <span key={m.id} className={`qbs-member-chip qbs-member-chip--${m.id}`}>
              <span className="qbs-member-dot" aria-hidden="true" />
              <span>{names[m.id]}</span>
              {m.id === t.controller && <span className="qbs-member-ctrl-tag">· 首脑</span>}
            </span>
          ))}
          <span className="qbs-mode-chip">{t.mode === 'edit' ? '受控编辑' : '只读'}</span>
        </div>

        <div className="qbs-task-card-foot">
          <div className="qbs-progress-wrap">
            <div className="qbs-progress-track" aria-hidden="true">
              <div className="qbs-progress-fill" style={{ width: `${pct}%` }} />
            </div>
            <span>
              {c.accepted}/{c.total} 已验收
            </span>
            {c.running > 0 && <span>· {c.running} 执行中</span>}
            {updatedShort && <span title={formatFullTime(t.updated)}>· {updatedShort}</span>}
          </div>
          <span className="qbs-card-cta">
            <span>{taskActionHint(t)}</span>
            <ArrowRight size={13} aria-hidden="true" />
          </span>
        </div>
      </button>
    );
  };

  /** 首屏工作台（完整浏览器模式） */
  const renderWorkbench = () => (
    <div className="qbs-workbench">
      <header className="qbs-wb-header">
        <div className="qbs-wb-title-block">
          <div className="qbs-wb-title-row">
            <h1 className="qbs-page-title">工作台</h1>
            <span className={`qbs-lib-tag ${isDemo ? 'qbs-lib-tag--demo' : 'qbs-lib-tag--live'}`}>
              {isDemo ? (
                <>
                  <FlaskConical size={12} aria-hidden="true" />
                  <span>演练 · 绝不调用模型</span>
                </>
              ) : (
                <>
                  <span className="qbs-live-dot" aria-hidden="true" />
                  <span>本机真实库</span>
                </>
              )}
            </span>
          </div>
          <p className="qbs-wb-subtitle">
            <span>
              {pendingTasks.length} 待处理 · {activeTasks.length} 进行中 · {completedTasks.length}{' '}
              已归档
            </span>
            {data.legacyCount > 0 && (
              <button
                type="button"
                className="qbs-btn qbs-btn--sm qbs-btn--subtle"
                onClick={() => openInBrowser(undefined, true)}
              >
                <GitBranch size={12} aria-hidden="true" />
                <span>独立任务树（含 {data.legacyCount} 条旧记录）</span>
              </button>
            )}
          </p>
        </div>

        <div className="qbs-wb-actions">
          {needLiveSetup && (
            <button type="button" className="qbs-btn" onClick={() => go('preferences')}>
              <Settings size={14} aria-hidden="true" />
              <span>完成首次设置</span>
            </button>
          )}
          <button
            type="button"
            className="qbs-btn qbs-btn--primary"
            disabled={!canCreateTask}
            title={
              canCreateTask
                ? '新建协作任务（快捷键 N）'
                : '请先在偏好设置中保存首次配置，保存后才能创建本机任务'
            }
            onClick={() => go('compose')}
          >
            <Plus size={15} aria-hidden="true" />
            <span>新建任务</span>
            {canCreateTask && <kbd className="qbs-kbd">N</kbd>}
          </button>
        </div>
      </header>

      {!online && renderOfflineCard()}

      {needLiveSetup && (
        <div className="qbs-callout qbs-callout--warn" role="status">
          <div className="qbs-callout-main">
            <ShieldAlert size={18} className="qbs-callout-icon" aria-hidden="true" />
            <div>
              <h2 className="qbs-callout-title">首次使用本机库前，请先确认成员配置</h2>
              <p className="qbs-callout-desc">
                核对已启用的智能体、默认模型与思考强度并保存后，即可创建本机任务；任务草稿均需人工确认后才执行。
              </p>
            </div>
          </div>
          <div className="qbs-callout-actions">
            <button
              type="button"
              className="qbs-btn qbs-btn--primary"
              onClick={() => go('preferences')}
            >
              <Settings size={14} aria-hidden="true" />
              <span>偏好设置</span>
            </button>
            <button type="button" className="qbs-btn" onClick={() => changeLibrary('demo')}>
              <FlaskConical size={14} aria-hidden="true" />
              <span>先用演练库</span>
            </button>
          </div>
        </div>
      )}

      {data.tasks.length === 0 ? (
        <section className="qbs-empty-guide" aria-label="快速开始">
          <div className="qbs-empty-head">
            <h2 className="qbs-empty-title">
              {isDemo ? '演练库还没有任务' : '本机库还没有任务'}
            </h2>
            <p className="qbs-empty-desc">
              用自然语言说明目标、选好项目位置与首脑成员，即可发起受控的四体协作。
            </p>
          </div>

          <div className="qbs-steps-grid">
            <div className="qbs-step-card">
              <span className="qbs-step-num">1</span>
              <h3 className="qbs-step-title">写清目标与项目位置</h3>
              <p className="qbs-step-text">
                直接用日常语言说明任务，指定工作目录，无需手写冗长验收清单。
              </p>
            </div>
            <div className="qbs-step-card">
              <span className="qbs-step-num">2</span>
              <h3 className="qbs-step-title">选定首脑与审批方式</h3>
              <p className="qbs-step-text">
                指定一位首脑成员，按需展开调整分工与模型；当前支持只读与受控编辑，三档全权限待后端接入。
              </p>
            </div>
            <div className="qbs-step-card">
              <span className="qbs-step-num">3</span>
              <h3 className="qbs-step-title">确认方案并查看进度树</h3>
              <p className="qbs-step-text">
                建单仅保存方案草稿，确认后才启动执行，可在横向任务树中实时查看协作进展。
              </p>
            </div>
          </div>

          <div className="qbs-empty-actions">
            {canCreateTask ? (
              <button
                type="button"
                className="qbs-btn qbs-btn--primary"
                onClick={() => go('compose')}
              >
                <Plus size={15} aria-hidden="true" />
                <span>{isDemo ? '新建演练任务' : '新建第一个任务'}</span>
              </button>
            ) : (
              <button
                type="button"
                className="qbs-btn qbs-btn--primary"
                onClick={() => go('preferences')}
              >
                <Settings size={15} aria-hidden="true" />
                <span>前往偏好设置</span>
              </button>
            )}

            {!isDemo && (
              <button type="button" className="qbs-btn" onClick={() => changeLibrary('demo')}>
                <FlaskConical size={14} aria-hidden="true" />
                <span>用演练库体验（不调用模型）</span>
              </button>
            )}

            <button
              type="button"
              className="qbs-btn"
              onClick={() => openInBrowser(undefined, true)}
            >
              <ExternalLink size={14} aria-hidden="true" />
              <span>独立任务树</span>
            </button>
          </div>
        </section>
      ) : (
        <>
          {/* 窄屏（<720px）单行 40px 横向摘要条 */}
          <nav className="qbs-summary-strip" aria-label="工作台状态快捷筛选">
            <button
              type="button"
              className={`qbs-strip-item ${mobileFilter === 'pending' ? 'qbs-strip-item--active' : ''}`}
              aria-pressed={mobileFilter === 'pending'}
              onClick={() => {
                setFilter('pending');
                setMobileFilter((prev) => (prev === 'pending' ? 'all' : 'pending'));
              }}
            >
              <span>待处理</span>
              <strong className="qbs-strip-num">{pendingTasks.length}</strong>
            </button>
            <span className="qbs-strip-dot" aria-hidden="true">
              ·
            </span>
            <button
              type="button"
              className={`qbs-strip-item ${mobileFilter === 'active' ? 'qbs-strip-item--active' : ''}`}
              aria-pressed={mobileFilter === 'active'}
              onClick={() => {
                setFilter('active');
                setMobileFilter((prev) => (prev === 'active' ? 'all' : 'active'));
              }}
            >
              <span>进行中</span>
              <strong className="qbs-strip-num">{activeTasks.length}</strong>
            </button>
            <span className="qbs-strip-dot" aria-hidden="true">
              ·
            </span>
            <button
              type="button"
              className={`qbs-strip-item ${mobileFilter === 'review' ? 'qbs-strip-item--active' : ''}`}
              aria-pressed={mobileFilter === 'review'}
              onClick={() => {
                setFilter('all');
                setMobileFilter((prev) => (prev === 'review' ? 'all' : 'review'));
              }}
            >
              <span>验收</span>
              <strong className="qbs-strip-num">
                {totalItemsSummary.accepted}/{totalItemsSummary.total}
              </strong>
            </button>
            <span className="qbs-strip-dot" aria-hidden="true">
              ·
            </span>
            <button
              type="button"
              className="qbs-strip-item"
              title="查看用量与订阅额度"
              onClick={() => go('usage')}
            >
              <span>Token</span>
              <strong className="qbs-strip-num">
                {usageTokensStr !== null ? usageTokensStr : '—'}
              </strong>
            </button>
          </nav>

          {/* 桌面端单条轻量概览栏（替代厚重四卡片，大观省空间） */}
          <section className="qbs-summary-bar" aria-label="工作台概览指标">
            <div className="qbs-metric-cell">
              <span className="qbs-stat-label">待你处理</span>
              <div className="qbs-stat-row">
                <span className="qbs-stat-val">{pendingTasks.length}</span>
                <span className="qbs-stat-sub">审批 / 核查 / 待验收</span>
              </div>
            </div>
            <div className="qbs-metric-cell">
              <span className="qbs-stat-label">进行中</span>
              <div className="qbs-stat-row">
                <span className="qbs-stat-val">{activeTasks.length}</span>
                <span className="qbs-stat-sub">运行与暂停</span>
              </div>
            </div>
            <div className="qbs-metric-cell">
              <span className="qbs-stat-label">节点验收</span>
              <div className="qbs-stat-row">
                <span className="qbs-stat-val">
                  {totalItemsSummary.accepted}/{totalItemsSummary.total}
                </span>
                <span className="qbs-stat-sub">
                  {totalItemsSummary.review > 0 ? `${totalItemsSummary.review} 待验收` : '无积压'}
                </span>
              </div>
            </div>
            <button
              type="button"
              className="qbs-metric-cell qbs-metric-cell--link"
              onClick={() => go('usage')}
              title="点击查看用量明细与订阅额度"
            >
              <span className="qbs-stat-label">累计已知 Token</span>
              <div className="qbs-stat-row">
                <span className="qbs-stat-val">
                  {usageTokensStr !== null ? (
                    usageTokensStr
                  ) : (
                    <span className="qbs-unreported" title="未上报">
                      —
                    </span>
                  )}
                </span>
                <span className="qbs-stat-sub">
                  {usageSummary.known}/{usageSummary.total} 上报 · 费用未知
                </span>
              </div>
            </button>
          </section>

          {/* 窄屏验收筛选视图 */}
          {mobileFilter === 'review' && (
            <section
              className="qbs-section qbs-mobile-only-section"
              aria-labelledby="qbs-sec-review"
            >
              <div className="qbs-section-head">
                <h2 id="qbs-sec-review" className="qbs-section-title">
                  <span>子项验收</span>
                  <span className="qbs-count-badge">
                    {totalItemsSummary.accepted}/{totalItemsSummary.total}
                  </span>
                </h2>
                <button
                  type="button"
                  className="qbs-btn qbs-btn--sm"
                  onClick={() => setMobileFilter('all')}
                >
                  显示全部
                </button>
              </div>
              {reviewFilterTasks.length === 0 ? (
                <p className="qbs-section-empty">当前没有已拆分子项的任务。</p>
              ) : (
                <div className="qbs-card-grid">{reviewFilterTasks.map(renderWorkbenchCard)}</div>
              )}
            </section>
          )}

          {/* 区块一：待你处理 */}
          <section
            className={`qbs-section ${mobileFilter !== 'all' && mobileFilter !== 'pending' ? 'qbs-mobile-hidden' : ''}`}
            aria-labelledby="qbs-sec-pending"
          >
            <div className="qbs-section-head">
              <h2 id="qbs-sec-pending" className="qbs-section-title">
                <span>待你处理</span>
                <span className="qbs-count-badge">{pendingTasks.length}</span>
              </h2>
              {mobileFilter === 'pending' && (
                <button
                  type="button"
                  className="qbs-btn qbs-btn--sm qbs-mobile-only-inline"
                  onClick={() => setMobileFilter('all')}
                >
                  显示全部
                </button>
              )}
            </div>
            {pendingTasks.length === 0 ? (
              <p className="qbs-section-empty">当前没有待你处理的任务。</p>
            ) : (
              <div className="qbs-card-grid">{pendingTasks.map(renderWorkbenchCard)}</div>
            )}
          </section>

          {/* 区块二：进行中 */}
          {(activeTasks.length > 0 || mobileFilter === 'active') && (
            <section
              className={`qbs-section ${mobileFilter !== 'all' && mobileFilter !== 'active' ? 'qbs-mobile-hidden' : ''}`}
              aria-labelledby="qbs-sec-active"
            >
              <div className="qbs-section-head">
                <h2 id="qbs-sec-active" className="qbs-section-title">
                  <span>进行中</span>
                  <span className="qbs-count-badge">{activeTasks.length}</span>
                </h2>
                {mobileFilter === 'active' && (
                  <button
                    type="button"
                    className="qbs-btn qbs-btn--sm qbs-mobile-only-inline"
                    onClick={() => setMobileFilter('all')}
                  >
                    显示全部
                  </button>
                )}
              </div>
              {activeTasks.length === 0 ? (
                <p className="qbs-section-empty">当前没有进行中的任务。</p>
              ) : (
                <div className="qbs-card-grid">{activeTasks.map(renderWorkbenchCard)}</div>
              )}
            </section>
          )}

          {/* 区块三：最近完成（紧凑可折叠行） */}
          {completedTasks.length > 0 && (
            <section
              className={`qbs-section ${mobileFilter !== 'all' ? 'qbs-mobile-hidden' : ''}`}
              aria-labelledby="qbs-sec-done"
            >
              <div className="qbs-section-head">
                <button
                  type="button"
                  id="qbs-sec-done"
                  className="qbs-section-title-btn"
                  aria-expanded={showCompletedSection}
                  onClick={() => setShowCompleted((v) => !v)}
                >
                  {showCompletedSection ? (
                    <ChevronDown size={15} aria-hidden="true" />
                  ) : (
                    <ChevronRight size={15} aria-hidden="true" />
                  )}
                  <span className="qbs-section-title">
                    <span>已归档</span>
                    <span className="qbs-count-badge">{completedTasks.length}</span>
                  </span>
                </button>
              </div>

              {showCompletedSection && (
                <div className="qbs-done-list">
                  {completedTasks.map((t) => {
                    const c = counts(t);
                    const badge = getTaskBadge(t);
                    const updatedShort = formatShortTime(t.updated);
                    const rowStyle = {
                      '--qbs-card-accent': agentAccentVar(t.controller),
                    } as CSSProperties;
                    return (
                      <button
                        key={t.id}
                        type="button"
                        className="qbs-done-row"
                        style={rowStyle}
                        onClick={() => go('detail', t.id)}
                      >
                        <div className="qbs-done-main">
                          <span className={`qbs-badge qbs-badge--${badge.tone}`}>
                            <TaskBadgeIcon kind={badge.kind} size={12} />
                            <span>{badge.label}</span>
                          </span>
                          <span className="qbs-done-title">{t.title}</span>
                        </div>
                        <div className="qbs-done-meta">
                          <span>{names[t.controller]} 首脑</span>
                          <span>
                            {c.accepted}/{c.total} 已验收
                          </span>
                          {updatedShort && (
                            <span title={formatFullTime(t.updated)}>{updatedShort}</span>
                          )}
                          <span className="qbs-card-cta">查看记录</span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );

  /* ================================================================
     Compact 模式（反重力侧栏 360-420px）
     ================================================================ */
  if (compact) {
    const isSlotRoute = route === 'compose' || route === 'detail';
    const isBrowserOnlyRoute = route === 'preferences' || route === 'usage' || route === 'help';

    return (
      <div
        className="qbs-root qbs-root--compact"
        data-theme={dark ? 'dark' : 'light'}
        data-reduce-motion={data.prefs.reduceMotion ? 'true' : undefined}
      >
        <header className={`qbs-topbar ${isDemo ? 'qbs-topbar--demo' : ''}`}>
          <div className="qbs-topbar-left">
            <button
              type="button"
              className="qbs-brand"
              aria-label="返回侧栏任务列表"
              onClick={() => go('home')}
            >
              <span className="qbs-brand-mark">
                <BrandMark />
              </span>
              <span className="qbs-brand-text">QuadBody</span>
            </button>

            <div className="qbs-lib-switch" role="group" aria-label="切换任务库">
              <button
                type="button"
                className={`qbs-lib-btn qbs-lib-btn--demo ${isDemo ? 'qbs-lib-btn--active' : ''}`}
                title="演练库：绝不调用真实模型"
                aria-pressed={isDemo}
                onClick={() => changeLibrary('demo')}
              >
                演练
              </button>
              <button
                type="button"
                className={`qbs-lib-btn qbs-lib-btn--live ${!isDemo ? 'qbs-lib-btn--active' : ''}`}
                title="本机库：真实调用已启用成员"
                aria-pressed={!isDemo}
                onClick={() => changeLibrary('live')}
              >
                <span className="qbs-live-dot" aria-hidden="true" />
                <span>本机</span>
              </button>
            </div>
          </div>

          <div className="qbs-topbar-right">
            <span
              className={`qbs-status-pill ${online ? 'qbs-status-pill--online' : 'qbs-status-pill--offline'}`}
              title={online ? '本机服务已连接' : '本机服务未连接'}
            >
              {online ? (
                <Wifi size={13} aria-hidden="true" />
              ) : (
                <WifiOff size={13} aria-hidden="true" />
              )}
            </span>

            <button
              type="button"
              className="qbs-btn qbs-btn--icon"
              aria-label="手动刷新"
              title="手动刷新"
              disabled={busy}
              onClick={refresh}
            >
              <RefreshCw size={14} className={busy ? 'qbs-spin' : undefined} aria-hidden="true" />
            </button>
          </div>
        </header>

        {renderToastOverlay()}

        {isSlotRoute ? (
          <main className="qbs-main">
            <div className="qbs-compact-subbar">
              <button type="button" className="qbs-btn qbs-btn--sm" onClick={() => go('home')}>
                <ArrowLeft size={13} aria-hidden="true" />
                <span>列表</span>
              </button>
              <span className="qbs-compact-subbar-title">
                {route === 'compose' ? '新建任务草稿' : task?.title || '任务摘要'}
              </span>
            </div>
            <div className="qbs-slot">{children}</div>
          </main>
        ) : isBrowserOnlyRoute ? (
          <main className="qbs-compact-body">
            <div className="qbs-compact-note">
              <strong>此页面仅在完整浏览器中提供</strong>
              <span>偏好设置、用量额度与完整横向任务树请在浏览器操控台中操作。</span>
              <div className="qbs-callout-actions">
                <button
                  type="button"
                  className="qbs-btn qbs-btn--primary"
                  onClick={() => openInBrowser()}
                >
                  <ExternalLink size={14} aria-hidden="true" />
                  <span>在浏览器中打开</span>
                </button>
                <button type="button" className="qbs-btn" onClick={() => go('home')}>
                  返回列表
                </button>
              </div>
            </div>
          </main>
        ) : (
          <main className="qbs-compact-body">
            {!online && renderOfflineCard()}

            {isDemo && (
              <div className="qbs-lib-tag qbs-lib-tag--demo" style={{ alignSelf: 'flex-start' }}>
                <FlaskConical size={12} aria-hidden="true" />
                <span>演练库 · 绝不调用模型</span>
              </div>
            )}

            {needLiveSetup && (
              <div className="qbs-callout qbs-callout--warn" role="status">
                <div className="qbs-callout-main">
                  <ShieldAlert size={16} className="qbs-callout-icon" aria-hidden="true" />
                  <div>
                    <h2 className="qbs-callout-title">本机库待完成首次设置</h2>
                    <p className="qbs-callout-desc">
                      请先在浏览器保存偏好设置后，再创建本机任务。
                    </p>
                  </div>
                </div>
                <div className="qbs-callout-actions">
                  <button
                    type="button"
                    className="qbs-btn qbs-btn--primary"
                    onClick={() => openInBrowser()}
                  >
                    <ExternalLink size={14} aria-hidden="true" />
                    <span>去浏览器设置</span>
                  </button>
                </div>
              </div>
            )}

            <div className="qbs-compact-actions">
              <button
                type="button"
                className="qbs-btn qbs-btn--primary"
                disabled={!canCreateTask}
                title={canCreateTask ? '新建任务草稿' : '需先在浏览器完成本机偏好设置'}
                onClick={() => go('compose')}
              >
                <Plus size={15} aria-hidden="true" />
                <span>新建任务草稿</span>
              </button>
            </div>

            <div className="qbs-search">
              <span className="qbs-search-icon" aria-hidden="true">
                <Search size={14} />
              </span>
              <input
                ref={searchInputRef}
                type="search"
                className="qbs-search-input"
                placeholder="搜索标题或任务 ID"
                aria-label="搜索任务标题或 ID"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              {query && (
                <span className="qbs-search-suffix">
                  <button
                    type="button"
                    className="qbs-search-clear"
                    aria-label="清空搜索"
                    onClick={() => setQuery('')}
                  >
                    <X size={13} aria-hidden="true" />
                  </button>
                </span>
              )}
            </div>

            <div className="qbs-filters" role="tablist" aria-label="任务筛选">
              {(
                [
                  { id: 'pending' as SidebarFilter, label: '待处理', count: pendingTasks.length },
                  { id: 'active' as SidebarFilter, label: '进行中', count: sidebarActiveCount },
                  { id: 'all' as SidebarFilter, label: '全部', count: data.tasks.length },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={filter === tab.id}
                  className={`qbs-filter-btn ${filter === tab.id ? 'qbs-filter-btn--active' : ''}`}
                  onClick={() => setFilter(tab.id)}
                >
                  <span>{tab.label}</span>
                  <span className="qbs-filter-num">{tab.count}</span>
                </button>
              ))}
            </div>

            {data.tasks.length === 0 ? (
              <div className="qbs-compact-note">
                <strong>当前库暂无任务</strong>
                <span>1. 写清目标与目录 → 2. 选定首脑与权限 → 3. 去浏览器确认开始。</span>
                {!isDemo && (
                  <button type="button" className="qbs-btn" onClick={() => changeLibrary('demo')}>
                    <FlaskConical size={14} aria-hidden="true" />
                    <span>用演练库体验（不调用模型）</span>
                  </button>
                )}
              </div>
            ) : filteredTasks.length === 0 ? (
              <p className="qbs-section-empty">
                {query.trim() ? '未找到匹配的任务。' : '当前筛选下没有任务。'}
              </p>
            ) : (
              filteredTasks.map((t) => {
                const c = counts(t);
                const badge = getTaskBadge(t);
                const updatedShort = formatShortTime(t.updated);
                const cardStyle = {
                  '--qbs-card-accent': agentAccentVar(t.controller),
                } as CSSProperties;
                return (
                  <div key={t.id} className="qbs-compact-card" style={cardStyle}>
                    <button
                      type="button"
                      className="qbs-compact-card-main"
                      onClick={() => go('detail', t.id)}
                    >
                      <div className="qbs-task-card-top">
                        <span className="qbs-task-card-title">{t.title}</span>
                        <span className={`qbs-badge qbs-badge--${badge.tone}`}>
                          <TaskBadgeIcon kind={badge.kind} size={12} />
                          <span>{badge.label}</span>
                        </span>
                      </div>
                      <div className="qbs-task-row-meta">
                        <span>
                          {names[t.controller]} 首脑 · {c.accepted}/{c.total} 已验收
                        </span>
                        {updatedShort && <span>{updatedShort}</span>}
                      </div>
                    </button>

                    <div className="qbs-compact-card-foot">
                      <span className="qbs-task-card-id">{t.id}</span>
                      {needs(t) ? (
                        <button
                          type="button"
                          className="qbs-btn qbs-btn--sm qbs-btn--subtle"
                          onClick={() => openInBrowser(t)}
                        >
                          <ExternalLink size={12} aria-hidden="true" />
                          <span>去浏览器确认</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="qbs-btn qbs-btn--sm"
                          onClick={() => go('detail', t.id)}
                        >
                          <span>查看摘要</span>
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </main>
        )}

        <footer className="qbs-compact-foot-bar">
          <span>设置、额度与确认请在浏览器操作</span>
          <button type="button" className="qbs-btn qbs-btn--sm" onClick={() => openInBrowser()}>
            完整版
          </button>
        </footer>
      </div>
    );
  }

  /* ================================================================
     完整浏览器操控台模式（固定 56px 顶栏 + 264px 左侧栏 + 稳定主区）
     ================================================================ */
  return (
    <div
      className="qbs-root"
      data-theme={dark ? 'dark' : 'light'}
      data-reduce-motion={data.prefs.reduceMotion ? 'true' : undefined}
    >
      {/* 顶栏固定 56px：演练斜纹以内嵌 bottom overlay 呈现，切换演练/本机 0px 位移 */}
      <header className={`qbs-topbar ${isDemo ? 'qbs-topbar--demo' : ''}`}>
        <div className="qbs-topbar-left">
          <button
            type="button"
            className="qbs-menu-btn"
            aria-label="打开任务导航栏"
            aria-expanded={drawerOpen}
            onClick={() => setDrawerOpen((v) => !v)}
          >
            <Menu size={18} aria-hidden="true" />
          </button>

          <button
            type="button"
            className="qbs-brand"
            aria-label="返回 QuadBody Studio 工作台"
            onClick={() => go('home')}
          >
            <span className="qbs-brand-mark">
              <BrandMark />
            </span>
            <span className="qbs-brand-text">
              QuadBody <span className="qbs-brand-sub">Studio</span>
            </span>
          </button>

          <div className="qbs-lib-switch" role="group" aria-label="任务库切换">
            <button
              type="button"
              className={`qbs-lib-btn qbs-lib-btn--demo ${isDemo ? 'qbs-lib-btn--active' : ''}`}
              aria-pressed={isDemo}
              title="演练库完全离线模拟，绝不调用真实模型或消耗额度"
              onClick={() => changeLibrary('demo')}
            >
              <FlaskConical size={13} aria-hidden="true" />
              <span>演练</span>
            </button>
            <button
              type="button"
              className={`qbs-lib-btn qbs-lib-btn--live ${!isDemo ? 'qbs-lib-btn--active' : ''}`}
              aria-pressed={!isDemo}
              title="本机库：在您人工确认后调用本机已启用智能体"
              onClick={() => changeLibrary('live')}
            >
              <span className="qbs-live-dot" aria-hidden="true" />
              <span>本机</span>
            </button>
          </div>
        </div>

        <div className="qbs-topbar-right">
          <span
            className={`qbs-status-pill ${online ? 'qbs-status-pill--online' : 'qbs-status-pill--offline'}`}
            role="status"
            title={online ? '本机操控台服务连接正常' : '无法连接到本机操控台服务'}
          >
            {online ? (
              <Wifi size={13} aria-hidden="true" />
            ) : (
              <WifiOff size={13} aria-hidden="true" />
            )}
            <span className="qbs-status-text">{online ? '在线' : '断开'}</span>
          </span>

          <button
            type="button"
            className="qbs-usage-chip"
            title={
              usageTokensStr !== null
                ? `累计已知 Token：${usageTokensStr}（${usageSummary.known}/${usageSummary.total} 项已上报，费用未知）。点击查看明细`
                : `累计已知 Token：未上报（${usageSummary.known}/${usageSummary.total} 项已上报，费用未知）。点击查看明细`
            }
            onClick={() => go('usage')}
          >
            <span className="qbs-usage-chip-label qbs-usage-chip-muted">Token</span>
            <span className="qbs-usage-chip-val">
              {usageTokensStr !== null ? (
                usageTokensStr
              ) : (
                <span className="qbs-unreported" title="未上报">
                  —
                </span>
              )}
            </span>
          </button>

          <button
            type="button"
            className="qbs-btn qbs-tree-btn"
            aria-label="在浏览器中打开当前网页"
            title="在默认浏览器中一键打开完整网页操控台"
            onClick={() => openInBrowser(route === 'detail' ? task : undefined, false)}
          >
            <ExternalLink size={14} aria-hidden="true" />
            <span className="qbs-tree-text">打开网页</span>
          </button>

          <button
            type="button"
            className="qbs-btn qbs-tree-btn"
            aria-label="在新窗口打开独立任务树"
            title={
              data.legacyCount > 0
                ? `在新窗口打开独立任务树（含 ${data.legacyCount} 条旧版只读记录）`
                : '在新窗口打开独立任务树'
            }
            onClick={() => openInBrowser(undefined, true)}
          >
            <ExternalLink size={14} aria-hidden="true" />
            <span className="qbs-tree-text">
              任务树{data.legacyCount > 0 ? ` (${data.legacyCount})` : ''}
            </span>
          </button>

          <button
            type="button"
            className="qbs-btn qbs-btn--icon"
            aria-label="手动刷新数据"
            title="手动刷新"
            disabled={busy}
            onClick={refresh}
          >
            <RefreshCw size={15} className={busy ? 'qbs-spin' : undefined} aria-hidden="true" />
          </button>

          <button
            type="button"
            className="qbs-btn qbs-btn--icon"
            aria-label={dark ? '切换到浅色主题' : '切换到深色主题'}
            title={dark ? '切换到浅色主题' : '切换到深色主题'}
            onClick={toggleTheme}
          >
            {dark ? <Sun size={15} aria-hidden="true" /> : <Moon size={15} aria-hidden="true" />}
          </button>
        </div>
      </header>

      {renderToastOverlay()}

      {/* 主体：左侧栏 264px + 主区 */}
      <div className="qbs-body">
        {drawerOpen && (
          <div
            className="qbs-backdrop"
            aria-hidden="true"
            onClick={() => setDrawerOpen(false)}
          />
        )}

        <aside
          className={`qbs-sidebar ${drawerOpen ? 'qbs-sidebar--open' : ''}`}
          aria-label="任务与功能导航"
        >
          <div className="qbs-sidebar-top">
            <div className="qbs-sidebar-head">
              <div className="qbs-sidebar-title-wrap">
                <span className="qbs-sidebar-title">任务</span>
                <span className="qbs-count-badge">{data.tasks.length}</span>
              </div>
              <button
                type="button"
                className="qbs-btn qbs-btn--icon qbs-drawer-close"
                aria-label="关闭导航栏"
                onClick={() => setDrawerOpen(false)}
              >
                <X size={15} aria-hidden="true" />
              </button>
            </div>

            <button
              type="button"
              className={`qbs-home-nav ${route === 'home' ? 'qbs-home-nav--active' : ''}`}
              onClick={() => go('home')}
            >
              <Home size={15} aria-hidden="true" />
              <span>工作台首页</span>
            </button>

            <div className="qbs-search">
              <span className="qbs-search-icon" aria-hidden="true">
                <Search size={14} />
              </span>
              <input
                ref={searchInputRef}
                type="search"
                className="qbs-search-input"
                placeholder="搜索任务标题或 ID"
                aria-label="搜索任务标题或 ID"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              <span className="qbs-search-suffix">
                {query ? (
                  <button
                    type="button"
                    className="qbs-search-clear"
                    aria-label="清空搜索"
                    onClick={() => setQuery('')}
                  >
                    <X size={13} aria-hidden="true" />
                  </button>
                ) : (
                  <kbd className="qbs-kbd qbs-kbd--muted" aria-hidden="true">
                    /
                  </kbd>
                )}
              </span>
            </div>

            <div className="qbs-filters" role="tablist" aria-label="任务状态筛选">
              {(
                [
                  { id: 'pending' as SidebarFilter, label: '待处理', count: pendingTasks.length },
                  { id: 'active' as SidebarFilter, label: '进行中', count: sidebarActiveCount },
                  { id: 'all' as SidebarFilter, label: '全部', count: data.tasks.length },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={filter === tab.id}
                  className={`qbs-filter-btn ${filter === tab.id ? 'qbs-filter-btn--active' : ''}`}
                  onClick={() => setFilter(tab.id)}
                >
                  <span>{tab.label}</span>
                  <span className="qbs-filter-num">{tab.count}</span>
                </button>
              ))}
            </div>
          </div>

          <nav className="qbs-task-nav-list" aria-label="任务列表">
            {filteredTasks.length === 0 ? (
              <p className="qbs-nav-empty">
                {query.trim()
                  ? '没有匹配的任务。'
                  : filter === 'pending'
                    ? '当前没有待处理任务。'
                    : filter === 'active'
                      ? '当前没有进行中任务。'
                      : '当前库暂无任务。'}
              </p>
            ) : (
              filteredTasks.map((t) => {
                const c = counts(t);
                const badge = getTaskBadge(t);
                const selected = route === 'detail' && task?.id === t.id;
                const deletable = canDeleteTask(t);
                const confirmingDel = confirmDeleteId === t.id;
                const rowStyle = {
                  '--qbs-row-accent': agentAccentVar(t.controller),
                } as CSSProperties;
                return (
                  <div
                    key={t.id}
                    className={`qbs-task-row-wrap ${selected ? 'qbs-task-row-wrap--active' : ''} ${confirmingDel ? 'qbs-task-row-wrap--confirm' : ''}`}
                    style={rowStyle}
                  >
                    <button
                      type="button"
                      className={`qbs-task-row ${selected ? 'qbs-task-row--active' : ''}`}
                      aria-current={selected ? 'page' : undefined}
                      onClick={() => go('detail', t.id)}
                    >
                      <div className="qbs-task-row-top">
                        <span className="qbs-task-row-title" title={t.title}>
                          {t.title}
                        </span>
                      </div>
                      <div className="qbs-task-row-meta">
                        <span className="qbs-task-row-ctrl">
                          {names[t.controller]} · {c.accepted}/{c.total}
                        </span>
                        <span className={`qbs-badge qbs-badge--${badge.tone}`}>
                          <TaskBadgeIcon kind={badge.kind} size={11} />
                          <span>{badge.label}</span>
                        </span>
                      </div>
                    </button>
                    {deletable && (
                      <button
                        type="button"
                        className={`qbs-task-del-btn ${confirmingDel ? 'qbs-task-del-btn--confirm' : ''}`}
                        disabled={busy}
                        title={confirmingDel ? '再次点击确认永久删除' : '删除此任务记录'}
                        aria-label={
                          confirmingDel ? `确认删除任务 ${t.title}` : `删除任务 ${t.title}`
                        }
                        onClick={(e) => handleDeleteClick(e, t)}
                      >
                        <Trash2 size={13} aria-hidden="true" />
                        {confirmingDel && <span>确认删</span>}
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </nav>

          <div className="qbs-sidebar-foot">
            <button
              type="button"
              className={`qbs-foot-btn ${route === 'preferences' ? 'qbs-foot-btn--active' : ''}`}
              aria-current={route === 'preferences' ? 'page' : undefined}
              onClick={() => go('preferences')}
            >
              <span className="qbs-foot-btn-main">
                <Settings size={15} aria-hidden="true" />
                <span>偏好设置</span>
              </span>
              {needLiveSetup && <span className="qbs-foot-pill">待设置</span>}
            </button>

            <button
              type="button"
              className={`qbs-foot-btn ${route === 'usage' ? 'qbs-foot-btn--active' : ''}`}
              aria-current={route === 'usage' ? 'page' : undefined}
              onClick={() => go('usage')}
            >
              <span className="qbs-foot-btn-main">
                <BarChart3 size={15} aria-hidden="true" />
                <span>用量与额度</span>
              </span>
            </button>

            <button
              type="button"
              className={`qbs-foot-btn ${route === 'help' ? 'qbs-foot-btn--active' : ''}`}
              aria-current={route === 'help' ? 'page' : undefined}
              onClick={() => go('help')}
            >
              <span className="qbs-foot-btn-main">
                <HelpCircle size={15} aria-hidden="true" />
                <span>使用说明</span>
              </span>
            </button>
          </div>
        </aside>

        {/* 主内容区 */}
        <main className="qbs-main">
          {route === 'compose' || route === 'detail' ? (
            <div className="qbs-slot">{children}</div>
          ) : (
            <div className="qbs-scroll">
              {route === 'home' && renderWorkbench()}
              {route === 'preferences' && <PreferencesPanel {...props} />}
              {route === 'usage' && <UsagePanel {...props} />}
              {route === 'help' && <HelpPanel {...props} />}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
