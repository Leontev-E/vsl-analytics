import {shiftDate, todayMsk} from './dates';
import type {
  CatalogResponse,
  KeitaroDay,
  KeitaroResponse,
  LeadBucket,
  LeadsResponse,
  RetentionPoint,
  StatsResponse,
} from './types';

interface DemoOfferSpec {
  key: string;
  offer_id: number;
  offer_name: string;
  duration: number;
  formPct: number;
  dropAtPct: number;
  dropStrength: number;
  clicksPerDay: number;
  openRate: number;
  playRate: number;
  consciousShare: number;
  completionRate: number;
  formRate: number;
  submitRate: number;
  crClicks: number;
  approveRate: number;
  rejectRate: number;
  payout: number;
  cpc: number;
  previewsPerDay: number;
  previewHeardRate: number;
  continuedPerDay: number;
  lastSeenOffsetSec: number;
  highlightTag?: string;
}

const SPECS: DemoOfferSpec[] = [
  {
    key: 'de-glucocare-plus-vsl',
    offer_id: 101,
    offer_name: 'DE GlucoCare Plus - VSL HLS (18:40)',
    duration: 1120,
    formPct: 76,
    dropAtPct: 14,
    dropStrength: 11,
    clicksPerDay: 354,
    openRate: 0.76,
    playRate: 0.71,
    consciousShare: 0.94,
    completionRate: 0.34,
    formRate: 0.31,
    submitRate: 0.24,
    crClicks: 0.0298,
    approveRate: 0.62,
    rejectRate: 0.16,
    payout: 34,
    cpc: 0.52,
    previewsPerDay: 0,
    previewHeardRate: 0,
    continuedPerDay: 11,
    lastSeenOffsetSec: 42,
    highlightTag: 'Топ CR',
  },
  {
    key: 'pl-flexovita-pro-bunny',
    offer_id: 102,
    offer_name: 'PL FlexoVita Pro - Bunny Stream (15:10)',
    duration: 910,
    formPct: 68,
    dropAtPct: 22,
    dropStrength: 14,
    clicksPerDay: 234,
    openRate: 0.74,
    playRate: 0.64,
    consciousShare: 0.68,
    completionRate: 0.29,
    formRate: 0.27,
    submitRate: 0.21,
    crClicks: 0.025,
    approveRate: 0.56,
    rejectRate: 0.19,
    payout: 26,
    cpc: 0.38,
    previewsPerDay: 97,
    previewHeardRate: 0.679,
    continuedPerDay: 17,
    lastSeenOffsetSec: 115,
    highlightTag: 'Автоплей',
  },
  {
    key: 'fr-cardiobalance-mp4',
    offer_id: 103,
    offer_name: 'FR CardioBalance - Native MP4 (12:30)',
    duration: 750,
    formPct: 72,
    dropAtPct: 18,
    dropStrength: 24,
    clicksPerDay: 170,
    openRate: 0.73,
    playRate: 0.55,
    consciousShare: 0.89,
    completionRate: 0.19,
    formRate: 0.18,
    submitRate: 0.16,
    crClicks: 0.0135,
    approveRate: 0.5,
    rejectRate: 0.22,
    payout: 31,
    cpc: 0.44,
    previewsPerDay: 0,
    previewHeardRate: 0,
    continuedPerDay: 4,
    lastSeenOffsetSec: 230,
    highlightTag: 'Провал 2:15',
  },
  {
    key: 'it-visionmax-formula',
    offer_id: 104,
    offer_name: 'IT VisionMax Formula - Custom HLS (21:00)',
    duration: 1260,
    formPct: 81,
    dropAtPct: 9,
    dropStrength: 9,
    clicksPerDay: 140,
    openRate: 0.78,
    playRate: 0.73,
    consciousShare: 0.92,
    completionRate: 0.384,
    formRate: 0.36,
    submitRate: 0.17,
    crClicks: 0.0295,
    approveRate: 0.59,
    rejectRate: 0.17,
    payout: 32,
    cpc: 0.46,
    previewsPerDay: 0,
    previewHeardRate: 0,
    continuedPerDay: 8,
    lastSeenOffsetSec: 390,
  },
  {
    key: 'cz-dermactive-short',
    offer_id: 105,
    offer_name: 'CZ DermActive Relief - Short VSL (09:45)',
    duration: 585,
    formPct: 67,
    dropAtPct: 31,
    dropStrength: 10,
    clicksPerDay: 106,
    openRate: 0.8,
    playRate: 0.75,
    consciousShare: 0.95,
    completionRate: 0.42,
    formRate: 0.4,
    submitRate: 0.25,
    crClicks: 0.031,
    approveRate: 0.65,
    rejectRate: 0.14,
    payout: 24,
    cpc: 0.35,
    previewsPerDay: 18,
    previewHeardRate: 0.74,
    continuedPerDay: 0,
    lastSeenOffsetSec: 610,
  },
  {
    key: 'ro-jointshield-forte',
    offer_id: 106,
    offer_name: 'RO JointShield Forte - Bunny HLS (16:20)',
    duration: 980,
    formPct: 74,
    dropAtPct: 12,
    dropStrength: 16,
    clicksPerDay: 74,
    openRate: 0.75,
    playRate: 0.51,
    consciousShare: 0.79,
    completionRate: 0.22,
    formRate: 0.21,
    submitRate: 0.19,
    crClicks: 0.0173,
    approveRate: 0.52,
    rejectRate: 0.24,
    payout: 21,
    cpc: 0.28,
    previewsPerDay: 29,
    previewHeardRate: 0.48,
    continuedPerDay: 5,
    lastSeenOffsetSec: 1420,
  },
];

