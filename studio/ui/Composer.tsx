import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent,
  type FormEvent,
  type KeyboardEvent,
} from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Ban,
  Check,
  ChevronDown,
  ChevronUp,
  Crown,
  ExternalLink,
  Eye,
  FlaskConical,
  FolderOpen,
  Info,
  Lock,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings,
  ShieldOff,
  SlidersHorizontal,
  Sparkles,
  Users,
  WifiOff,
  X,
} from 'lucide-react';
import {
  effortLabel,
  excludedMembers,
  families,
  ids,
  levels,
  modelFamily,
  names,
  pickConfig,
  type Agent,
  type CapabilityInfo,
  type ComposerProps,
  type Draft,
  type Flow,
  type Id,
  type LeaderMode,
  type Library,
  type Member,
  type Mode,
  type Quota,
} from './contract';
import './composer.css';

// 日常语言分工选项：面向所有智能体开放，默认「自动安排」（未调用模型预判）
const AUTO_ROLE = '自动安排' as const;
const CUSTOM_ROLE_OPTION = '自定义' as const;
const PRESET_ROLES = [
  AUTO_ROLE,
  '梳理需求',
  '设计界面',
  '编写与修改',
  '检查与测试',
  '查找资料',
] as const;
const ROLE_DROPDOWN_OPTIONS = [...PRESET_ROLES, CUSTOM_ROLE_OPTION] as const;

type RoleOption = (typeof ROLE_DROPDOWN_OPTIONS)[number];

// 去掉验收条件输入后，提交旧 contract 时赋合理默认值（与 transport.ts 兜底保持一致）
const DEFAULT_CRITERIA = '按任务目标逐项核对，给出可检查的结果，说明未完成事项。';

interface MemberOverride {
  roleOption: RoleOption;
  customRole: string;
  model: string;
  effort: string;
}

interface TeamSuggestion {
  members: Member[];
  controller: Id;
  reason: string;
  goal: string;
}

interface ResolvedMember extends Member {
  agent: Agent;
  family: string;
  roleOption: RoleOption;
  customRole: string;
}

interface PathCheckResult {
  ok: boolean;
  normalized: string;
  error?: string;
}

interface StatusMeta {
  kind: 'ok' | 'disabled' | 'warn' | 'error' | 'unknown';
  label: string;
  detail: string;
}

type FieldErrorKey = 'workspace' | 'goal' | 'allow' | 'team';

// 判断成员是否处于可参与协作的状态（必须已启用且本机/演练可用）
function isUsableAgent(agent: Agent | undefined): boolean {
  return Boolean(agent && agent.enabled && agent.available);
}

// 保持成员顺序稳定，避免勾选或轮询时界面跳动
function orderAgents(agents: Agent[]): Agent[] {
  const rank = new Map<Id, number>(ids.map((id, index) => [id, index]));
  return [...agents].sort((a, b) => (rank.get(a.id) ?? 99) - (rank.get(b.id) ?? 99));
}

// 将历史或外部传入的 role 字符串映射到 7 项日常语言下拉（不丢弃已有自定义值）
function parseRoleInput(rawRole: string | undefined): {
  roleOption: RoleOption;
  customRole: string;
} {
  const clean = (rawRole || '').trim();
  if (!clean || clean === AUTO_ROLE) {
    return { roleOption: AUTO_ROLE, customRole: '' };
  }
  if ((PRESET_ROLES as readonly string[]).includes(clean)) {
    return { roleOption: clean as RoleOption, customRole: '' };
  }
  return { roleOption: CUSTOM_ROLE_OPTION, customRole: clean.slice(0, 512) };
}

// 将下拉或自定义输入解析为提交后端的非空 role（≤512 字符）
function resolveRoleText(roleOption: RoleOption, customRole: string): string {
  if (roleOption === CUSTOM_ROLE_OPTION) {
    const trimmed = customRole.trim().slice(0, 512);
    return trimmed || AUTO_ROLE;
  }
  return roleOption;
}

// 标题为空时从描述首行智能截断：落在词或标点处并加「…」，不切开成员名与否定短语
function deriveTitle(title: string, goal: string): string {
  const trimmedTitle = title.trim();
  if (trimmedTitle) return trimmedTitle;
  const firstLine =
    goal
      .split(/\r?\n/)
      .map((line) => line.trim())
      .find((line) => line.length > 0) ?? '';
  const maxLen = 38;
  if (Array.from(firstLine).length <= maxLen) return firstLine;

  const protectedSpans: Array<[number, number]> = [];
  const spanRe =
    /(?:(?:不用|不要|不能|不许|禁止|别用|别让|别|无需|无须|排除|禁用|除去|不再)\s*(?:再|额外|让|用|请|需要|选|选用|调用|加入|拉上|使用|派给|包括|邀请|用到|安排)?\s*)?(?:codex|gemini|claude|dsh|deepseek|antigravity|克劳德|反重力|深度求索)|[A-Za-z0-9_.-]+/gi;
  let match: RegExpExecArray | null = spanRe.exec(firstLine);
  while (match !== null) {
    protectedSpans.push([match.index, match.index + match[0].length]);
    match = spanRe.exec(firstLine);
  }

  let target = 0;
  let cpCount = 0;
  for (const ch of firstLine) {
    if (cpCount >= maxLen - 1) break;
    target += ch.length;
    cpCount += 1;
  }

  let cut = target;
  for (const [start, end] of protectedSpans) {
    if (start < cut && cut < end) {
      cut = start >= 8 ? start : end;
      break;
    }
  }

  const inProtected = (idx: number) =>
    protectedSpans.some(([start, end]) => start < idx && idx < end);
  const punctRe = /[。！？；，、：,.!?;:]/;
  const spaceRe = /\s/;
  const minSnap = Math.max(12, cut - 14);

  if (
    cut < firstLine.length &&
    !punctRe.test(firstLine[cut] ?? '') &&
    !spaceRe.test(firstLine[cut] ?? '')
  ) {
    let snapped = -1;
    for (let i = cut; i >= minSnap; i -= 1) {
      if (punctRe.test(firstLine[i - 1] ?? '') && !inProtected(i)) {
        snapped = i;
        break;
      }
    }
    if (snapped === -1) {
      for (let i = cut; i >= minSnap; i -= 1) {
        if (spaceRe.test(firstLine[i - 1] ?? '') && !inProtected(i)) {
          snapped = i;
          break;
        }
      }
    }
    if (snapped !== -1) {
      cut = snapped;
    }
  }

  const prefix = firstLine
    .slice(0, cut)
    .replace(/(?:\s+(?:和|与|及|或|\+))?[\s,，、;；:：。！？.!?—-]+$/, '');
  if (!prefix) {
    return `${Array.from(firstLine).slice(0, maxLen - 1).join('')}…`;
  }
  return cut >= firstLine.length ? prefix : `${prefix}…`;
}

// 严格校验受控编辑白名单路径：仅允许工作区内具体文件的相对路径
function validateAllowPath(raw: string): PathCheckResult {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: false, normalized: '', error: '路径不能为空' };
  }
  if (/[\u0000-\u001F\u007F]/.test(trimmed)) {
    return { ok: false, normalized: '', error: '路径包含非法控制字符' };
  }
  if (/[*?{}[\]]/.test(trimmed)) {
    return {
      ok: false,
      normalized: '',
      error: '不支持通配符（*、?、[]、{}），请填写具体文件',
    };
  }
  if (/[<>|"]/.test(trimmed)) {
    return { ok: false, normalized: '', error: '路径包含非法字符（< > | "）' };
  }
  if (/^[a-zA-Z]:/.test(trimmed) || trimmed.includes(':')) {
    return {
      ok: false,
      normalized: '',
      error: '仅支持工作区内的相对路径，不能包含盘符或冒号',
    };
  }
  if (trimmed.startsWith('/') || trimmed.startsWith('\\')) {
    return {
      ok: false,
      normalized: '',
      error: '仅支持相对路径，不能以 / 或 \\ 开头',
    };
  }
  if (trimmed.endsWith('/') || trimmed.endsWith('\\')) {
    return {
      ok: false,
      normalized: '',
      error: '不支持目录路径，请指定具体文件（不能以 / 或 \\ 结尾）',
    };
  }

  let normalized = trimmed.replace(/\\/g, '/');
  if (normalized === '.' || normalized === './') {
    return { ok: false, normalized: '', error: '不允许当前目录占位符，请指定具体文件' };
  }
  if (normalized.startsWith('./')) {
    normalized = normalized.slice(2);
  }
  if (!normalized || normalized.startsWith('/') || normalized.endsWith('/')) {
    return { ok: false, normalized: '', error: '路径格式无效，请填写具体相对文件路径' };
  }
  if (normalized.includes('//')) {
    return { ok: false, normalized: '', error: '路径不能包含连续斜杠' };
  }

  const segments = normalized.split('/');
  for (const seg of segments) {
    if (!seg) {
      return { ok: false, normalized: '', error: '路径包含空白目录层级' };
    }
    if (seg === '..') {
      return { ok: false, normalized: '', error: '不允许使用 .. 向上跳出工作区' };
    }
    if (seg === '.') {
      return { ok: false, normalized: '', error: '路径中不允许包含 . 占位段' };
    }
    if (/[.\s]$/.test(seg)) {
      return { ok: false, normalized: '', error: '路径段不能以句点或空格结尾' };
    }
  }

  return { ok: true, normalized };
}

// 通过 contract.ts 的 families/levels/modelFamily/pickConfig 同步模型完整 ID 与思考强度
function resolveMemberConfig(
  agent: Agent,
  rawModel: string,
  rawEffort: string
): { model: string; effort: string; family: string } {
  const availableFamilies = families(agent);
  if (availableFamilies.length === 0) {
    const effort = agent.efforts.includes(rawEffort)
      ? rawEffort
      : agent.effort || agent.efforts[0] || '';
    const model = rawModel || agent.model;
    return { model, effort, family: model ? modelFamily(agent, model) : '' };
  }

  const candidateFamily = rawModel ? modelFamily(agent, rawModel) : '';
  const defaultFamily = agent.model ? modelFamily(agent, agent.model) : '';
  const chosenFamily = availableFamilies.includes(candidateFamily)
    ? candidateFamily
    : availableFamilies.includes(defaultFamily)
      ? defaultFamily
      : availableFamilies[0] ?? '';

  const validLevels = levels(agent, chosenFamily);
  if (agent.models.includes(chosenFamily) || validLevels.length > 0) {
    const picked = pickConfig(agent, chosenFamily, rawEffort || agent.effort);
    return {
      model: picked.model,
      effort: picked.effort,
      family: chosenFamily,
    };
  }

  const fallbackModel =
    agent.models.find((m) => modelFamily(agent, m) === chosenFamily) ?? agent.model;
  return {
    model: fallbackModel,
    effort: rawEffort || agent.effort || '',
    family: chosenFamily,
  };
}

