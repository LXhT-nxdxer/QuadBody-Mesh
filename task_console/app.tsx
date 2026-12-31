import React, { useEffect, useMemo, useRef, useState, useLayoutEffect } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import './task-map.css';
import { FlowTrail } from './FlowTrail';
import { layOut, CARD, HEIGHT, START_W, END_W, type Spot } from './map-layout';
import { useReplay, stages, type Replay } from './replay';

export type Step = {
  id: string;
  type: string;
  title: string;
  actor: string;
  state: string;
  sender?: string;
  time: number;
  updated?: number;
  mode?: string;
  model?: string;
  effort?: string;
  round?: number;
  deps?: string[];
  prior?: string;
  waiting?: string[];
  tokens?: number | null;
  elapsed?: number;
  notices: string[];
  reason?: string;
  reviewed?: string;
  changes?: number;
  verified?: boolean;
  events?: Activity[];
};
export type Relation = { from: string; to: string; kind: 'branch' | 'depends' | 'rework' };
export type Activity = { kind: string; actor: string; target?: string; node?: string; time: number };
export type Mission = {
  id: string;
  title: string;
  state: string;
  owner: string;
  entry: string;
  time: number;
  start: number;
  members: string[];
  summary: Record<string, number>;
  gate: string;
  verified: boolean;
  blocked: boolean;
  warnings: string[];
  leases: number;
  nodes: Step[];
  edges: Relation[];
  timeline: Activity[];
};
type Feed = { missions: Mission[]; source: string; schema: number; missing: boolean };
const glyphs: Record<string, string> = {
  play: 'M7 4L20 12L7 20Z',
  step: 'M5 5L15 12L5 19ZM19 5V19',
  flow: 'M3 7H16M7 12H21M3 17H16M13 4L16 7L13 10M18 9L21 12L18 15M13 14L16 17L13 20',
  quiet: 'M4 4L20 20M3 9H5M9 9H19L16 6M3 15H11M17 15H21M7 12L4 15L7 18',
  tree: 'M12 8v5M5 13h14M5 13v3M19 13v3M9 3h6v5H9zM2 16h6v5H2zM16 16h6v5h-6z',
  git: 'M5 7v10 M5 14c0-4 13 1 13-7 M5 2a2.5 2.5 0 1 0 .1 0 Z M18 2a2.5 2.5 0 1 0 .1 0 Z M5 17a2.5 2.5 0 1 0 .1 0 Z',
  time: 'M12 3a9 9 0 1 0 .1 0 M12 7v5l3.3 2',
  log: 'M4 4h2v2H4zM4 11h2v2H4zM4 18h2v2H4zM10 5h10M10 12h10M10 19h10',
  task: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M8 8h8M8 12h5M8 16h3',
  search: 'M10.4 3.5a6.9 6.9 0 1 0 .1 0M15.4 15.5l5.1 5.1',
  arrow: 'M9 5l7 7-7 7',
  back: 'M15 5l-7 7 7 7',
  right: 'M4 12h15m-6-6 6 6-6 6',
  sun: 'M12 7a5 5 0 1 0 .1 0 M12 1v2M12 21v2M1 12h2M21 12h2M4 4l1.6 1.6M18.4 18.4L20 20M20 4l-1.6 1.6M5.6 18.4L4 20',
  moon: 'M20.5 14.5A9 9 0 0 1 9.5 3.4a9 9 0 1 0 11 11.1z',
  refresh: 'M20 9A8.4 8.4 0 0 0 5 6.7L3 9m0 0h5M3 9V4M4 15a8.4 8.4 0 0 0 15 2.3l2-2.3m0 0h-5m5 0v5',
  monitor: 'M4 4h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zM12 17v4M8 21h8',
  sample: 'M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
  settings: 'M4 5h16M4 12h9m4 0h3M4 19h3m4 0h9M15 10a2 2 0 1 0 .1 0M9 17a2 2 0 1 0 .1 0',
  expand: 'M3 9V3h6 M15 3h6v6M3 15v6h6M21 15v6h-6',
  shrink: 'M9 3v6H3 M15 3v6h6M3 15h6v6M21 15h-6v6',
  fit: 'M3 8V5a2 2 0 0 1 2-2h3m8 0h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m8 0h3a2 2 0 0 0 2-2v-3M8 8h8v8H8z',
  zoomIn: 'M5 12h14M12 5v14',
  zoomOut: 'M5 12h14',
  check: 'M4.8 12.6l4.7 4.7 9.7-10.5',
  warn: 'M12 3a9 9 0 1 0 .1 0M12 7.6v5M12 16.3v.1',
  progress: 'M12 3a9 9 0 1 0 9 9M12 7v5l4 2M16 4l.3.1M20 8l.2.2',
  diamond: 'M12 3 21 12 12 21 3 12zM12 9v3M12 15v.1',
  redo: 'M3 4v6h6M3.6 9.4A8.5 8.5 0 1 1 5 17',
  close: 'M6 6l12 12M18 6 6 18',
  pause: 'M9 6v12M15 6v12',
  cycle: 'M5 8h14l-3-3M19 16H5l3 3',
  lock: 'M5 10h14v10H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v2',
  flag: 'M5 21V4c5-5 9 4 15-1v11c-6 5-10-4-15 1',
  menu: 'M3 5h18M3 12h18M3 19h18',
  info: 'M12 3a9 9 0 1 0 .1 0M12 11v5M12 8v.1',
  users: 'M9 4a3.5 3.5 0 1 0 .1 0 M2 20a7 6 0 0 1 14 0M16 5a3 3 0 0 1 0 6M18 14q4 1 4 6',
  copy: 'M8 8h12v13H8z M4 16V3h11',
  eye: 'M2 12c5-9 15-9 20 0-5 9-15 9-20 0z M12 9a3 3 0 1 0 .1 0',
  link: 'M9 8l2-2a5 5 0 0 1 7 7l-2 2M15 16l-2 2a5 5 0 0 1-7-7l2-2M9 15l6-6',
  down: 'M6 9l6 6 6-6',
  dot: 'M12 4a8 8 0 1 0 .1 0',
  branch: 'M5 6v12M5 10c1 5 14-1 14 8M5 2a2 2 0 1 0 .1 0M5 18a2 2 0 1 0 .1 0M19 18a2 2 0 1 0 .1 0',
};
function Icon({ name, size = 17 }: { name: string; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={glyphs[name] || glyphs.dot} />
    </svg>
  );
}
function Logo() {
  return (
    <svg aria-hidden="true" width="34" height="34" viewBox="0 0 36 36">
      <rect width="36" height="36" rx="10" fill="#273358" />
      <path
        stroke="#dbe6ff"
        d="M11 9v18M11 19c0-6 14-2 14-9M11 17c0 6 14 2 14 9"
        fill="none"
        strokeWidth="2.2"
      />
      <circle cx="11" cy="9" r="3.25" fill="#75e3ce" />
      <circle cx="11" cy="27" r="3.25" fill="#fff" />
      <circle cx="25" cy="9" r="3.25" fill="#b9adff" />
      <circle cx="25" cy="27" r="3.25" fill="#82baff" />
    </svg>
  );
}
const badges: Record<string, [string, string, string]> = {
  ACTIVE: ['进行中', 'blue', 'progress'],
  RUNNING: ['执行中', 'blue', 'progress'],
  PAUSED: ['已暂停', 'grey', 'pause'],
  COMPLETED: ['已完成', 'green', 'check'],
  ACCEPTED: ['已验收', 'green', 'check'],
  DONE: ['调用结束', 'green', 'check'],
  READY_FOR_REVIEW: ['待验收', 'gold', 'diamond'],
  REWORK_REQUESTED: ['已返工', 'orange', 'redo'],
  QUEUED: ['已排队', 'grey', 'time'],
  WAITING: ['等前置', 'grey', 'lock'],
  CHECK_REQUIRED: ['需核查', 'red', 'warn'],
  INCONSISTENT: ['历史异常', 'red', 'warn'],
  UNVERIFIED: ['验收存疑', 'red', 'warn'],
  FAILED: ['失败', 'red', 'warn'],
  CANCELLED: ['已取消', 'grey', 'close'],
  INTERRUPTED: ['已中断', 'red', 'warn'],
  START: ['已建单', 'blue', 'flag'],
  HANDOFF: ['主控移交', 'purple', 'cycle'],
  RECORDED: ['有记录', 'grey', 'log'],
  UNKNOWN: ['状态未知', 'grey', 'info'],
  PENDING_USER_APPROVAL: ['待审批', 'gold', 'diamond'],
  TRIAGE_REQUIRED: ['待评估', 'gold', 'diamond'],
};
const pretty: Record<string, string> = {
  gemini: 'Gemini',
  codex: 'Codex',
  claude: 'Claude',
  dsh: 'DSH',
  user: '用户',
  system: '系统',
};
const actors: Record<string, string> = {
  gemini: 'blue',
  codex: 'green',
  claude: 'coral',
  dsh: 'violet',
  user: 'brown',
  system: 'slate',
};
const events: Record<string, string> = {
  MISSION_CREATED: '创建任务',
  ITEM_QUEUED: '子任务入队',
  ITEM_RUNNING: '开始执行',
  READY_FOR_REVIEW: '提交结果，等待验收',
  ITEM_ACCEPTED: '验收通过',
  ITEM_REWORK_CREATED: '打回并生成新一轮',
  CONTROLLER_HANDOFF: '移交主控',
  MISSION_COMPLETED: '主任务记录完结',
  MISSION_PAUSED: '暂停后续派单',
  MISSION_ACTIVE: '恢复任务',
  MISSION_CANCELLED: '取消任务',
  ITEM_CANCELLED_RUNNING: '取消运行项',
  CHECK_REQUIRED: '需要核查',
  OUTSIDE_FILES_BLOCKED: '变更范围待核查',
  STALE_CONTROLLER_BLOCKED: '拦截旧主控回执',
  STALE_MARKED_CHECK_REQUIRED: '失联任务待核查',
  CONSULT: '发起咨询',
  BRAIN_TRIAGE_RECORDED: '完成协作评估',
  UPGRADE_PLAN_CONFIRMED: '确认协作方案',
  CANCELLED_RECEIPT: '已取消任务收到迟到回执',
  EPHEMERAL_SESSION_CLEANED: '清理临时会话',
  EPHEMERAL_SESSION_REGISTERED: '登记临时会话',
  TEAM_EXPANDED: '加入新成员',
};
const why: Record<string, string> = {
  EXECUTION_FAILED: '执行未通过',
  CODEX_NOT_FOUND: '未找到 Codex 客户端',
  OUTSIDE_FILES_CHANGED: '发现授权范围外的文件变化',
  TIMEOUT: '执行超时',
  CONTROLLER_CHANGED: '主控已变更',
  AUTH_REQUIRED: '需要登录客户端',
};
const nameOf = (n?: string) => (n ? pretty[n] || n : '未记录');
const hue = (a: string) => actors[a] || 'slate';
const pad = (n: number) => String(n).padStart(2, '0');
function date(t: number, fmt = 'short') {
  if (!t) return '时间未知';
  const d = new Date(t),
    hm = pad(d.getHours()) + ':' + pad(d.getMinutes()),
    md = pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  return fmt === 'time'
    ? hm + ':' + pad(d.getSeconds())
    : fmt === 'day'
      ? md
      : fmt === 'long'
        ? d.getFullYear() + '-' + md + ' ' + hm + ':' + pad(d.getSeconds())
        : md + ' ' + hm;
}
function tone(s: string) {
  return (badges[s] || badges.UNKNOWN)[1];
}
function impact(s: Step) {
  return !!(s.notices.length || ['gold', 'red'].includes(tone(s.state)));
}
function shown(s: Step) {
  return s.state === 'QUEUED' && !!s.waiting?.length ? 'WAITING' : s.state;
}
function Badge({ state, small = false }: { state: string; small?: boolean }) {
  const b = badges[state] || badges.UNKNOWN;
  return (
    <span className={'badge ' + b[1] + (small ? ' small' : '')}>
      <Icon name={b[2]} size={small ? 13 : 15} />
      {b[0]}
    </span>
  );
}
function Agent({ id }: { id: string }) {
  return (
    <span className={'agent ' + hue(id)}>
      <span className="avatar" aria-hidden="true">
        {nameOf(id)[0]}
      </span>
      {nameOf(id)}
    </span>
  );
}
function IconButton({
  icon,
  label,
  act,
  active = false,
  disabled = false,
}: {
  icon: string;
  label: string;
  act: () => void;
  active?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={'iconBtn ' + (active ? 'on' : '')}
      disabled={disabled}
      onClick={act}
    >
      <Icon name={icon} />
    </button>
  );
}
function useMedia(query: string) {
  const [match, setMatch] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query),
      ch = () => setMatch(m.matches);
    m.addEventListener('change', ch);
    return () => m.removeEventListener('change', ch);
  }, [query]);
  return match;
}
function useSize(ref: React.RefObject<HTMLElement | null>) {
  const [v, set] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const e = ref.current;
    if (!e) return;
    const measure = () => set({ w: e.clientWidth, h: e.clientHeight });
    measure();
    const o = new ResizeObserver(measure);
    o.observe(e);
    return () => o.disconnect();
  }, [ref]);
  return v;
}
function Box({
  children,
  close,
  title,
  kind = 'drawer',
}: {
  children: React.ReactNode;
  close: () => void;
  title: string;
  kind?: string;
}) {
  const panel = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const e = panel.current!;
    e.showModal();
    return () => e.close();
  }, []);
  return (
    <dialog
      ref={panel}
      aria-label={title}
      className={kind}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === panel.current) close();
      }}
    >
      <div className="dialogInner">
        <div className="dialogTop">
          <b>{title}</b>
          <IconButton icon="close" label="关闭" act={close} />
        </div>
        {children}
      </div>
    </dialog>
  );
}

