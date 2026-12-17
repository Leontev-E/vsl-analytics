import {shortDate, validDate} from './format';

// All periods are Moscow calendar days, both ends included. The API keeps
// 30 days: today and the 29 days before it.
export type Preset = 'today' | 'yesterday' | '7' | '30' | 'custom';
export const PRESETS: {id: Exclude<Preset, 'custom'>; label: string}[] = [
  {id: 'today', label: 'Сегодня'},
  {id: 'yesterday', label: 'Вчера'},
  {id: '7', label: '7 дней'},
  {id: '30', label: '30 дней'},
];
export const KEPT_DAYS = 30;

export interface Range {
  from: string;
  to: string;
  preset: Preset;
}

export function todayInTz(now: Date = new Date(), timezone = 'Europe/Moscow'): string {
  const parts = new Intl.DateTimeFormat('en-CA', {timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit'}).formatToParts(now);
  return (['year', 'month', 'day'] as const).map(name => parts.find(part => part.type === name)!.value).join('-');
}
export function todayMsk(now: Date = new Date()): string {
  return todayInTz(now, 'Europe/Moscow');
}
export function shiftDate(value: string, days: number): string {
  const date = new Date(value + 'T12:00:00Z');
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}
export function earliestDay(today: string): string {
  return shiftDate(today, -(KEPT_DAYS - 1));
}
export function presetRange(preset: Exclude<Preset, 'custom'>, today: string): Range {
  if (preset === 'yesterday') {
    const day = shiftDate(today, -1);
    return {from: day, to: day, preset};
  }
  return {from: shiftDate(today, preset === '7' ? -6 : preset === '30' ? -29 : 0), to: today, preset};
}
/** A preset period follows the calendar: after Moscow midnight "today" is the new day. */
export function rollRange(range: Range, today: string): Range {
  return range.preset === 'custom' ? range : presetRange(range.preset, today);
}
export function customRangeError(from: string, to: string, today: string): string | null {
  if (!validDate(from) || !validDate(to)) return 'Укажите обе даты в правильном формате.';
  if (from > to) return 'Начало периода не может быть позже окончания.';
  if (to > today) return 'Выберите дату не позже сегодняшней.';
  if (from < earliestDay(today)) return 'Доступны последние 30 дней, включая сегодня.';
  return null;
}
/** A custom period ages out at Moscow midnight once its start leaves the 30-day window. */
export function rangeExpired(range: Range, today: string): boolean {
  return range.preset === 'custom' && range.from < earliestDay(today);
}
export function rangeCaption(range: Range, timezoneLabel = 'МСК', timezone = 'Europe/Moscow'): string {
  return shortDate(range.from, timezone) + (range.from === range.to ? '' : ' – ' + shortDate(range.to, timezone)) + ' · ' + timezoneLabel + ', включительно';
}