function enumerateDays(from: string, to: string): string[] {
  const days: string[] = [];
  let cur = from;
  for (let i = 0; i < 32; i++) {
    days.push(cur);
    if (cur >= to) break;
    cur = shiftDate(cur, 1);
  }
  return days;
}

function dayFactor(day: string, offerId: number): number {
  const seed = Number(day.replace(/-/g, '')) + offerId * 17;
  const wave = Math.sin(seed * 0.37) * 0.14 + Math.cos(seed * 0.19) * 0.08;
  return Math.max(0.68, Math.min(1.32, 1 + wave));
}

function aggregateOffer(spec: DemoOfferSpec, from: string, to: string) {
  const days = enumerateDays(from, to);
  const dailyRows = days.map(date => {
    const f = dayFactor(date, spec.offer_id);
    const clicks = Math.round(spec.clicksPerDay * f);
    const uniqueClicks = Math.round(clicks * 0.84);
    const opens = Math.round(clicks * spec.openRate);
    const plays = Math.round(opens * spec.playRate);
    const completions = Math.round(plays * spec.completionRate);
    const formViews = Math.round(opens * spec.formRate);
    const formSubmit = Math.round(formViews * spec.submitRate);
    const conversions = Math.max(0, Math.round(clicks * spec.crClicks));
    const sales = Math.round(conversions * spec.approveRate);
    const rejected = Math.min(conversions - sales, Math.round(conversions * spec.rejectRate));
    const leads = Math.max(0, conversions - sales - rejected);
    const revenue = Math.round(sales * spec.payout);
    const cost = Math.round(clicks * spec.cpc);
    return {
      date,
      clicks,
      uniqueClicks,
      opens,
      plays,
      completions,
      formViews,
      formSubmit,
      conversions,
      sales,
      rejected,
      leads,
      revenue,
      cost,
      previews: Math.round(spec.previewsPerDay * f),
      continued: Math.round(spec.continuedPerDay * f),
    };
  });

  const sum = <K extends keyof (typeof dailyRows)[number]>(k: K): number =>
    dailyRows.reduce((acc, r) => acc + (r[k] as number), 0);

  const clicks = sum('clicks');
  const unique_clicks = sum('uniqueClicks');
  const opens = sum('opens');
  const plays = sum('plays');
  const completions = sum('completions');
  const form_views = sum('formViews');
  const form_submit = sum('formSubmit');
  const conversions = sum('conversions');
  const sales = sum('sales');
  const rejected = sum('rejected');
  const leads = sum('leads');
  const revenue = sum('revenue');
  const cost = sum('cost');
  const previews = sum('previews');
  const preview_heard = Math.round(previews * spec.previewHeardRate);
  const continued = sum('continued');
  return {
    dailyRows,
    clicks,
    unique_clicks,
    opens,
    plays,
    completions,
    form_views,
    form_submit,
    conversions,
    sales,
    rejected,
    leads,
    revenue,
    cost,
    profit: revenue - cost,
    previews,
    preview_heard,
    continued,
  };
}