// 横向任务树。Git 轨迹与事件流继续使用原组件；移动的光只存在于有效运行边。
type Pick = (id: string) => void;
type ViewProps = { m: Mission; pick: Pick; focus: boolean };
type Camera = { x: number; y: number; s: number };
type TreeOptions = ViewProps & {
  showCalls: boolean;
  still: boolean;
  hidden: boolean;
  disconnected: boolean;
  replay?: Replay;
  sample?: Mission;
  example: boolean;
};
const limitZoom = (z: number) => Math.max(0.5, Math.min(1.6, z));
const unit = (n: number) => Math.round(n * 100) / 100;

function RunClock({ n, at }: { n: Step; at?: number }) {
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    if (at !== undefined) return;
    const id = window.setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(id);
  }, [at]);
  const start =
    n.events?.find((e) => e.kind === 'ITEM_RUNNING')?.time ?? (n.type === 'call' ? n.time : n.updated);
  if (!start) return <span className="mono">--:--</span>;
  const seconds = Math.max(0, Math.floor(((at ?? now) - start) / 1000));
  const hours = Math.floor(seconds / 3600);
  return (
    <time className="mono" title={'开始执行 ' + date(start, 'long')}>
      {hours > 99 ? Math.floor(hours / 24) + '天' : hours ? pad(hours) + ':' : ''}
      {pad(Math.floor(seconds / 60) % 60)}:{pad(seconds % 60)}
    </time>
  );
}

function DemoBar({ r }: { r: Replay }) {
  const final = r.frame === stages.length - 1;
  const label = r.playing ? '暂停' : final ? '重新播放' : r.frame < 0 ? '播放演示' : '继续';
  return (
    <div className="mapReplay" aria-label="协作过程演示">
      <button type="button" className="replayRun" onClick={r.toggle}>
        <Icon name={r.playing ? 'pause' : 'play'} size={15} />
        {label}
      </button>
      <IconButton label="单步前进" icon="step" act={r.next} disabled={final} />
      <IconButton label="重置演示" icon="redo" act={() => r.go(0)} />
      <div className="mapChapters" aria-label="演示阶段">
        {stages.map((title, i) => (
          <button
            key={title}
            title={title}
            aria-label={'跳到' + title}
            aria-current={i === r.frame ? 'step' : undefined}
            onClick={() => r.go(i)}
            className={(r.frame === i ? 'chapterNow ' : '') + (r.frame > i ? 'chapterPast' : '')}
          >
            <i />
          </button>
        ))}
      </div>
      <span className="chapterName" role="status">
        {r.frame < 0 ? '协作快照' : r.frame + 1 + ' / 6　' + stages[r.frame]}
      </span>
      <button className="replaySpeed" onClick={r.faster} aria-label="切换演示倍速" title="切换演示倍速">
        {r.speed}×
      </button>
      {r.frame >= 0 && (
        <button
          className="backSnapshot"
          title="返回原示例快照"
          aria-label="返回快照"
          onClick={() => r.go(-1)}
        >
          <Icon name="back" size={14} />
          <span>快照</span>
        </button>
      )}
    </div>
  );
}

