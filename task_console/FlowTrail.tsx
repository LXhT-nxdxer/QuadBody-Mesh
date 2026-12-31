import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import './flow-trail.css';

export interface FlowTrailProps {
  /** 单条 SVG 路径定义（支持负坐标、直线、H 段与贝塞尔曲线） */
  d: string;
  /** 是否处于激活点亮状态 */
  active: boolean;
  /** 是否启用减少动效模式（由外部 props 统一管理） */
  reduceMotion: boolean;
  /** 是否初次出现（为 true 时延迟 300ms 点亮，给外层绘制底线留出时间） */
  fresh: boolean;
  /** 是否暂停流动（暂停时冻结在当前进度并保留可见标识） */
  paused: boolean;
}

/** 组件内部生命周期阶段 */
type TrailPhase = 'idle' | 'waiting' | 'running' | 'fading';

/** 匀速移动阶段时长（毫秒） */
const MOVE_DURATION_MS = 1600;
/** 到达终点端口后的脉冲停留时长（毫秒） */
const PULSE_DURATION_MS = 300;
/** 单个完整动画周期时长（毫秒） */
const CYCLE_DURATION_MS = MOVE_DURATION_MS + PULSE_DURATION_MS;
/** 初次出现延迟与失活淡出时长（毫秒） */
const TRANSITION_DELAY_MS = 300;
/** 拖尾长度（像素） */
const TRAIL_LENGTH_PX = 36;
/** 光头与静态点半径（直径 6px） */
const HEAD_RADIUS_PX = 3;
/** 减少动效模式下静态点在路径上的位置比例 */
const STATIC_DOT_RATIO = 0.7;
/** 单帧最大时间步进（毫秒），防止切后台后大幅跳帧 */
const MAX_FRAME_DELTA_MS = 100;
/** 拖尾最小可见长度阈值（像素），避免退化渐变与零长度圆帽闪烁 */
const MIN_VISIBLE_TRAIL_PX = 0.5;

/**
 * 横向流光任务树 SVG 流光组件。
 * 返回 SVG 子元素 <g> 或 null，不干扰鼠标事件，支持多实例独立渲染且不串色。
 */
