import {useEffect, useId, useMemo, type PointerEvent} from 'react';
import {inScope, type DayRow} from '../../lib/analysis';
import {count, finite, fmt, pct, shortDate, showCount, showPct, type VideoClock} from '../../lib/format';
import type {Bin, RetentionPoint} from '../../lib/types';
import {ChartCaption, Grid, InspectorLayer, Markers, useInspector, type Geometry} from './core';

const KEYS = '. Стрелки влево и вправо: выбор точки, Home и End: начало и конец.';

export interface SelectRequest {
  progress: number;
  seq: number;
}
export function RetentionChart({g, mobile, points, sample, start, end, video, exit, form, request, onSelect, onHide}: {
  g: Geometry; mobile: boolean; points: RetentionPoint[]; sample: number; start: number; end: number; video: VideoClock;
  exit: number | null; form: number | null; request: SelectRequest | null; onSelect: (point: RetentionPoint) => void; onHide: () => void;
}) {
  const captionId = useId();
  const pos = (point: RetentionPoint) => ({
    x: g.left + (g.w * (point.progress - start)) / (end - start),
    y: pct(point.rate) === null ? null : g.top + g.h * (1 - (point.rate as number) / 100),
  });
  const xs = useMemo(() => points.map(p => g.left + (g.w * (p.progress - start)) / (end - start)), [points, g, start, end]);
  const inspector = useInspector(points.length, xs, g.width, index => onSelect(points[index]), onHide);
  const {select, selected} = inspector;
  // Only a new pick on the heat strip moves the selection; a data refresh never
  // brings back a label the user has dismissed.
  const seq = request ? request.seq : 0;
  useEffect(() => {
    if (!request) return;
    const index = points.findIndex(p => p.progress === request.progress);
    if (index >= 0) select(index);
  }, [seq]); // points/select are read at request time on purpose
  // Null rates leave a real gap: no invented value between known points.
  const segments: RetentionPoint[][] = [];
  let segment: RetentionPoint[] = [];
  for (const point of points) {
    if (pct(point.rate) === null) {
      if (segment.length) segments.push(segment);
      segment = [];
    } else segment.push(point);
  }
  if (segment.length) segments.push(segment);
  const span = (p: number) => video.span(Math.max(0, p - 0.5), Math.min(100, p + 0.5));
  const current = selected === null ? null : points[selected];
  return (
    <div className="flex flex-col gap-2">
      <svg
        aria-describedby={captionId}
        aria-label={'Удержание по позиции видео ' + start + '–' + end + '%. Выборка: ' + fmt(sample) + ' сессий' + KEYS}
        className="chart-svg"
        role="img"
        viewBox={'0 0 ' + g.width + ' ' + g.height}
        {...inspector.svgProps}
      >
        <Grid g={g} maximum={100} percent video={video} xMax={end} xMin={start} />
        {segments.map((part, i) => {
          const coords = part.map(pos);
          const d = coords.map((c, j) => (j ? 'L' : 'M') + c.x + ',' + c.y).join(' ');
          const bottom = g.top + g.h;
          return (
            <g key={i}>
              <path className="chart-area" d={d + ' L' + coords[coords.length - 1].x + ',' + bottom + ' L' + coords[0].x + ',' + bottom + ' Z'} />
              <path className="chart-line" d={d} />
            </g>
          );
        })}
        <line className="chart-reference" x1={g.left} x2={g.left + g.w} y1={g.top + g.h / 2} y2={g.top + g.h / 2} />
        <Markers
          g={g}
          markers={[
            {value: exit, className: 'chart-median', label: 'Позиция ' + video.atLabel(exit)},
            {value: form, className: 'chart-form', label: 'Форма ' + video.atLabel(form)},
          ]}
          mobile={mobile}
          xMax={end}
          xMin={start}
        />
        <InspectorLayer
          bubble={current ? {axis: video.at(current.progress) || showPct(current.progress), head: 'Смотрят ' + showPct(current.rate), sub: span(current.progress) + ' · ' + showCount(current.viewers) + ' сессий'} : null}
          g={g}
          mobile={mobile}
          point={current ? pos(current) : null}
        />
      </svg>
      <ChartCaption id={captionId} text={current ? span(current.progress) + ' видео · ' + showCount(current.viewers) + ' из ' + fmt(sample) + ' сессий · ' + showPct(current.rate) : null} />
    </div>
  );
}

