import {useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode} from 'react';
import {fmt, pct, type VideoClock} from '../../lib/format';
import {useMediaQuery} from '../hooks';

// SVG plots draw actual API samples only. One keyboard stop per chart: arrows,
// Home and End walk every sample without a tab stop per bin.
export interface Geometry {
  width: number;
  height: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
  w: number;
  h: number;
}
export type ChartKind = 'retention' | 'daily' | 'small';

export function geometry(kind: ChartKind, mobile: boolean): Geometry {
  const large = kind !== 'small', wide = large && !mobile;
  const width = wide ? (kind === 'daily' ? 1200 : 900) : mobile ? 440 : 660;
  const height = large ? (wide ? (kind === 'daily' ? 272 : 320) : 284) : 254;
  const left = wide ? 48 : 39, right = 16, top = 30, bottom = 36;
  return {width, height, left, right, top, bottom, w: width - left - right, h: height - top - bottom};
}

let measureContext: CanvasRenderingContext2D | null | undefined;
export function textWidth(text: string, px: number, weight = 400): number {
  if (measureContext === undefined) {
    try {
      measureContext = document.createElement('canvas').getContext('2d');
    } catch {
      measureContext = null;
    }
  }
  if (measureContext) {
    measureContext.font = weight + ' ' + px + 'px Onest, system-ui, sans-serif';
    const width = measureContext.measureText(text).width;
    if (width > 0) return width;
  }
  return text.length * px * 0.58;
}

/** Horizontal grid with value labels and optional percent/time labels on the x axis. */
export function Grid({g, maximum, percent = false, xLabels = true, xMin = 0, xMax = 100, video}: {
  g: Geometry; maximum: number; percent?: boolean; xLabels?: boolean; xMin?: number; xMax?: number; video?: VideoClock;
}) {
  const ticks = percent ? [0, 25, 50, 75, 100] : [...new Set([0, Math.ceil(maximum / 2), maximum])];
  return (
    <g>
      {ticks.map(value => {
        const y = g.top + g.h * (1 - value / maximum);
        return (
          <g key={'y' + value}>
            <line className={percent && value === 50 ? 'chart-reference' : 'chart-grid'} x1={g.left} x2={g.left + g.w} y1={y} y2={y} />
            <text textAnchor="end" x={g.left - 9} y={y + 4}>
              {fmt(value) + (percent ? '%' : '')}
            </text>
          </g>
        );
      })}
      {xLabels &&
        [0, 0.25, 0.5, 0.75, 1].map(fraction => {
          const value = xMin + (xMax - xMin) * fraction, time = video ? video.at(value) : null;
          return (
            <text key={'x' + fraction} textAnchor={fraction === 0 ? 'start' : fraction === 1 ? 'end' : 'middle'} x={g.left + g.w * fraction} y={g.height - 8}>
              {time || fmt(value) + '%'}
              {time && (
                <tspan className="axis-sub" dx={4}>
                  {fmt(value) + '%'}
                </tspan>
              )}
            </text>
          );
        })}
    </g>
  );
}

export interface MarkerSpec {
  value: number | null;
  className: 'chart-median' | 'chart-form';
  label?: string;
}
/** Vertical markers; on narrow charts the second label drops below the first instead of overprinting. */
export function Markers({g, markers, xMin = 0, xMax = 100, mobile}: {g: Geometry; markers: MarkerSpec[]; xMin?: number; xMax?: number; mobile: boolean}) {
  const px = mobile ? 14 : 11;
  const placed: {x: number; x0: number; x1: number; y: number}[] = [];
  return (
    <g>
      {markers.map(marker => {
        const value = pct(marker.value);
        if (value === null || value < xMin || value > xMax) return null;
        const x = g.left + (g.w * (value - xMin)) / (xMax - xMin);
        const right = value > xMin + (xMax - xMin) * 0.72;
        let label: ReactNode = null;
        if (marker.label) {
          const width = textWidth(marker.label, px, 600), lx = x + (right ? -5 : 5);
          const x0 = right ? lx - width : lx, x1 = right ? lx : lx + width;
          const clash = placed.some(p => x0 < p.x1 + 6 && p.x0 < x1 + 6 && p.y === g.top - 10);
          const y = clash ? g.top + 16 : g.top - 10;
          placed.push({x, x0, x1, y});
          label = (
            <text className={'marker-label ' + marker.className + '-label'} textAnchor={right ? 'end' : 'start'} x={lx} y={y}>
              {marker.label}
            </text>
          );
        }
        return (
          <g key={marker.className}>
            <line className={marker.className} x1={x} x2={x} y1={g.top} y2={g.top + g.h} />
            {label}
          </g>
        );
      })}
    </g>
  );
}

export interface Bubble {
  axis: string;
  head: string;
  sub?: string;
}
export interface Point {
  x: number;
  y: number | null;
}

