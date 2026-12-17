import {Alert, Button, Chip, Skeleton} from '@heroui/react';
import {useEffect, useRef, useState} from 'react';
import {dailyRows, leadSpark, sparkValues} from '../lib/analysis';
import {isAbort, request, type ApiError} from '../lib/api';
import type {Range} from '../lib/dates';
import {clock, count, DASH, fmt, ratio, showCount, showPct, videoClock, videoSecondsOf} from '../lib/format';
import {DEFAULT_META, type AppMeta} from '../lib/meta';
import type {KeitaroResponse, LeadsResponse, StatsResponse} from '../lib/types';
import {RadialDepth, Sparkline} from './charts/charts';
import {useMediaQuery} from './hooks';
import {DailyPanel, Definitions, DistributionPanel, FunnelPanel, LeadsPanel, MetricCard, MoneyLine, RateNote, RetentionPanel, SecondaryStats} from './panels';
import {identity, rememberOffer} from './recent';
import type {Report} from './Shell';

interface Props {
  offerKey: string | null;
  range: Range;
  expired: boolean;
  tick: number;
  report: Report;
  setBusy: (busy: boolean) => void;
  meta?: AppMeta;
}

type TrackerState = {state: 'loading' | 'pending' | 'ready' | 'unavailable'; data: KeitaroResponse | null};
type LeadsState = {state: 'loading' | 'ready' | 'unavailable'; data: LeadsResponse | null};
type Failure = {title: string; text: string; retry: boolean} | null;

const TRACKER_RETRY = [1500, 3000, 6000, 12000];
const LEADS_RETRY = [1600, 3200, 6400, 12800];

export function OfferDetail(props: Props) {
  if (props.offerKey === null) return <UnknownRoute report={props.report} setBusy={props.setBusy} />;
  return <Offer {...props} offerKey={props.offerKey} />;
}

function UnknownRoute({report, setBusy}: {report: Report; setBusy: (busy: boolean) => void}) {
  useEffect(() => {
    setBusy(false);
    report({text: 'Проверьте ссылку.', error: true});
  }, [report, setBusy]);
  return (
    <Alert status="warning">
      <Alert.Indicator />
      <Alert.Content>
        <Alert.Title>Неизвестный адрес</Alert.Title>
        <Alert.Description>Вернитесь в каталог и выберите оффер.</Alert.Description>
      </Alert.Content>
    </Alert>
  );
}

