// Number, percent and time formatting shared by every panel. "-" / "–" always means
// "no data", never zero: missing values must not look like measured zeros.
const numberFormat = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 1});
const deltaFormat = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 2});
const moneyFormat = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 0});
const dayFormats = new Map<string, Intl.DateTimeFormat>();
const stampFormats = new Map<string, Intl.DateTimeFormat>();

function getDayFormat(tz: string): Intl.DateTimeFormat {
  let fmt = dayFormats.get(tz);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('ru-RU', {timeZone: tz, day: '2-digit', month: '2-digit'});
    dayFormats.set(tz, fmt);
  }
  return fmt;
}

function getStampFormat(tz: string): Intl.DateTimeFormat {
  let fmt = stampFormats.get(tz);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('ru-RU', {
      timeZone: tz, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
    });
    stampFormats.set(tz, fmt);
  }
  return fmt;
}

export const DASH = '–';

export function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}
export function count(value: unknown): number | null {
  const v = finite(value);
  return v === null ? null : Math.floor(v);
}
export function pct(value: unknown): number | null {
  const v = finite(value);
  return v !== null && v <= 100 ? v : null;
}
export const fmt = (value: number) => numberFormat.format(value);
export const fmtDelta = (value: number) => deltaFormat.format(value);
export function showCount(value: unknown): string {
  const v = count(value);
  return v === null ? DASH : fmt(v);
}
export function showPct(value: unknown): string {
  const v = pct(value);
  return v === null ? DASH : fmt(v) + '%';
}
/** Share in percent with one decimal, or null when either side is unknown or the whole is zero. */
export function ratio(part: unknown, whole: unknown): number | null {
  const p = count(part), w = count(whole);
  return p !== null && w !== null && w > 0 ? Math.round((p / w) * 1000) / 10 : null;
}
/** Rate as reported by the API, shown only when its denominator is known and positive. */
export function rate(value: unknown, denominator: unknown): string {
  const d = count(denominator);
  return d !== null && d > 0 ? showPct(value) : DASH;
}
export function money(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value) ? moneyFormat.format(value) : DASH;
}

export function validDate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value + 'T12:00:00Z');
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}
export function shortDate(value: unknown, timezone = 'Europe/Moscow'): string {
  return validDate(value) ? getDayFormat(timezone).format(new Date(value + 'T12:00:00Z')) : DASH;
}
export function stamp(value: unknown, timezone = 'Europe/Moscow', timezoneLabel = 'МСК'): string {
  const v = finite(value);
  return v === null || v === 0 ? DASH : getStampFormat(timezone).format(new Date(v * 1000)) + (timezoneLabel ? ' ' + timezoneLabel : '');
}
/** Duration in words: 42 с, 5 мин 3 с, 2 ч 10 мин. */
export function seconds(value: unknown): string {
  const v = finite(value);
  if (v === null) return DASH;
  const total = Math.round(v);
  if (total < 60) return fmt(v) + ' с';
  if (total < 3600) return Math.floor(total / 60) + ' мин ' + (total % 60) + ' с';
  return fmt(Math.floor(total / 3600)) + ' ч ' + Math.floor((total % 3600) / 60) + ' мин';
}
/** Video clock: 354.8 -> 5:55, 3725 -> 1:02:05. */
export function clock(value: unknown): string {
  const v = finite(value);
  if (v === null) return DASH;
  const total = Math.round(v), h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60);
  const sec = String(total % 60).padStart(2, '0');
  return h ? h + ':' + String(m).padStart(2, '0') + ':' + sec : m + ':' + sec;
}

/**
 * Video timestamps for percent positions. Each offer has one video, so
 * the dominant played length is its length; below half agreement the
 * measurement itself is suspect and only percents are shown.
 */
export interface VideoClock {
  seconds: number | null;
  at(value: unknown): string | null;
  atLabel(value: unknown): string;
  span(a: number, b: number): string;
}
export function videoClock(videoSeconds: number | null): VideoClock {
  const at = (value: unknown) => {
    const v = finite(value);
    return videoSeconds && v !== null ? clock((Math.min(v, 100) * videoSeconds) / 100) : null;
  };
  return {
    seconds: videoSeconds,
    at,
    atLabel: value => {
      const time = at(value);
      return time ? time + ' · ' + showPct(value) : showPct(value);
    },
    span: (a, b) => {
      const from = at(a), to = at(b);
      return (from && to ? from + '–' + to + ' · ' : '') + fmt(a) + '–' + fmt(b) + '%';
    },
  };
}
export function videoSecondsOf(metrics: {video_duration?: unknown; video_duration_share?: unknown} | null | undefined): number | null {
  if (!metrics) return null;
  const d = finite(metrics.video_duration), share = finite(metrics.video_duration_share);
  return d !== null && d > 0 && share !== null && share >= 50 ? d : null;
}