function TreeView({
  m,
  pick,
  focus,
  showCalls,
  still,
  hidden,
  disconnected,
  replay,
  sample,
  example,
}: TreeOptions) {
  const wrap = useRef<HTMLDivElement>(null),
    { w, h } = useSize(wrap);
  const narrow = useMedia('(max-width:767px)');
  const prior = useRef<Map<string, Spot> | undefined>(undefined);
  const lastEdges = useRef<Set<string> | undefined>(undefined);
  const first = useRef(true);
  const [over, hover] = useState('');
  const [manual, setManual] = useState<Camera | null>(null);
  const [badge, badgeFor] = useState('');
  const [api, seeAgain] = useState(0);
  const initial = useMemo(() => (sample ? layOut(sample) : undefined), [sample]);
  const inReplay = !!replay && replay.frame >= 0;
  // 占位卡只在离线演示的画布中出现，不能生成事件、验收记录或真实任务。
  const labels: Record<string, string> = {
    'w:a': '拆分验收标准',
    'w:b': '接通导出接口',
    'w:c': '检查界面层次',
    'w:d': '核对空状态',
    'w:e': '复核深浅主题',
    'w:f': '串联错误恢复',
    'w:g': '整体回归验收',
  };
  const shortTitle = (n: Step) => (sample ? (labels[n.id] ?? n.title) : n.title);
  const layout = useMemo(() => {
    const graph = layOut(m, showCalls, initial?.pos ?? prior.current);
    const incoming = graph.work.filter((n) => prior.current && !prior.current.has(n.id)).map((n) => n.id);
    const fresh = new Set(
      graph.paths.filter((p) => !!lastEdges.current && !lastEdges.current.has(p.key)).map((p) => p.key),
    );
    return { graph, incoming, fresh };
  }, [m, showCalls, initial]);
  const { graph, incoming, fresh } = layout;
  const { pos, exits, entries, origin } = graph;
  const planned = inReplay && initial ? initial.work.filter((n) => !pos.has(n.id)) : [];
  const work = graph.work;
  const extent = initial ?? graph;
  const paths = inReplay && replay!.frame < 4 ? graph.paths.filter((p) => p.kind !== 'guide') : graph.paths;
  const running = work
    .filter((n) => n.state === 'RUNNING')
    .sort((a, b) => pos.get(a.id)!.x - pos.get(b.id)!.x);
  const actorsNow = [...new Set(running.map((n) => n.actor))];
  const paused = hidden || !!replay?.paused;
  const occupied = work.length > 0 || inReplay;
  const end = extent.end;
  const fit = limitZoom(Math.min(1.14, (w - 12) / extent.width, (h - 8) / extent.height));
  const fitCamera = (z = fit): Camera => ({
    s: z,
    x: Math.max(0, (w - extent.width * z) / 2),
    y: extent.height * z <= h ? (h - (extent.top + extent.bottom) * z) / 2 : h / 2,
  });
  const firstActive = running.length ? pos.get(running[0].id) : undefined;
  const opening = () => {
    if (!narrow) return fitCamera();
    const anchor = firstActive ?? pos.get(work[0]?.id);
    return anchor
      ? { x: w / 2 - (anchor.x + CARD / 2) * 0.8, y: h / 2 - anchor.y * 0.8, s: 0.8 }
      : { x: 8, y: h / 2, s: 0.8 };
  };
  const [auto, setAuto] = useState<Camera | null>(null);
  const cam = manual ?? auto ?? opening();
  const clamp = (view: Camera): Camera => {
    const margin = Math.min(64, w / 4, h / 4);
    return {
      ...view,
      x: Math.min(w - margin, Math.max(margin - extent.width * view.s, view.x)),
      y: Math.min(h - margin - extent.top * view.s, Math.max(margin - extent.bottom * view.s, view.y)),
    };
  };
  const outside = (p: Spot, view = cam) =>
    view.x + p.x * view.s < 0 ||
    view.x + (p.x + CARD) * view.s > w ||
    view.y + (p.y - HEIGHT / 2) * view.s < 0 ||
    view.y + (p.y + HEIGHT / 2) * view.s > h;
  const goTo = (key: string) => {
    const p = pos.get(key);
    if (!p) return;
    const s = Math.max(narrow ? 0.8 : 0.83, cam.s);
    setManual(clamp({ s, x: w / 2 - (p.x + CARD / 2) * s, y: h / 2 - p.y * s }));
    badgeFor('');
  };
  const lastSize = useRef({ w: 0, h: 0 });
  const didFocus = useRef(false);
  useLayoutEffect(() => {
    if (!w || !h) return;
    const size = lastSize.current,
      resize = size.w !== w || size.h !== h;
    // 新分支若仍在画布内就沿用原视口。主动平移、缩放后只给提示，绝不抢镜头。
    if (!manual) {
      // 窄屏跟随超出画面的执行节点；用户拖拽或缩放后保留其选择。
      if (first.current || resize || !auto || (narrow && firstActive && outside(firstActive))) {
        setAuto(opening());
      } else if (
        !narrow &&
        (extent.width * cam.s + cam.x > w ||
          extent.bottom * cam.s + cam.y > h ||
          extent.top * cam.s + cam.y < 0)
      )
        setAuto(fitCamera());
    }
    if (!first.current && (manual || narrow || fit <= 0.5)) {
      const key = incoming.find((k) => outside(pos.get(k)!));
      if (key && !(narrow && !manual && firstActive)) badgeFor(key);
    }
    if (focus && !didFocus.current) {
      const target = work.find(impact);
      if (target && outside(pos.get(target.id)!)) goTo(target.id);
    }
    didFocus.current = focus;
    first.current = false;
    prior.current = pos;
    lastEdges.current = new Set(graph.paths.map((p) => p.key));
    lastSize.current = { w, h };
  }, [layout, w, h, focus, api, narrow, occupied]);
  const centreZoom = (s: number, x = w / 2, y = h / 2) => {
    const z = limitZoom(s);
    setManual(clamp({ s: z, x: x - ((x - cam.x) * z) / cam.s, y: y - ((y - cam.y) * z) / cam.s }));
  };
  const fitAll = () => {
    setManual(null);
    setAuto(fitCamera());
    badgeFor('');
    seeAgain((n) => n + 1);
  };
  const useCamera = useRef({ cam, clamp, centreZoom });
  useLayoutEffect(() => {
    useCamera.current = { cam, clamp, centreZoom };
  });
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const wheel = (ev: WheelEvent) => {
      const { cam, clamp, centreZoom } = useCamera.current;
      ev.preventDefault();
      const d = ev.deltaMode === 1 ? 16 : 1;
      if (ev.shiftKey) {
        setManual(
          clamp({
            ...cam,
            x: cam.x - d * (ev.deltaY || ev.deltaX),
            y: cam.y,
          }),
        );
      } else {
        const rect = el.getBoundingClientRect();
        const delta = (ev.deltaY || ev.deltaX) * d;
        centreZoom(cam.s * Math.exp(-delta * 0.0018), ev.clientX - rect.left, ev.clientY - rect.top);
      }
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);
  const touches = useRef(new Map<number, { x: number; y: number }>());
  const axis = () => {
    const pts = [...touches.current.values()];
    const a = pts[0],
      b = pts[1] || a;
    return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, span: Math.hypot(a.x - b.x, a.y - b.y) };
  };
  const down = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest('button')) return;
    const rect = e.currentTarget.getBoundingClientRect();
    touches.current.set(e.pointerId, { x: e.clientX - rect.left, y: e.clientY - rect.top });
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.classList.add('panning');
  };
  const move = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!touches.current.has(e.pointerId)) return;
    const before = axis(),
      rect = e.currentTarget.getBoundingClientRect();
    touches.current.set(e.pointerId, { x: e.clientX - rect.left, y: e.clientY - rect.top });
    const after = axis();
    setManual((old) => {
      const cur = old ?? cam;
      const z = before.span && after.span ? limitZoom((cur.s * after.span) / before.span) : cur.s;
      return clamp({
        s: z,
        x: after.x - ((before.x - cur.x) * z) / cur.s,
        y: after.y - ((before.y - cur.y) * z) / cur.s,
      });
    });
  };
  const up = (e: React.PointerEvent<HTMLDivElement>) => {
    touches.current.delete(e.pointerId);
    if (!touches.current.size) e.currentTarget.classList.remove('panning');
  };
  const off = work.find((n) => n.id === badge);
  const flagged = off && outside(pos.get(off.id)!) ? off : undefined;
  const hint = flagged ? pos.get(flagged.id) : null;
  const edge = hint
    ? cam.x + hint.x * cam.s < 0
      ? 'left'
      : cam.x + (hint.x + CARD) * cam.s > w
        ? 'right'
        : cam.y + hint.y * cam.s < h / 2
          ? 'top'
          : 'bottom'
    : 'right';
  const arrow = { right: '→', left: '←', top: '↑', bottom: '↓' }[edge];
  // 两次单向遍历：沿每条分支追溯上下游，不从公共祖先误入兄弟分支。
  const reach = (up: boolean) => {
    const seen = new Set<string>();
    if (!over) return seen;
    const links = new Map<string, string[]>();
    for (const p of paths) {
      if (p.kind === 'guide' || p.kind === 'merge') continue;
      const [a, b] = up ? [p.to, p.from] : [p.from, p.to];
      if (!links.has(a)) links.set(a, []);
      links.get(a)!.push(b);
    }
    const queue = [over];
    while (queue.length) {
      const id = queue.pop()!;
      if (seen.has(id)) continue;
      seen.add(id);
      for (const child of links.get(id) ?? []) queue.push(child);
    }
    return seen;
  };
  const before = reach(true),
    after = reach(false);
  const adjacent = new Set([...before, ...after]);
  const pending = new Set(work.filter(impact).map((n) => n.id));
  const hand = m.nodes.filter((n) => n.type === 'handoff');
  const rootPick = hand.length ? hand[hand.length - 1].id : 'root';
  const startName = m.entry && m.entry !== m.owner ? nameOf(m.entry) + ' → ' : '';
  const endState = m.verified
    ? '已完结'
    : m.state === 'CANCELLED'
      ? '已取消'
      : m.state === 'INCONSISTENT'
        ? '待核查'
        : '完结';
  // 底线和流光共用坐标。交汇时任何一条边的底色都不应把另一条正在移动的光头盖住。
  const layer = {
    width: extent.width,
    height: extent.height,
    viewBox: '0 ' + extent.top + ' ' + extent.width + ' ' + extent.height,
    style: { top: extent.top },
    'aria-hidden': true,
  };
  const routes = paths.map((p) => {
    const active = p.running && !disconnected;
    const low = over
      ? !before.has(p.to) && !after.has(p.from)
      : focus && !pending.has(p.from) && !pending.has(p.to);
    const kind = p.kind === 'guide' ? 'exitHint' : p.kind;
    const className =
      'mapLine ' + kind + ' ' + hue(p.actor) + (active ? ' isLive' : '') +
      (p.bad ? ' badEdge' : '') + (low ? ' low' : '');
    const isNew = fresh.has(p.key) && !still && !paused;
    return { p, active, isNew, trace: isNew && p.kind !== 'rework', className };
  });
  const tiny = cam.s < 0.75;
  const focusKey = (id: string) => {
    if (outside(pos.get(id)!)) goTo(id);
    hover(id);
  };

  return (
    <div
      className={
        'canvas mapCanvas' +
        (still ? ' mapStill' : '') +
        (paused ? ' mapPaused' : '') +
        (hidden ? ' mapHidden' : '')
      }
      data-orientation="horizontal"
    >
      <div className="mapSpace">
        {narrow && !disconnected && running.length > 0 && (
          <button className="mapMobile" onClick={() => goTo(running[0].id)}>
            正在执行：{nameOf(running[0].actor)} · {shortTitle(running[0])}
            {running.length > 1 ? ' 等 ' + running.length + ' 项' : ''}
          </button>
        )}
        <div
          className="world"
          ref={wrap}
          role="region"
          aria-label="从左向右的任务思维导图"
          onPointerDown={down}
          onPointerMove={move}
          onPointerCancel={up}
          onPointerUp={up}
          onLostPointerCapture={up}
        >
          {!occupied ? (
            <div className="vacant">
              <Icon name="tree" size={36} />
              <b>
                {m.summary.calls
                  ? '辅助调用已隐藏'
                  : m.verified
                    ? '主任务已完结，无派单项'
                    : m.state === 'CANCELLED'
                      ? '主任务已取消'
                      : '暂无工作分支'}
              </b>
              <span>
                {m.summary.calls
                  ? '打开辅助调用或查看事件。'
                  : m.verified || m.state === 'CANCELLED'
                    ? '可在任务详情和事件流查看记录。'
                    : m.gate === 'PENDING_USER_APPROVAL'
                      ? '等待入口确认协作方案。'
                      : '收到派单记录后会自动显示任务分支。'}
              </span>
              <button className="softBtn" onClick={() => pick('root')}>
                查看主任务
              </button>
            </div>
          ) : (
            <>
              <div
                className={'mapPlane' + (tiny ? ' tiny' : '')}
                style={{ transform: 'translate3d(' + cam.x + 'px,' + cam.y + 'px,0) scale(' + cam.s + ')' }}
              >
                <svg className="roadBed" {...layer}>
                  {routes.map(({ p, className, trace }) => (
                    <g key={p.key} className={className} data-from={p.from} data-to={p.to}>
                      <path className="mapGap" d={p.d} />
                      <path className={trace ? 'mapWire newWire' : 'mapWire'} d={p.d} pathLength={trace ? 1 : undefined} />
                    </g>
                  ))}
                </svg>
                <svg className="roads" {...layer}>
                  {routes.map(({ p, active, isNew, className }) =>
                    p.kind === 'merge' || p.kind === 'guide' ? null : (
                      <g
                        key={p.key}
                        className={className}
                        data-from={p.from}
                        data-to={p.to}
                        data-flow={active ? 'on' : 'off'}
                        data-actor={p.actor}
                      >
                        <FlowTrail d={p.d} active={active} reduceMotion={still} fresh={isNew} paused={paused} />
                      </g>
                    ),
                  )}
                </svg>
                <button
                  className="junction start"
                  style={{ left: origin.x, width: START_W, top: origin.y }}
                  onClick={() => pick(rootPick)}
                  title={startName + nameOf(m.owner) + ' 主控'}
                >
                  {startName ? <small>{startName}</small> : <Icon name="branch" size={13} />}
                  <strong>{nameOf(m.owner)} 主控</strong>
                </button>
                {planned.map((n) => {
                  const p = initial!.pos.get(n.id)!;
                  return (
                    <button
                      type="button"
                      disabled
                      className={'node planned ' + hue(n.actor)}
                      key={'plan:' + n.id}
                      style={{ left: p.x, top: p.y - HEIGHT / 2, width: CARD, height: HEIGHT }}
                      aria-label={nameOf(n.actor) + ' · ' + shortTitle(n) + ' · 尚未开始'}
                    >
                      <span className="mapTitle">
                        <span className="mapActor">{nameOf(n.actor)}</span>
                        <strong>{shortTitle(n)}</strong>
                      </span>
                      <span className="mapMeta">
                        <Badge state="QUEUED" small />
                        <span>R{n.round || 1}</span>
                        <span>—</span>
                      </span>
                    </button>
                  );
                })}
                {paths.map((p) =>
                  p.label ? (
                    <button
                      key={p.key}
                      className="returnLabel"
                      onClick={() => pick(p.to)}
                      aria-label="查看返工后的节点"
                      style={{ left: p.label.x, top: p.label.y }}
                    >
                      <Icon name="redo" size={11} />
                      返工
                    </button>
                  ) : null,
                )}
                {work.map((n) => {
                  const p = pos.get(n.id)!;
                  const low = over ? !adjacent.has(n.id) : focus && !pending.has(n.id);
                  const state = shown(n),
                    working = state === 'RUNNING' && !disconnected;
                  const alt = badges[state] || badges.UNKNOWN;
                  const actor = nameOf(n.actor);
                  const freshNode = incoming.includes(n.id) && !still && !paused;
                  return (
                    <button
                      key={n.id}
                      className={
                        'node ' +
                        hue(n.actor) +
                        ' is-' +
                        state +
                        (freshNode ? ' sprout' : '') +
                        (low ? ' dimmer' : '') +
                        (over === n.id ? ' hovered' : '') +
                        (n.notices.length ? ' has-alert' : '')
                      }
                      style={{ left: p.x, top: p.y - HEIGHT / 2, width: CARD, height: HEIGHT }}
                      data-node={n.id}
                      data-actor={n.actor}
                      data-state={state}
                      title={actor + ' · ' + n.title + ' · ' + alt[0]}
                      aria-label={actor + '，' + n.title + '，' + alt[0]}
                      onClick={() => pick(n.id)}
                      onMouseEnter={() => hover(n.id)}
                      onMouseLeave={() => hover('')}
                      onFocus={(e) => {
                        if (e.currentTarget.matches(':focus-visible')) focusKey(n.id);
                      }}
                      onBlur={() => hover('')}
                    >
                      {entries.has(n.id) && <i className="pin in" />}
                      {exits.has(n.id) && <i className="pin out" />}
                      <span className="mapTitle">
                        <span className="mapActor">{actor}</span>
                        <i aria-hidden="true" className={'tinyState ' + tone(state)} />
                        <strong>{shortTitle(n)}</strong>
                      </span>
                      <span className="mapMeta">
                        {disconnected && state === 'RUNNING' ? (
                          <span className="badge small grey">上次执行中</span>
                        ) : (
                          <Badge state={state} small />
                        )}
                        {n.type === 'work' && n.round ? (
                          <span>R{n.round}</span>
                        ) : (
                          <span>{n.type === 'call' ? '辅助' : '—'}</span>
                        )}
                        {working ? (
                          <RunClock n={n} at={example ? m.time : undefined} />
                        ) : (
                          <time className="mono" title={date(n.time, 'long')}>
                            {n.time ? date(n.time, 'time').slice(0, 5) : '—'}
                          </time>
                        )}
                      </span>
                    </button>
                  );
                })}
                <button
                  className={
                    'junction ' +
                    (m.verified ? 'end' : 'waitEnd') +
                    (m.state === 'INCONSISTENT' ? ' endIssue' : '')
                  }
                  onClick={() => pick('end')}
                  style={{ left: end.x, top: end.y, width: END_W }}
                  title={m.verified ? '主任务已完结' : '查看主任务状态'}
                >
                  <Icon
                    name={m.verified ? 'check' : m.state === 'INCONSISTENT' ? 'warn' : 'flag'}
                    size={14}
                  />
                  {endState}
                </button>
              </div>
              {flagged && (
                <button
                  className={'mapHint ' + edge + ' ' + hue(flagged.actor)}
                  onClick={() => goTo(flagged.id)}
                  title={flagged.title}
                >
                  <i />
                  新分支 · {nameOf(flagged.actor)} {arrow}
                </button>
              )}
            </>
          )}
        </div>
        {replay && <DemoBar r={replay} />}
      </div>
      <div className="canvasBar">
        <div className="legend">
          <span>
            <i className="rule" />
            分支 / 依赖
          </span>
          <span>
            <i className="rule dash" />
            返工
          </span>
          <span title={still ? '执行中的路径用实线和静态圆点标记' : '光段沿当前任务的输入方向移动'}>
            <i className={'rule flow' + (still ? ' reduced' : '')} />
            {still ? '圆点' : '流光'} · 执行中
          </span>
          <span className="mapAgentKey">
            {['claude', 'gemini', 'codex', 'dsh'].map((id) => (
              <span key={id}>
                <i className={hue(id)} />
                {nameOf(id)}
              </span>
            ))}
          </span>
        </div>
        <div className="canvasSummary" aria-live="polite">
          {disconnected ? (
            <span>离线 · 上次记录</span>
          ) : (
            running.length > 0 && (
              <button
                className="runningLink"
                onClick={() => {
                  const visible = running.find((n) => outside(pos.get(n.id)!)) || running[0];
                  if (visible) goTo(visible.id);
                }}
                title={actorsNow.map(nameOf).join('、') + ' · 定位执行节点'}
              >
                <span className="actorStack">
                  {actorsNow.map((a) => (
                    <i key={a} className={hue(a)} />
                  ))}
                </span>
                {actorsNow.length === 1 ? nameOf(actorsNow[0]) + ' · ' : ''}
                {running.length} 执行中
              </button>
            )
          )}
          {m.summary.pending > 0 && (
            <span>
              <i className="stateDot gold" />
              {m.summary.pending} 待验收
            </span>
          )}
          {m.summary.queued > 0 && (
            <span>
              <i className="stateDot grey" />
              {m.summary.queued} 排队
            </span>
          )}
          {m.summary.check > 0 && (
            <span>
              <i className="stateDot red" />
              {m.summary.check} 需核查
            </span>
          )}
        </div>
        {occupied && (
          <div className="zoomGroup">
            <IconButton
              label="缩小"
              icon="zoomOut"
              act={() => centreZoom(unit(cam.s - 0.1))}
              disabled={cam.s <= 0.5}
            />
            <button className="zoomLevel mono" title="还原实际大小" onClick={() => centreZoom(1)}>
              {Math.round(cam.s * 100)}%
            </button>
            <IconButton
              label="放大"
              icon="zoomIn"
              act={() => centreZoom(unit(cam.s + 0.1))}
              disabled={cam.s >= 1.6}
            />
            <i className="sep" />
            <IconButton label="适应画布" icon="fit" act={fitAll} />
          </div>
        )}
      </div>
    </div>
  );
}

