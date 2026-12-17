// Response shapes of backend/server.py. Every number may be missing or null:
// the UI shows "-" instead of inventing zeros.
export type Num = number | null | undefined;

export interface OfferIdentity {
  key: string;
  offer_id?: Num;
  offer_name?: string | null;
  status?: string | null;
}

export interface CatalogKeitaro {
  clicks?: Num;
  conversions?: Num;
  sales?: Num;
  rejected?: Num;
}

export interface CatalogItem extends OfferIdentity {
  opens?: Num;
  plays?: Num;
  last_seen?: Num;
  keitaro?: CatalogKeitaro | null;
}

export interface CatalogResponse {
  items: CatalogItem[];
  total: number;
  offset?: number;
  limit?: number;
  has_more?: boolean;
  generated_at?: Num;
  sync?: {status?: string; last_sync?: Num};
  keitaro_status?: string;
}

export interface Metrics {
  opens?: Num;
  plays?: Num;
  completions?: Num;
  form_views?: Num;
  form_submit?: Num;
  ended?: Num;
  conscious?: Num;
  active_sessions?: Num;
  previews?: Num;
  preview_heard?: Num;
  continued?: Num;
  play_rate?: Num;
  completion_rate?: Num;
  form_rate?: Num;
  median_watch_seconds?: Num;
  median_depth_pct?: Num;
  median_exit_pct?: Num;
  median_duration?: Num;
  watch_seconds?: Num;
  video_duration?: Num;
  video_duration_share?: Num;
}

export interface RetentionPoint {
  progress: number;
  viewers?: Num;
  rate?: Num;
}
export interface Bin {
  start: number;
  end: number;
  count: number;
}
export interface Distribution {
  sample_size?: Num;
  median_pct?: Num;
  bins?: Bin[];
}
export interface DailyPoint {
  date: string;
  opens?: Num;
  plays?: Num;
  completions?: Num;
  form_views?: Num;
}

export interface StatsResponse {
  offer: OfferIdentity;
  metrics: Metrics;
  charts: {
    retention: {sample_size?: Num; points?: RetentionPoint[]};
    markers?: {form_pct?: Num};
    depth: Distribution;
    exits: Distribution;
    daily: {points?: DailyPoint[]};
  };
  generated_at?: Num;
}

export interface KeitaroDay {
  date: string;
  clicks?: Num;
  conversions?: Num;
  sales?: Num;
  rejected?: Num;
  revenue?: Num;
  cost?: Num;
}
export interface KeitaroResponse {
  status: 'ready' | 'pending' | 'unavailable' | string;
  clicks?: Num;
  unique_clicks?: Num;
  conversions?: Num;
  leads?: Num;
  sales?: Num;
  rejected?: Num;
  revenue?: Num;
  cost?: Num;
  profit?: Num;
  daily?: KeitaroDay[];
  generated_at?: Num;
}

export interface LeadBucket {
  key?: string;
  label: string;
  sessions: number;
  conversions?: Num;
  sales?: Num;
  rejected?: Num;
  cr?: Num;
}
export interface LeadGroup {
  sessions?: Num;
  conversions?: Num;
  sales?: Num;
  cr?: Num;
}
export interface LeadsResponse {
  status: 'ready' | 'pending' | 'unavailable' | string;
  linked_sessions?: Num;
  conversions_total?: Num;
  conversions_linked?: Num;
  truncated?: boolean;
  buckets?: LeadBucket[];
  groups?: Partial<Record<'completed' | 'not_completed' | 'form_seen' | 'form_not_seen', LeadGroup>>;
  generated_at?: Num;
}