function buildRetention(spec: DemoOfferSpec, sampleSize: number): {
  points: RetentionPoint[];
  depthBins: {start: number; end: number; count: number}[];
  exitBins: {start: number; end: number; count: number}[];
  medianDepth: number;
  medianExit: number;
} {
  const rates: number[] = [];
  let r = 100;
  for (let i = 0; i < 100; i++) {
    if (i === 0) {
      r = 100;
    } else {
      let drop = 0.42 + (i < 10 ? 0.55 : i > spec.formPct ? 0.65 : 0.28);
      if (Math.abs(i - spec.dropAtPct) <= 1) {
        drop += i === spec.dropAtPct ? spec.dropStrength : spec.dropStrength * 0.28;
      }
      const targetFloor = spec.completionRate * 100;
      if (r - drop < targetFloor && i < 95) {
        drop = Math.max(0.08, (r - targetFloor) / Math.max(1, 96 - i));
      }
      r = Math.max(targetFloor * 0.92, r - drop);
    }
    rates.push(Math.round(r * 10) / 10);
  }

  const points: RetentionPoint[] = rates.map((rate, i) => ({
    progress: i + 0.5,
    rate,
    viewers: Math.max(1, Math.round((sampleSize * rate) / 100)),
  }));

  // Convert retention curve into normalized depth & exit histograms
  const rawDrops = rates.map((rate, i) => (i === 99 ? rate : Math.max(0, rate - rates[i + 1])));
  const totalDrop = rawDrops.reduce((a, b) => a + b, 0) || 1;
  const depthBins = rawDrops.map((d, i) => ({
    start: i,
    end: i + 1,
    count: Math.max(0, Math.round((d / totalDrop) * sampleSize)),
  }));
  const exitBins = depthBins.map((b, i) => ({
    start: b.start,
    end: b.end,
    count: i === 99 ? Math.max(0, Math.round(b.count * 0.35)) : b.count,
  }));

  let cum = 0;
  let medianDepth = 45;
  const half = depthBins.reduce((a, b) => a + b.count, 0) / 2;
  for (const b of depthBins) {
    cum += b.count;
    if (cum >= half) {
      medianDepth = b.start + 0.5;
      break;
    }
  }
  const medianExit = Math.max(5, Math.round((medianDepth - 2) * 10) / 10);
  return {points, depthBins, exitBins, medianDepth, medianExit};
}