// Git 日志始终保留真实工作轮次和移交；不同执行者使用稳定的色轨。
function GitView({ m, pick, focus, showCalls }: { showCalls: boolean } & ViewProps) {
  const data = m.nodes.filter((n) => showCalls || n.type !== 'call');
  const actorsList = [
    ...new Set(data.filter((n) => n.type === 'work' || n.type === 'call').map((n) => n.actor)),
  ];
  const mini = useMedia('(max-width: 600px)');
  const stride = mini ? 19 : actorsList.length > 4 ? 21 : 26;
  const width = (mini ? 34 : 48) + Math.max(1, actorsList.length) * stride;
  const slot = 63,
    y = (i: number) => i * slot + slot / 2;
  const trunk = mini ? 16 : 23;
  const x = (n: Step) =>
    trunk + stride * (n.type === 'work' || n.type === 'call' ? 1 + actorsList.indexOf(n.actor) : 0);
  const idx = new Map(data.map((n, i) => [n.id, i]));
  const [over, setOver] = useState('');
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focus) scroll.current?.querySelector('.gitRow:not(.faded)')?.scrollIntoView({ block: 'center' });
  }, [focus]);
  const connections = m.edges.filter((e) => idx.has(e.to) && idx.has(e.from));
  const nearby = new Set([
    over,
    ...connections.filter((e) => e.from === over || e.to === over).flatMap((e) => [e.from, e.to]),
  ]);
  const rowTag = (n: Step) =>
    n.type === 'root'
      ? nameOf(m.entry) + ' · 任务入口'
      : n.type === 'end'
        ? '主线 · ' + nameOf(m.owner)
        : n.type === 'handoff'
          ? nameOf(n.sender) + ' → ' + nameOf(n.actor)
          : nameOf(n.actor) + (n.round ? '  /  R' + n.round : '  /  辅助调用');
  const rowName = (n: Step) =>
    n.type === 'root'
      ? m.title
      : n.type === 'end'
        ? m.verified
          ? '主任务已完成'
          : n.state === 'INCONSISTENT'
            ? '历史完结记录需核对'
            : n.state === 'CANCELLED'
              ? '任务已被取消'
              : n.state === 'PAUSED'
                ? '主任务已暂停'
                : m.blocked
                  ? '等待分支收尾'
                  : '等待主控完结'
        : n.title;
  return (
    <div className="gitScroll" ref={scroll}>
      <div className="gitContent" style={{ minWidth: width + (mini ? 156 : 240) }}>
        <svg className="gitLines" width={width} height={slot * data.length} aria-hidden="true">
          <path
            className="spine"
            d={'M' + trunk + ' ' + y(0) + 'V' + y(data.length - 1)}
            fill="none"
            strokeWidth={2.4}
          />
          {connections.map((e, i) => {
            const u = idx.get(e.from)!,
              v = idx.get(e.to)!,
              a = data[u],
              b = data[v],
              x1 = x(a),
              x2 = x(b),
              y1 = y(u),
              y2 = y(v);
            const isReturn = e.kind === 'rework',
              hot = over ? over === a.id || over === b.id : !focus || impact(a) || impact(b);
            const vy = Math.min(46, (y2 - y1) * 0.46);
            const sx = x1 === x2 ? Math.min(stride * 0.48, 13) : 0;
            const d =
              x1 === x2
                ? 'M' +
                  x1 +
                  ' ' +
                  y1 +
                  'C' +
                  (x1 + sx * 1.4) +
                  ' ' +
                  (y1 + vy) +
                  ' ' +
                  (x1 + sx * 1.4) +
                  ' ' +
                  (y2 - vy) +
                  ' ' +
                  x2 +
                  ' ' +
                  y2
                : 'M' +
                  x1 +
                  ' ' +
                  y1 +
                  'C' +
                  x1 +
                  ' ' +
                  (y1 + vy) +
                  ' ' +
                  x2 +
                  ' ' +
                  (y1 + 16) +
                  ' ' +
                  x2 +
                  ' ' +
                  (y1 + Math.min(60, 0.85 * (y2 - y1))) +
                  'V' +
                  y2;
            return (
              <g
                className={'edge ' + e.kind + ' ' + (isReturn ? 'amber' : hue(b.actor)) + (hot ? '' : ' low')}
                key={i}
              >
                <path d={d} className="gap" />
                <path d={d} className="ink" />
              </g>
            );
          })}
          {data.map((n, i) => {
            const xi = x(n),
              yi = y(i),
              state = shown(n),
              done = state === 'ACCEPTED' || state === 'COMPLETED';
            const safeMerge = (n.verified || n.state === 'DONE') && !connections.some((e) => e.from === n.id);
            return (
              <g key={n.id} className={'dot ' + hue(n.actor) + (over && !nearby.has(n.id) ? ' low' : '')}>
                {safeMerge && m.verified && (
                  <path
                    d={
                      'M' +
                      xi +
                      ' ' +
                      yi +
                      'V' +
                      (y(data.length - 1) - 39) +
                      'Q' +
                      xi +
                      ' ' +
                      (y(data.length - 1) - 16) +
                      ' ' +
                      (xi - 15) +
                      ' ' +
                      (y(data.length - 1) - 16) +
                      'H' +
                      (trunk + 12) +
                      'Q' +
                      trunk +
                      ' ' +
                      (y(data.length - 1) - 16) +
                      ' ' +
                      trunk +
                      ' ' +
                      y(data.length - 1)
                    }
                    stroke="var(--actor)"
                    strokeWidth={2.4}
                    fill="none"
                  />
                )}
                <g transform={'translate(' + xi + ' ' + yi + ')'}>
                  <circle r={10} fill="var(--paper)" />
                  {done && <circle r={10.1} fill="none" stroke="var(--actor)" strokeWidth={1.4} />}
                  {state === 'HANDOFF' && (
                    <path d="M-5 -4H6L2 -8M5 4H-6L-2 8" stroke="var(--actor)" fill="none" strokeWidth={1.3} />
                  )}
                  {state === 'READY_FOR_REVIEW' ? (
                    <rect
                      x="-6"
                      y="-6"
                      width="12"
                      height="12"
                      fill="var(--goldTint)"
                      transform="rotate(45)"
                      stroke="var(--gold)"
                      strokeWidth={2.4}
                      rx={1}
                    />
                  ) : (
                    <circle
                      r={done ? 5.8 : 6.6}
                      fill={done ? 'var(--actor)' : 'var(--paper)'}
                      stroke={n.notices.length || tone(n.state) === 'red' ? 'var(--red)' : 'var(--actor)'}
                      strokeWidth={2.6}
                      strokeDasharray={['QUEUED', 'WAITING', 'CANCELLED'].includes(state) ? '4 2' : undefined}
                    />
                  )}
                  {done ? (
                    <path
                      d="M-3 0l2 2 4-4"
                      fill="none"
                      stroke="#fff"
                      strokeWidth={1.8}
                      strokeLinecap="round"
                    />
                  ) : state === 'RUNNING' || state === 'START' || state === 'HANDOFF' ? (
                    <circle r={3.4} fill="var(--actor)" />
                  ) : tone(n.state) === 'red' ? (
                    <path d="M0 -3V1M0 3v.1" stroke="var(--red)" strokeWidth={2} strokeLinecap="round" />
                  ) : null}
                </g>
              </g>
            );
          })}
        </svg>
        {data.map((n, i) => (
          <button
            className={'gitRow ' + (focus && !impact(n) && !over ? 'faded' : '')}
            key={n.id}
            data-git={n.id}
            style={{ height: slot, paddingLeft: width }}
            onClick={() => pick(n.id)}
            onMouseEnter={() => setOver(n.id)}
            onMouseLeave={() => setOver('')}
          >
            <span className="grow lines">
              <b>{rowName(n)}</b>
              <small>
                <span>{rowTag(n)}</span>
                {n.prior && <em>返工</em>}
                {n.deps?.length ? <span>{n.deps.length} 项依赖</span> : null}
              </small>
            </span>
            <Badge state={shown(n)} small />
            <time className="mono">{date(n.time, 'time')}</time>
            <Icon name="arrow" size={15} />
          </button>
        ))}
      </div>
    </div>
  );
}

