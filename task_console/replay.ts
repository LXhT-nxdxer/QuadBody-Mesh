import { useEffect, useMemo, useState } from 'react';
import type { Mission, Step, Activity } from './app';

export const stages = ['移交主控', '需求拆分', '三路并行', '返工与联调', '整体验收', '全部完成'];
const starts = new Map(
  Object.entries({ 'w:a': 1, 'w:b': 2, 'w:c': 2, 'w:d': 2, 'w:e': 3, 'w:f': 3, 'w:g': 4 }),
);

// 这是独立示例的分镜，不读写任务库。只接收内置示例，线上数据绝不进入这条路径。
export function exampleFrame(base: Mission, frame: number): Mission {
  if (frame < 0 || frame >= stages.length || base.id !== 'DEMO-01') return base;
  const stamp = (stage: number) => base.start + (stage + 1) * 60000;
  const time = stamp(frame);
  const done = frame === stages.length - 1;
  const nodes: Step[] = [];
  const timeline: Activity[] = base.timeline.filter(
    (e) => e.kind === 'MISSION_CREATED' || e.kind === 'CONTROLLER_HANDOFF',
  );
  const push = (e: Activity) => {
    timeline.push(e);
    return e;
  };
  let accepted = 0,
    total = 0,
    running = 0,
    measured = 0,
    known = 0,
    tokens = 0;
  for (const node of base.nodes) {
    if (node.type === 'root' || node.type === 'handoff') {
      nodes.push(node);
      continue;
    }
    const start = starts.get(node.id);
    if (start === undefined || start > frame) continue;
    const complete = frame > start;
    const returned = complete && node.id === 'w:c';
    const state = !complete ? 'RUNNING' : returned ? 'REWORK_REQUESTED' : 'ACCEPTED';
    const created = stamp(start);
    const events = [
      push({
        kind: node.id === 'w:e' ? 'ITEM_REWORK_CREATED' : 'ITEM_QUEUED',
        node: node.id,
        time: created,
        actor: base.owner,
      }),
      push({ kind: 'ITEM_RUNNING', node: node.id, time: created, actor: node.actor }),
    ];
    if (complete) {
      events.push(
        push({ kind: 'READY_FOR_REVIEW', node: node.id, time: stamp(start + 1) - 1000, actor: node.actor }),
      );
      if (!returned)
        events.push(
          push({ kind: 'ITEM_ACCEPTED', node: node.id, time: stamp(start + 1) - 500, actor: base.owner }),
        );
      measured++;
      if (node.tokens != null) {
        known++;
        tokens += node.tokens;
      }
    }
    if (!returned) total++;
    if (!complete) running++;
    if (state === 'ACCEPTED') accepted++;
    nodes.push({
      ...node,
      state,
      time: created,
      updated: complete ? stamp(start + 1) - 500 : created,
      elapsed: complete ? 59 : undefined,
      reviewed: complete ? base.owner : undefined,
      tokens: complete ? node.tokens : null,
      changes: complete ? (node.changes ?? 0) : undefined,
      verified: state === 'ACCEPTED',
      waiting: [],
      events,
    });
  }
  const state = done ? 'COMPLETED' : 'ACTIVE';
  nodes.push({ id: 'end', type: 'end', title: '主任务', actor: base.owner, state, time, notices: [] });
  if (done) push({ kind: 'MISSION_COMPLETED', actor: base.owner, time });
  const ids = new Set(nodes.map((n) => n.id));
  return {
    ...base,
    nodes,
    time,
    verified: done,
    blocked: running > 0,
    state,
    edges: base.edges.filter((e) => ids.has(e.from) && ids.has(e.to)),
    timeline: timeline.sort((a, b) => a.time - b.time),
    summary: {
      ...base.summary,
      accepted,
      total,
      needs: 0,
      measured,
      known,
      tokens,
      pending: 0,
      check: 0,
      running,
      queued: 0,
      reworks: frame >= 3 ? 1 : 0,
      calls: 0,
    },
  };
}

export function useReplay(sample: Mission | undefined, visible: boolean) {
  const [frame, seek] = useState(-1),
    [playing, play] = useState(false),
    [speed, setSpeed] = useState(1);
  const end = stages.length - 1;
  const paused = !playing || !visible;
  useEffect(() => {
    if (!sample) {
      play(false);
      seek(-1);
    }
  }, [sample]);
  useEffect(() => {
    if (!sample || paused) return;
    if (frame >= end) {
      play(false);
      return;
    }
    const timer = window.setTimeout(() => seek(frame + 1), 2500 / speed);
    return () => window.clearTimeout(timer);
  }, [sample, frame, paused, speed, end]);
  const view = useMemo(() => sample && exampleFrame(sample, frame), [sample, frame]);
  const go = (f: number) => {
    play(false);
    seek(Math.max(-1, Math.min(end, f)));
  };
  const toggle = () => {
    if (frame < 0 || frame === end) {
      seek(0);
      play(true);
    } else play(!playing);
  };
  return {
    view,
    frame,
    playing,
    speed,
    paused: frame >= 0 && paused,
    go,
    toggle,
    next: () => go(frame + 1),
    faster: () => setSpeed((x) => (x === 1 ? 2 : 1)),
  };
}
export type Replay = ReturnType<typeof useReplay>;
