import {count, pct, ratio, validDate} from './format';
import type {DailyPoint, KeitaroDay, KeitaroResponse, Metrics, RetentionPoint} from './types';

export const RETENTION_SCOPES = [
  {id: 'full', start: 0, end: 100},
  {id: '0', start: 0, end: 25},
  {id: '25', start: 25, end: 50},
  {id: '50', start: 50, end: 75},
  {id: '75', start: 75, end: 100},
] as const;
export type ScopeId = (typeof RETENTION_SCOPES)[number]['id'];

export function retentionPoints(points: RetentionPoint[] | undefined): RetentionPoint[] {
  return (Array.isArray(points) ? points : []).filter(point => point && pct(point.progress) !== null).slice().sort((a, b) => a.progress - b.progress);
}
export function inScope(point: RetentionPoint, start: number, end: number): boolean {
  return point.progress >= start && (end === 100 ? point.progress <= end : point.progress < end);
}

/** The largest drop between two neighbouring 1% bins with known rates. */
export function largestDecline(points: RetentionPoint[]): {from: number; to: number; drop: number} | null {
  let best: {from: number; to: number; drop: number} | null = null;
  points.forEach((point, i) => {
    const previous = points[i - 1];
    if (!previous || pct(point.rate) === null || pct(previous.rate) === null || Math.abs(point.progress - previous.progress - 1) > 0.001) return;
    const drop = (previous.rate as number) - (point.rate as number);
    if (drop > 0 && (!best || drop > best.drop)) best = {from: previous.progress - 0.5, to: point.progress + 0.5, drop};
  });
  return best;
}

export interface DayRow {
  date: string;
  clicks: number | null;
  opens: number | null;
  plays: number | null;
  completions: number | null;
  form_views: number | null;
  leads: number | null;
}
/**
 * Own daily counts joined with tracker days. Days before the first observed open
 * predate the page code: they are "no data", not zero.
 */
export function dailyRows(points: DailyPoint[] | undefined, trackerDaily: KeitaroDay[] | undefined): DayRow[] {
  const byDate = new Map((trackerDaily || []).filter(day => day && validDate(day.date)).map(day => [day.date, day]));
  const rows: DayRow[] = (Array.isArray(points) ? points : [])
    .filter(point => point && validDate(point.date))
    .map(point => {
      const kt = byDate.get(point.date);
      return {
        date: point.date,
        clicks: kt ? count(kt.clicks) : null,
        leads: kt ? count(kt.conversions) : null,
        opens: count(point.opens),
        plays: count(point.plays),
        completions: count(point.completions),
        form_views: count(point.form_views),
      };
    });
  const firstOpen = rows.findIndex(row => (row.opens ?? 0) > 0);
  if (firstOpen > 0) for (const row of rows.slice(0, firstOpen)) row.opens = row.plays = row.completions = row.form_views = null;
  return rows;
}

export interface FunnelStep {
  label: string;
  value: number | null;
  share: number | null;
  basis: string;
}
export function funnelSteps(metrics: Metrics, tracker: KeitaroResponse | null, trackerLabel = 'трекера'): {steps: FunnelStep[]; base: number} {
  const t = tracker && tracker.status === 'ready' ? tracker : null;
  const raw: [string, unknown, unknown, string][] = [
    ['Клики ' + trackerLabel, t ? t.clicks : null, null, ''],
    ['Открыли страницу', metrics.opens, t ? t.clicks : null, 'от кликов'],
    ['Включили видео', metrics.plays, metrics.opens, 'от открытий'],
    ['Досмотрели', metrics.completions, metrics.plays, 'от включивших'],
    ['Увидели форму', metrics.form_views, metrics.opens, 'от открытий'],
    ['Отправили форму', metrics.form_submit, metrics.form_views, 'от увидевших'],
    ['Лиды ' + trackerLabel, t ? t.conversions : null, t ? t.clicks : null, 'от кликов'],
    ['Апрув', t ? t.sales : null, t ? t.conversions : null, 'от лидов'],
  ];
  const steps = raw.map(([label, value, denominator, basis]) => ({label, value: count(value), share: ratio(value, denominator), basis}));
  const clicks = steps[0].value;
  return {steps, base: clicks !== null && clicks > 0 ? clicks : count(metrics.opens) ?? 0};
}

export function sparkValues(points: DailyPoint[] | undefined, field: keyof Omit<DailyPoint, 'date'>): {date: string; value: number | null}[] {
  return (Array.isArray(points) ? points : []).filter(point => point && validDate(point.date)).map(point => ({date: point.date, value: count(point[field])}));
}
export function leadSpark(points: DailyPoint[] | undefined, tracker: KeitaroResponse | null): {date: string; value: number | null}[] {
  if (!tracker || !Array.isArray(tracker.daily)) return [];
  const days = tracker.daily;
  return (Array.isArray(points) ? points : []).filter(point => point && validDate(point.date)).map(point => {
    const day = days.find(d => d.date === point.date);
    return {date: point.date, value: day ? count(day.conversions) : null};
  });
}

