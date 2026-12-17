import {readStored, writeStored} from './hooks';
import type {OfferIdentity} from '../lib/types';

// Recently opened offers and catalog preferences live only in this browser.
export const RECENT_KEY = 'vsl-recent-offers-v2';
export const PREFS_KEY = 'vsl-catalog-prefs-v3';
export const SORTS = [
  {id: 'recent', label: 'По активности'},
  {id: 'clicks', label: 'По кликам'},
  {id: 'opens', label: 'По открытиям'},
  {id: 'conversions', label: 'По лидам'},
  {id: 'sales', label: 'По апрувам'},
] as const;
export type Sort = (typeof SORTS)[number]['id'];

export interface Label {
  key: string;
  id: string;
  name: string;
}
export function identity(offer: OfferIdentity): Label {
  return {
    key: typeof offer.key === 'string' ? offer.key : '',
    id: /^[1-9]\d*$/.test(String(offer.offer_id)) ? String(offer.offer_id) : '–',
    name: typeof offer.offer_name === 'string' && offer.offer_name ? offer.offer_name : 'Название недоступно',
  };
}

const isRecent = (value: unknown): value is Label[] =>
  Array.isArray(value) &&
  value.every(item => item && typeof item.key === 'string' && typeof item.id === 'string' && typeof item.name === 'string');
export function loadRecent(): Label[] {
  return readStored(RECENT_KEY, [] as Label[], isRecent).slice(0, 5);
}
export function rememberOffer(offer: OfferIdentity): Label[] {
  const item = identity(offer);
  if (!item.key) return loadRecent();
  const next = [item, ...loadRecent().filter(previous => previous.key !== item.key)].slice(0, 5);
  writeStored(RECENT_KEY, next);
  return next;
}

export interface Prefs {
  trafficOnly: boolean;
  sort: Sort;
}
const isPrefs = (value: unknown): value is Partial<Prefs> => !!value && typeof value === 'object';
export function loadPrefs(): Prefs {
  const saved = readStored(PREFS_KEY, {} as Partial<Prefs>, isPrefs);
  return {
    trafficOnly: typeof saved.trafficOnly === 'boolean' ? saved.trafficOnly : true,
    sort: SORTS.some(s => s.id === saved.sort) ? (saved.sort as Sort) : 'recent',
  };
}
export function savePrefs(prefs: Prefs): void {
  writeStored(PREFS_KEY, prefs);
}
