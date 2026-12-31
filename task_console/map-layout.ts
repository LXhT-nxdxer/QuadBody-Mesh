import type { Mission, Step, Relation } from './app';

// 画布以主控为原点，按最长依赖路径向右延伸。纵坐标允许为负，顶部新枝不会顶走整张图。
export const CARD = 176,
  HEIGHT = 60,
  GAP = 52,
  ROW = HEIGHT + 76,
  START_W = 88,
  END_W = 72,
  PAD = 14;
export type Spot = { x: number; y: number; rank: number };
export type Line = {
  key: string;
  from: string;
  to: string;
  kind: Relation['kind'] | 'guide' | 'merge';
  actor: string;
  d: string;
  running: boolean;
  bad: boolean;
  label?: { x: number; y: number };
};
const items = (m: Mission, calls: boolean) =>
  m.nodes.filter((n) => n.type === 'work' || (calls && n.type === 'call'));
const stopped = new Set(['COMPLETED', 'CANCELLED', 'INCONSISTENT', 'FAILED', 'INTERRUPTED']);
export const failure = new Set(['CHECK_REQUIRED', 'UNVERIFIED', 'FAILED', 'INTERRUPTED', 'INCONSISTENT']);
const mean = (v: number[]) => (v.length ? v.reduce((total, x) => total + x, 0) / v.length : 0);
const round = (x: number) => Math.round(x * 100) / 100;

// 有确认过的入边才能点亮。排队、交卷待验收、失败和旧完结记录不会被当成执行。
export function isFlow(m: Mission, edge: Relation, source: Step | undefined, target: Step) {
  if (!source || m.verified || stopped.has(m.state) || target.state !== 'RUNNING' || target.waiting?.length)
    return false;
  if (target.notices.some((note) => /断链|前置|依赖|返工/.test(note))) return false;
  if (target.prior || edge.kind === 'rework') {
    return edge.kind === 'rework' && source.id === target.prior && source.state === 'REWORK_REQUESTED';
  }
  if (edge.kind === 'branch') return source.type === 'root' && source.state === 'START';
  // 协作内核允许上游交卷后运行下游。这只说明执行已返回，不代表已验收。
  return (
    source.state === 'ACCEPTED' ||
    source.state === 'DONE' ||
    (source.state === 'READY_FOR_REVIEW' && !!source.events?.some((e) => e.kind === 'READY_FOR_REVIEW'))
  );
}

function nearest(y: number, filled: number[]) {
  const free = (v: number) => filled.every((other) => Math.abs(v - other) >= ROW - 0.01);
  if (free(y)) return y;
  let best = Infinity,
    separation = Infinity;
  for (const other of filled) {
    for (const v of [other + ROW, other - ROW]) {
      const dist = Math.abs(v - y);
      if (dist < separation && free(v)) {
        best = v;
        separation = dist;
      }
    }
  }
  return best;
}

