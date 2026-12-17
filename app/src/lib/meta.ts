import {useEffect, useState} from 'react';

export interface AppMeta {
  brandName: string;
  brandSubtitle: string;
  trackerName: string;
  timezone: string;
  timezoneLabel: string;
  postbacksEnabled: boolean;
  demoMode: boolean;
}

export const IS_DEMO = import.meta.env.VITE_DEMO_MODE === '1';

export const DEFAULT_META: AppMeta = {
  brandName: 'VSL-аналитика',
  brandSubtitle: IS_DEMO ? 'Интерактивное демо' : 'Воронки и удержание',
  trackerName: 'Трекер',
  timezone: 'Europe/Moscow',
  timezoneLabel: 'МСК',
  postbacksEnabled: false,
  demoMode: IS_DEMO,
};

let cachedMeta: AppMeta | null = IS_DEMO ? DEFAULT_META : null;
let inflight: Promise<AppMeta> | null = null;

export function loadMeta(): Promise<AppMeta> {
  if (IS_DEMO) return Promise.resolve(DEFAULT_META);
  if (cachedMeta) return Promise.resolve(cachedMeta);
  if (inflight) return inflight;
  inflight = fetch('/_vsl/api/meta', {credentials: 'same-origin', cache: 'no-store'})
    .then(async res => {
      if (!res.ok) return DEFAULT_META;
      const d = (await res.json()) as Partial<Record<string, unknown>>;
      const next: AppMeta = {
        brandName: typeof d.brand_name === 'string' && d.brand_name ? d.brand_name : DEFAULT_META.brandName,
        brandSubtitle: typeof d.brand_subtitle === 'string' && d.brand_subtitle ? d.brand_subtitle : DEFAULT_META.brandSubtitle,
        trackerName: typeof d.tracker_name === 'string' && d.tracker_name ? d.tracker_name : DEFAULT_META.trackerName,
        timezone: typeof d.timezone === 'string' && d.timezone ? d.timezone : DEFAULT_META.timezone,
        timezoneLabel: typeof d.timezone_label === 'string' && d.timezone_label ? d.timezone_label : DEFAULT_META.timezoneLabel,
        postbacksEnabled: Boolean(d.postbacks_enabled),
        demoMode: false,
      };
      cachedMeta = next;
      return next;
    })
    .catch(() => DEFAULT_META);
  return inflight;
}

export function useMeta(): AppMeta {
  const [meta, setMeta] = useState<AppMeta>(() => cachedMeta || DEFAULT_META);
  useEffect(() => {
    let alive = true;
    loadMeta().then(next => {
      if (alive) setMeta(next);
    });
    return () => {
      alive = false;
    };
  }, []);
  return meta;
}
