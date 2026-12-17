import {useCallback, useEffect, useRef, useState} from 'react';
import {todayInTz} from '../lib/dates';

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => typeof matchMedia === 'function' && matchMedia(query).matches);
  useEffect(() => {
    if (typeof matchMedia !== 'function') return;
    const list = matchMedia(query);
    const update = () => setMatches(list.matches);
    update();
    list.addEventListener('change', update);
    return () => list.removeEventListener('change', update);
  }, [query]);
  return matches;
}

export interface Route {
  key: string | null;
  invalid: boolean;
}
export function parseRoute(hash: string): Route {
  const value = hash || '#/';
  const match = value.match(/^#\/offers\/([^/?#]+)$/);
  let key: string | null = null;
  try {
    if (match) key = decodeURIComponent(match[1]);
  } catch {
    key = null;
  }
  return {key, invalid: !['#/', '#'].includes(value) && !key};
}
export function routeFor(key: string): string {
  return '#/offers/' + encodeURIComponent(key);
}
export function useHashRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  useEffect(() => {
    const update = () => setRoute(parseRoute(location.hash));
    addEventListener('hashchange', update);
    return () => removeEventListener('hashchange', update);
  }, []);
  return route;
}

/**
 * Soft refresh tick: every 30 s while the tab is visible and on return to the
 * tab. The Moscow day is re-read on each tick so preset periods roll at midnight.
 */
export function useRefreshTick(intervalMs = 30000, timezone = 'Europe/Moscow'): {tick: number; today: string; bump: () => void} {
  const [tick, setTick] = useState(0);
  const [today, setToday] = useState(() => todayInTz(new Date(), timezone));
  useEffect(() => {
    setToday(todayInTz(new Date(), timezone));
  }, [timezone]);
  const bump = useCallback(() => {
    setToday(todayInTz(new Date(), timezone));
    setTick(n => n + 1);
  }, [timezone]);
  useEffect(() => {
    const timer = setInterval(() => {
      if (!document.hidden) bump();
    }, intervalMs);
    const visible = () => {
      if (!document.hidden) bump();
    };
    document.addEventListener('visibilitychange', visible);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [bump, intervalMs]);
  return {tick, today, bump};
}

export function readStored<T>(key: string, fallback: T, valid: (value: unknown) => value is T): T {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return fallback;
    const value: unknown = JSON.parse(raw);
    return valid(value) ? value : fallback;
  } catch {
    return fallback; // storage may be disabled in private sessions
  }
}
export function writeStored(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage may be disabled */
  }
}

/** Latest-value ref: async callbacks read current props without re-subscribing. */
export function useLatest<T>(value: T) {
  const ref = useRef(value);
  ref.current = value;
  return ref;
}
