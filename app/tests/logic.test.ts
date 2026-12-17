import {describe, expect, it} from 'vitest';
import {dailyRows, funnelSteps, inScope, largestDecline, retentionPoints} from '../src/lib/analysis';
import {customRangeError, earliestDay, presetRange, rangeCaption, rangeExpired, rollRange, shiftDate, todayMsk} from '../src/lib/dates';
import {clock, count, ratio, seconds, showCount, showPct, stamp, videoClock, videoSecondsOf} from '../src/lib/format';
import {catalogRow} from '../src/dashboard/Catalog';
import {parseRoute} from '../src/dashboard/hooks';

describe('format', () => {
  it('keeps missing data distinct from zero', () => {
    expect(showCount(0)).toBe('0');
    expect(showCount(null)).toBe('–');
    expect(showCount(undefined)).toBe('–');
    expect(showCount(-1)).toBe('–');
    expect(showPct(0)).toBe('0%');
    expect(showPct(101)).toBe('–');
    expect(count(Number.NaN)).toBeNull();
    expect(ratio(1, 0)).toBeNull();
    expect(ratio(3, 539)).toBe(0.6);
  });
  it('formats video clocks and durations', () => {
    expect(clock(354.8)).toBe('5:55');
    expect(clock(3725)).toBe('1:02:05');
    expect(seconds(42)).toBe('42 с');
    expect(seconds(305)).toBe('5 мин 5 с');
    expect(seconds(62832)).toBe('17 ч 27 мин');
    expect(stamp(0)).toBe('–');
    expect(stamp(1794762047)).toMatch(/МСК$/);
  });
  it('turns percent positions into video time only when the length is trusted', () => {
    expect(videoSecondsOf({video_duration: 988.3, video_duration_share: 92})).toBe(988.3);
    expect(videoSecondsOf({video_duration: 988.3, video_duration_share: 40})).toBeNull();
    const v = videoClock(988.3);
    expect(v.at(90)).toBe('14:49');
    expect(v.atLabel(56.1)).toBe('9:14 · 56,1%');
    expect(v.span(87, 89)).toBe('14:20–14:40 · 87–89%');
    const none = videoClock(null);
    expect(none.at(50)).toBeNull();
    expect(none.atLabel(50)).toBe('50%');
    expect(none.span(0, 1)).toBe('0–1%');
  });
});

describe('dates (Moscow calendar, 30 kept days)', () => {
  it('reads today in Moscow, not in the browser zone', () => {
    // 21:30 UTC is already the next day in Moscow (UTC+3)
    expect(todayMsk(new Date('2026-11-15T21:30:00Z'))).toBe('2026-11-16');
    expect(todayMsk(new Date('2026-11-15T20:59:00Z'))).toBe('2026-11-15');
  });
  it('builds presets and rolls them at midnight; custom periods stay', () => {
    expect(presetRange('yesterday', '2026-11-15')).toEqual({from: '2026-11-14', to: '2026-11-14', preset: 'yesterday'});
    expect(presetRange('7', '2026-11-15')).toEqual({from: '2026-11-09', to: '2026-11-15', preset: '7'});
    expect(presetRange('30', '2026-11-15').from).toBe('2026-10-17');
    expect(rollRange(presetRange('today', '2026-11-15'), '2026-11-16')).toEqual({from: '2026-11-16', to: '2026-11-16', preset: 'today'});
    const custom = {from: '2026-11-01', to: '2026-11-03', preset: 'custom' as const};
    expect(rollRange(custom, '2026-11-16')).toBe(custom);
  });
  it('validates custom periods and ages them out', () => {
    expect(customRangeError('2026-11-10', '2026-11-12', '2026-11-15')).toBeNull();
    expect(customRangeError('2026-11-12', '2026-11-10', '2026-11-15')).toMatch(/позже окончания/);
    expect(customRangeError('2026-11-10', '2026-11-16', '2026-11-15')).toMatch(/не позже сегодняшней/);
    expect(customRangeError(shiftDate(earliestDay('2026-11-15'), -1), '2026-11-15', '2026-11-15')).toMatch(/30 дней/);
    expect(customRangeError('2026-02-30', '2026-11-15', '2026-11-15')).toMatch(/правильном формате/);
    expect(rangeExpired({from: '2026-10-17', to: '2026-10-20', preset: 'custom'}, '2026-11-16')).toBe(true);
    expect(rangeExpired({from: '2026-10-17', to: '2026-10-20', preset: 'custom'}, '2026-11-15')).toBe(false);
    expect(rangeCaption({from: '2026-11-09', to: '2026-11-15', preset: '7'})).toBe('09.11 – 15.11 · МСК, включительно');
  });
});