function Events({ m, pick, items }: { m: Mission; pick: Pick; items?: Activity[] }) {
  const all = items || m.timeline;
  return (
    <div className="history">
      {!all.length && <p className="empty">没有关联的事件记录</p>}
      {all.map((e, i) => {
        const n = m.nodes.find((x) => x.id === e.node);
        const contents = (
          <>
            <span className={'actorMark ' + hue(e.actor)}>
              <i />
            </span>
            <span className="lines grow">
              <b>{events[e.kind] || e.kind}</b>
              <small>
                {nameOf(e.actor)}
                {e.target ? ' → ' + nameOf(e.target) : ''}
                {!items && n?.type === 'work' ? ' · ' + n.title : ''}
              </small>
            </span>
            <time title={date(e.time, 'long')} className="mono">
              {date(e.time, 'time')}
            </time>
            {!items && n && <Icon name="arrow" size={14} />}
          </>
        );
        return !items && n ? (
          <button key={i} className="evRow" onClick={() => pick(n.id)}>
            {contents}
          </button>
        ) : (
          <div key={i} className="evRow">
            {contents}
          </div>
        );
      })}
    </div>
  );
}

function Progress({ m }: { m: Mission }) {
  const t = m.summary.total,
    a = m.summary.accepted;
  if (!t)
    return (
      <div className="zeroProgress">
        <b>{m.summary.calls || 0}</b> 次辅助调用 · 无有效派单项
      </div>
    );
  return (
    <div className="progress">
      <div>
        <span>验收进度</span>
        <span>
          <b>{a}</b> / {t} 项
        </span>
      </div>
      <div
        className="track"
        role="progressbar"
        aria-label="有效工作项验收进度"
        aria-valuenow={a}
        aria-valuemin={0}
        aria-valuemax={t}
      >
        {t <= 32 ? (
          Array.from({ length: t }, (_, i) => <i key={i} className={i < a ? 'ok' : ''} />)
        ) : (
          <i className="ok" style={{ width: (100 * a) / t + '%', flex: 'none' }} />
        )}
      </div>
    </div>
  );
}