export function layOut(m: Mission, showCalls = true, history?: Map<string, Spot>) {
  const work = items(m, showCalls);
  const lookup = new Map(m.nodes.map((n) => [n.id, n]));
  const ids = new Set(work.map((n) => n.id));
  const input = new Map<string, Relation[]>(),
    output = new Map<string, string[]>();
  for (const edge of m.edges) {
    if (!ids.has(edge.to) || !(ids.has(edge.from) || edge.from === 'root')) continue;
    const incoming = input.get(edge.to) || [];
    incoming.push(edge);
    input.set(edge.to, incoming);
    const outgoing = output.get(edge.from) || [];
    outgoing.push(edge.to);
    output.set(edge.from, outgoing);
  }
  const columns: Step[][] = [];
  const rankOf = new Map<string, number>([['root', -1]]);
  // 服务已经稳定拓扑排序；返工重指下游时只推进受影响的列。
  for (const n of work) {
    const rank = (input.get(n.id) || []).reduce(
      (best, e) => Math.max(best, (rankOf.get(e.from) ?? -1) + 1),
      0,
    );
    rankOf.set(n.id, rank);
    (columns[rank] ||= []).push(n);
  }
  const origin = { x: PAD, y: 0, rank: -1 };
  const pos = new Map<string, Spot>([['root', origin]]);
  const indexes = new Map(work.map((n, i) => [n.id, i]));
  const plannedY = (node: Step) => mean((input.get(node.id) || []).map((edge) => pos.get(edge.from)?.y ?? 0));
  const targetRank = (n: Step) => mean((output.get(n.id) || []).map((id) => indexes.get(id) ?? 0));
  const first = PAD + START_W + GAP;
  const columnBounds: { top: number; bottom: number }[] = [];
  columns.forEach((nodes, rank) => {
    const x = first + rank * (CARD + GAP);
    const filled: number[] = [];
    // 先锁住已出现的位置，后来的节点只能占用最近空行，不能把旧节点全部洗牌。
    for (const n of nodes) {
      const prior = history?.get(n.id);
      if (prior && prior.rank === rank && filled.every((y) => Math.abs(prior.y - y) >= ROW - 0.01)) {
        pos.set(n.id, { x, y: prior.y, rank });
        filled.push(prior.y);
      }
    }
    const seeded = filled.length > 0;
    const inserted = nodes.filter((n) => !pos.has(n.id));
    inserted.sort(
      (a, b) =>
        plannedY(a) - plannedY(b) ||
        targetRank(a) - targetRank(b) ||
        Number(a.state === 'REWORK_REQUESTED') - Number(b.state === 'REWORK_REQUESTED') ||
        (indexes.get(a.id) ?? 0) - (indexes.get(b.id) ?? 0),
    );
    const centre = mean(inserted.map(plannedY));
    inserted.forEach((n, j) => {
      const target = seeded ? plannedY(n) : centre + (j - (inserted.length - 1) / 2) * ROW;
      const y = nearest(round(target), filled);
      filled.push(y);
      pos.set(n.id, { x, y, rank });
    });
    columnBounds[rank] = { top: Math.min(...filled) - HEIGHT / 2, bottom: Math.max(...filled) + HEIGHT / 2 };
  });
  // 完结胶囊只是路标。任务未完结时只画浅色引导线，不把它算作 DAG 的真实合并。
  const end = {
    x: first + Math.max(1, columns.length) * (CARD + GAP),
    y: 0,
    rank: Math.max(1, columns.length),
  };
  const width = end.x + END_W + PAD;
  let top = Math.min(-HEIGHT / 2, ...columnBounds.map((c) => c.top)),
    bottom = Math.max(HEIGHT / 2, ...columnBounds.map((c) => c.bottom));
  const paths: Line[] = [];
  const exits = new Set<string>(),
    entries = new Set<string>();
  const lanes = new Map<string, number>();
  function connect(
    edge: Relation | { from: string; to: string; kind: 'merge' | 'guide' },
    src: Spot,
    dst: Spot,
  ) {
    const { from, to, kind } = edge;
    const left = src.x + (from === 'root' ? START_W : CARD),
      right = dst.x - (kind === 'guide' ? 6 : 0);
    const y = src.y,
      y2 = dst.y;
    const xmid = (left + right) / 2;
    let d = 'M' + left + ' ' + y + ' C' + xmid + ' ' + y + ' ' + xmid + ' ' + y2 + ' ' + right + ' ' + y2;
    if (dst.rank - src.rank > 1) {
      // 长依赖从中间所有占用列的外侧绕行，而非穿过别人的节点。
      const between = columnBounds.slice(src.rank + 1, dst.rank);
      const up = Math.min(...between.map((c) => c.top)) - 32,
        down = Math.max(...between.map((c) => c.bottom)) + 32;
      const sign = Math.abs(y - up) + Math.abs(y2 - up) < Math.abs(y - down) + Math.abs(y2 - down) ? -1 : 1;
      const base = sign < 0 ? up : down;
      const key = String(base);
      const track = lanes.get(key) || 0;
      lanes.set(key, track + 1);
      const lane = base + sign * (track % 6) * 7;
      const a = left + GAP * 0.56,
        b = right - GAP * 0.56;
      d =
        'M' +
        left +
        ' ' +
        y +
        ' C' +
        a +
        ' ' +
        y +
        ' ' +
        a +
        ' ' +
        lane +
        ' ' +
        (left + GAP) +
        ' ' +
        lane +
        ' H' +
        (right - GAP) +
        ' C' +
        b +
        ' ' +
        lane +
        ' ' +
        b +
        ' ' +
        y2 +
        ' ' +
        right +
        ' ' +
        y2;
      top = Math.min(top, lane);
      bottom = Math.max(bottom, lane);
    }
    const a = lookup.get(from),
      b = lookup.get(to);
    const running = !!b && kind !== 'merge' && kind !== 'guide' && isFlow(m, edge as Relation, a, b);
    exits.add(from);
    entries.add(to);
    paths.push({
      key: JSON.stringify([kind, from, to]),
      from,
      to,
      kind,
      d,
      actor: (to === 'end' ? a?.actor : b?.actor) || 'system',
      running,
      bad: to !== 'end' && !!b && failure.has(b.state),
      label: kind === 'rework' ? { x: left + 12, y: y - HEIGHT / 2 - 12 } : undefined,
    });
  }
  for (const n of work) {
    const p = pos.get(n.id)!;
    for (const edge of input.get(n.id) || []) {
      // 返工前后双方的同一依赖仅沿上一轮画一次，详情保留完整记录。
      if (n.prior && edge.kind === 'depends' && (input.get(n.prior) || []).some((e) => e.from === edge.from))
        continue;
      const src = pos.get(edge.from);
      if (src && src.rank < p.rank) connect(edge, src, p);
    }
  }
  for (const n of work) {
    if (exits.has(n.id) || ['CANCELLED', 'REWORK_REQUESTED'].includes(n.state) || n.notices.length) continue;
    if (m.verified && !n.verified && n.state !== 'DONE') continue;
    if (stopped.has(m.state) && !m.verified) continue;
    connect({ from: n.id, to: 'end', kind: m.verified ? 'merge' : 'guide' }, pos.get(n.id)!, end);
  }
  return {
    work,
    paths,
    pos,
    origin,
    end,
    width,
    top: top - 34,
    bottom: bottom + 34,
    height: bottom - top + 68,
    exits,
    entries,
  };
}