/** One cell per 1% of the video; picking a cell outside the current scope widens it. */
export function Heatstrip({points, start, end, selectedProgress, video, onPick}: {
  points: RetentionPoint[]; start: number; end: number; selectedProgress: number | null; video: VideoClock;
  onPick: (point: RetentionPoint, fromMove: boolean) => void;
}) {
  const pick = (event: PointerEvent<SVGSVGElement>, move: boolean) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width || !points.length || !Number.isFinite(event.clientX)) return;
    const progress = Math.max(0, Math.min(100, ((event.clientX - rect.left) / rect.width) * 100));
    const point = points.reduce((best, item) => (Math.abs(item.progress - progress) < Math.abs(best.progress - progress) ? item : best));
    if (move && !inScope(point, start, end)) return;
    onPick(point, move);
  };
  return (
    <svg
      aria-label="Удержание каждого однопроцентного участка. Нажмите участок, чтобы увидеть его значение."
      className="h-6 w-full cursor-pointer"
      preserveAspectRatio="none"
      role="img"
      viewBox="0 0 1000 24"
      onPointerDown={event => pick(event, false)}
      onPointerMove={event => pick(event, true)}
    >
      {points.map(point => {
        const known = pct(point.rate) !== null;
        return (
          <rect
            key={point.progress}
            className={known ? 'heat-cell' : 'heat-cell heat-missing'}
            data-in-scope={String(point.progress >= start && point.progress <= end)}
            data-selected={String(point.progress === selectedProgress)}
            fillOpacity={known ? 0.14 + ((point.rate as number) / 100) * 0.86 : undefined}
            height={20}
            rx={1.5}
            width={8}
            x={Math.max(0, point.progress - 0.5) * 10}
            y={2}
          >
            <title>{video.span(Math.max(0, point.progress - 0.5), Math.min(100, point.progress + 0.5)) + ' видео: ' + showPct(point.rate)}</title>
          </rect>
        );
      })}
    </svg>
  );
}

export function Histogram({g, mobile, label, bins, sample, median, video}: {
  g: Geometry; mobile: boolean; label: string; bins: Bin[]; sample: number; median: number | null; video: VideoClock;
}) {
  const captionId = useId();
  const maximum = Math.max(1, ...bins.map(bin => bin.count));
  const pos = (bin: Bin) => ({x: g.left + (g.w * (bin.start + bin.end)) / 200, y: g.top + g.h * (1 - bin.count / maximum)});
  const xs = useMemo(() => bins.map(bin => g.left + (g.w * (bin.start + bin.end)) / 200), [bins, g]);
  const inspector = useInspector(bins.length, xs, g.width);
  const current = inspector.selected === null ? null : bins[inspector.selected];
  return (
    <div className="flex flex-col gap-2">
      <svg aria-describedby={captionId} aria-label={label + '. Выборка: ' + fmt(sample) + ' сессий' + KEYS} className="chart-svg" role="img" viewBox={'0 0 ' + g.width + ' ' + g.height} {...inspector.svgProps}>
        <Grid g={g} maximum={maximum} video={video} />
        {bins.map(bin => {
          const height = (g.h * bin.count) / maximum;
          return <rect key={bin.start} className="chart-bar" height={height} rx={1} width={Math.max(0.5, (g.w * (bin.end - bin.start)) / 100 - 0.6)} x={g.left + (g.w * bin.start) / 100} y={g.top + g.h - height} />;
        })}
        <Markers g={g} markers={[{value: median, className: 'chart-median', label: video.atLabel(median)}]} mobile={mobile} />
        <InspectorLayer
          bubble={current ? {axis: video.at((current.start + current.end) / 2) || showPct((current.start + current.end) / 2), head: showCount(current.count) + ' сессий', sub: video.span(current.start, current.end)} : null}
          g={g}
          mobile={mobile}
          point={current ? pos(current) : null}
        />
      </svg>
      <ChartCaption id={captionId} text={current ? video.span(current.start, current.end) + ' · ' + showCount(current.count) + ' сессий · ' + fmt((current.count / sample) * 100) + '% выборки' : null} />
    </div>
  );
}

export const DAILY_SERIES = [
  {key: 'clicks', label: 'Клики', cls: 'series-clicks'},
  {key: 'opens', label: 'Открытия', cls: 'series-opens'},
  {key: 'plays', label: 'Видео', cls: 'series-plays'},
  {key: 'completions', label: 'Досмотры', cls: 'series-completions'},
  {key: 'form_views', label: 'Форма', cls: 'series-form'},
] as const;