export function useInspector(count: number, xs: number[], width: number, onSelect?: (index: number) => void, onHide?: () => void) {
  const svg = useRef<SVGSVGElement>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const last = useRef(0);
  const notify = useRef(onSelect);
  notify.current = onSelect;
  const notifyHide = useRef(onHide);
  notifyHide.current = onHide;
  const select = useCallback(
    (index: number) => {
      if (!count) return;
      const next = Math.max(0, Math.min(count - 1, index));
      last.current = next;
      setSelected(next);
      notify.current?.(next);
    },
    [count],
  );
  const hide = useCallback(() => {
    setSelected(null);
    notifyHide.current?.();
  }, []);
  useEffect(() => {
    if (last.current >= count) last.current = 0;
    setSelected(current => (current !== null && current >= count ? null : current));
  }, [count]);
  const nearest = (event: PointerEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width || !xs.length) return;
    const x = ((event.clientX - rect.left) / rect.width) * width;
    let best = 0, distance = Infinity;
    xs.forEach((value, i) => {
      const d = Math.abs(value - x);
      if (d < distance) {
        distance = d;
        best = i;
      }
    });
    select(best);
  };
  const svgProps = {
    ref: svg,
    tabIndex: 0,
    onFocus: () => select(last.current),
    onBlur: hide,
    onKeyDown: (event: KeyboardEvent<SVGSVGElement>) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End', 'Escape'].includes(event.key)) return;
      event.preventDefault();
      if (event.key === 'Escape') return hide();
      const base = selected ?? last.current;
      select(event.key === 'Home' ? 0 : event.key === 'End' ? count - 1 : base + (event.key === 'ArrowRight' ? 1 : -1));
    },
    onPointerMove: nearest,
    onPointerDown: nearest,
    onPointerLeave: () => {
      if (document.activeElement !== svg.current) hide();
    },
  };
  return {selected, select, hide, svgProps};
}

/** Focus line, point and the on-chart label: video moment on the axis, value next to the point. */
export function InspectorLayer({g, point, bubble, mobile}: {g: Geometry; point: Point | null; bubble?: Bubble | null; mobile: boolean}) {
  if (!point) return null;
  const head = mobile ? 17 : 13, sub = mobile ? 14 : 11, pillPx = mobile ? 15 : 12;
  let label: ReactNode = null;
  if (bubble) {
    const y = point.y ?? g.top + g.h / 2;
    const w = Math.max(textWidth(bubble.head, head, 600), bubble.sub ? textWidth(bubble.sub, sub) : 0) + 22;
    const h = bubble.sub ? (mobile ? 56 : 46) : mobile ? 36 : 30;
    const right = point.x + 12 + w <= g.left + g.w;
    const bx = Math.max(2, Math.min(g.width - w - 2, right ? point.x + 12 : point.x - 12 - w));
    const by = Math.max(g.top + 2, Math.min(g.top + g.h - h - 2, y - h - 10));
    const pw = textWidth(bubble.axis, pillPx, 600) + 16;
    const px = Math.max(g.left + pw / 2, Math.min(g.left + g.w - pw / 2, point.x));
    const base = g.height - 8;
    label = (
      <>
        <g className="chart-bubble">
          <rect className="chart-bubble-box" height={h} rx={7} width={w} x={bx} y={by} />
          <text className="chart-bubble-head" x={bx + 11} y={by + (mobile ? 23 : 19)}>
            {bubble.head}
          </text>
          {bubble.sub && (
            <text className="chart-bubble-sub" x={bx + 11} y={by + (mobile ? 45 : 37)}>
              {bubble.sub}
            </text>
          )}
        </g>
        <g className="chart-axis-pill">
          <rect className="chart-axis-pill-box" height={mobile ? 24 : 21} rx={5} width={pw} x={px - pw / 2} y={base - (mobile ? 18 : 15)} />
          <text className="chart-axis-pill-text" textAnchor="middle" x={px} y={base}>
            {bubble.axis}
          </text>
        </g>
      </>
    );
  }
  return (
    <g pointerEvents="none">
      <line className="chart-focus" x1={point.x} x2={point.x} y1={g.top} y2={g.top + g.h} />
      {point.y !== null && <circle className="chart-dot" cx={point.x} cy={point.y} r={4} />}
      {label}
    </g>
  );
}

export const HINT = 'Наведите на график или выберите точку клавишами ← →';
export const TOUCH_HINT = 'Коснитесь графика или проведите по нему пальцем';

export function ChartEmpty({title, text, busy}: {title: string; text?: string; busy?: boolean}) {
  return (
    <div aria-busy={busy || undefined} className="flex min-h-48 flex-col items-center justify-center gap-1 rounded-xl bg-surface-secondary px-6 py-10 text-center">
      <p className="text-sm font-medium">{title}</p>
      {text && <p className="text-xs text-muted">{text}</p>}
    </div>
  );
}

/** Live description under the chart for screen readers and touch users. */
export function ChartCaption({text, id}: {text: string | null; id: string}) {
  const touch = useMediaQuery('(pointer: coarse)');
  return (
    <p aria-atomic="true" aria-live="polite" className="min-h-9 rounded-lg bg-surface-secondary px-3 py-2 text-xs text-muted" id={id}>
      {text ?? (touch ? TOUCH_HINT : HINT)}
    </p>
  );
}