function buildLeads(spec: DemoOfferSpec, totals: ReturnType<typeof aggregateOffer>): LeadsResponse {
  const linked = Math.max(1, Math.round(totals.opens * 0.86));
  const convTotal = totals.conversions;
  const convLinked = Math.max(0, Math.round(convTotal * 0.89));
  const weights = [
    {key: 'none', label: 'Не включали', sShare: 0.24, cShare: 0.03},
    {key: '0-10', label: '0–10%', sShare: 0.14, cShare: 0.04},
    {key: '10-25', label: '10–25%', sShare: 0.15, cShare: 0.06},
    {key: '25-50', label: '25–50%', sShare: 0.13, cShare: 0.1},
    {key: '50-75', label: '50–75%', sShare: 0.11, cShare: 0.21},
    {key: '75-90', label: '75–90%', sShare: 0.11, cShare: 0.27},
    {key: '90-101', label: '90–100%', sShare: 0.12, cShare: 0.29},
  ];
  const buckets: LeadBucket[] = weights.map(w => {
    const sessions = Math.max(1, Math.round(linked * w.sShare));
    const conversions = Math.round(convLinked * w.cShare);
    const sales = Math.round(conversions * spec.approveRate);
    const rejected = Math.min(conversions - sales, Math.round(conversions * spec.rejectRate));
    return {
      key: w.key,
      label: w.label,
      sessions,
      conversions,
      sales,
      rejected,
      cr: Math.round((conversions / sessions) * 10000) / 100,
    };
  });
  const completedSessions = Math.max(1, Math.round(totals.completions * 0.88));
  const notCompletedSessions = Math.max(1, linked - buckets[0].sessions - completedSessions);
  const completedConv = Math.round(convLinked * 0.42);
  const notCompletedConv = Math.max(0, convLinked - completedConv - (buckets[0].conversions ?? 0));
  const formSeenSessions = Math.max(1, Math.round(totals.form_views * 0.88));
  const formNotSeenSessions = Math.max(1, linked - formSeenSessions);
  const formSeenConv = Math.round(convLinked * 0.88);
  const formNotSeenConv = Math.max(0, convLinked - formSeenConv);
  return {
    status: 'ready',
    linked_sessions: linked,
    conversions_total: convTotal,
    conversions_linked: convLinked,
    truncated: false,
    buckets,
    groups: {
      completed: {
        sessions: completedSessions,
        conversions: completedConv,
        sales: Math.round(completedConv * spec.approveRate),
        cr: Math.round((completedConv / completedSessions) * 10000) / 100,
      },
      not_completed: {
        sessions: notCompletedSessions,
        conversions: notCompletedConv,
        sales: Math.round(notCompletedConv * spec.approveRate),
        cr: Math.round((notCompletedConv / notCompletedSessions) * 10000) / 100,
      },
      form_seen: {
        sessions: formSeenSessions,
        conversions: formSeenConv,
        sales: Math.round(formSeenConv * spec.approveRate),
        cr: Math.round((formSeenConv / formSeenSessions) * 10000) / 100,
      },
      form_not_seen: {
        sessions: formNotSeenSessions,
        conversions: formNotSeenConv,
        sales: Math.round(formNotSeenConv * spec.approveRate),
        cr: Math.round((formNotSeenConv / formNotSeenSessions) * 10000) / 100,
      },
    },
    generated_at: Math.floor(Date.now() / 1000),
  };
}

export const DEMO_QUICK_OFFERS = SPECS.filter(s => s.highlightTag).map(s => ({
  key: s.key,
  id: s.offer_id,
  label: `${s.offer_name.split(' - ')[0]} · ${s.highlightTag}`,
}));