function Info({ m, node, choose, close }: { m: Mission; node: Step; choose: Pick; close: () => void }) {
  const item = node.type === 'work',
    end = node.type === 'end',
    main = end || node.type === 'root';
  const [copied, copy] = useState<'ok' | 'no' | ''>('');
  useEffect(() => {
    copy('');
  }, [node.id]);
  const id = item || node.id.startsWith('c:') ? node.id.slice(2) : m.id;
  const rel = m.edges.filter((e) => e.from === node.id || e.to === node.id);
  const note = (n: Step) => {
    if (main && m.warnings.length) return m.warnings.join(' · ');
    if (main && m.gate === 'PENDING_USER_APPROVAL') return '入口需先确认协作方案。未确认前，不继续派单。';
    if (main && m.gate === 'TRIAGE_REQUIRED') return '需先完成协作方案评估。';
    if (n.notices.length) return n.notices.join(' · ');
    if (shown(n) === 'WAITING') {
      const who = [
        ...new Set(m.nodes.filter((x) => n.waiting?.includes(x.id)).map((x) => nameOf(x.actor))),
      ].join('、');
      return '正在等 ' + who + ' 提交 ' + n.waiting!.length + ' 项前置工作。可在下方查看对应节点。';
    }
    const tip: Record<string, string> = {
      PAUSED: '已暂停新的调度，仍在执行的工作不一定停止。',
      FAILED: '此次辅助调用失败，请核对入口端的执行记录。',
      INTERRUPTED: '调用中断，结果待确认。',
      READY_FOR_REVIEW: '执行已返回，等待主控验收。当前主控：' + nameOf(m.owner) + '。此时不计作完成。',
      CHECK_REQUIRED: '需要核对执行结果和授权范围。' + (why[n.reason || ''] || n.reason || ''),
      REWORK_REQUESTED: '保留上一轮轨迹，验收进度以有效的新一轮为准。',
      ACCEPTED: '有明确验收事件，已计入验收进度。',
      CANCELLED: '任务已取消，不计作验收通过。',
      QUEUED: '已经入队，还没有开始执行。',
      RUNNING: '执行中。关闭控制台不会取消这项工作。',
      ACTIVE: m.blocked ? '任务尚有待处理工作。' : '主控尚未提交完结。',
      INCONSISTENT: m.warnings.join(' · '),
      START: '主控负责协作、验收与完结，入口可以是其他成员。',
      HANDOFF: '主控已从 ' + nameOf(n.sender) + ' 移交给 ' + nameOf(n.actor) + '。',
      RECORDED: '仅有历史咨询记录，不推测执行结果。',
      DONE: '辅助调用已结束，不计入工作项验收进度。',
      COMPLETED: '主任务已完结，未发现尚未解决的工作项。',
    };
    return tip[n.state] || '';
  };
  const facts: [string, string][] = main
    ? [
        ['任务入口', nameOf(m.entry)],
        ['当前主控', nameOf(m.owner)],
        ['有效验收', m.summary.accepted + ' / ' + m.summary.total],
        ['参与成员', m.members.map(nameOf).join('、')],
        ['返工次数', String(m.summary.reworks)],
        ['辅助调用', String(m.summary.calls)],
        ['已知 Token', m.summary.known ? m.summary.tokens.toLocaleString() : '未上报'],
        ['计量覆盖', m.summary.known + ' / ' + m.summary.measured + ' 条结束记录'],
        ['文件租约', String(m.leases) + ' 项'],
        ['创建时间', date(m.start, 'long')],
        ['最近变更', date(m.time, 'long')],
      ]
    : node.type === 'handoff'
      ? [
          ['移交前', nameOf(node.sender)],
          ['移交后', nameOf(node.actor)],
          ['移交时间', date(node.time, 'long')],
        ]
      : [
          ['执行者', nameOf(node.actor)],
          ['发起方', nameOf(node.sender)],
          ['创建记录', date(node.time, 'long')],
          ...(item
            ? ([
                ['最近变更', date(node.updated || 0, 'long')],
                ['工作模式', node.mode === 'read-only' ? '只读' : node.mode === 'edit' ? '编辑' : '未记录'],
                ['任务轮次', node.round ? '第 ' + node.round + ' 轮' : '未记录'],
                ['配置模型', node.model || '未记录'],
                ['推理强度', node.effort || '未记录'],
                ['验收人', node.reviewed ? nameOf(node.reviewed) : '—'],
                ['变更文件', String(node.changes ?? '—')],
              ] as [string, string][])
            : []),
          ['执行耗时', typeof node.elapsed === 'number' ? node.elapsed.toFixed(2) + ' 秒' : '未记录'],
          ['Token', node.tokens == null ? '未上报' : node.tokens.toLocaleString()],
        ];
  const record =
    item || node.type === 'call'
      ? node.events
      : node.type === 'handoff'
        ? m.timeline.filter((e) => e.node === node.id)
        : main
          ? m.timeline.filter((e) => !e.node)
          : [];
  const buttons = m.nodes.filter((n) => n.type === 'work' || n.type === 'call');
  const index = buttons.indexOf(node);
  return (
    <Box
      title={
        main
          ? '主任务详情'
          : node.type === 'handoff'
            ? '主控移交'
            : node.type === 'call'
              ? '辅助调用'
              : '节点详情'
      }
      close={close}
    >
      <div className="drawerBody" key={node.id}>
        <div className="flexBetween">
          <Agent id={node.actor} />
          <Badge state={shown(node)} />
        </div>
        <h2>{main ? m.title : node.title}</h2>
        <div className="copyID">
          <code>{id}</code>
          {navigator.clipboard && (
            <IconButton
              icon={copied === 'ok' ? 'check' : 'copy'}
              label="复制编号"
              act={() =>
                navigator.clipboard
                  .writeText(id)
                  .then(() => copy('ok'))
                  .catch(() => copy('no'))
              }
            />
          )}
          <span role="status">{copied === 'ok' ? '已复制' : copied ? '请手动复制' : ''}</span>
        </div>
        {note(node) && (
          <div className={'note ' + tone(node.state)}>
            <Icon name="info" size={16} />
            <span>{note(node)}</span>
          </div>
        )}
        {rel.length > 0 && (
          <>
            <h3>节点关系</h3>
            {rel.map((e, i) => {
              const back = e.to === node.id,
                x = m.nodes.find((y) => y.id === (back ? e.from : e.to));
              if (!x) return null;
              const tag =
                back && node.waiting?.includes(e.from)
                  ? '等待'
                  : e.kind === 'branch'
                    ? back
                      ? '主任务'
                      : '派发'
                    : e.kind === 'rework'
                      ? back
                        ? '上一轮'
                        : '下一轮'
                      : back
                        ? '依赖'
                        : '后续';
              return (
                <button className="refRow" onClick={() => choose(x.id)} key={i}>
                  <span>{tag}</span>
                  <b>{x.type === 'root' ? m.title : x.title}</b>
                  <Badge state={shown(x)} small />
                  <Icon name="arrow" size={14} />
                </button>
              );
            })}
          </>
        )}
        <h3>记录信息</h3>
        <dl>
          {facts.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
        {main && (
          <p className="usageTip">含历史轮次与辅助调用。未上报的记录不估算；可见用量不是套餐剩余额度。</p>
        )}
        {!!record?.length && (
          <>
            <h3>相关事件</h3>
            <Events m={m} items={record} pick={choose} />
          </>
        )}
      </div>
      {index >= 0 && (
        <div className="drawerFoot">
          <button disabled={!index} onClick={() => choose(buttons[index - 1].id)}>
            <Icon name="back" size={15} />
            上一节点
          </button>
          <span className="mono">
            {index + 1} / {buttons.length}
          </span>
          <button disabled={index === buttons.length - 1} onClick={() => choose(buttons[index + 1].id)}>
            下一节点
            <Icon name="arrow" size={15} />
          </button>
        </div>
      )}
    </Box>
  );
}

// 离线示例无网络入口。正常页面只轮询当前服务，以编号保留选中项。
const token = document.querySelector<HTMLMetaElement>('meta[name=qb-token]')?.content || '';
const offline = location.protocol === 'file:' || !token || token.startsWith('__');
const examples = JSON.parse(document.getElementById('examples')!.textContent!) as Feed;
function useFeed() {
  const [db, set] = useState<Feed | null>(offline ? examples : null);
  const [error, fail] = useState(''),
    [busy, working] = useState(false),
    [last, update] = useState(0),
    [serial, again] = useState(0);
  const etag = useRef('');
  const localFeed = useRef(false);
  useEffect(() => {
    if (offline) return;
    let dead = false,
      task = 0,
      controller: AbortController;
    async function poll() {
      if (dead) return;
      controller = new AbortController();
      const limit = window.setTimeout(() => controller.abort(), 8000);
      // 前台请求带上上次版本号；服务在数据变化时立即返回，否则两秒后回传心跳。
      const watching = !!etag.current && localFeed.current && !document.hidden;
      const since = performance.now();
      let delay = 1800;
      if (!watching) working(true);
      try {
        const headers: Record<string, string> = { 'X-QuadBody-View': token };
        if (etag.current) headers['If-None-Match'] = etag.current;
        if (watching) headers['X-QuadBody-Watch'] = '1';
        const response = await fetch('/api/tree', {
          headers,
          cache: 'no-store',
          credentials: 'omit',
          signal: controller.signal,
        });
        if (!dead && response.status !== 304) {
          if (!response.ok) throw new Error(String(response.status));
          const data = (await response.json()) as Feed;
          if (data.schema !== 1 || !Array.isArray(data.missions)) throw new Error('format');
          if (!dead) {
            etag.current = response.headers.get('etag') || '';
            localFeed.current = data.source === 'local';
            set(data);
          }
        }
        if (!dead) {
          fail('');
          update(Date.now());
          delay = localFeed.current ? Math.max(16, 140 - (performance.now() - since)) : 8000;
        }
      } catch (e) {
        if (!dead)
          fail(
            e instanceof Error && e.message === '503'
              ? '任务库暂时不可读，或找不到指定任务。'
              : e instanceof Error && e.message === '403'
                ? '本机服务已更换，请重新打开控制台。'
                : '本机服务未连接，请检查启动窗口。',
          );
      } finally {
        clearTimeout(limit);
        if (!dead) {
          working(false);
          task = window.setTimeout(poll, document.hidden ? 12000 : delay);
        }
      }
    }
    const wake = () => {
      if (!document.hidden) again((n) => n + 1);
    };
    document.addEventListener('visibilitychange', wake);
    poll();
    return () => {
      dead = true;
      clearTimeout(task);
      controller?.abort();
      document.removeEventListener('visibilitychange', wake);
    };
  }, [serial]);
  return { db, error, busy, last, reload: () => again((n) => n + 1) };
}
function Help({ close }: { close: () => void }) {
  return (
    <Box title="如何看这棵任务树" kind="popup" close={close}>
      <div className="help">
        <div>
          <Icon name="tree" />
          <section>
            <b>任务树 · 谁在等谁</b>
            <p>
              任务从左往右展开。实线表示分支或依赖，橙色虚线连接返工的新一轮。流光指向正在执行的智能体，交卷即停止，不等于验收通过。点击节点可查看详情。
              拖动空白处平移，Ctrl + 滚轮缩放。选择「减少动效」后，实线和静态圆点代替流光。
            </p>
          </section>
        </div>
        <div>
          <Icon name="git" />
          <section>
            <b>Git 轨迹 · 哪一轮发生了什么</b>
            <p>
              每种轨道颜色代表一位执行者。菱形为待验收，虚线圈为等待，双圈勾为已验收或已完成。按依赖关系排列，真实发生顺序看事件流。
            </p>
          </section>
        </div>
        <div>
          <Icon name="diamond" />
          <section>
            <b>执行结束，不等于验收通过</b>
            <p>
              进度只算有验收记录的有效工作项。返工旧轮次、已取消项和辅助调用不进入分母。前置项已提交即可继续调度，不代表已通过审查。
            </p>
          </section>
        </div>
        <div>
          <Icon name="eye" />
          <section>
            <b>本机只读</b>
            <p>
              点击节点查看真实记录和上下游。显示的模型是配置值；没有上报 Token
              就显示“未上报”。页面不派单、不改 Git，也不消耗模型额度。
            </p>
          </section>
        </div>
        <div className="keys">
          <kbd>/</kbd> 查找任务 <kbd>Esc</kbd> 关闭面板或退出专注
        </div>
      </div>
    </Box>
  );
}
type Tab = 'tree' | 'git' | 'log';
const tabs: [Tab, string][] = [
  ['tree', '任务树'],
  ['git', 'Git 轨迹'],
  ['log', '事件流'],
];
function App() {
  const compact = useMedia('(max-width: 820px)');
  const mobile = useMedia('(max-width: 767px)');
  const osMotion = useMedia('(prefers-reduced-motion: reduce)');
  const [userStill, setStill] = useState(() => {
    try {
      return localStorage.getItem('qb-reduce-flow') === 'yes';
    } catch {
      return false;
    }
  });
  const still = osMotion || userStill;
  const [hidden, markHidden] = useState(() => document.hidden);
  useEffect(() => {
    const change = () => markHidden(document.hidden);
    document.addEventListener('visibilitychange', change);
    return () => document.removeEventListener('visibilitychange', change);
  }, []);
  const toggleMotion = () => {
    const next = !userStill;
    setStill(next);
    try {
      localStorage.setItem('qb-reduce-flow', next ? 'yes' : 'no');
    } catch {}
  };
  const { db, error, last, busy, reload } = useFeed();
  const [demo, setDemo] = useState(false),
    [dark, theme] = useState(() => {
      try {
        return localStorage.getItem('qb-theme') === 'dark';
      } catch {
        return false;
      }
    });
  const data = demo ? examples : db,
    isExample = data?.source === 'demo';
  const listSource = data?.missions || [];
  const [sel, select] = useState(''),
    [detail, pick] = useState(''),
    [tab, show] = useState<Tab>(mobile ? 'git' : 'tree');
  const [sidebar, side] = useState(false),
    [help, guide] = useState(false),
    [full, expand] = useState(false);
  const [focus, setFocus] = useState(false),
    [showCalls, calls] = useState(true);
  const [filter, narrow] = useState(0),
    [q, search] = useState('');
  const searchbox = useRef<HTMLInputElement>(null);
  const base =
    listSource.find((x) => x.id === sel) ||
    listSource.find((x) => x.state === 'ACTIVE' && x.summary.running) ||
    listSource.find((x) => x.state === 'ACTIVE' && x.summary.total) ||
    listSource[0];
  const sample = isExample && base?.id === 'DEMO-01' ? base : undefined;
  const replay = useReplay(sample, !hidden && !help && !sidebar && !detail && tab === 'tree');
  const m = replay.view ?? base;
  const all = replay.view ? listSource.map((x) => (x.id === m.id ? m : x)) : listSource;
  const node = m?.nodes.find((n) => n.id === detail);
  const tag = m?.id;
  const change = (key: string) => {
    if (key !== sel) replay.go(-1);
    select(key);
    pick('');
    side(false);
    setFocus(false);
    calls(true);
  };
  const swap = () => {
    change('');
    search('');
    narrow(0);
    setDemo(!demo);
    expand(false);
  };
  useEffect(() => {
    if (m && m.id !== sel) select(m.id);
  }, [m, sel]);
  useEffect(() => {
    if (detail && !node) pick('');
  }, [node, detail]);
  useEffect(() => {
    if (!m?.summary.needs) setFocus(false);
  }, [m?.summary.needs]);
  useEffect(() => {
    if (!compact) side(false);
  }, [compact]);
  useEffect(() => {
    if (sidebar) searchbox.current?.focus();
  }, [sidebar]);
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    try {
      localStorage.setItem('qb-theme', dark ? 'dark' : 'light');
    } catch {}
  }, [dark]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (detail || help || e.ctrlKey || e.altKey || e.metaKey) return;
      if (e.key === '/' && e.target !== searchbox.current) {
        e.preventDefault();
        expand(false);
        side(compact);
        requestAnimationFrame(() => searchbox.current?.focus());
      }
      if (e.key === 'Escape') {
        if (sidebar) side(false);
        else if (e.target === searchbox.current) {
          search('');
          searchbox.current?.blur();
        } else expand(false);
      }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [compact, detail, sidebar, help]);
  const list = all.filter(
    (x) =>
      (!filter || (filter === 1 ? x.state === 'ACTIVE' : x.summary.needs > 0)) &&
      [x.title, x.id, x.owner, x.entry, ...x.members, ...x.nodes.map((n) => n.title)]
        .join(' ')
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );
  const dbMode = !offline && !isExample;
  const problem = !!error && !demo;
  const menu = (
    <div className="menuBody">
      <div className="menuTitle">
        <b>任务列表</b>
        <span>{all.length}</span>
        <div className="push" />
        {compact && <IconButton label="收起任务列表" icon="close" act={() => side(false)} />}
      </div>
      <div className="query">
        <Icon name="search" size={16} />
        <input
          type="search"
          ref={searchbox}
          aria-label="搜索任务"
          placeholder="搜索任务或成员"
          value={q}
          onChange={(e) => search(e.target.value)}
        />
        {!q && <kbd>/</kbd>}
      </div>
      <div className="filters">
        {['全部', '进行中', '待处理'].map((x, i) => (
          <button
            key={i}
            aria-pressed={filter === i}
            className={filter === i ? 'sel' : ''}
            onClick={() => narrow(i)}
          >
            {x}
            {i === 2 && all.some((a) => a.summary.needs > 0) && <i />}
          </button>
        ))}
      </div>
      <div className="missionList">
        {list.map((x) => (
          <button
            key={x.id}
            onClick={() => change(x.id)}
            className={'entry ' + (x.id === tag ? 'current' : '')}
            aria-current={x.id === tag ? 'true' : undefined}
            title={x.title}
          >
            <span className="entryTitle">
              <i className={'stateDot ' + (x.warnings.length || x.summary.check ? 'red' : tone(x.state))} />
              <b>{x.title}</b>
            </span>
            <span className="entryMeta">
              <span>{nameOf(x.owner)}</span>
              {x.summary.total > 0 && (
                <>
                  <i />
                  {x.summary.accepted}/{x.summary.total}
                </>
              )}
              <span className="push" />
              {x.summary.check ? (
                <em className="red">需核查</em>
              ) : x.warnings.length ? (
                <em className="red">异常</em>
              ) : x.summary.pending ? (
                <em className="gold">{x.summary.pending} 待验收</em>
              ) : x.gate === 'PENDING_USER_APPROVAL' ? (
                <em className="gold">待审批</em>
              ) : (
                <time title={date(x.time, 'long')}>{date(x.time, 'day')}</time>
              )}
            </span>
          </button>
        ))}
        {!list.length && (
          <div className="empty">
            {all.length ? '没有匹配的任务' : problem ? '等待重新连接' : !data ? '正在读取…' : '还没有任务'}
            {all.length > 0 && (
              <button
                className="link"
                onClick={() => {
                  search('');
                  narrow(0);
                }}
              >
                清除筛选
              </button>
            )}
          </div>
        )}
      </div>
      <button
        className="guide"
        onClick={() => {
          side(false);
          guide(true);
        }}
      >
        <Icon name="info" />
        如何看这棵树
        <span className="push" />
        <Icon name="arrow" size={14} />
      </button>
    </div>
  );
  const gate = m && ['PENDING_USER_APPROVAL', 'TRIAGE_REQUIRED'].includes(m.gate);
  const activeFocus = focus && tab !== 'log';
  const props = { m, pick, focus: activeFocus, showCalls };
  return (
    <div className={'app' + (full ? ' full' : '')}>
      <header>
        {compact && <IconButton label="任务列表" icon="menu" act={() => side(true)} />}
        <div className="brand">
          <Logo />
          <strong>QuadBody</strong>
          <span>Mesh</span>
        </div>
        <i className="vline" />
        <div className="crumb">
          <span>控制台</span>
          <Icon name="arrow" size={14} />
          <b>任务进度树</b>
        </div>
        <div className="push" />
        {isExample ? (
          <span className="demoMark">
            <Icon name="sample" size={15} />
            示例数据
          </span>
        ) : (
          <span
            role="status"
            className={'health ' + (problem ? 'red' : db ? 'green' : 'grey')}
            title={last ? '上次同步 ' + date(last, 'time') + ' · 前台监听任务变化' : '等待同步'}
          >
            <i />
            {problem ? '连接中断' : db ? '本机同步' : '连接中'}
          </span>
        )}
        {dbMode && <IconButton label="立即刷新" icon="refresh" disabled={busy} act={reload} />}
        {(demo || dbMode) && (
          <button className="source" onClick={swap}>
            <Icon name={demo ? 'monitor' : 'sample'} size={15} />
            {demo ? '返回本机' : '看示例'}
          </button>
        )}
        <i className="vline endsep" />
        <IconButton
          label={dark ? '切换到浅色' : '切换到深色'}
          icon={dark ? 'sun' : 'moon'}
          act={() => theme(!dark)}
        />
      </header>
      <div className="shell">
        {!compact && <aside>{menu}</aside>}
        {compact && sidebar && (
          <Box title="选择任务" kind="menuDialog" close={() => side(false)}>
            {menu}
          </Box>
        )}
        <main>
          {problem && (
            <div className="alert red" role="alert">
              <Icon name="warn" />
              <span>
                {error}
                {data ? ' 当前保留上次数据。' : ''}
              </span>
              <button className="link" onClick={reload}>
                重试
              </button>
            </div>
          )}
          {m ? (
            <React.Fragment>
              <div className="overview">
                <div className="intro">
                  <div className="headline">
                    <h1 title={m.title}>{m.title}</h1>
                    <Badge state={m.state} />
                  </div>
                  <div className="meta">
                    <button className="metaId mono" title="主任务详情" onClick={() => pick('end')}>
                      {m.id}
                      <Icon name="arrow" size={12} />
                    </button>
                    <i />
                    <span>{nameOf(m.owner)} 主控</span>
                    <i />
                    <span>{m.members.length} 位成员</span>
                    <i className="wider" />
                    <time className="wider" title={date(m.time, 'long')}>
                      {date(m.time)} 更新
                    </time>
                  </div>
                </div>
                <Progress m={m} />
              </div>
              {!!(m.warnings.length || gate || m.leases) && (
                <button
                  className={'alert ' + (m.warnings.length ? 'red' : gate ? 'gold' : 'blue')}
                  onClick={() => pick('end')}
                >
                  <Icon name="info" />
                  <span>
                    {m.warnings[0] ||
                      (gate
                        ? m.gate === 'TRIAGE_REQUIRED'
                          ? '协作方案待评估'
                          : '等待用户确认协作方案'
                        : '仍有 ' + m.leases + ' 个文件租约处于占用状态')}
                  </span>
                  <Icon name="arrow" size={14} />
                </button>
              )}
              <section className="panel">
                <div className="toolbar">
                  <nav aria-label="视图">
                    {tabs.map(([k, v]) => (
                      <button
                        key={k}
                        aria-pressed={tab === k}
                        onClick={() => show(k)}
                        className={tab === k ? 'sel' : ''}
                      >
                        <Icon name={k} size={16} />
                        {v}
                      </button>
                    ))}
                  </nav>
                  <div className="push" />
                  {tab === 'tree' && (
                    <button
                      type="button"
                      className={'action motionBtn' + (still ? ' isStatic' : '')}
                      aria-pressed={still}
                      title={
                        osMotion
                          ? '已跟随系统减少动态效果'
                          : still
                            ? '恢复流光'
                            : '减少动效，用实线和静态圆点代替流光'
                      }
                      aria-label={osMotion ? '跟随系统减少动效' : still ? '恢复流光' : '减少动效'}
                      onClick={toggleMotion}
                      disabled={osMotion}
                    >
                      <Icon name={still ? 'quiet' : 'flow'} size={16} />
                      <span>{osMotion ? '已减弱动效' : still ? '恢复流光' : '减少动效'}</span>
                    </button>
                  )}
                  {m.summary.calls > 0 && tab !== 'log' && (
                    <button
                      aria-pressed={showCalls}
                      className={'action ' + (showCalls ? 'on' : '')}
                      onClick={() => calls(!showCalls)}
                      title={showCalls ? '隐藏辅助调用' : '显示辅助调用'}
                    >
                      <Icon name="eye" size={16} />
                      <span>辅助调用</span> {m.summary.calls}
                    </button>
                  )}
                  {m.summary.needs > 0 && tab !== 'log' && (
                    <button
                      className={'action needs ' + (activeFocus ? 'on' : '')}
                      aria-pressed={activeFocus}
                      title="突出待验收或需要核查的节点"
                      onClick={() => {
                        if (!m.nodes.some((n) => n.type !== 'end' && impact(n))) {
                          pick('end');
                          return;
                        }
                        if (!focus) calls(true);
                        setFocus(!focus);
                      }}
                    >
                      <Icon name="diamond" size={16} />
                      <span>{activeFocus ? '取消聚焦' : '待处理'}</span>
                      <b>{m.summary.needs}</b>
                    </button>
                  )}
                  <i className="vline" />
                  <IconButton
                    icon={full ? 'shrink' : 'expand'}
                    label={full ? '退出专注' : '专注查看'}
                    act={() => expand(!full)}
                  />
                </div>
                {tab === 'tree' ? (
                  <TreeView
                    key={(isExample ? 'example:' : 'local:') + m.id}
                    {...props}
                    disconnected={problem}
                    still={still}
                    hidden={hidden}
                    replay={sample ? replay : undefined}
                    sample={sample}
                    example={!!isExample}
                  />
                ) : tab === 'git' ? (
                  <GitView key={m.id} {...props} />
                ) : (
                  <div className="scroll">
                    <Events key={m.id} m={m} pick={pick} />
                  </div>
                )}
              </section>
            </React.Fragment>
          ) : (
            <div className="vacant welcome">
              <Icon name="tree" size={42} />
              <b>
                {problem
                  ? '等待本机服务'
                  : !data
                    ? '正在读取任务…'
                    : data.missing
                      ? '未找到任务库'
                      : '目前还没有任务'}
              </b>
              <span>
                {problem ? '恢复后会自动更新。' : data ? '使用协作内核创建任务后，这里会自动显示进度。' : ''}
              </span>
              {dbMode && (
                <button className="softBtn" onClick={swap}>
                  <Icon name="sample" />
                  先看交互示例
                </button>
              )}
            </div>
          )}
        </main>
      </div>
      {m && node && <Info m={m} node={node} choose={pick} close={() => pick('')} />}
      {help && <Help close={() => guide(false)} />}
    </div>
  );
}
createRoot(document.getElementById('root')!).render(<App />);