// 统一映射成员状态芯片（图标 + 文字，不单靠颜色区分）
function getAgentStatusMeta(agent: Agent): StatusMeta {
  if (!agent.enabled) {
    return {
      kind: 'disabled',
      label: '已禁用',
      detail: agent.reason || '已在偏好设置中停用该成员',
    };
  }
  if (agent.available) {
    return {
      kind: 'ok',
      label: '可用',
      detail: agent.reason || '',
    };
  }
  const raw = (agent.status || '').toLowerCase();
  if (
    raw.includes('not_installed') ||
    raw.includes('uninstalled') ||
    raw.includes('missing') ||
    raw.includes('未安装')
  ) {
    return {
      kind: 'error',
      label: '未安装',
      detail: agent.reason || '本机未检测到对应命令或运行环境',
    };
  }
  if (
    raw.includes('unauth') ||
    raw.includes('login') ||
    raw.includes('auth') ||
    raw.includes('未登录')
  ) {
    return {
      kind: 'warn',
      label: '未登录',
      detail: agent.reason || '尚未完成账号登录或授权',
    };
  }
  if (
    raw.includes('restrict') ||
    raw.includes('limit') ||
    raw.includes('quota') ||
    raw.includes('block') ||
    raw.includes('受限')
  ) {
    return {
      kind: 'warn',
      label: '受限',
      detail: agent.reason || '当前账号受限或额度受限',
    };
  }
  if (raw.includes('unknown') || raw.includes('未知') || !raw) {
    return {
      kind: 'unknown',
      label: '未知',
      detail: agent.reason || '未能确认当前环境状态',
    };
  }
  return {
    kind: 'unknown',
    label: agent.status,
    detail: agent.reason || '当前不可用',
  };
}

// 对 initialDraft 生成内容指纹，防止后续轮询重复覆盖用户编辑
function draftSignature(draft: Draft): string {
  return JSON.stringify({
    title: draft.title,
    goal: draft.goal,
    workspace: draft.workspace,
    mode: draft.mode,
    allow: draft.allow,
    controller: draft.controller,
    members: draft.members.map((m) => ({
      id: m.id,
      role: m.role,
      model: m.model,
      effort: m.effort,
    })),
  });
}

// 从真实数据汇总调用来源，绝不编造渠道或费用
function formatCallSources(
  activeMembers: ResolvedMember[],
  quotaList: Quota[],
  isDemo: boolean
): string {
  if (isDemo) {
    return '本地演练模拟（不调用外部模型）';
  }
  if (activeMembers.length === 0) {
    return '未选择成员';
  }
  const quotaMap = new Map<Id, Quota>(quotaList.map((q) => [q.id, q]));
  const sources = new Set<string>();
  for (const member of activeMembers) {
    const quota = quotaMap.get(member.id);
    const source = quota?.source?.trim() || member.agent.driver?.trim() || names[member.id];
    if (source) {
      sources.add(source);
    }
  }
  return Array.from(sources).join(' · ') || '本机驱动';
}

// 构建组件初始表单状态（空目标时不预选成员；支持首次挂载带入 initialDraft）
function buildInitialFormState(props: ComposerProps) {
  const { data, initialDraft } = props;
  const isDemo = data.library === 'demo';

  if (initialDraft) {
    const overrides: Partial<Record<Id, MemberOverride>> = {};
    const draftIds: Id[] = [];
    for (const member of initialDraft.members) {
      if (!draftIds.includes(member.id)) {
        draftIds.push(member.id);
      }
      const parsed = parseRoleInput(member.role);
      overrides[member.id] = {
        roleOption: parsed.roleOption,
        customRole: parsed.customRole,
        model: member.model,
        effort: member.effort,
      };
    }
    return {
      title: initialDraft.title || '',
      goal: initialDraft.goal || '',
      workspace: isDemo
        ? data.defaultWorkspace || initialDraft.workspace || ''
        : initialDraft.workspace || data.defaultWorkspace || '',
      mode: initialDraft.mode === 'edit' ? ('edit' as Mode) : ('read-only' as Mode),
      allow: Array.isArray(initialDraft.allow) ? [...initialDraft.allow] : [],
      selectedIds: draftIds,
      controller: initialDraft.controller ?? draftIds[0] ?? null,
      memberConfigs: overrides,
      teamMode: 'manual' as const,
      hasExplicitTeam: true,
      recommendReason: '已带入草稿中的团队配置',
      teamExpanded: initialDraft.members.length > 0,
    };
  }

  return {
    title: '',
    goal: '',
    workspace: data.defaultWorkspace || '',
    mode: 'read-only' as Mode,
    allow: [] as string[],
    selectedIds: [] as Id[],
    controller: null as Id | null,
    memberConfigs: {} as Partial<Record<Id, MemberOverride>>,
    teamMode: 'auto' as const,
    hasExplicitTeam: false,
    recommendReason: '',
    teamExpanded: false,
  };
}