export function FlowTrail({
  d,
  active,
  reduceMotion,
  fresh,
  paused,
}: FlowTrailProps) {
  // 生成实例独立的渐变 ID，防止多条流光并发时串色
  const rawId = useId();
  const gradientId = `qbflow-grad-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`;

  // 仅在启停、等待结束、淡出结束时切换阶段，绝不逐帧触发 React setState
  const [phase, setPhase] = useState<TrailPhase>(() => {
    if (!active) {
      return 'idle';
    }
    return fresh ? 'waiting' : 'running';
  });

  // 动效模式下的 DOM 引用
  const trailPathRef = useRef<SVGPathElement | null>(null);
  const headCircleRef = useRef<SVGCircleElement | null>(null);
  const gradientRef = useRef<SVGLinearGradientElement | null>(null);

  // 减少动效模式下的 DOM 引用
  const staticLineRef = useRef<SVGPathElement | null>(null);
  const staticDotRef = useRef<SVGCircleElement | null>(null);

  // 当前周期内的已播放进度（毫秒），用于暂停冻结与恢复原进度
  const elapsedRef = useRef<number>(0);

  // 同步外部 active / fresh / reduceMotion 状态到内部阶段状态机
  useLayoutEffect(() => {
    if (active) {
      setPhase((prev) => {
        if (prev === 'idle' || prev === 'fading') {
          elapsedRef.current = 0;
          return fresh ? 'waiting' : 'running';
        }
        return prev;
      });
      return;
    }

    // active 为 false 时的收尾逻辑
    setPhase((prev) => {
      if (prev === 'waiting') {
        // 等待中结束直接消失，不触发淡出
        return 'idle';
      }
      if (prev === 'running') {
        // 减少动效时直接移除；否则立即停住并进入 300ms 淡出
        return reduceMotion ? 'idle' : 'fading';
      }
      if (prev === 'fading' && reduceMotion) {
        return 'idle';
      }
      return prev;
    });
  }, [active, fresh, reduceMotion]);

  // 处理 waiting（300ms 初次延迟）与 fading（300ms 淡出销毁）定时器
  useEffect(() => {
    if (phase === 'waiting') {
      const waitTimerId = window.setTimeout(() => {
        setPhase('running');
      }, TRANSITION_DELAY_MS);
      return () => {
        window.clearTimeout(waitTimerId);
      };
    }

    if (phase === 'fading') {
      const fadeTimerId = window.setTimeout(() => {
        setPhase('idle');
      }, TRANSITION_DELAY_MS);
      return () => {
        window.clearTimeout(fadeTimerId);
      };
    }

    return undefined;
  }, [phase, d]);

  // 减少动效模式：在路径 70% 处精确放置静态点，绘制前同步更新避免首帧偏移
  useLayoutEffect(() => {
    if (phase !== 'running' || !reduceMotion) {
      return;
    }

    const lineEl = staticLineRef.current;
    const dotEl = staticDotRef.current;
    if (!lineEl || !dotEl) {
      return;
    }

    if (!d) {
      dotEl.style.visibility = 'hidden';
      return;
    }

    const totalLen = lineEl.getTotalLength();
    if (!Number.isFinite(totalLen) || totalLen <= 0) {
      dotEl.style.visibility = 'hidden';
      return;
    }

    const point = lineEl.getPointAtLength(totalLen * STATIC_DOT_RATIO);
    dotEl.setAttribute('transform', `translate(${point.x} ${point.y})`);
    dotEl.style.visibility = 'visible';
  }, [phase, reduceMotion, d]);

  // 正常动效模式：使用单一 rAF 循环直接操作 SVG 属性，保证路径精准且零 React 重渲染
  useLayoutEffect(() => {
    if (phase !== 'running' || reduceMotion) {
      return;
    }

    const pathEl = trailPathRef.current;
    const headEl = headCircleRef.current;
    const gradEl = gradientRef.current;
    if (!pathEl || !headEl || !gradEl) {
      return;
    }

    const totalLen = d ? pathEl.getTotalLength() : 0;
    if (!Number.isFinite(totalLen) || totalLen <= 0) {
      headEl.style.visibility = 'hidden';
      pathEl.style.opacity = '0';
      return;
    }

    // 预留足够大的空白间隔，确保 stroke-dasharray 在整条路径上不会重复出现第二段拖尾
    const gapLen = totalLen + TRAIL_LENGTH_PX + 64;

    /** 根据当前周期时间渲染单帧光头与贴合曲线的渐变拖尾 */
    const renderFrame = (cycleTimeMs: number) => {
      const normalizedTime =
        ((cycleTimeMs % CYCLE_DURATION_MS) + CYCLE_DURATION_MS) %
        CYCLE_DURATION_MS;

      let headDist: number;
      let tailDist: number;
      let headScale = 1;
      let trailOpacity = 1;

      if (normalizedTime <= MOVE_DURATION_MS) {
        // 匀速移动阶段：沿路径从 0 到 totalLen
        const moveProgress = normalizedTime / MOVE_DURATION_MS;
        headDist = moveProgress * totalLen;
        tailDist = Math.max(0, headDist - TRAIL_LENGTH_PX);
      } else {
        // 终点端口脉冲阶段：光头固定在终点脉冲一次，拖尾平滑收束进端口
        const pulseProgress =
          (normalizedTime - MOVE_DURATION_MS) / PULSE_DURATION_MS;
        headDist = totalLen;
        headScale = 1 + 0.45 * Math.sin(Math.PI * pulseProgress);

        const maxTrailLen = Math.min(totalLen, TRAIL_LENGTH_PX);
        const remainLen = maxTrailLen * (1 - pulseProgress);
        tailDist = totalLen - remainLen;
        trailOpacity = Math.max(0, 1 - pulseProgress);
      }

      // 定位光头（圆心固定在 0,0，通过 translate + scale 保证脉冲缩放绝不偏离路径）
      const headPoint = pathEl.getPointAtLength(headDist);
      headEl.setAttribute(
        'transform',
        `translate(${headPoint.x} ${headPoint.y}) scale(${headScale})`
      );
      headEl.style.visibility = 'visible';

      // 更新沿曲线贴合的拖尾与用户空间线性渐变坐标（兼容水平直线与负坐标）
      const segLen = headDist - tailDist;
      if (segLen > MIN_VISIBLE_TRAIL_PX && trailOpacity > 0.01) {
        const tailPoint = pathEl.getPointAtLength(tailDist);
        gradEl.setAttribute('x1', String(tailPoint.x));
        gradEl.setAttribute('y1', String(tailPoint.y));
        gradEl.setAttribute('x2', String(headPoint.x));
        gradEl.setAttribute('y2', String(headPoint.y));

        pathEl.setAttribute('stroke-dasharray', `${segLen} ${gapLen}`);
        pathEl.setAttribute('stroke-dashoffset', String(-tailDist));
        pathEl.style.opacity = String(trailOpacity);
      } else {
        pathEl.style.opacity = '0';
      }
    };

    // 同步绘制当前帧（确保初始挂载、d 变更及暂停冻结时均有准确可见的流光标识）
    renderFrame(elapsedRef.current);

    // 暂停态只保留冻结画面，不运行 rAF 循环以节省资源
    if (paused) {
      return;
    }

    let rafId = 0;
    let lastTimestamp: number | null = null;

    const tick = (now: number) => {
      if (lastTimestamp !== null) {
        const delta = Math.max(0, Math.min(now - lastTimestamp, MAX_FRAME_DELTA_MS));
        elapsedRef.current = (elapsedRef.current + delta) % CYCLE_DURATION_MS;
      }
      lastTimestamp = now;
      renderFrame(elapsedRef.current);
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(rafId);
    };
  }, [phase, reduceMotion, paused, d]);

  // 未点亮或处于初次出现 300ms 等待期时，不渲染任何 SVG 元素
  if (phase === 'idle' || phase === 'waiting') {
    return null;
  }

  const rootClassName = [
    'qbflow-root',
    phase === 'running' ? 'qbflow-active' : '',
    phase === 'fading' ? 'qbflow-fading' : '',
    paused ? 'qbflow-paused' : '',
    reduceMotion ? 'qbflow-reduced' : '',
  ]
    .filter(Boolean)
    .join(' ');

  // 减少动效模式：仅渲染 2.5px 执行者色实线与位于路径 70% 处的静态点
  if (reduceMotion) {
    return (
      <g className={rootClassName} pointerEvents="none" aria-hidden="true">
        <path ref={staticLineRef} className="qbflow-static-line" d={d} />
        <circle
          ref={staticDotRef}
          className="qbflow-static-dot"
          cx={0}
          cy={0}
          r={HEAD_RADIUS_PX}
        />
      </g>
    );
  }

  // 正常动效模式：渲染实例独立渐变、曲线贴合拖尾与 6px 光头
  return (
    <g className={rootClassName} pointerEvents="none" aria-hidden="true">
      <defs>
        <linearGradient
          ref={gradientRef}
          id={gradientId}
          gradientUnits="userSpaceOnUse"
          x1="0"
          y1="0"
          x2="0"
          y2="0"
        >
          <stop offset="0%" className="qbflow-grad-start" />
          <stop offset="55%" className="qbflow-grad-mid" />
          <stop offset="100%" className="qbflow-grad-end" />
        </linearGradient>
      </defs>
      <path
        ref={trailPathRef}
        className="qbflow-trail"
        d={d}
        stroke={`url(#${gradientId})`}
      />
      <circle
        ref={headCircleRef}
        className="qbflow-head"
        cx={0}
        cy={0}
        r={HEAD_RADIUS_PX}
      />
    </g>
  );
}