export function DailyChart({g, rows, timezone = 'Europe/Moscow', timezoneLabel = 'МСК'}: {g: Geometry; rows: DayRow[]; timezone?: string; timezoneLabel?: string}) {
  const captionId = useId();
  const values = rows.flatMap(row => DAILY_SERIES.map(s => finite(row[s.key])).filter((v): v is number => v !== null));
  const maximum = Math.max(1, ...values);
  const leadMax = Math.max(1, ...rows.map(row => row.leads || 0));
  const grouped = rows.length < 4; // a lonely dot per line says nothing for one to three days
  const slot = g.w / Math.max(1, rows.length);
  const x = (i: number) => (grouped ? g.left + slot * (i + 0.5) : g.left + g.w * (rows.length === 1 ? 0.5 : i / (rows.length - 1)));
  const xs = useMemo(() => rows.map((_, i) => x(i)), [rows, g]); // x() depends only on rows and g
  const inspector = useInspector(rows.length, xs, g.width);
  const current = inspector.selected === null ? null : rows[inspector.selected];
  const describe = (row: DayRow) =>
    shortDate(row.date, timezone) + ' ' + timezoneLabel + ' · Клики ' + showCount(row.clicks) + ' · Открытия ' + showCount(row.opens) + ' · Видео ' + showCount(row.plays) +
    ' · Досмотры ' + showCount(row.completions) + ' · Форма ' + showCount(row.form_views) + ' · Лиды ' + showCount(row.leads);
  const bar = Math.min(34, slot / (DAILY_SERIES.length + 2));
  const ticks = grouped ? rows.map((_, i) => i) : [...new Set([0, Math.floor((rows.length - 1) / 2), rows.length - 1])];
  return (
    <div className="flex flex-col gap-2">
      <svg aria-describedby={captionId} aria-label={'События по дням (' + timezoneLabel + ')' + KEYS} className="chart-svg" role="img" viewBox={'0 0 ' + g.width + ' ' + g.height} {...inspector.svgProps}>
        <Grid g={g} maximum={maximum} xLabels={false} />
        {grouped
          ? rows.map((row, i) => {
              const startX = g.left + slot * i + (slot - bar * DAILY_SERIES.length) / 2;
              return (
                <g key={row.date}>
                  {DAILY_SERIES.map((s, j) => {
                    const v = finite(row[s.key]);
                    if (v === null) return null;
                    const h = (g.h * v) / maximum;
                    return <rect key={s.key} className={'daily-bar ' + s.cls} height={Math.max(h, 0.5)} rx={3} width={Math.max(1, bar - 4)} x={startX + j * bar + 2} y={g.top + g.h - h} />;
                  })}
                  {row.leads !== null && (
                    <text className="daily-leads" textAnchor="middle" x={x(i)} y={g.top + 14}>
                      {'Лиды: ' + showCount(row.leads)}
                    </text>
                  )}
                </g>
              );
            })
          : (
            <>
              {rows.map((row, i) => {
                if (!row.leads) return null;
                const w = Math.max(3, Math.min(18, (g.w / rows.length) * 0.45)), h = (g.h * 0.28 * row.leads) / leadMax;
                return <rect key={row.date} className="lead-bar-svg" height={h} rx={2} width={w} x={x(i) - w / 2} y={g.top + g.h - h} />;
              })}
              {DAILY_SERIES.map(s => {
                let d = '', drawing = false;
                rows.forEach((row, i) => {
                  const v = finite(row[s.key]);
                  if (v === null) {
                    drawing = false;
                    return;
                  }
                  d += (drawing ? ' L' : ' M') + x(i) + ',' + (g.top + g.h * (1 - v / maximum));
                  drawing = true;
                });
                return d ? <path key={s.key} className={'chart-line ' + s.cls} d={d} /> : null;
              })}
            </>
          )}
        {ticks.map(i => (
          <text key={'t' + i} textAnchor={grouped || rows.length === 1 ? 'middle' : i === 0 ? 'start' : i === rows.length - 1 ? 'end' : 'middle'} x={x(i)} y={g.height - 8}>
            {shortDate(rows[i].date, timezone)}
          </text>
        ))}
        <InspectorLayer g={g} mobile={false} point={current ? {x: x(inspector.selected as number), y: grouped || finite(current.opens) === null ? null : g.top + g.h * (1 - (current.opens as number) / maximum)} : null} />
      </svg>
      <ChartCaption id={captionId} text={current ? describe(current) : null} />
    </div>
  );
}

export function Sparkline({points, label}: {points: {date: string; value: number | null}[]; label: string}) {
  const known = points.filter(point => count(point.value) !== null);
  if (points.length < 2 || !known.length) return null;
  const maximum = Math.max(1, ...known.map(point => point.value as number));
  let path = '', drawing = false;
  const dots = points.map((point, i) => {
    if (point.value === null) {
      drawing = false;
      return null;
    }
    const x = 3 + (194 * i) / (points.length - 1), y = 36 - (point.value / maximum) * 29;
    path += (drawing ? ' L' : ' M') + x + ',' + y;
    drawing = true;
    return <circle key={point.date} className="spark-dot" cx={x} cy={y} r={2} />;
  });
  return (
    <svg aria-label={label + ' по дням: ' + points.map(point => shortDate(point.date) + ' - ' + showCount(point.value)).join('; ')} className="h-9 w-full" role="img" viewBox="0 0 200 42">
      <path className="spark-line" d={path} />
      {dots}
    </svg>
  );
}

export function RadialDepth({value}: {value: number | null}) {
  if (pct(value) === null) return null;
  return (
    <svg aria-label={'Медианная глубина ' + showPct(value)} className="size-12" role="img" viewBox="0 0 64 64">
      <circle className="radial-track" cx={32} cy={32} r={25} />
      <circle className="radial-value" cx={32} cy={32} pathLength={100} r={25} strokeDasharray={value + ' 100'} transform="rotate(-90 32 32)" />
      <path className="radial-play" d="M28 23L41 32L28 41Z" />
    </svg>
  );
}