function Offer({offerKey, range, expired, tick, report, setBusy, meta = DEFAULT_META}: Props & {offerKey: string}) {
  const mobile = useMediaQuery('(max-width: 640px)');
  const signature = [offerKey, range.from, range.to].join('|');
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [failure, setFailure] = useState<Failure>(null);
  const [retry, setRetry] = useState(0);
  const [tracker, setTracker] = useState<TrackerState>({state: 'loading', data: null});
  const [trackerRetry, setTrackerRetry] = useState(0);
  const [leads, setLeads] = useState<LeadsState>({state: 'loading', data: null});
  const loaded = useRef('');
  const heading = useRef<HTMLHeadingElement>(null);
  const params = new URLSearchParams({from: range.from, to: range.to, offer: offerKey}).toString();

  useEffect(() => {
    heading.current?.focus({preventScroll: true});
  }, []);

  // Own statistics. A soft refresh keeps the shown data until the new answer.
  useEffect(() => {
    if (expired) {
      setBusy(false);
      if (loaded.current !== signature) setFailure({title: 'Выберите новый период', text: 'Доступны последние 30 дней. Измените дату начала выше.', retry: false});
      report({text: loaded.current === signature ? 'Период нужно обновить. Показаны ранее загруженные данные.' : 'Период нужно обновить, чтобы загрузить данные.', error: true});
      return;
    }
    const controller = new AbortController();
    const keep = loaded.current === signature;
    if (!keep) {
      setStats(null);
      setFailure(null);
    }
    setBusy(true);
    report({text: 'Обновление статистики…'});
    request<StatsResponse>('/api/stats?' + params, controller.signal)
      .then(data => {
        if (!data || !data.offer || data.offer.key !== offerKey || !data.metrics || !data.charts) throw new Error('Некорректная статистика оффера');
        loaded.current = signature;
        setStats(data);
        setFailure(null);
        const video = videoClock(videoSecondsOf(data.metrics));
        report({
          text: video.seconds
            ? 'Досмотр: дошли до ' + video.at(95) + ' (последние 5% ролика) и посмотрели не меньше ' + video.at(70) + ' (70%)'
            : 'Досмотр: дошли до последних 5% ролика и посмотрели не меньше 70%',
          updated: data.generated_at ?? null,
        });
        rememberOffer(data.offer);
        const label = identity(data.offer);
        document.title = label.id + ' · ' + label.name + ' · VSL-аналитика';
      })
      .catch(error => {
        if (isAbort(error) || (error as ApiError).auth) return;
        report({text: keep ? 'Не удалось обновить данные. Показан предыдущий результат.' : 'Не удалось получить статистику.', error: true});
        if (!keep)
          setFailure(
            (error as ApiError).status === 404
              ? {title: 'Оффер не найден', text: 'Проверьте ссылку или вернитесь к каталогу. Если оффер подключён недавно, обновите каталог.', retry: true}
              : {title: 'Статистика недоступна', text: 'Не удалось получить данные за выбранный период. Попробуйте ещё раз.', retry: true},
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => controller.abort();
  }, [signature, params, offerKey, expired, tick, retry, report, setBusy]);

  // Tracker numbers come from a background report or S2S postbacks.
  useEffect(() => {
    if (expired) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    setTracker(current => (current.state === 'ready' && loaded.current === signature ? current : {state: 'loading', data: null}));
    const load = (attempt: number) => {
      request<KeitaroResponse>('/api/keitaro?' + params, controller.signal)
        .then(data => {
          if (data.status === 'ready' && (count(data.clicks) !== null || count(data.conversions) !== null)) setTracker({state: 'ready', data});
          else if (data.status === 'pending' && attempt < TRACKER_RETRY.length) {
            setTracker(current => (current.state === 'ready' ? current : {state: 'pending', data: null}));
            timer = setTimeout(() => load(attempt + 1), TRACKER_RETRY[attempt]);
          } else setTracker(current => (current.state === 'ready' ? current : {state: 'unavailable', data: null}));
        })
        .catch(error => {
          if (isAbort(error) || (error as ApiError).auth) return;
          setTracker(current => (current.state === 'ready' ? current : {state: 'unavailable', data: null}));
        });
    };
    load(0);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [signature, params, expired, tick, trackerRetry]);

  useEffect(() => {
    if (expired) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    setLeads(current => (current.state === 'ready' && loaded.current === signature ? current : {state: 'loading', data: null}));
    const load = (attempt: number) => {
      request<LeadsResponse>('/api/leads?' + params, controller.signal)
        .then(data => {
          if (data.status === 'ready') setLeads({state: 'ready', data});
          else if (data.status === 'pending' && attempt < LEADS_RETRY.length) timer = setTimeout(() => load(attempt + 1), LEADS_RETRY[attempt]);
          else setLeads(current => (current.state === 'ready' ? current : {state: 'unavailable', data: null}));
        })
        .catch(error => {
          if (isAbort(error) || (error as ApiError).auth) return;
          setLeads(current => (current.state === 'ready' ? current : {state: 'unavailable', data: null}));
        });
    };
    load(0);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [signature, params, expired, tick]);

  const m = stats?.metrics;
  const video = videoClock(videoSecondsOf(m));
  const t = tracker.state === 'ready' ? tracker.data : null;
  const label = stats ? identity(stats.offer) : null;
  const status = stats?.offer.status === 'active' ? 'В каталоге' : stats?.offer.status === 'inactive' ? 'Неактивен' : '';
  const openShare = t && m ? ratio(m.opens, t.clicks) : null;
  const cr = t ? ratio(t.conversions, t.clicks) : null, approve = t ? ratio(t.sales, t.conversions) : null;
  const daily = stats?.charts.daily.points;
  const depthAt = m ? video.at(m.median_depth_pct) : null;

  return (
    <section aria-labelledby="detail-title" className="flex min-w-0 flex-col gap-5">
      <div className="flex flex-wrap items-center gap-3">
        <Chip className="font-mono" color="accent" variant="soft">
          ID {label ? label.id : DASH}
        </Chip>
        <h2 ref={heading} className="min-w-0 text-2xl font-semibold tracking-tight outline-none md:text-3xl" id="detail-title" tabIndex={-1}>
          {label ? label.name : failure ? failure.title : 'Загрузка оффера…'}
        </h2>
        {status && (
          <Chip className="ml-auto" color={status === 'В каталоге' ? 'success' : 'default'} size="sm" variant="soft">
            {status}
          </Chip>
        )}
      </div>

      {failure && !stats && (
        <Alert status="danger">
          <Alert.Indicator />
          <Alert.Content>
            <Alert.Title>{failure.title}</Alert.Title>
            <Alert.Description>{failure.text}</Alert.Description>
          </Alert.Content>
          {failure.retry && (
            <Button size="sm" variant="secondary" onPress={() => setRetry(n => n + 1)}>
              Повторить
            </Button>
          )}
        </Alert>
      )}

      {!failure && !stats && (
        <div aria-busy="true" aria-label="Загрузка статистики" className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
          {Array.from({length: 7}, (_, i) => (
            <div key={i} className="flex flex-col gap-3 rounded-2xl bg-surface p-4 shadow-surface">
              <Skeleton className="h-3 w-2/3 rounded" />
              <Skeleton className="h-8 w-1/2 rounded-md" />
              <Skeleton className="h-3 w-3/4 rounded" />
            </div>
          ))}
        </div>
      )}

      {stats && m && (
        <>
          <div aria-label="Основные показатели" className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7" role="group">
            <MetricCard
              help="Все клики трекера по офферу за период, включая повторные. Часть людей закрывает страницу раньше, чем она загрузится, поэтому открытий всегда меньше."
              label="Клики трекера"
              note={
                tracker.state === 'ready' ? (count(t?.unique_clicks) !== null ? 'уникальных ' + showCount(t?.unique_clicks) : 'из трекера') :
                tracker.state === 'unavailable' ? (
                  <span className="flex items-center gap-2">
                    Недоступно
                    <Button size="sm" variant="ghost" onPress={() => setTrackerRetry(n => n + 1)}>
                      Повторить
                    </Button>
                  </span>
                ) : tracker.state === 'pending' ? 'Ожидаем трекер' : 'Загрузка…'
              }
              value={t ? showCount(t.clicks) : DASH}
            />
            <MetricCard
              help="Страница начала загружаться в браузере: сигнал уходит из начала страницы, ещё до стилей и видео. Каждая загрузка страницы считается отдельно."
              label="Открыли"
              note={openShare === null ? 'сессии страницы' : <span><strong className="font-semibold text-foreground">{fmt(Math.min(openShare, 100))}%</strong> от кликов</span>}
              tone="accent"
              value={showCount(m.opens)}
            >
              <Sparkline label="Открытия" points={sparkValues(daily, 'opens')} />
            </MetricCard>
            <MetricCard
              help="Сессии, где видео реально проигрывалось. Беззвучный автозапуск до включения звука не считается. Процент от открытий."
              label="Включили видео"
              note={<RateNote denominator={m.opens} suffix="от открытий" value={m.play_rate} />}
              value={showCount(m.plays)}
            >
              <Sparkline label="Запуски" points={sparkValues(daily, 'plays')} />
            </MetricCard>
            <MetricCard
              help="Медиана: какую долю ролика человек реально посмотрел. Перемотка не засчитывается, повторы не суммируются."
              label="Глубина"
              note={depthAt ? 'медиана · ' + depthAt + ' из ' + clock(video.seconds) : 'медиана просмотра'}
              value={showPct(m.median_depth_pct)}
            >
              <RadialDepth value={m.median_depth_pct ?? null} />
            </MetricCard>
            <MetricCard
              help="Дошли проигрыванием до последних 5% ролика и посмотрели не меньше 70% его длины. Перемотка в конец не считается. Процент от включивших видео."
              label="Досмотрели"
              note={<RateNote denominator={m.plays} suffix="от запусков" value={m.completion_rate} />}
              value={showCount(m.completions)}
            >
              <Sparkline label="Досмотры" points={sparkValues(daily, 'completions')} />
            </MetricCard>
            <MetricCard
              help="Форма заняла половину своей площади или половину экрана. Процент от открытий."
              label="Увидели форму"
              note={<RateNote denominator={m.opens} suffix="от открытий" value={m.form_rate} />}
              value={showCount(m.form_views)}
            >
              <Sparkline label="Показы формы" points={sparkValues(daily, 'form_views')} />
            </MetricCard>
            <MetricCard
              help="Все конверсии трекера по кликам этого периода: в ожидании, апрув и отказ. CR от кликов."
              label="Лиды трекера"
              note={
                t ? (
                  <span>
                    <strong className="font-semibold text-foreground">{cr === null ? DASH : 'CR ' + fmt(cr) + '%'}</strong>
                    {approve === null ? '' : ' · апрув ' + fmt(approve) + '%'}
                  </span>
                ) : (
                  DASH
                )
              }
              tone="success"
              value={t ? showCount(t.conversions) : DASH}
            >
              <Sparkline label="Лиды" points={leadSpark(daily, t)} />
            </MetricCard>
          </div>

          <div className="flex flex-col gap-4 rounded-2xl bg-surface p-4 shadow-surface md:p-5">
            <MoneyLine tracker={t} />
            <SecondaryStats m={m} />
          </div>

          {m.opens === 0 ? (
            <div className="flex flex-col items-center gap-2 rounded-2xl bg-surface px-6 py-12 text-center shadow-surface">
              <h3 className="text-base font-semibold">За этот период открытий пока нет</h3>
              <p className="max-w-md text-sm text-muted">Выберите другой период или дождитесь первых посетителей. Клики трекера выше считаются отдельно.</p>
            </div>
          ) : (
            <>
              <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(0,2fr)_minmax(20rem,1fr)]">
                <RetentionPanel mobile={mobile} stats={stats} video={video} />
                <FunnelPanel metrics={m} tracker={t} />
              </div>
              <LeadsPanel data={leads.data} state={leads.state} video={video} />
              <div className="grid min-w-0 gap-5 lg:grid-cols-2">
                <DistributionPanel chart={stats.charts.depth} kind="depth" mobile={mobile} video={video} />
                <DistributionPanel chart={stats.charts.exits} kind="exits" mobile={mobile} video={video} />
              </div>
              <DailyPanel meta={meta} mobile={mobile} rows={dailyRows(daily, t?.daily)} />
            </>
          )}
        </>
      )}
      <Definitions />
    </section>
  );
}