describe('analysis', () => {
  it('finds the largest neighbour drop and keeps two decimals of meaning', () => {
    const points = retentionPoints([
      {progress: 2.5, rate: 80},
      {progress: 0.5, rate: 100},
      {progress: 1.5, rate: 93.8},
      {progress: 3.5, rate: null},
      {progress: 4.5, rate: 70},
    ]);
    expect(points.map(p => p.progress)).toEqual([0.5, 1.5, 2.5, 3.5, 4.5]);
    expect(largestDecline(points)).toEqual({from: 1, to: 3, drop: 13.799999999999997});
    expect(largestDecline([{progress: 0.5, rate: 50}, {progress: 1.5, rate: 49.99}])!.drop).toBeCloseTo(0.01);
  });
  it('scopes include the right edge only for the last quarter', () => {
    expect(inScope({progress: 25}, 0, 25)).toBe(false);
    expect(inScope({progress: 100}, 75, 100)).toBe(true);
  });
  it('days before the first open are no data, not zero, and tracker days join by date', () => {
    const rows = dailyRows(
      [{date: '2026-11-13', opens: 0, plays: 0}, {date: '2026-11-14', opens: 5, plays: 2}, {date: 'bad'}],
      [{date: '2026-11-14', clicks: 9, conversions: 1}],
    );
    expect(rows).toHaveLength(2);
    expect(rows[0]).toMatchObject({opens: null, plays: null, clicks: null, leads: null});
    expect(rows[1]).toMatchObject({opens: 5, plays: 2, clicks: 9, leads: 1});
  });
  it('funnel uses tracker only when its report is ready', () => {
    const m = {opens: 363, plays: 127, completions: 32, form_views: 30, form_submit: 3};
    const ready = funnelSteps(m, {status: 'ready', clicks: 539, conversions: 3, sales: 1});
    expect(ready.base).toBe(539);
    expect(ready.steps[1]).toMatchObject({label: 'Открыли страницу', value: 363, share: 67.3});
    expect(ready.steps[7]).toMatchObject({label: 'Апрув', value: 1, share: 33.3});
    const pending = funnelSteps(m, {status: 'pending', clicks: 539});
    expect(pending.base).toBe(363);
    expect(pending.steps[0].value).toBeNull();
  });
});

describe('catalog and routes', () => {
  it('shows tracker numbers only when present and never invents a share', () => {
    const row = catalogRow({key: 'a', offer_id: 101, offer_name: 'DE', opens: 363, plays: 127, last_seen: 1794762047, keitaro: {clicks: 539, conversions: 3, sales: 1}});
    expect(row).toMatchObject({id: '101', clicks: '539', opens: '363', openShare: '67,3% кликов', playShare: '35%', leads: '3', cr: 'CR 0,6%', hasLeads: true, sales: '1'});
    const bare = catalogRow({key: 'b', offer_id: 'x' as unknown as number, offer_name: '', opens: 0, keitaro: null});
    expect(bare).toMatchObject({id: '–', name: 'Название недоступно', clicks: '–', playShare: '–', leads: '–', openShare: ''});
  });
  it('parses hash routes strictly', () => {
    expect(parseRoute('')).toEqual({key: null, invalid: false});
    expect(parseRoute('#/')).toEqual({key: null, invalid: false});
    expect(parseRoute('#/offers/de-glucocare%20x')).toEqual({key: 'de-glucocare x', invalid: false});
    expect(parseRoute('#/offers/%E0%A4%A')).toEqual({key: null, invalid: true});
    expect(parseRoute('#/unknown')).toEqual({key: null, invalid: true});
  });
});