export function demoRequest<T>(path: string): Promise<T> {
  const [pathname, rawQuery = ''] = path.split('?');
  const q = new URLSearchParams(rawQuery);
  const today = todayMsk();
  const from = q.get('from') || today;
  const to = q.get('to') || today;
  const nowSec = Math.floor(Date.now() / 1000);

  if (pathname === '/api/sync') {
    return Promise.resolve({status: 'ready'} as T);
  }

  if (pathname === '/api/offers') {
    const search = (q.get('q') || '').trim().toLowerCase();
    const sort = q.get('sort') || 'recent';
    const trafficOnly = q.get('traffic') !== '0';
    const limit = Math.max(1, Math.min(50, Number(q.get('limit') || 12)));
    const offset = Math.max(0, Number(q.get('offset') || 0));

    let items = SPECS.map(spec => {
      const agg = aggregateOffer(spec, from, to);
      return {
        key: spec.key,
        offer_id: spec.offer_id,
        offer_name: spec.offer_name,
        status: 'active',
        opens: agg.opens,
        plays: agg.plays,
        last_seen: nowSec - spec.lastSeenOffsetSec,
        keitaro: {
          clicks: agg.clicks,
          conversions: agg.conversions,
          sales: agg.sales,
          rejected: agg.rejected,
        },
      };
    });

    if (search) {
      items = items.filter(
        it =>
          String(it.offer_id).includes(search) ||
          it.offer_name.toLowerCase().includes(search) ||
          it.key.toLowerCase().includes(search),
      );
    }
    if (trafficOnly) {
      items = items.filter(it => it.opens > 0 || (it.keitaro?.clicks ?? 0) > 0);
    }

    items.sort((a, b) => {
      if (sort === 'clicks') return (b.keitaro?.clicks ?? 0) - (a.keitaro?.clicks ?? 0);
      if (sort === 'opens') return b.opens - a.opens;
      if (sort === 'conversions') return (b.keitaro?.conversions ?? 0) - (a.keitaro?.conversions ?? 0);
      if (sort === 'sales') return (b.keitaro?.sales ?? 0) - (a.keitaro?.sales ?? 0);
      return (b.last_seen ?? 0) - (a.last_seen ?? 0);
    });

    const resp: CatalogResponse = {
      items: items.slice(offset, offset + limit),
      total: items.length,
      offset,
      limit,
      has_more: offset + limit < items.length,
      generated_at: nowSec,
      sync: {status: 'ready', last_sync: nowSec - 18},
      keitaro_status: 'ready',
    };
    return Promise.resolve(resp as T);
  }

  const offerKey = q.get('offer') || '';
  const spec = SPECS.find(s => s.key === offerKey);
  if (!spec) {
    return Promise.reject(new Error('Offer not found in demo'));
  }
  const agg = aggregateOffer(spec, from, to);

  if (pathname === '/api/stats') {
    const sampleSize = Math.max(10, agg.plays - agg.continued);
    const {points, depthBins, exitBins, medianDepth, medianExit} = buildRetention(spec, sampleSize);
    const medianWatchSec = Math.round((medianDepth / 100) * spec.duration);
    const watchSeconds = Math.round(agg.plays * medianWatchSec * 1.15);
    const resp: StatsResponse = {
      offer: {key: spec.key, offer_id: spec.offer_id, offer_name: spec.offer_name, status: 'active'},
      metrics: {
        opens: agg.opens,
        plays: agg.plays,
        completions: agg.completions,
        form_views: agg.form_views,
        form_submit: agg.form_submit,
        ended: Math.round(agg.completions * 0.82),
        conscious: Math.round(agg.plays * spec.consciousShare),
        active_sessions: Math.max(3, Math.round((agg.opens / agg.dailyRows.length) * 0.04)),
        previews: agg.previews,
        preview_heard: agg.preview_heard,
        continued: agg.continued,
        play_rate: Math.round((agg.plays / Math.max(1, agg.opens)) * 1000) / 10,
        completion_rate: Math.round((agg.completions / Math.max(1, agg.plays)) * 1000) / 10,
        form_rate: Math.round((agg.form_views / Math.max(1, agg.opens)) * 1000) / 10,
        median_watch_seconds: medianWatchSec,
        median_depth_pct: medianDepth,
        median_exit_pct: medianExit,
        median_duration: spec.duration,
        video_duration: spec.duration,
        video_duration_share: 96,
        watch_seconds: watchSeconds,
      },
      charts: {
        retention: {sample_size: sampleSize, points},
        markers: {form_pct: spec.formPct},
        depth: {sample_size: sampleSize, median_pct: medianDepth, bins: depthBins},
        exits: {sample_size: Math.max(10, sampleSize - Math.round(agg.plays * 0.04)), median_pct: medianExit, bins: exitBins},
        daily: {
          points: agg.dailyRows.map(d => ({
            date: d.date,
            opens: d.opens,
            plays: d.plays,
            completions: d.completions,
            form_views: d.formViews,
          })),
        },
      },
      generated_at: nowSec,
    };
    return Promise.resolve(resp as T);
  }

  if (pathname === '/api/keitaro' || pathname === '/api/tracker') {
    const daily: KeitaroDay[] = agg.dailyRows.map(d => ({
      date: d.date,
      clicks: d.clicks,
      conversions: d.conversions,
      sales: d.sales,
      rejected: d.rejected,
      revenue: d.revenue,
      cost: d.cost,
    }));
    const resp: KeitaroResponse = {
      status: 'ready',
      clicks: agg.clicks,
      unique_clicks: agg.unique_clicks,
      conversions: agg.conversions,
      leads: agg.leads,
      sales: agg.sales,
      rejected: agg.rejected,
      revenue: agg.revenue,
      cost: agg.cost,
      profit: agg.profit,
      daily,
      generated_at: nowSec,
    };
    return Promise.resolve(resp as T);
  }

  if (pathname === '/api/leads') {
    return Promise.resolve(buildLeads(spec, agg) as T);
  }

  return Promise.reject(new Error('Unknown demo endpoint: ' + path));
}