export default function Composer(props: ComposerProps) {
  const {
    data,
    capabilities,
    compact,
    busy,
    online,
    dark,
    initialDraft,
    navigate,
    submitDraft,
    recommend,
    chooseFolder,
  } = props;

  const isDemo = data.library === 'demo';
  const orderedAgents = useMemo(() => orderAgents(data.agents), [data.agents]);
  const agentMap = useMemo(
    () => new Map<Id, Agent>(orderedAgents.map((agent) => [agent.id, agent])),
    [orderedAgents]
  );

  const baseId = useId();
  const workspaceFieldId = `${baseId}-workspace`;
  const goalFieldId = `${baseId}-goal`;
  const titleFieldId = `${baseId}-title`;
  const pathFieldId = `${baseId}-path`;
  const controllerRadioName = `${baseId}-controller`;

  const [initial] = useState(() => buildInitialFormState(props));

  const [title, setTitle] = useState<string>(initial.title);
  const [goal, setGoal] = useState<string>(initial.goal);
  const [workspace, setWorkspace] = useState<string>(initial.workspace);
  const [mode, setMode] = useState<Mode>(initial.mode);
  const [flow, setFlow] = useState<Flow>(
    initialDraft?.flow === 'leader_plan' ? 'leader_plan' : 'legacy'
  );
  const [leaderMode, setLeaderMode] = useState<LeaderMode>(
    initialDraft?.leaderMode ?? 'request'
  );
  const [analyst, setAnalyst] = useState<Id | ''>(() => {
    if (initialDraft && 'analyst' in initialDraft) {
      return initialDraft.analyst ?? '';
    }
    const gem = data.agents.find((a) => a.id === 'gemini' && isUsableAgent(a));
    return gem ? 'gemini' : '';
  });
  const [allow, setAllow] = useState<string[]>(initial.allow);
  const [pathInput, setPathInput] = useState<string>('');
  const [pathError, setPathError] = useState<string>('');
  const [pathNotice, setPathNotice] = useState<string>('');

  const [selectedIds, setSelectedIds] = useState<Id[]>(initial.selectedIds);
  const [controller, setController] = useState<Id | null>(initial.controller);
  const [memberConfigs, setMemberConfigs] = useState<Partial<Record<Id, MemberOverride>>>(
    initial.memberConfigs
  );
  const [teamExpanded, setTeamExpanded] = useState<boolean>(initial.teamExpanded);
  const [teamMode, setTeamMode] = useState<'auto' | 'manual'>(initial.teamMode);
  const [hasExplicitTeam, setHasExplicitTeam] = useState<boolean>(initial.hasExplicitTeam);
  const [recommendReason, setRecommendReason] = useState<string>(initial.recommendReason);

  const [submitting, setSubmitting] = useState<boolean>(false);
  const [recommending, setRecommending] = useState<boolean>(false);
  const [recommendError, setRecommendError] = useState<string>('');
  const [recommendSettledKey, setRecommendSettledKey] = useState<string>('');
  const [pendingSuggestion, setPendingSuggestion] = useState<TeamSuggestion | null>(null);
  const [pickingFolder, setPickingFolder] = useState<boolean>(false);
  const [mobilePreviewOpen, setMobilePreviewOpen] = useState<boolean>(false);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<FieldErrorKey, string>>>({});

  const appliedDraftSigRef = useRef<string | null>(
    initialDraft ? draftSignature(initialDraft) : null
  );
  const prevLibraryRef = useRef<Library>(data.library);
  const workspaceTouchedRef = useRef<boolean>(Boolean(initialDraft?.workspace));
  const recommendRef = useRef(recommend);
  recommendRef.current = recommend;
  const recommendSeqRef = useRef<number>(0);
  const manualGoalRef = useRef<string>(initial.hasExplicitTeam ? initial.goal.trim() : '');

  const workspaceInputRef = useRef<HTMLInputElement | null>(null);
  const goalInputRef = useRef<HTMLTextAreaElement | null>(null);
  const pathInputRef = useRef<HTMLInputElement | null>(null);
  const teamSectionRef = useRef<HTMLElement | null>(null);

  // 成员默认档位与可用性指纹，防止轮询产生新数组引用导致重复触发本地匹配
  const agentFingerprint = useMemo(
    () =>
      orderedAgents
        .map(
          (a) =>
            `${a.id}:${a.enabled ? 1 : 0}:${a.available ? 1 : 0}:${a.model}:${a.effort}`
        )
        .join('|'),
    [orderedAgents]
  );

  const usableAgents = useMemo(() => orderedAgents.filter(isUsableAgent), [orderedAgents]);
  const usableIdSet = useMemo(() => new Set<Id>(usableAgents.map((a) => a.id)), [usableAgents]);

  const agentMapRef = useRef(agentMap);
  agentMapRef.current = agentMap;
  const usableIdSetRef = useRef(usableIdSet);
  usableIdSetRef.current = usableIdSet;

  const cleanGoal = goal.trim();
  const currentRecommendKey = cleanGoal ? `${data.library}||${agentFingerprint}||${cleanGoal}` : '';

  // 应用本地关键词匹配结果：保留默认「自动安排」，绝不伪称模型已判断分工
  const applyRecommendedResult = (
    result: { members: Member[]; controller: Id; reason: string },
    targetGoal: string,
    settledKey: string
  ) => {
    const hardExcluded = new Set<Id>(excludedMembers(targetGoal));
    const currentUsable = usableIdSetRef.current;
    const currentAgentMap = agentMapRef.current;
    const validRecommended = result.members.filter(
      (m) => currentUsable.has(m.id) && !hardExcluded.has(m.id)
    );

    if (validRecommended.length > 0) {
      const nextIds: Id[] = [];
      const nextOverrides: Partial<Record<Id, MemberOverride>> = {};
      for (const item of validRecommended) {
        const agent = currentAgentMap.get(item.id);
        if (!agent) continue;
        if (!nextIds.includes(item.id)) {
          nextIds.push(item.id);
        }
        const synced = resolveMemberConfig(agent, item.model, item.effort);
        nextOverrides[item.id] = {
          roleOption: AUTO_ROLE,
          customRole: '',
          model: synced.model,
          effort: synced.effort,
        };
      }
      const nextController = nextIds.includes(result.controller)
        ? result.controller
        : nextIds[0] ?? null;

      setSelectedIds(nextIds);
      setController(nextController);
      setMemberConfigs((prev) => {
        // 保留用户此前调整过的分工，未调过的成员使用本地默认
        const merged: Partial<Record<Id, MemberOverride>> = { ...prev };
        for (const id of nextIds) {
          const base = nextOverrides[id]!;
          const existing = prev[id];
          merged[id] = existing
            ? {
                roleOption: existing.roleOption,
                customRole: existing.customRole,
                model: base.model,
                effort: base.effort,
              }
            : base;
        }
        return merged;
      });
      setTeamMode('auto');
      setHasExplicitTeam(false);
      setPendingSuggestion(null);
      setRecommendReason(result.reason || '按任务关键词本地匹配成员，未调用模型');
      setRecommendError('');
      setRecommendSettledKey(settledKey);
      return;
    }

    setSelectedIds([]);
    setController(null);
    setTeamMode('auto');
    setHasExplicitTeam(false);
    setPendingSuggestion(null);
    setRecommendReason('');
    setRecommendError(
      result.reason?.trim() || '当前描述下没有符合条件的可用成员，请调整描述或手动点选首脑'
    );
    setRecommendSettledKey(settledKey);
  };

  // 监听后续送达的新 initialDraft（例如从侧栏跳转后加载），相同指纹不覆盖用户编辑
  useEffect(() => {
    if (!initialDraft) return;
    const sig = draftSignature(initialDraft);
    if (sig === appliedDraftSigRef.current) return;

    appliedDraftSigRef.current = sig;
    workspaceTouchedRef.current = Boolean(initialDraft.workspace);
    recommendSeqRef.current += 1;
    manualGoalRef.current = (initialDraft.goal || '').trim();

    const overrides: Partial<Record<Id, MemberOverride>> = {};
    const draftIds: Id[] = [];
    for (const member of initialDraft.members) {
      if (!draftIds.includes(member.id)) {
        draftIds.push(member.id);
      }
      const parsed = parseRoleInput(member.role);
      overrides[member.id] = {
        roleOption: parsed.roleOption,
        customRole: parsed.customRole,
        model: member.model,
        effort: member.effort,
      };
    }

    setTitle(initialDraft.title || '');
    setGoal(initialDraft.goal || '');
    setWorkspace(
      data.library === 'demo'
        ? data.defaultWorkspace || initialDraft.workspace || ''
        : initialDraft.workspace || data.defaultWorkspace || ''
    );
    setMode(initialDraft.mode === 'edit' ? 'edit' : 'read-only');
    setFlow(initialDraft.flow === 'leader_plan' ? 'leader_plan' : 'legacy');
    setLeaderMode(initialDraft.leaderMode ?? 'request');
    setAnalyst(initialDraft.analyst ?? '');
    setAllow(Array.isArray(initialDraft.allow) ? [...initialDraft.allow] : []);
    setPathInput('');
    setPathError('');
    setPathNotice('');
    setSelectedIds(draftIds);
    setController(initialDraft.controller ?? draftIds[0] ?? null);
    setMemberConfigs(overrides);
    setTeamMode('manual');
    setHasExplicitTeam(true);
    setTeamExpanded(draftIds.length > 0);
    setRecommending(false);
    setRecommendError('');
    setRecommendSettledKey('');
    setPendingSuggestion(null);
    setRecommendReason('已带入草稿中的团队配置');
    setFieldErrors({});
  }, [initialDraft, data.library, data.defaultWorkspace]);

  // 切换演练库 / 本机库时隔离目录；不破坏用户已输入描述
  useEffect(() => {
    if (prevLibraryRef.current === data.library) return;
    prevLibraryRef.current = data.library;
    workspaceTouchedRef.current = false;
    setWorkspace(data.defaultWorkspace || '');
    setFieldErrors((prev) => {
      if (!prev.workspace && !prev.team) return prev;
      const next = { ...prev };
      delete next.workspace;
      delete next.team;
      return next;
    });
  }, [data.library, data.defaultWorkspace]);

  // 演练模式始终展示只读演练目录；本机模式仅在未输入且当前为空时补填默认目录
  useEffect(() => {
    if (data.library === 'demo') {
      if (data.defaultWorkspace && workspace !== data.defaultWorkspace) {
        setWorkspace(data.defaultWorkspace);
      }
      return;
    }
    if (!workspaceTouchedRef.current && !workspace && data.defaultWorkspace) {
      setWorkspace(data.defaultWorkspace);
    }
  }, [data.library, data.defaultWorkspace, workspace]);

  // 500ms 防抖本地关键词匹配（不调用模型；已手调后不覆盖仅在固定状态槽给出建议）
  useEffect(() => {
    if (!cleanGoal) {
      recommendSeqRef.current += 1;
      setRecommending(false);
      setPendingSuggestion(null);
      setRecommendError('');
      if (!hasExplicitTeam && teamMode === 'auto') {
        setSelectedIds([]);
        setController(null);
        setRecommendReason('');
        setRecommendSettledKey('');
      }
      return;
    }

    if (hasExplicitTeam || teamMode === 'manual') {
      if (cleanGoal === manualGoalRef.current) {
        setPendingSuggestion(null);
        return;
      }
      const seq = ++recommendSeqRef.current;
      const timer = window.setTimeout(() => {
        setRecommending(true);
        setRecommendError('');
        void recommendRef
          .current(cleanGoal)
          .then((result) => {
            if (seq !== recommendSeqRef.current) return;
            const hardExcluded = new Set<Id>(excludedMembers(cleanGoal));
            const currentUsable = usableIdSetRef.current;
            const filtered = result.members.filter(
              (m) => currentUsable.has(m.id) && !hardExcluded.has(m.id)
            );
            if (filtered.length === 0) {
              setPendingSuggestion(null);
              if (result.reason?.trim()) {
                setRecommendError(result.reason.trim());
              }
              return;
            }
            const nextController = filtered.some((m) => m.id === result.controller)
              ? result.controller
              : filtered[0]?.id ?? result.controller;
            setPendingSuggestion({
              members: filtered,
              controller: nextController,
              reason: result.reason,
              goal: cleanGoal,
            });
          })
          .catch((err: unknown) => {
            if (seq !== recommendSeqRef.current) return;
            const msg =
              err instanceof Error && err.message.trim()
                ? err.message.trim()
                : '按描述生成本地建议失败，已保留当前团队选择';
            setPendingSuggestion(null);
            setRecommendError(msg);
          })
          .finally(() => {
            if (seq === recommendSeqRef.current) {
              setRecommending(false);
            }
          });
      }, 500);
      return () => {
        window.clearTimeout(timer);
      };
    }

    if (recommendSettledKey === currentRecommendKey) {
      return;
    }

    const seq = ++recommendSeqRef.current;
    const targetKey = currentRecommendKey;
    const timer = window.setTimeout(() => {
      setRecommending(true);
      setRecommendError('');
      void recommendRef
        .current(cleanGoal)
        .then((result) => {
          if (seq !== recommendSeqRef.current) return;
          applyRecommendedResult(result, cleanGoal, targetKey);
        })
        .catch((err: unknown) => {
          if (seq !== recommendSeqRef.current) return;
          const msg =
            err instanceof Error && err.message.trim()
              ? err.message.trim()
              : '本地匹配失败，请调整描述或手动点选首脑成员';
          setSelectedIds([]);
          setController(null);
          setRecommendReason('');
          setRecommendError(msg);
          setRecommendSettledKey(targetKey);
        })
        .finally(() => {
          if (seq === recommendSeqRef.current) {
            setRecommending(false);
          }
        });
    }, 500);

    return () => {
      window.clearTimeout(timer);
    };
  }, [
    cleanGoal,
    agentFingerprint,
    data.library,
    hasExplicitTeam,
    teamMode,
    currentRecommendKey,
    recommendSettledKey,
  ]);

  // Esc 关闭移动端展开的预览抽屉
  useEffect(() => {
    if (!mobilePreviewOpen) return;
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobilePreviewOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobilePreviewOpen]);

  const activeSelectedIds = useMemo(
    () => selectedIds.filter((id) => usableIdSet.has(id)),
    [selectedIds, usableIdSet]
  );

  const activeController: Id | null = useMemo(() => {
    if (controller && activeSelectedIds.includes(controller)) {
      return controller;
    }
    return activeSelectedIds[0] ?? null;
  }, [controller, activeSelectedIds]);

  const excludedDraftMembers = useMemo(
    () => selectedIds.filter((id) => !usableIdSet.has(id)),
    [selectedIds, usableIdSet]
  );

  // 为每个成员计算经 contract.ts 校验后的模型完整 ID、族名、思考强度与分工
  const resolvedByAgent = useMemo(() => {
    const map = new Map<Id, ResolvedMember>();
    for (const agent of orderedAgents) {
      const override = memberConfigs[agent.id];
      const synced = resolveMemberConfig(
        agent,
        override?.model ?? agent.model,
        override?.effort ?? agent.effort
      );
      const roleOption = override?.roleOption ?? AUTO_ROLE;
      const customRole = override?.customRole ?? '';
      map.set(agent.id, {
        id: agent.id,
        role: resolveRoleText(roleOption, customRole),
        roleOption,
        customRole,
        model: synced.model,
        effort: synced.effort,
        family: synced.family,
        agent,
      });
    }
    return map;
  }, [orderedAgents, memberConfigs]);

  const activeMembers = useMemo<ResolvedMember[]>(() => {
    const list: ResolvedMember[] = [];
    for (const id of activeSelectedIds) {
      const item = resolvedByAgent.get(id);
      if (item) list.push(item);
    }
    return list;
  }, [activeSelectedIds, resolvedByAgent]);

  const controllerMember = useMemo(
    () => (activeController ? activeMembers.find((m) => m.id === activeController) ?? null : null),
    [activeController, activeMembers]
  );

  const parallelWorkers = useMemo(
    () => activeMembers.filter((m) => m.id !== activeController),
    [activeMembers, activeController]
  );

  const goalExcludedIds = useMemo(() => excludedMembers(goal), [goal]);
  const goalExcludedSet = useMemo(() => new Set<Id>(goalExcludedIds), [goalExcludedIds]);
  const conflictMembers = useMemo(
    () => activeMembers.filter((m) => goalExcludedSet.has(m.id)),
    [activeMembers, goalExcludedSet]
  );

  const isAutoSyncing =
    !hasExplicitTeam &&
    teamMode === 'auto' &&
    cleanGoal.length > 0 &&
    (recommending || recommendSettledKey !== currentRecommendKey);

  const autoTitlePreview = useMemo(() => deriveTitle('', goal), [goal]);
  const callSources = useMemo(
    () => formatCallSources(activeMembers, data.quota, isDemo),
    [activeMembers, data.quota, isDemo]
  );

  // 汇总成员自定义情况，便于收起态诚实展示摘要
  const teamConfigSummary = useMemo(() => {
    const customRoleCount = activeMembers.filter((m) => m.role !== AUTO_ROLE).length;
    const customModelCount = activeMembers.filter(
      (m) => m.model !== m.agent.model || m.effort !== m.agent.effort
    ).length;
    return { customRoleCount, customModelCount };
  }, [activeMembers]);

  const invalidAllowSet = useMemo(() => {
    const bad = new Set<string>();
    for (const item of allow) {
      if (!validateAllowPath(item).ok) {
        bad.add(item);
      }
    }
    return bad;
  }, [allow]);

  const clearFieldError = (key: FieldErrorKey) => {
    setFieldErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  // 本机完整浏览器选择目录
  const handleChooseFolder = async () => {
    if (isDemo || compact || busy || !online || pickingFolder) return;
    setPickingFolder(true);
    try {
      const picked = await chooseFolder();
      if (picked && picked.trim()) {
        workspaceTouchedRef.current = true;
        setWorkspace(picked.trim());
        clearFieldError('workspace');
      }
    } catch {
      // 错误提示由 app.tsx 统一展示，组件保留现有输入
    } finally {
      setPickingFolder(false);
    }
  };

  // 解析并添加一条或多条白名单相对文件路径
  const commitAllowPaths = (
    rawText: string,
    baseAllow: string[]
  ): {
    nextAllow: string[];
    rejectedLines: string[];
    firstError: string;
    addedCount: number;
    duplicateCount: number;
  } => {
    const lines = rawText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0);

    const nextAllow = [...baseAllow];
    const existing = new Set(baseAllow);
    const rejectedLines: string[] = [];
    let firstError = '';
    let addedCount = 0;
    let duplicateCount = 0;

    for (const line of lines) {
      const check = validateAllowPath(line);
      if (!check.ok) {
        rejectedLines.push(line);
        if (!firstError) {
          firstError = `「${line}」：${check.error ?? '路径不合法'}`;
        }
        continue;
      }
      if (existing.has(check.normalized)) {
        duplicateCount += 1;
        continue;
      }
      existing.add(check.normalized);
      nextAllow.push(check.normalized);
      addedCount += 1;
    }

    return { nextAllow, rejectedLines, firstError, addedCount, duplicateCount };
  };

  const handleAddPaths = (rawOverride?: string) => {
    const raw = rawOverride ?? pathInput;
    if (!raw.trim()) {
      setPathError('请先输入相对文件路径，例如 src/App.tsx');
      return;
    }

    const res = commitAllowPaths(raw, allow);
    if (res.addedCount > 0) {
      setAllow(res.nextAllow);
      clearFieldError('allow');
    }

    if (res.rejectedLines.length > 0) {
      setPathInput(res.rejectedLines[0] ?? '');
      setPathError(
        res.rejectedLines.length > 1
          ? `共 ${res.rejectedLines.length} 条路径无效，首条 ${res.firstError}`
          : res.firstError
      );
      setPathNotice(
        res.addedCount > 0 ? `已添加 ${res.addedCount} 个有效路径，请修正剩余路径` : ''
      );
    } else {
      setPathInput('');
      setPathError('');
      if (res.addedCount === 0 && res.duplicateCount > 0) {
        setPathNotice('该路径已在白名单中');
      } else {
        setPathNotice('');
      }
    }
  };

  const handlePathKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      handleAddPaths();
    }
  };

  const handlePathPaste = (event: ClipboardEvent<HTMLInputElement>) => {
    const pasted = event.clipboardData.getData('text');
    if (pasted.includes('\n') || pasted.includes('\r')) {
      event.preventDefault();
      handleAddPaths(pasted);
    }
  };

  const handleRemoveAllowPath = (target: string) => {
    setAllow((prev) => prev.filter((item) => item !== target));
    setPathNotice('');
    clearFieldError('allow');
  };

  // 标记已手调并终止在途本地匹配，避免覆盖用户选择
  const markManual = () => {
    recommendSeqRef.current += 1;
    setRecommending(false);
    setTeamMode('manual');
    setHasExplicitTeam(true);
    manualGoalRef.current = cleanGoal;
    setPendingSuggestion(null);
    setRecommendError('');
  };

  // 勾选/取消协作参与成员（当前首脑默认锁定参与，切换首脑请使用上方首脑单选区）
  const handleToggleMember = (agentId: Id) => {
    if (!usableIdSet.has(agentId)) return;
    if (agentId === activeController) return;
    markManual();
    clearFieldError('team');

    const nextSelected = activeSelectedIds.includes(agentId)
      ? activeSelectedIds.filter((id) => id !== agentId)
      : [...activeSelectedIds, agentId];

    setSelectedIds(nextSelected);
    if (nextSelected.length === 0) {
      setController(null);
    } else if (!activeController || !nextSelected.includes(activeController)) {
      setController(nextSelected[0] ?? null);
    }
  };

  // 指定唯一首脑；若该可用成员尚未勾选，自动一并勾选
  const handleSelectController = (agentId: Id) => {
    if (!usableIdSet.has(agentId)) return;
    markManual();
    clearFieldError('team');

    if (!activeSelectedIds.includes(agentId)) {
      setSelectedIds([...activeSelectedIds, agentId]);
    }
    setController(agentId);
  };

  // 修改日常语言分工下拉（不限制任何智能体）
  const handleRoleOptionChange = (agent: Agent, nextOption: RoleOption) => {
    const current = resolvedByAgent.get(agent.id);
    markManual();
    setMemberConfigs((prev) => ({
      ...prev,
      [agent.id]: {
        roleOption: nextOption,
        customRole: nextOption === CUSTOM_ROLE_OPTION ? current?.customRole ?? '' : '',
        model: current?.model ?? agent.model,
        effort: current?.effort ?? agent.effort,
      },
    }));
  };

  const handleCustomRoleChange = (agent: Agent, nextText: string) => {
    const current = resolvedByAgent.get(agent.id);
    markManual();
    setMemberConfigs((prev) => ({
      ...prev,
      [agent.id]: {
        roleOption: CUSTOM_ROLE_OPTION,
        customRole: nextText.slice(0, 512),
        model: current?.model ?? agent.model,
        effort: current?.effort ?? agent.effort,
      },
    }));
  };

  const handleFamilyChange = (agent: Agent, nextFamily: string) => {
    const current = resolvedByAgent.get(agent.id);
    const currentEffort = current?.effort ?? agent.effort;
    const validLevels = levels(agent, nextFamily);
    const picked =
      agent.models.includes(nextFamily) || validLevels.length > 0
        ? pickConfig(agent, nextFamily, currentEffort)
        : {
            model: agent.models.find((m) => modelFamily(agent, m) === nextFamily) ?? agent.model,
            effort: currentEffort,
          };

    markManual();
    setMemberConfigs((prev) => ({
      ...prev,
      [agent.id]: {
        roleOption: current?.roleOption ?? AUTO_ROLE,
        customRole: current?.customRole ?? '',
        model: picked.model,
        effort: picked.effort,
      },
    }));
  };

  const handleEffortChange = (agent: Agent, nextEffort: string) => {
    const current = resolvedByAgent.get(agent.id);
    const currentFamily = current?.family || modelFamily(agent, agent.model);
    const picked =
      families(agent).length > 0
        ? pickConfig(agent, currentFamily, nextEffort)
        : { model: current?.model ?? agent.model, effort: nextEffort };

    markManual();
    setMemberConfigs((prev) => ({
      ...prev,
      [agent.id]: {
        roleOption: current?.roleOption ?? AUTO_ROLE,
        customRole: current?.customRole ?? '',
        model: picked.model,
        effort: picked.effort,
      },
    }));
  };

  // 一键按描述重新做本地匹配（不调用模型）
  const handleRunRecommend = async () => {
    if (busy || recommending) return;
    clearFieldError('team');
    if (!cleanGoal) {
      recommendSeqRef.current += 1;
      setTeamMode('auto');
      setHasExplicitTeam(false);
      setSelectedIds([]);
      setController(null);
      setPendingSuggestion(null);
      setRecommendReason('');
      setRecommendError('');
      setRecommendSettledKey('');
      return;
    }

    const seq = ++recommendSeqRef.current;
    const targetKey = currentRecommendKey;
    setRecommending(true);
    setRecommendError('');
    try {
      const result = await recommendRef.current(cleanGoal);
      if (seq !== recommendSeqRef.current) return;
      applyRecommendedResult(result, cleanGoal, targetKey);
    } catch (err: unknown) {
      if (seq !== recommendSeqRef.current) return;
      const msg =
        err instanceof Error && err.message.trim()
          ? err.message.trim()
          : '本地匹配失败，请调整描述或手动点选首脑成员';
      setRecommendError(msg);
      if (!hasExplicitTeam && teamMode === 'auto') {
        setSelectedIds([]);
        setController(null);
        setRecommendReason('');
        setRecommendSettledKey(targetKey);
      }
    } finally {
      if (seq === recommendSeqRef.current) {
        setRecommending(false);
      }
    }
  };

  const handleApplySuggestion = () => {
    if (!pendingSuggestion) return;
    recommendSeqRef.current += 1;
    setRecommending(false);
    clearFieldError('team');
    applyRecommendedResult(pendingSuggestion, cleanGoal, currentRecommendKey);
  };

  // 提交表单：严格校验并生成未执行方案；criteria 赋合理默认值保持旧 contract 兼容
  const handleSubmit = async (event?: FormEvent) => {
    if (event) event.preventDefault();
    if (busy || !online || submitting || isAutoSyncing) return;

    const nextErrors: Partial<Record<FieldErrorKey, string>> = {};

    const finalWorkspace = isDemo
      ? (data.defaultWorkspace || workspace).trim()
      : workspace.trim();
    if (!isDemo && !finalWorkspace) {
      nextErrors.workspace = '请填写本机项目位置路径';
    }

    if (!cleanGoal) {
      nextErrors.goal = '请先用自然语言说明要做什么';
    }

    let finalAllow: string[] = [];
    if (mode === 'edit') {
      let workingAllow = [...allow];
      if (pathInput.trim()) {
        const committed = commitAllowPaths(pathInput, workingAllow);
        if (committed.addedCount > 0) {
          workingAllow = committed.nextAllow;
          setAllow(workingAllow);
        }
        if (committed.rejectedLines.length > 0) {
          setPathInput(committed.rejectedLines[0] ?? '');
          const errText =
            committed.rejectedLines.length > 1
              ? `共 ${committed.rejectedLines.length} 条路径无效，首条 ${committed.firstError}`
              : committed.firstError;
          setPathError(errText);
          nextErrors.allow = errText;
        } else {
          setPathInput('');
          setPathError('');
        }
      }

      if (!nextErrors.allow) {
        const checkedAllow: string[] = [];
        const dedupe = new Set<string>();
        for (const item of workingAllow) {
          const check = validateAllowPath(item);
          if (!check.ok) {
            nextErrors.allow = `白名单路径「${item}」无效：${check.error ?? '格式不合法'}`;
            break;
          }
          if (!dedupe.has(check.normalized)) {
            dedupe.add(check.normalized);
            checkedAllow.push(check.normalized);
          }
        }
        if (!nextErrors.allow && checkedAllow.length === 0) {
          nextErrors.allow = '受控编辑模式至少需要添加 1 个可编辑的具体文件相对路径';
        }
        finalAllow = checkedAllow;
      }
    }

    if (activeMembers.length === 0 || !activeController) {
      nextErrors.team =
        usableAgents.length === 0
          ? '当前没有可用成员，请先前往偏好设置启用并检查环境'
          : '请至少选择 1 位可用成员作为首脑';
    }

    setFieldErrors(nextErrors);
    const errorOrder: readonly FieldErrorKey[] = ['goal', 'team', 'allow', 'workspace'];
    const firstInvalidTarget = errorOrder.find((key) => Boolean(nextErrors[key])) ?? null;
    if (firstInvalidTarget) {
      if (firstInvalidTarget === 'goal') goalInputRef.current?.focus();
      else if (firstInvalidTarget === 'workspace') workspaceInputRef.current?.focus();
      else if (firstInvalidTarget === 'allow') pathInputRef.current?.focus();
      else {
        teamSectionRef.current?.scrollIntoView({
          behavior: data.prefs.reduceMotion ? 'auto' : 'smooth',
          block: 'nearest',
        });
      }
      return;
    }

    if (!activeController) return;

    const payload: Draft = {
      title: deriveTitle(title, cleanGoal),
      goal: cleanGoal,
      criteria: DEFAULT_CRITERIA,
      workspace: finalWorkspace,
      mode: flow === 'leader_plan' ? 'read-only' : mode,
      allow: flow === 'leader_plan' ? [] : mode === 'edit' ? finalAllow : [],
      controller: activeController,
      members: activeMembers.map((member) => ({
        id: member.id,
        role: resolveRoleText(member.roleOption, member.customRole),
        model: member.model,
        effort: member.effort,
      })),
      flow,
      ...(flow === 'leader_plan' ? { leaderMode } : {}),
      ...(analyst && usableIdSet.has(analyst) ? { analyst } : {}),
    };

    setSubmitting(true);
    try {
      await submitDraft(payload);
    } catch {
      // 异步失败时 app.tsx 统一提示，表单内容原样保留
    } finally {
      setSubmitting(false);
    }
  };

  const submitDisabled =
    busy ||
    !online ||
    submitting ||
    !cleanGoal ||
    isAutoSyncing ||
    activeMembers.length === 0 ||
    !activeController;

  const submitLabel = compact
    ? submitting
      ? '正在发送…'
      : '送到浏览器确认'
    : submitting
      ? '正在生成方案…'
      : isAutoSyncing
        ? '正在本地匹配…'
        : '生成方案';

  const suggestionSummary = useMemo(() => {
    if (!pendingSuggestion || pendingSuggestion.goal !== cleanGoal) return '';
    return pendingSuggestion.members
      .map((m) => (m.id === pendingSuggestion.controller ? `${names[m.id]}（首脑）` : names[m.id]))
      .join(' + ');
  }, [pendingSuggestion, cleanGoal]);

  const capMap = useMemo(() => {
    const map = new Map<Id, CapabilityInfo>();
    for (const item of capabilities?.members ?? []) {
      map.set(item.member, item);
    }
    return map;
  }, [capabilities]);

  const leaderCapCheck = useMemo(() => {
    if (flow !== 'leader_plan') return { ok: true, reasons: [] as string[] };
    if (isDemo) return { ok: true, reasons: [] as string[] };
    if (!activeController) return { ok: false, reasons: ['请先选择首脑成员。'] };
    if (capMap.size === 0) return { ok: true, reasons: [] as string[] };
    const leaderCap = capMap.get(activeController);
    const reasons: string[] = [];
    if (!leaderCap || !leaderCap.leaderApprovalModes.includes(leaderMode)) {
      reasons.push(`当前首脑 ${names[activeController]} 尚未接入该审批档位。`);
    }
    if ((leaderMode === 'request' || leaderMode === 'assist') && !leaderCap?.approvalRelay) {
      reasons.push(`当前首脑 ${names[activeController]} 尚未接入实时审批转交通道。`);
    }
    for (const m of activeMembers) {
      if (m.id === activeController) continue;
      if (!capMap.get(m.id)?.workerFullAccess) {
        reasons.push(`子成员 ${names[m.id]} 尚未接入完全权限（可在演练库体验，或仅由 Codex 单兵首脑试用）。`);
      }
    }
    return { ok: reasons.length === 0, reasons };
  }, [flow, isDemo, activeController, leaderMode, activeMembers, capMap]);

  const leaderModeLabel =
    leaderMode === 'request'
      ? '逐项请求'
      : leaderMode === 'assist'
        ? '辅助确认'
        : '完全授权';

  const errorEntries = Object.values(fieldErrors).filter((msg): msg is string => Boolean(msg));

  // 固定高度单行底部槽：精简状态提示与参与汇总（原地切换，绝不推跳容器高度）
  const renderTeamFooter = () => {
    if (recommendError) {
      return (
        <div className="qbc-team-footer qbc-team-footer--danger" role="alert">
          <AlertTriangle size={13} aria-hidden="true" />
          <span className="qbc-team-footer-text" title={recommendError}>
            {recommendError}
          </span>
        </div>
      );
    }
    if (fieldErrors.team) {
      return (
        <div className="qbc-team-footer qbc-team-footer--danger" role="alert">
          <AlertTriangle size={13} aria-hidden="true" />
          <span className="qbc-team-footer-text">{fieldErrors.team}</span>
        </div>
      );
    }
    if (conflictMembers.length > 0) {
      return (
        <div className="qbc-team-footer qbc-team-footer--warn" role="status">
          <AlertTriangle size={13} aria-hidden="true" />
          <span className="qbc-team-footer-text">
            描述排除了 {conflictMembers.map((m) => names[m.id]).join('、')}，当前手调仍保留
          </span>
        </div>
      );
    }
    if (hasExplicitTeam && suggestionSummary) {
      return (
        <div className="qbc-team-footer qbc-team-footer--info" role="status">
          <Sparkles size={13} aria-hidden="true" />
          <span className="qbc-team-footer-text" title={`本地匹配建议：${suggestionSummary}`}>
            本地建议：{suggestionSummary}
          </span>
          <button
            type="button"
            className="qbc-inline-action"
            onClick={handleApplySuggestion}
          >
            应用
          </button>
        </div>
      );
    }
    if (excludedDraftMembers.length > 0) {
      return (
        <div className="qbc-team-footer qbc-team-footer--muted" role="status">
          <Info size={13} aria-hidden="true" />
          <span className="qbc-team-footer-text">
            {excludedDraftMembers.map((id) => names[id]).join('、')} 不可用，已排除
          </span>
          <button
            type="button"
            className="qbc-inline-action"
            onClick={() => navigate('preferences')}
          >
            去设置
          </button>
        </div>
      );
    }
    if (isAutoSyncing) {
      return (
        <div className="qbc-team-footer qbc-team-footer--info" role="status">
          <RefreshCw size={13} className="qbc-spin" aria-hidden="true" />
          <span className="qbc-team-footer-text">本地关键词匹配中（不调用模型）…</span>
        </div>
      );
    }
    if (activeMembers.length > 0) {
      const membersText = activeMembers
        .map((m) => (m.id === activeController ? `${names[m.id]}(首脑)` : names[m.id]))
        .join('、');
      const roleTag =
        teamConfigSummary.customRoleCount > 0
          ? `分工已改 ${teamConfigSummary.customRoleCount}`
          : '分工自动';
      const modelTag =
        teamConfigSummary.customModelCount > 0
          ? `档位已调 ${teamConfigSummary.customModelCount}`
          : '默认档位';
      const matchHint = teamMode === 'auto' && cleanGoal ? ' · 本地匹配' : '';
      const summaryLine = `参与：${membersText} · ${roleTag} · ${modelTag}${matchHint}`;
      const summaryTitle =
        teamMode === 'auto' && cleanGoal && recommendReason
          ? `${recommendReason}（未调用模型预判）`
          : summaryLine;

      return (
        <div className="qbc-team-footer qbc-team-footer--muted">
          <Users size={13} aria-hidden="true" />
          <span className="qbc-team-footer-text" title={summaryTitle}>
            {summaryLine}
          </span>
        </div>
      );
    }
    return (
      <div className="qbc-team-footer qbc-team-footer--muted">
        <Info size={13} aria-hidden="true" />
        <span className="qbc-team-footer-text">
          点选卡片设为首脑，或输入描述后自动本地匹配（不调用模型）
        </span>
      </div>
    );
  };

  // 复用右侧方案概览与移动端抽屉内容（去掉重复演练标记与重复任务标题）
  const renderPreviewContent = (inDrawer: boolean) => (
    <div className={inDrawer ? 'qbc-preview-body qbc-preview-body-drawer' : 'qbc-preview-body'}>
      {!inDrawer && (
        <div className="qbc-preview-head">
          <h2 className="qbc-section-title">方案概览</h2>
        </div>
      )}

      {/* 协作拓扑简图 */}
      <div className="qbc-flow-box" aria-label="协作执行顺序">
        <div className="qbc-flow-label">执行顺序</div>
        {activeMembers.length === 0 ? (
          <div className="qbc-flow-empty">
            <Info size={13} aria-hidden="true" />
            <span>
              {!cleanGoal && !hasExplicitTeam
                ? '输入描述后匹配，或点选首脑成员'
                : isAutoSyncing
                  ? '正在本地匹配…'
                  : '请至少选择 1 位可用成员'}
            </span>
          </div>
        ) : parallelWorkers.length > 0 && controllerMember ? (
          <div className="qbc-flow-steps">
            <div className="qbc-flow-stage">
              <div className="qbc-flow-stage-head">
                <span className="qbc-stage-badge">1. 并行分析</span>
                <span className="qbc-stage-note">{parallelWorkers.length} 位 · 只读</span>
              </div>
              <div className="qbc-chip-row">
                {parallelWorkers.map((member) => (
                  <span key={member.id} className={`qbc-agent-chip qbc-agent-${member.id}`}>
                    <span>{names[member.id]}</span>
                    {member.role !== AUTO_ROLE && (
                      <span className="qbc-chip-role">· {member.role}</span>
                    )}
                  </span>
                ))}
              </div>
            </div>
            <div className="qbc-flow-connector" aria-hidden="true">
              <span className="qbc-flow-connector-line" />
              <span className="qbc-flow-connector-text">上游确认后交由首脑整合</span>
            </div>
            <div className="qbc-flow-stage qbc-flow-stage-controller">
              <div className="qbc-flow-stage-head">
                <span className="qbc-stage-badge qbc-stage-badge-primary">2. 首脑整合</span>
                <span className="qbc-stage-note">
                  {mode === 'edit' ? `白名单 ${allow.length} 文件` : '只读输出'}
                </span>
              </div>
              <div className="qbc-chip-row">
                <span className={`qbc-agent-chip qbc-agent-${controllerMember.id}`}>
                  <Crown size={11} aria-hidden="true" />
                  <span>{names[controllerMember.id]}</span>
                </span>
                <span className="qbc-stage-model-text">
                  {controllerMember.family || controllerMember.model}
                  {controllerMember.effort ? ` · ${effortLabel(controllerMember.effort)}` : ''}
                </span>
              </div>
            </div>
          </div>
        ) : controllerMember ? (
          <div className="qbc-flow-steps">
            <div className="qbc-flow-stage qbc-flow-stage-controller">
              <div className="qbc-flow-stage-head">
                <span className="qbc-stage-badge qbc-stage-badge-primary">首脑独立执行</span>
                <span className="qbc-stage-note">
                  {mode === 'edit' ? `白名单 ${allow.length} 文件` : '只读输出'}
                </span>
              </div>
              <div className="qbc-chip-row">
                <span className={`qbc-agent-chip qbc-agent-${controllerMember.id}`}>
                  <Crown size={11} aria-hidden="true" />
                  <span>{names[controllerMember.id]}</span>
                </span>
                <span className="qbc-stage-model-text">
                  {controllerMember.family || controllerMember.model}
                  {controllerMember.effort ? ` · ${effortLabel(controllerMember.effort)}` : ''}
                </span>
              </div>
            </div>
          </div>
        ) : null}
      </div>

      {/* 精简事实摘要（调用来源收进悬停提示，去掉验收条件行） */}
      <dl className="qbc-meta-list">
        <div className="qbc-meta-row">
          <dt>成员与首脑</dt>
          <dd title={`调用来源：${callSources}`}>
            {activeMembers.length} 位
            {controllerMember ? ` · ${names[controllerMember.id]} 首脑` : ''}
          </dd>
        </div>
        <div className="qbc-meta-row">
          <dt>需求解析</dt>
          <dd>
            {analyst && usableIdSet.has(analyst)
              ? `${names[analyst]}（前置翻译补充）`
              : '跳过（直接交首脑）'}
          </dd>
        </div>
        <div className="qbc-meta-row">
          <dt>分工设定</dt>
          <dd>
            {activeMembers.length === 0
              ? '—'
              : teamConfigSummary.customRoleCount > 0
                ? `已指定 ${teamConfigSummary.customRoleCount} 项`
                : '自动安排（未预判）'}
          </dd>
        </div>
        <div className="qbc-meta-row">
          <dt>生效权限</dt>
          <dd>
            {flow === 'leader_plan'
              ? `首脑规划 · ${leaderModeLabel}（只读）`
              : mode === 'edit'
                ? `仅首脑白名单（${allow.length} 文件）`
                : '只读（不改文件）'}
          </dd>
        </div>
        <div className="qbc-meta-row">
          <dt>调用费用</dt>
          <dd>
            <span className="qbc-cost-tag">{isDemo ? '不产生费用' : '费用未知'}</span>
          </dd>
        </div>
      </dl>

      {!inDrawer && (
        <div className="qbc-preview-footer">
          {/* 固定高度提示槽，避免校验错误或离线状态弹出时顶动按钮 */}
          <div className="qbc-footer-alert-slot">
            {errorEntries.length > 0 ? (
              <div className="qbc-error-summary" role="alert">
                <AlertTriangle size={13} aria-hidden="true" />
                <span>{errorEntries[0]}</span>
              </div>
            ) : !online ? (
              <div className="qbc-offline-note" role="status">
                <WifiOff size={13} aria-hidden="true" />
                <span>服务当前离线，恢复连接后可提交</span>
              </div>
            ) : conflictMembers.length > 0 ? (
              <div className="qbc-warn-summary" role="status">
                <AlertTriangle size={13} aria-hidden="true" />
                <span>
                  名单含描述排除成员：{conflictMembers.map((m) => names[m.id]).join('、')}
                </span>
              </div>
            ) : (
              <div className="qbc-ready-note">
                <Check size={13} aria-hidden="true" />
                <span>
                  {submitDisabled
                    ? '填写任务描述并选定首脑后即可生成方案'
                    : '方案就绪，提交后进入确认页'}
                </span>
              </div>
            )}
          </div>

          <button
            type="button"
            className="qbc-primary-btn qbc-submit-btn"
            disabled={submitDisabled}
            onClick={() => {
              void handleSubmit();
            }}
          >
            {submitting ? (
              <RefreshCw size={15} className="qbc-spin" aria-hidden="true" />
            ) : compact ? (
              <ExternalLink size={15} aria-hidden="true" />
            ) : (
              <ArrowRight size={15} aria-hidden="true" />
            )}
            <span>{submitLabel}</span>
          </button>

          <p className="qbc-submit-hint">
            {compact
              ? '草稿仅送往浏览器确认，侧栏不会发起模型调用。'
              : isDemo
                ? '离线模拟运行，下一步确认即可体验完整流程。'
                : '仅保存待确认方案，不会立即执行；需在下一步点击「确认并开始」。'}
          </p>
        </div>
      )}
    </div>
  );

  return (
    <div
      className="qbc-root"
      data-compact={compact ? 'true' : undefined}
      data-dark={dark ? 'true' : undefined}
      data-library={data.library}
      data-reduce-motion={data.prefs.reduceMotion ? 'true' : undefined}
    >
      <div className="qbc-inner">
        {/* 顶部轻量导航行 */}
        <header className="qbc-header">
          <div className="qbc-header-left">
            <button
              type="button"
              className="qbc-back-btn"
              onClick={() => navigate('home')}
            >
              <ArrowLeft size={14} aria-hidden="true" />
              <span>工作台</span>
            </button>
            <span className="qbc-header-sep" aria-hidden="true" />
            <h1 className="qbc-page-title">新建任务</h1>
          </div>

          <div className="qbc-header-right">
            {!online && (
              <span className="qbc-status-chip qbc-chip-error" role="status">
                <WifiOff size={12} aria-hidden="true" />
                <span>服务离线</span>
              </span>
            )}
            <span
              className={isDemo ? 'qbc-lib-pill qbc-lib-demo' : 'qbc-lib-pill qbc-lib-live'}
              title={
                isDemo
                  ? '当前处于演练库，不会调用真实模型或改动本地代码'
                  : '当前处于本机库，生成方案并二次确认后才会执行'
              }
            >
              {isDemo ? (
                <>
                  <FlaskConical size={12} aria-hidden="true" />
                  <span>演练 · 不调用模型</span>
                </>
              ) : (
                <>
                  <span className="qbc-live-dot" aria-hidden="true" />
                  <span>本机</span>
                </>
              )}
            </span>
          </div>
        </header>

        {/* 主体两列布局：左核心表单面 + 右固定方案概览 */}
        <div className="qbc-layout">
          <form
            className="qbc-form-sheet"
            onSubmit={(e) => {
              void handleSubmit(e);
            }}
            noValidate
          >
            {/* 1. 自然语言任务描述（核心主体） */}
            <section className="qbc-section qbc-section-hero" aria-labelledby={`${baseId}-sec-goal`}>
              <div className="qbc-section-head">
                <label id={`${baseId}-sec-goal`} htmlFor={goalFieldId} className="qbc-field-label">
                  <span>要做什么</span>
                  <span className="qbc-required" aria-hidden="true">*</span>
                </label>
                <span className="qbc-field-sub">直接用自然语言描述目标、范围或限制</span>
              </div>

              <textarea
                ref={goalInputRef}
                id={goalFieldId}
                className={
                  fieldErrors.goal
                    ? 'qbc-textarea qbc-textarea-goal qbc-input-error'
                    : 'qbc-textarea qbc-textarea-goal'
                }
                rows={3}
                value={goal}
                aria-invalid={Boolean(fieldErrors.goal)}
                placeholder="例如：排查导出模块在空数据时报错的原因，核对边界条件并给出可验证的修复方案…"
                onChange={(e) => {
                  setGoal(e.target.value);
                  clearFieldError('goal');
                }}
              />

              <div className="qbc-title-row">
                <label htmlFor={titleFieldId} className="qbc-inline-label">
                  任务标题
                </label>
                <input
                  id={titleFieldId}
                  type="text"
                  className="qbc-input qbc-input-compact"
                  value={title}
                  maxLength={80}
                  placeholder={
                    autoTitlePreview
                      ? `留空自动采用：${autoTitlePreview}`
                      : '可选 · 留空将自动从描述首行生成摘要'
                  }
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>

              <p
                className={`qbc-field-error-slot ${fieldErrors.goal ? 'qbc-field-error-visible' : ''}`}
                role={fieldErrors.goal ? 'alert' : undefined}
              >
                {fieldErrors.goal || '\u00A0'}
              </p>
            </section>

            {/* 2. 唯一首脑（单选）与按需展开的参与成员/分工/模型/强度配置 */}
            <section
              ref={teamSectionRef}
              className="qbc-section"
              aria-labelledby={`${baseId}-sec-team`}
            >
              <div className="qbc-team-head">
                <div className="qbc-label-with-count">
                  <span id={`${baseId}-sec-team`} className="qbc-field-label">
                    <Crown size={14} className="qbc-label-icon" aria-hidden="true" />
                    <span>首脑</span>
                  </span>
                  <span className="qbc-count-pill">
                    唯一主控 · 参与 {activeMembers.length}/{usableAgents.length}
                  </span>
                </div>

                <div className="qbc-team-actions">
                  <button
                    type="button"
                    className="qbc-ghost-btn"
                    disabled={busy || recommending || !cleanGoal}
                    onClick={() => {
                      void handleRunRecommend();
                    }}
                    title={
                      cleanGoal
                        ? '按任务描述做本地关键词匹配（不调用模型）'
                        : '先输入任务描述后再匹配'
                    }
                  >
                    <RefreshCw
                      size={13}
                      className={recommending ? 'qbc-spin' : undefined}
                      aria-hidden="true"
                    />
                    <span>{recommending ? '匹配中…' : '按描述匹配'}</span>
                  </button>

                  <button
                    type="button"
                    className={`qbc-expand-toggle ${teamExpanded ? 'qbc-expand-toggle--open' : ''}`}
                    aria-expanded={teamExpanded}
                    onClick={() => setTeamExpanded((prev) => !prev)}
                  >
                    <SlidersHorizontal size={13} aria-hidden="true" />
                    <span>{teamExpanded ? '收起成员与模型' : '成员 · 分工 · 模型'}</span>
                    {teamExpanded ? (
                      <ChevronUp size={14} aria-hidden="true" />
                    ) : (
                      <ChevronDown size={14} aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>

              {/* 固定尺寸首脑卡片：切换只改变边框色与固定槽位图标，容器高度零变化 */}
              <div className="qbc-lead-grid" role="radiogroup" aria-label="选择首脑成员">
                {orderedAgents.map((agent) => {
                  const usable = isUsableAgent(agent);
                  const isLead = usable && activeController === agent.id;
                  const isMember = usable && activeSelectedIds.includes(agent.id);
                  const statusMeta = getAgentStatusMeta(agent);
                  const resolved = resolvedByAgent.get(agent.id);

                  return (
                    <button
                      key={agent.id}
                      type="button"
                      role="radio"
                      aria-checked={isLead}
                      disabled={!usable}
                      title={
                        usable
                          ? isLead
                            ? `${names[agent.id]} 当前为首脑（${resolved?.family || agent.model} · ${effortLabel(resolved?.effort || agent.effort)}）`
                            : `将 ${names[agent.id]} 设为首脑`
                          : `${names[agent.id]} ${statusMeta.label}：${statusMeta.detail}`
                      }
                      className={[
                        'qbc-lead-pill',
                        `qbc-lead-pill--${agent.id}`,
                        isLead ? 'qbc-lead-pill--lead' : '',
                        isMember && !isLead ? 'qbc-lead-pill--joined' : '',
                        !usable ? 'qbc-lead-pill--disabled' : '',
                      ]
                        .filter(Boolean)
                        .join(' ')}
                      onClick={() => handleSelectController(agent.id)}
                    >
                      <span className="qbc-lead-pill-top">
                        <span className="qbc-lead-title-group">
                          <span className="qbc-lead-dot" aria-hidden="true" />
                          <span className="qbc-lead-name">{names[agent.id]}</span>
                        </span>
                        <span className="qbc-lead-icon" aria-hidden="true">
                          {!usable ? (
                            statusMeta.kind === 'warn' ? (
                              <Lock size={12} />
                            ) : (
                              <Ban size={12} />
                            )
                          ) : isLead ? (
                            <Crown size={13} />
                          ) : isMember ? (
                            <Check size={13} />
                          ) : null}
                        </span>
                      </span>
                      <span className="qbc-lead-meta">
                        {!usable ? statusMeta.label : isLead ? '当前首脑' : isMember ? '参与协作' : '设为首脑'}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* 单一固定高度底部槽：合并状态提示与简洁参与汇总 */}
              {renderTeamFooter()}

              {/* 前置需求解析成员选择（先翻译补充需求，再交首脑评估推荐模型与分工） */}
              <div className="qbc-analyst-bar">
                <label htmlFor={`${baseId}-analyst`} className="qbc-analyst-label">
                  <Sparkles size={13} aria-hidden="true" />
                  <span>需求解析智能体</span>
                </label>
                <select
                  id={`${baseId}-analyst`}
                  className="qbc-select qbc-analyst-select"
                  value={analyst && usableIdSet.has(analyst) ? analyst : ''}
                  aria-label="选择需求解析智能体"
                  onChange={(e) => setAnalyst((e.target.value as Id | '') || '')}
                >
                  <option value="">不启用（直接交首脑）</option>
                  {usableAgents.map((a) => (
                    <option key={a.id} value={a.id}>
                      {names[a.id]}
                      {a.id === 'gemini' ? '（推荐 · 翻译与补充需求）' : ''}
                    </option>
                  ))}
                </select>
                <span className="qbc-analyst-hint">
                  生成方案后在确认页一键运行：翻译补充需求 → 首脑推荐模型与分工
                </span>
              </div>

              {/* 按需展开的完整参与成员、分工、模型、强度面板（首脑置顶锁定，其余成员自由勾选） */}
              {teamExpanded && (
                <div className="qbc-team-drawer">
                  <div className="qbc-team-drawer-note">
                    <span>
                      首脑默认参与且置顶（切换首脑请点上方卡片）；可勾选其他协作参与成员，并调整分工、模型与思考强度。
                    </span>
                  </div>

                  {orderedAgents.length === 0 ? (
                    <div className="qbc-team-empty">
                      <span>暂未获取到成员列表</span>
                      <button
                        type="button"
                        className="qbc-link-btn"
                        onClick={() => navigate('preferences')}
                      >
                        <Settings size={13} aria-hidden="true" />
                        <span>前往设置</span>
                      </button>
                    </div>
                  ) : (
                    <div className="qbc-member-table">
                      <div className="qbc-member-table-head" aria-hidden="true">
                        <span>参与成员</span>
                        <span>分工</span>
                        <span>模型</span>
                        <span>思考强度</span>
                      </div>

                      <ul className="qbc-member-list" aria-label="参与成员分工与档位列表">
                        {[...orderedAgents]
                          .sort((a, b) =>
                            a.id === activeController ? -1 : b.id === activeController ? 1 : 0
                          )
                          .map((agent) => {
                          const usable = isUsableAgent(agent);
                          const isController = usable && activeController === agent.id;
                          const checked = usable && (isController || activeSelectedIds.includes(agent.id));
                          const resolved = resolvedByAgent.get(agent.id);
                          const statusMeta = getAgentStatusMeta(agent);
                          const agentFamilies = families(agent);
                          const currentFamily =
                            resolved?.family || modelFamily(agent, agent.model);
                          const currentEffort = resolved?.effort ?? agent.effort;
                          const validLevels = levels(agent, currentFamily);
                          const roleOption = resolved?.roleOption ?? AUTO_ROLE;
                          const customRole = resolved?.customRole ?? '';

                          return (
                            <li
                              key={agent.id}
                              className={[
                                'qbc-member-item',
                                `qbc-member-bar-${agent.id}`,
                                checked ? 'qbc-member-selected' : '',
                                isController ? 'qbc-member-is-lead' : '',
                                !usable ? 'qbc-member-unavailable' : '',
                              ]
                                .filter(Boolean)
                                .join(' ')}
                            >
                              {/* 列 1：勾选与成员标识（首脑锁定参与并标皇冠） */}
                              <div className="qbc-member-cell qbc-member-lead">
                                <label
                                  className={
                                    isController
                                      ? 'qbc-check-wrap qbc-check-locked'
                                      : 'qbc-check-wrap'
                                  }
                                  title={
                                    isController
                                      ? '首脑默认参与；如需更换首脑请点击上方首脑卡片'
                                      : undefined
                                  }
                                >
                                  <input
                                    type="checkbox"
                                    className="qbc-check-input"
                                    checked={checked}
                                    disabled={!usable || isController}
                                    aria-label={
                                      isController
                                        ? `${names[agent.id]}（当前首脑，默认参与）`
                                        : `选择参与成员 ${names[agent.id]}`
                                    }
                                    onChange={() => handleToggleMember(agent.id)}
                                  />
                                  <span className="qbc-check-box" aria-hidden="true">
                                    {checked && <Check size={12} strokeWidth={2.8} />}
                                  </span>
                                </label>

                                <span className={`qbc-agent-chip qbc-agent-${agent.id}`}>
                                  {isController && <Crown size={11} aria-hidden="true" />}
                                  <span>{names[agent.id]}</span>
                                </span>

                                {isController && (
                                  <span className="qbc-lead-mini-tag">首脑</span>
                                )}

                                {checked && goalExcludedSet.has(agent.id) && (
                                  <span
                                    className="qbc-conflict-dot"
                                    title="任务描述包含排除此成员的表述，当前由你手动保留"
                                  >
                                    <AlertTriangle size={12} aria-hidden="true" />
                                  </span>
                                )}
                              </div>

                              {usable ? (
                                <>
                                  {/* 列 2：日常语言分工下拉 / 原地自定义输入框（固定 32px 高度不跳动） */}
                                  <div className="qbc-member-cell qbc-cell-role">
                                    <span className="qbc-cell-mobile-label">分工</span>
                                    {roleOption === CUSTOM_ROLE_OPTION ? (
                                      <div className="qbc-custom-role-wrap">
                                        <input
                                          id={`${baseId}-role-${agent.id}`}
                                          type="text"
                                          className="qbc-input qbc-input-compact"
                                          value={customRole}
                                          maxLength={512}
                                          aria-label={`${names[agent.id]} 自定义分工`}
                                          placeholder="输入分工（留空自动安排）"
                                          onChange={(e) =>
                                            handleCustomRoleChange(agent, e.target.value)
                                          }
                                          onKeyDown={(e) => {
                                            if (e.key === 'Escape') {
                                              e.preventDefault();
                                              handleRoleOptionChange(agent, AUTO_ROLE);
                                            }
                                          }}
                                        />
                                        <button
                                          type="button"
                                          className="qbc-role-reset-btn"
                                          title="返回常用分工下拉（Esc）"
                                          aria-label={`将 ${names[agent.id]} 分工切回预设下拉`}
                                          onClick={() =>
                                            handleRoleOptionChange(agent, AUTO_ROLE)
                                          }
                                        >
                                          <RotateCcw size={12} aria-hidden="true" />
                                        </button>
                                      </div>
                                    ) : (
                                      <select
                                        id={`${baseId}-role-${agent.id}`}
                                        className="qbc-select"
                                        value={roleOption}
                                        aria-label={`${names[agent.id]} 分工`}
                                        onChange={(e) =>
                                          handleRoleOptionChange(
                                            agent,
                                            e.target.value as RoleOption
                                          )
                                        }
                                      >
                                        {ROLE_DROPDOWN_OPTIONS.map((opt) => (
                                          <option key={opt} value={opt}>
                                            {opt}
                                          </option>
                                        ))}
                                      </select>
                                    )}
                                  </div>

                                  {/* 列 3：实际模型下拉（保留全部本机可选族） */}
                                  <div className="qbc-member-cell qbc-cell-model">
                                    <span className="qbc-cell-mobile-label">模型</span>
                                    <select
                                      id={`${baseId}-model-${agent.id}`}
                                      className="qbc-select"
                                      value={currentFamily}
                                      disabled={agentFamilies.length === 0}
                                      aria-label={`${names[agent.id]} 模型`}
                                      title={`完整模型 ID：${resolved?.model || agent.model}`}
                                      onChange={(e) =>
                                        handleFamilyChange(agent, e.target.value)
                                      }
                                    >
                                      {agentFamilies.length > 0 ? (
                                        agentFamilies.map((fam) => (
                                          <option key={fam} value={fam}>
                                            {fam}
                                          </option>
                                        ))
                                      ) : (
                                        <option value={currentFamily}>
                                          {currentFamily || '默认模型'}
                                        </option>
                                      )}
                                    </select>
                                  </div>

                                  {/* 列 4：实际思考强度下拉（保留全部有效档位） */}
                                  <div className="qbc-member-cell qbc-cell-effort">
                                    <span className="qbc-cell-mobile-label">强度</span>
                                    <select
                                      id={`${baseId}-effort-${agent.id}`}
                                      className="qbc-select"
                                      value={currentEffort}
                                      disabled={validLevels.length === 0}
                                      aria-label={`${names[agent.id]} 思考强度`}
                                      onChange={(e) =>
                                        handleEffortChange(agent, e.target.value)
                                      }
                                    >
                                      {validLevels.length > 0 ? (
                                        validLevels.map((lv) => (
                                          <option key={lv} value={lv}>
                                            {effortLabel(lv)}
                                          </option>
                                        ))
                                      ) : (
                                        <option value={currentEffort}>
                                          {currentEffort ? effortLabel(currentEffort) : '默认'}
                                        </option>
                                      )}
                                    </select>
                                  </div>
                                </>
                              ) : (
                                <>
                                  <div className="qbc-member-cell qbc-unavail-span">
                                    <span
                                      className={`qbc-status-chip qbc-chip-${statusMeta.kind}`}
                                    >
                                      {statusMeta.kind === 'disabled' ? (
                                        <Ban size={12} aria-hidden="true" />
                                      ) : statusMeta.kind === 'warn' ? (
                                        <Lock size={12} aria-hidden="true" />
                                      ) : (
                                        <Info size={12} aria-hidden="true" />
                                      )}
                                      <span>{statusMeta.label}</span>
                                    </span>
                                    <span
                                      className="qbc-unavail-reason"
                                      title={statusMeta.detail}
                                    >
                                      {statusMeta.detail}
                                    </span>
                                    <button
                                      type="button"
                                      className="qbc-link-btn"
                                      onClick={() => navigate('preferences')}
                                    >
                                      <Settings size={12} aria-hidden="true" />
                                      <span>设置</span>
                                    </button>
                                  </div>
                                </>
                              )}
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </section>

            {/* 3. 协作方式与首脑三档审批（接入 /api/capabilities 能力协商） */}
            <section className="qbc-section" aria-labelledby={`${baseId}-sec-mode`}>
              <div className="qbc-section-head">
                <span id={`${baseId}-sec-mode`} className="qbc-field-label">
                  <span>{flow === 'leader_plan' ? '首脑三档审批' : '协作与权限'}</span>
                </span>
                <div className="qbc-flow-switch" role="group" aria-label="切换协作方式">
                  <button
                    type="button"
                    className={
                      flow === 'legacy'
                        ? 'qbc-flow-btn qbc-flow-btn--active'
                        : 'qbc-flow-btn'
                    }
                    aria-pressed={flow === 'legacy'}
                    onClick={() => {
                      setFlow('legacy');
                      clearFieldError('allow');
                    }}
                  >
                    常规协同
                  </button>
                  <button
                    type="button"
                    className={
                      flow === 'leader_plan'
                        ? 'qbc-flow-btn qbc-flow-btn--active'
                        : 'qbc-flow-btn'
                    }
                    aria-pressed={flow === 'leader_plan'}
                    onClick={() => {
                      setFlow('leader_plan');
                      setMode('read-only');
                      setPathError('');
                      clearFieldError('allow');
                    }}
                  >
                    首脑规划
                  </button>
                </div>
              </div>

              {flow === 'leader_plan' ? (
                <>
                  <div
                    className="qbc-tier-grid"
                    role="radiogroup"
                    aria-label="首脑审批档位"
                  >
                    <button
                      type="button"
                      role="radio"
                      aria-checked={leaderMode === 'request'}
                      className={
                        leaderMode === 'request'
                          ? 'qbc-tier-card qbc-tier-card--active'
                          : 'qbc-tier-card'
                      }
                      onClick={() => setLeaderMode('request')}
                    >
                      <div className="qbc-tier-head">
                        <span className="qbc-tier-title">
                          <Lock size={14} aria-hidden="true" />
                          <span>逐项请求</span>
                        </span>
                        <span className="qbc-tier-tag qbc-tier-tag--live">推荐</span>
                      </div>
                      <span className="qbc-tier-desc">操作前推送实时审批卡片，人工批准后执行</span>
                    </button>

                    <button
                      type="button"
                      role="radio"
                      aria-checked={leaderMode === 'assist'}
                      className={
                        leaderMode === 'assist'
                          ? 'qbc-tier-card qbc-tier-card--active'
                          : 'qbc-tier-card'
                      }
                      onClick={() => setLeaderMode('assist')}
                    >
                      <div className="qbc-tier-head">
                        <span className="qbc-tier-title">
                          <SlidersHorizontal size={14} aria-hidden="true" />
                          <span>辅助确认</span>
                        </span>
                        <span className="qbc-tier-tag">工作区</span>
                      </div>
                      <span className="qbc-tier-desc">工作区范围内协同，关键动作经实时审批确认</span>
                    </button>

                    <button
                      type="button"
                      role="radio"
                      aria-checked={leaderMode === 'full'}
                      className={
                        leaderMode === 'full'
                          ? 'qbc-tier-card qbc-tier-card--active'
                          : 'qbc-tier-card'
                      }
                      onClick={() => setLeaderMode('full')}
                    >
                      <div className="qbc-tier-head">
                        <span className="qbc-tier-title">
                          <Sparkles size={14} aria-hidden="true" />
                          <span>完全授权</span>
                        </span>
                        <span className="qbc-tier-tag">免弹窗</span>
                      </div>
                      <span className="qbc-tier-desc">不逐项弹窗确认；本机模式须全部成员通过核验</span>
                    </button>
                  </div>

                  <div className="qbc-perm-detail">
                    {isDemo ? (
                      <div className="qbc-perm-ok-bar">
                        <FlaskConical size={13} aria-hidden="true" />
                        <span>
                          {leaderMode === 'full'
                            ? '演练模式已就绪：完全授权将自动模拟首脑规划与验收流程，不调用真实模型。'
                            : '演练模式已就绪：进入任务详情页后将弹出实时审批卡片，可点击批准执行 / 拒绝 / 取消本次体验完整交互（不调用真实模型）。'}
                        </span>
                      </div>
                    ) : leaderCapCheck.ok ? (
                      <div className="qbc-perm-ok-bar">
                        <Check size={13} aria-hidden="true" />
                        <span>
                          当前组合已通过能力核验（首脑规划试点限定只读安全模式，实时审批经 AppServerTransport 中继）。
                        </span>
                      </div>
                    ) : (
                      <div className="qbc-perm-warn-bar" role="status">
                        <AlertTriangle size={13} aria-hidden="true" />
                        <span>{leaderCapCheck.reasons.join(' ')}</span>
                      </div>
                    )}
                  </div>
                </>
              ) : (
                <>
                  <div
                    className="qbc-tier-grid"
                    role="radiogroup"
                    aria-labelledby={`${baseId}-sec-mode`}
                  >
                    <button
                      type="button"
                      role="radio"
                      aria-checked={mode === 'read-only'}
                      className={
                        mode === 'read-only'
                          ? 'qbc-tier-card qbc-tier-card--active'
                          : 'qbc-tier-card'
                      }
                      onClick={() => {
                        setMode('read-only');
                        setPathError('');
                        clearFieldError('allow');
                      }}
                    >
                      <div className="qbc-tier-head">
                        <span className="qbc-tier-title">
                          <Eye size={14} aria-hidden="true" />
                          <span>只读</span>
                        </span>
                        <span className="qbc-tier-tag qbc-tier-tag--live">已生效</span>
                      </div>
                      <span className="qbc-tier-desc">不修改项目文件（当前默认）</span>
                    </button>

                    <button
                      type="button"
                      role="radio"
                      aria-checked={mode === 'edit'}
                      className={
                        mode === 'edit'
                          ? 'qbc-tier-card qbc-tier-card--active'
                          : 'qbc-tier-card'
                      }
                      onClick={() => {
                        setMode('edit');
                        clearFieldError('allow');
                      }}
                    >
                      <div className="qbc-tier-head">
                        <span className="qbc-tier-title">
                          <Pencil size={14} aria-hidden="true" />
                          <span>受控编辑</span>
                        </span>
                        <span className="qbc-tier-tag">仅首脑</span>
                      </div>
                      <span className="qbc-tier-desc">首脑按白名单改文件，子成员只读</span>
                    </button>

                    <button
                      type="button"
                      role="radio"
                      aria-checked={false}
                      className="qbc-tier-card"
                      onClick={() => {
                        setFlow('leader_plan');
                        setMode('read-only');
                        setPathError('');
                        clearFieldError('allow');
                      }}
                    >
                      <div className="qbc-tier-head">
                        <span className="qbc-tier-title">
                          <Sparkles size={14} aria-hidden="true" />
                          <span>首脑规划</span>
                        </span>
                        <span className="qbc-tier-tag qbc-tier-tag--live">三档审批</span>
                      </div>
                      <span className="qbc-tier-desc">切换首脑自主规划与实时审批中继</span>
                    </button>
                  </div>

                  {/* 上下文槽：只读为紧凑单行提示，受控编辑展开白名单输入 */}
                  <div className="qbc-perm-detail">
                    {mode === 'read-only' ? (
                      <div className="qbc-perm-readonly-bar">
                        <Lock size={13} aria-hidden="true" />
                        <span>
                          当前以只读运行；如需体验首脑自主规划与实时审批卡片，可点击右上角切换「首脑规划」。
                        </span>
                      </div>
                    ) : (
                      <div className="qbc-allow-panel">
                        <div className="qbc-input-group">
                          <input
                            ref={pathInputRef}
                            id={pathFieldId}
                            type="text"
                            className={
                              pathError || fieldErrors.allow
                                ? 'qbc-input qbc-input-compact qbc-input-error'
                                : 'qbc-input qbc-input-compact'
                            }
                            value={pathInput}
                            aria-label="可编辑文件相对路径"
                            aria-invalid={Boolean(pathError || fieldErrors.allow)}
                            placeholder="输入允许首脑修改的相对文件路径并按回车（支持粘贴多行，如 studio/ui/Composer.tsx）"
                            onChange={(e) => {
                              setPathInput(e.target.value);
                              if (pathError) setPathError('');
                              if (pathNotice) setPathNotice('');
                              clearFieldError('allow');
                            }}
                            onKeyDown={handlePathKeyDown}
                            onPaste={handlePathPaste}
                          />
                          <button
                            type="button"
                            className="qbc-secondary-btn qbc-btn-sm"
                            onClick={() => handleAddPaths()}
                          >
                            <Plus size={14} aria-hidden="true" />
                            <span>添加文件</span>
                          </button>
                        </div>

                        <div className="qbc-allow-meta">
                          {pathError || fieldErrors.allow ? (
                            <span className="qbc-allow-err" role="alert">
                              {pathError || fieldErrors.allow}
                            </span>
                          ) : pathNotice ? (
                            <span className="qbc-allow-hint">{pathNotice}</span>
                          ) : (
                            <span className="qbc-allow-hint">
                              仅限具体文件相对路径（不支持目录、通配符或 ..）；其他子成员仍保持只读。
                            </span>
                          )}
                        </div>

                        {allow.length > 0 && (
                          <ul className="qbc-path-chips" aria-label="已允许编辑的文件列表">
                            {allow.map((filePath) => {
                              const isBad = invalidAllowSet.has(filePath);
                              return (
                                <li
                                  key={filePath}
                                  className={
                                    isBad ? 'qbc-path-chip qbc-path-chip-error' : 'qbc-path-chip'
                                  }
                                >
                                  <span className="qbc-path-chip-text" title={filePath}>
                                    {filePath}
                                  </span>
                                  <button
                                    type="button"
                                    className="qbc-path-chip-remove"
                                    aria-label={`移除可编辑文件 ${filePath}`}
                                    onClick={() => handleRemoveAllowPath(filePath)}
                                  >
                                    <X size={12} aria-hidden="true" />
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                    )}
                  </div>
                </>
              )}
            </section>

            {/* 4. 项目位置（不重复演练标志，保留只读锁定与本机选目录） */}
            <section className="qbc-section qbc-section-workspace" aria-labelledby={`${baseId}-sec-ws`}>
              <div className="qbc-row-grid">
                <div className="qbc-label-col">
                  <label id={`${baseId}-sec-ws`} htmlFor={workspaceFieldId} className="qbc-field-label">
                    {isDemo ? (
                      <Lock size={14} className="qbc-label-icon" aria-hidden="true" />
                    ) : (
                      <FolderOpen size={14} className="qbc-label-icon" aria-hidden="true" />
                    )}
                    <span>项目位置</span>
                    {!isDemo && <span className="qbc-required" aria-hidden="true">*</span>}
                  </label>
                  <span className="qbc-field-sub">
                    {isDemo ? '隔离只读目录' : '本机项目目录'}
                  </span>
                </div>

                <div className="qbc-control-col">
                  <div className="qbc-input-group">
                    <input
                      ref={workspaceInputRef}
                      id={workspaceFieldId}
                      type="text"
                      className={
                        isDemo
                          ? 'qbc-input qbc-input-compact qbc-input-readonly'
                          : fieldErrors.workspace
                            ? 'qbc-input qbc-input-compact qbc-input-error'
                            : 'qbc-input qbc-input-compact'
                      }
                      value={workspace}
                      readOnly={isDemo}
                      aria-readonly={isDemo}
                      aria-invalid={Boolean(fieldErrors.workspace)}
                      placeholder={
                        isDemo
                          ? '隔离只读工作区'
                          : compact
                            ? '输入本机项目目录绝对路径'
                            : '输入本机项目绝对路径，或点击右侧「选目录」'
                      }
                      onChange={(e) => {
                        if (isDemo) return;
                        workspaceTouchedRef.current = true;
                        setWorkspace(e.target.value);
                        clearFieldError('workspace');
                      }}
                    />
                    {!isDemo && !compact ? (
                      <button
                        type="button"
                        className="qbc-secondary-btn qbc-btn-sm"
                        disabled={busy || !online || pickingFolder}
                        onClick={() => {
                          void handleChooseFolder();
                        }}
                      >
                        {pickingFolder ? (
                          <RefreshCw size={13} className="qbc-spin" aria-hidden="true" />
                        ) : (
                          <FolderOpen size={13} aria-hidden="true" />
                        )}
                        <span>{pickingFolder ? '选择中…' : '选目录'}</span>
                      </button>
                    ) : null}
                  </div>
                  <p
                    className={`qbc-field-error-slot ${fieldErrors.workspace ? 'qbc-field-error-visible' : ''}`}
                    role={fieldErrors.workspace ? 'alert' : undefined}
                  >
                    {fieldErrors.workspace || '\u00A0'}
                  </p>
                </div>
              </div>
            </section>
          </form>

          {/* 右侧固定方案概览列 */}
          <aside className="qbc-preview-col" aria-label="方案概览">
            <div className="qbc-preview-card">{renderPreviewContent(false)}</div>
          </aside>
        </div>
      </div>

      {/* 窄屏 (<720px) 与反重力侧栏：固定底部摘要条 + 可展开概览 */}
      <div className="qbc-mobile-bar-wrap">
        {mobilePreviewOpen && (
          <div className="qbc-mobile-drawer" role="region" aria-label="展开的方案概览">
            <div className="qbc-mobile-drawer-head">
              <span className="qbc-mobile-drawer-title">方案概览</span>
              <button
                type="button"
                className="qbc-ghost-btn"
                onClick={() => setMobilePreviewOpen(false)}
              >
                <X size={14} aria-hidden="true" />
                <span>收起</span>
              </button>
            </div>
            {renderPreviewContent(true)}
          </div>
        )}

        <div className="qbc-mobile-bar">
          <button
            type="button"
            className="qbc-mobile-summary-btn"
            aria-expanded={mobilePreviewOpen}
            onClick={() => setMobilePreviewOpen((prev) => !prev)}
          >
            <div className="qbc-mobile-summary-main">
              <span>
                {activeMembers.length} 成员 · {isDemo ? '演练无费用' : '费用未知'}
              </span>
              {mobilePreviewOpen ? (
                <ChevronDown size={14} aria-hidden="true" />
              ) : (
                <ChevronUp size={14} aria-hidden="true" />
              )}
            </div>
            <span
              className={
                errorEntries.length > 0
                  ? 'qbc-mobile-summary-sub qbc-mobile-summary-sub-error'
                  : 'qbc-mobile-summary-sub'
              }
            >
              {errorEntries.length > 0
                ? errorEntries[0]
                : !online
                  ? '服务离线，暂不可提交'
                  : !cleanGoal && !hasExplicitTeam
                    ? '输入描述后匹配，或点选首脑'
                    : isAutoSyncing
                      ? '正在本地匹配…'
                      : controllerMember
                        ? `首脑 ${names[controllerMember.id]} · ${mode === 'edit' ? `白名单 ${allow.length} 文件` : '只读'}`
                        : '待选首脑'}
            </span>
          </button>

          <button
            type="button"
            className="qbc-primary-btn qbc-mobile-submit-btn"
            disabled={submitDisabled}
            onClick={() => {
              void handleSubmit();
            }}
          >
            {submitting ? (
              <RefreshCw size={15} className="qbc-spin" aria-hidden="true" />
            ) : compact ? (
              <ExternalLink size={15} aria-hidden="true" />
            ) : (
              <ArrowRight size={15} aria-hidden="true" />
            )}
            <span>{submitLabel}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
