import {Button, Chip, Disclosure, Meter, Popover, ToggleButton, ToggleButtonGroup} from '@heroui/react';
import {useState, type ReactNode} from 'react';
import {funnelSteps, inScope, largestDecline, RETENTION_SCOPES, retentionPoints, type DayRow, type ScopeId} from '../lib/analysis';
import {clock, count, DASH, finite, fmt, fmtDelta, money, pct, ratio, seconds, showCount, showPct, type VideoClock} from '../lib/format';
import {IconInfo} from '../lib/icons';
import {DEFAULT_META, type AppMeta} from '../lib/meta';
import type {Distribution, KeitaroResponse, LeadsResponse, Metrics, RetentionPoint, StatsResponse} from '../lib/types';
import {DAILY_SERIES, DailyChart, Heatstrip, Histogram, RetentionChart, type SelectRequest} from './charts/charts';
import {ChartEmpty, geometry} from './charts/core';
import {SectionCard} from './Shell';

export function HelpTip({label, children}: {label: string; children: ReactNode}) {
  return (
    <Popover>
      <Button isIconOnly aria-label={label} className="size-6 min-w-6 text-muted" size="sm" variant="ghost">
        <IconInfo size={15} />
      </Button>
      <Popover.Content className="max-w-72">
        <Popover.Dialog>
          <Popover.Arrow />
          <p className="text-sm">{children}</p>
        </Popover.Dialog>
      </Popover.Content>
    </Popover>
  );
}

export function MetricCard({label, help, value, note, tone, children}: {label: string; help: string; value: string; note?: ReactNode; tone?: 'accent' | 'success'; children?: ReactNode}) {
  return (
    <div className="flex min-w-0 flex-col gap-1 rounded-2xl bg-surface p-4 shadow-surface">
      <div className="flex items-center gap-1 text-sm text-muted">
        <span className="truncate">{label}</span>
        <HelpTip label={'Как считается: ' + label.toLowerCase()}>{help}</HelpTip>
      </div>
      <div className={'text-3xl font-semibold tabular-nums tracking-tight ' + (tone === 'accent' ? 'text-accent' : tone === 'success' ? 'text-success' : '')}>{value}</div>
      {note && <div className="text-xs text-muted">{note}</div>}
      {children && <div className="mt-auto pt-2">{children}</div>}
    </div>
  );
}

export function RateNote({value, denominator, suffix}: {value: unknown; denominator: unknown; suffix: string}) {
  const d = count(denominator);
  return (
    <span>
      <strong className="font-semibold text-foreground">{d !== null && d > 0 ? showPct(value) : DASH}</strong> {suffix}
    </span>
  );
}

export function MoneyLine({tracker}: {tracker: KeitaroResponse | null}) {
  if (!tracker || tracker.status !== 'ready') return null;
  const items: [string, string, string?][] = [
    ['Апрув', showCount(tracker.sales)],
    ['В ожидании', showCount(tracker.leads)],
    ['Отказ', showCount(tracker.rejected)],
    ['Доход', money(tracker.revenue)],
    ['Расход', money(tracker.cost)],
    ['Профит', money(tracker.profit), typeof tracker.profit === 'number' ? (tracker.profit < 0 ? 'text-danger' : 'text-success') : ''],
  ];
  return (
    <dl aria-label="Трекер" className="grid grid-cols-3 gap-x-6 gap-y-2 sm:grid-cols-6">
      {items.map(([label, value, cls]) => (
        <div key={label} className="flex flex-col">
          <dt className="text-xs text-muted">{label}</dt>
          <dd className={'text-sm font-semibold tabular-nums ' + (cls || '')}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function SecondaryStats({m}: {m: Metrics}) {
  const previews = count(m.previews), heard = ratio(m.preview_heard, m.previews), continued = count(m.continued);
  const items: [string, string][] = [
    ['Медиана просмотра', clock(m.median_watch_seconds)],
    ['Длина ролика', clock(m.median_duration)],
    ['Всего просмотрено', seconds(m.watch_seconds)],
    ['Включили сами', showCount(m.conscious)],
  ];
  if (previews && previews > 0) items.push(['Автозапуск без звука', showCount(previews) + (heard === null ? '' : ' · звук включили ' + fmt(heard) + '%')]);
  if (continued && continued > 0) items.push(['Продолжили с места остановки', showCount(continued)]);
  items.push(['Конец видео', showCount(m.ended)], ['Сейчас на странице', showCount(m.active_sessions)]);
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4 xl:grid-cols-8">
      {items.map(([label, value]) => (
        <div key={label} className="flex flex-col">
          <dt className="text-xs text-muted">{label}</dt>
          <dd className="text-sm font-semibold tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function RetentionPanel({stats, video, mobile}: {stats: StatsResponse; video: VideoClock; mobile: boolean}) {
  const [scope, setScope] = useState<ScopeId>('full');
  const [highlight, setHighlight] = useState<number | null>(null);
  const [request, setRequest] = useState<SelectRequest | null>(null);
  const chart = stats.charts.retention, exits = stats.charts.exits;
  const sample = count(chart.sample_size) ?? 0;
  const points = retentionPoints(chart.points);
  const ready = sample > 0 && points.some(point => pct(point.rate) !== null);
  const {start, end} = RETENTION_SCOPES.find(s => s.id === scope) ?? RETENTION_SCOPES[0];
  const focused = points.filter(point => inScope(point, start, end));
  const exit = exits && (count(exits.sample_size) ?? 0) > 0 ? pct(exits.median_pct) : null;
  const form = pct(stats.charts.markers?.form_pct);
  const decline = ready ? largestDecline(points) : null;
  const g = geometry('retention', mobile);
  const d = video.seconds;
  const copy =
    'Доля включивших видео, кто смотрел каждый участок' +
    (d ? '. Длина ролика ' + clock(d) + ', время указано по ролику' : (stats.metrics.video_duration ?? 0) > 0 ? '. Длина ролика в сессиях не совпадает (сбой замера), поэтому только проценты' : '');
  function pickFromStrip(point: RetentionPoint) {
    if (!inScope(point, start, end)) setScope('full');
    setHighlight(point.progress);
    setRequest(current => ({progress: point.progress, seq: (current ? current.seq : 0) + 1}));
  }
  return (
    <SectionCard
      aside={
        <Chip size="sm" variant="secondary">
          {showCount(sample) + ' сессий с начала ролика' + (sample > 0 && sample < 30 ? ' · мало данных, график неустойчив' : '')}
        </Chip>
      }
      description={copy}
      title="Удержание по ходу ролика"
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col">
          <span className="text-xs text-muted">Медиана глубины</span>
          <strong className="text-3xl font-semibold tabular-nums tracking-tight">{video.atLabel(stats.metrics.median_depth_pct)}</strong>
        </div>
        {decline && (
          <p className="flex flex-col border-l-2 border-warning pl-3 text-sm">
            <span className="text-xs text-muted">Самый заметный спад</span>
            <strong className="font-semibold">
              {video.at(decline.from) && video.at(decline.to) ? <span className="whitespace-nowrap">{video.at(decline.from)}–{video.at(decline.to)}</span> : null}
              {video.at(decline.from) ? ' · ' : ''}
              <span className="whitespace-nowrap">{fmt(decline.from)}–{fmt(decline.to)}% видео</span>
            </strong>
            <span className="text-xs text-muted">−{fmtDelta(decline.drop)} п.п. · выборка {fmt(sample)}</span>
          </p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted">Участок видео</span>
        <ToggleButtonGroup
          disallowEmptySelection
          aria-label="Участок видео для подробного просмотра"
          className="max-w-full"
          isDisabled={!ready}
          selectedKeys={[scope]}
          selectionMode="single"
          size="sm"
          onSelectionChange={keys => {
            const key = [...keys][0];
            if (typeof key === 'string') setScope(key as ScopeId);
          }}
        >
          {RETENTION_SCOPES.map((s, i) => (
            <ToggleButton key={s.id} aria-label={(d ? clock((s.start * d) / 100) + '–' + clock((s.end * d) / 100) + ', ' : '') + s.start + '–' + s.end + '% ролика'} id={s.id}>
              {i > 0 && <ToggleButtonGroup.Separator />}
              {d && !mobile ? clock((s.start * d) / 100) + '–' + clock((s.end * d) / 100) : s.start + '–' + s.end + '%'}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
      </div>
      {!ready ? (
        <ChartEmpty text="Нужны запуски с известной длительностью видео." title="Нет данных об удержании" />
      ) : !focused.length ? (
        <ChartEmpty text="Выберите другой участок видео." title="Нет данных на этом участке" />
      ) : (
        <RetentionChart
          end={end}
          exit={exit}
          form={form}
          g={g}
          mobile={mobile}
          points={focused}
          sample={sample}
          request={request}
          start={start}
          video={video}
          onHide={() => setHighlight(null)}
          onSelect={point => setHighlight(point.progress)}
        />
      )}
      {ready && (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-muted">
            <span>
              Карта просмотра <span className="opacity-70">по 1% ролика</span>
            </span>
            <span>реже → чаще</span>
          </div>
          <Heatstrip end={end} points={points} selectedProgress={highlight} start={start} video={video} onPick={pickFromStrip} />
        </div>
      )}
      <div className="flex flex-wrap justify-between gap-2 text-xs text-muted">
        <span className="flex items-center gap-2">
          <span aria-hidden="true" className="h-0.5 w-5 rounded bg-accent" /> Фактический просмотр
        </span>
        <span>{[exit === null ? '' : 'Медиана позиции ' + video.atLabel(exit), form === null ? '' : 'Форма ' + video.atLabel(form)].filter(Boolean).join(' · ')}</span>
      </div>
    </SectionCard>
  );
}

export function FunnelPanel({metrics, tracker}: {metrics: Metrics; tracker: KeitaroResponse | null}) {
  const {steps, base} = funnelSteps(metrics, tracker);
  return (
    <SectionCard description="От клика в трекере до апрува" title="Воронка">
      <ol className="flex flex-col gap-3">
        {steps.map((step, i) => (
          <li key={step.label} className="flex flex-col gap-1">
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <span className="flex items-baseline gap-2">
                <span className="font-mono text-xs text-muted">{String(i + 1).padStart(2, '0')}</span>
                <span>{step.label}</span>
              </span>
              <span className="text-xs text-muted">{step.share === null ? '' : fmt(step.share) + '% ' + step.basis}</span>
            </div>
            <strong className="text-xl font-semibold tabular-nums">{showCount(step.value)}</strong>
            {base > 0 && step.value !== null && (
              <Meter aria-label={step.label + ': ' + showCount(step.value)} color={i >= 6 ? 'success' : 'accent'} maxValue={Math.max(1, base, step.value)} size="sm" value={step.value}>
                <Meter.Track>
                  <Meter.Fill />
                </Meter.Track>
              </Meter>
            )}
          </li>
        ))}
      </ol>
      <p className="text-xs text-muted">Шаги считаются независимо: форму можно увидеть без досмотра, а лид в трекере приходит по клику, даже если сессия не записалась.</p>
    </SectionCard>
  );
}

const GROUPS = [
  ['completed', 'Досмотрели'],
  ['not_completed', 'Не досмотрели'],
  ['form_seen', 'Видели форму'],
  ['form_not_seen', 'Не видели форму'],
] as const;

export function LeadsPanel({state, data, video}: {state: 'loading' | 'ready' | 'unavailable'; data: LeadsResponse | null; video: VideoClock}) {
  const linked = count(data?.linked_sessions) ?? 0;
  const buckets = (data?.buckets ?? []).filter(b => b && typeof b.label === 'string' && count(b.sessions) !== null);
  const maxSessions = Math.max(1, ...buckets.map(b => b.sessions));
  const bestCr = Math.max(0, ...buckets.filter(b => b.sessions >= 20).map(b => finite(b.cr) ?? 0));
  let body: ReactNode;
  if (state === 'loading') body = <ChartEmpty busy title="Загрузка лидов…" />;
  else if (state === 'unavailable' || !data) body = <ChartEmpty text="Повторите обновление через минуту." title="Лиды трекера сейчас недоступны" />;
  else if (!linked) body = <ChartEmpty text="Связка по click ID / sub_id копится с новыми визитами. Выберите сегодняшний день или подождите." title="Связанных с кликами сессий пока нет" />;
  else
    body = (
      <>
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
          {GROUPS.map(([key, label]) => {
            const group = data.groups?.[key];
            if (!group || !count(group.sessions)) return null;
            return (
              <div key={key} className={'flex flex-col gap-0.5 rounded-xl p-3 ' + (key === 'completed' ? 'bg-success/10' : 'bg-surface-secondary')}>
                <span className="text-xs text-muted">{label}</span>
                <strong className="text-lg font-semibold tabular-nums">{finite(group.cr) === null ? DASH : 'CR ' + fmt(group.cr as number) + '%'}</strong>
                <span className="text-xs text-muted">
                  {showCount(group.conversions)} лидов из {showCount(group.sessions)}
                </span>
              </div>
            );
          })}
        </div>
        <div className="flex flex-col gap-3 sm:grid sm:grid-cols-[minmax(7rem,9rem)_1fr_4rem_4.5rem_4rem] sm:items-center sm:gap-x-4">
            {['Посмотрели', 'Сессии', '', 'Лиды', 'CR'].map((head, i) => (
              <span key={i} aria-hidden="true" className={'hidden text-xs text-muted sm:block ' + (i >= 2 ? 'text-right' : '')}>
                {head}
              </span>
            ))}
            {buckets.map(b => {
              const span = /^(\d+)-(\d+)$/.exec(String(b.key || ''));
              const when = span && video.at(+span[1]) && video.at(+span[2]) ? video.at(+span[1]) + '–' + video.at(+span[2]) : null;
              const conv = count(b.conversions) ?? 0;
              const best = (finite(b.cr) ?? 0) > 0 && b.cr === bestCr && b.sessions >= 20;
              return (
                <div
                  key={b.key ?? b.label}
                  aria-label={b.label + (when ? ' (' + when + ')' : '') + ': ' + showCount(b.sessions) + ' сессий, ' + showCount(b.conversions) + ' лидов, CR ' + (finite(b.cr) === null ? 'нет данных' : fmt(b.cr as number) + '%')}
                  className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1.5 rounded-xl bg-surface-secondary p-3 sm:contents"
                  role="group"
                >
                  <span className="flex flex-col">
                    <span className="text-sm font-medium">{b.label}</span>
                    {when && <span className="text-xs text-muted">{when}</span>}
                  </span>
                  <span className="text-right sm:hidden">
                    <Chip color={best ? 'success' : 'default'} size="sm" variant="soft">
                      {finite(b.cr) === null ? DASH : 'CR ' + fmt(b.cr as number) + '%'}
                    </Chip>
                  </span>
                  <svg aria-hidden="true" className="col-span-2 h-2.5 w-full sm:col-span-1" preserveAspectRatio="none" viewBox="0 0 100 10">
                    <rect className="lead-bar-track" height={10} rx={2} width={100} x={0} y={0} />
                    <rect className="lead-bar-fill" height={10} rx={2} width={Math.max(1.5, (b.sessions / maxSessions) * 100)} x={0} y={0} />
                    {conv > 0 && <rect className="lead-bar-conv" height={10} rx={2} width={Math.max(1, (conv / maxSessions) * 100)} x={0} y={0} />}
                  </svg>
                  <span className="col-span-2 text-xs text-muted sm:hidden">
                    {showCount(b.sessions)} сессий · {showCount(b.conversions)} лидов{count(b.sales) ? ' · апрув ' + showCount(b.sales) : ''}
                  </span>
                  <span className="hidden text-right text-sm tabular-nums sm:block">{showCount(b.sessions)}</span>
                  <span className="hidden flex-col items-end leading-tight sm:flex">
                    <strong className="text-sm tabular-nums">{showCount(b.conversions)}</strong>
                    <span className="text-xs text-muted">{count(b.sales) ? 'апрув ' + showCount(b.sales) : 'лидов'}</span>
                  </span>
                  <span className="hidden text-right sm:block">
                    <Chip color={best ? 'success' : 'default'} size="sm" variant="soft">
                      {finite(b.cr) === null ? DASH : fmt(b.cr as number) + '%'}
                    </Chip>
                  </span>
                </div>
              );
            })}
        </div>
      </>
    );
  const note = linked
    ? (linked < 300 ? 'Данных пока мало: CR по группам станет надёжным после нескольких сотен связанных сессий. ' : '') +
      'Сопоставлено лидов: ' + showCount(data?.conversions_linked) + ' из ' + showCount(data?.conversions_total) +
      '. Остальные пришли с визитов, где страница не успела отправить маячок, или без click ID. Лид в трекере обычно появляется с небольшой задержкой после клика.' +
      (data?.truncated ? ' Показаны первые 20 000 конверсий.' : '')
    : '';
  return (
    <SectionCard
      aside={
        <Chip size="sm" variant="secondary">
          {state === 'ready' ? showCount(linked) + ' сессий с кликом' : DASH}
        </Chip>
      }
      description="Сессии, связанные с кликом трекера, и их конверсии"
      title="Лиды по глубине просмотра"
    >
      {body}
      {note && <p className="text-xs text-muted">{note}</p>}
    </SectionCard>
  );
}

export function DistributionPanel({kind, chart, video, mobile}: {kind: 'depth' | 'exits'; chart: Distribution; video: VideoClock; mobile: boolean}) {
  const sample = count(chart?.sample_size) ?? 0, median = pct(chart?.median_pct);
  const bins = (chart?.bins ?? []).filter(bin => bin && pct(bin.start) !== null && pct(bin.end) !== null && bin.end > bin.start && count(bin.count) !== null);
  const depth = kind === 'depth';
  return (
    <SectionCard
      aside={
        <Chip size="sm" variant="secondary">
          Медиана {video.atLabel(median)}
        </Chip>
      }
      description={depth ? 'Сколько ролика реально посмотрели' : 'Последняя позиция в ролике у завершённых сессий'}
      title={depth ? 'Глубина просмотра' : 'Где остановились'}
    >
      {!(sample > 0) || !bins.length ? (
        <ChartEmpty text={depth ? 'Нужна известная длительность видео.' : 'Активные сессии не считаются выходами.'} title={depth ? 'Нет данных о глубине' : 'Нет завершённых наблюдений'} />
      ) : (
        <Histogram bins={bins} g={geometry('small', mobile)} label={depth ? 'Глубина просмотра' : 'Последняя наблюдаемая позиция'} median={median} mobile={mobile} sample={sample} video={video} />
      )}
      <div className="flex justify-between text-xs text-muted">
        <span>{showCount(sample)} сессий</span>
        <span>шаг 1%</span>
      </div>
    </SectionCard>
  );
}

export function DailyPanel({rows, mobile, meta = DEFAULT_META}: {rows: DayRow[]; mobile: boolean; meta?: AppMeta}) {
  const hasValues = rows.some(row => DAILY_SERIES.some(s => row[s.key] !== null));
  return (
    <SectionCard
      aside={
        <ul aria-label="Легенда" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
          {DAILY_SERIES.map(s => (
            <li key={s.key} className="flex items-center gap-1.5">
              <svg aria-hidden="true" className="h-2 w-5" viewBox="0 0 20 4">
                <line className={'chart-line ' + s.cls} x1={1} x2={19} y1={2} y2={2} />
              </svg>
              {s.label}
            </li>
          ))}
          <li className="flex items-center gap-1.5">
            <span aria-hidden="true" className="size-2.5 rounded-sm bg-success/70" />
            Лиды
          </li>
        </ul>
      }
      description={'Клики, открытия, видео и лиды по дням (' + meta.timezoneLabel + ')'}
      title="По дням"
    >
      {!rows.length || !hasValues ? <ChartEmpty text="Дни отображаются в часовом поясе панели." title="Нет событий по дням" /> : <DailyChart g={geometry('daily', mobile)} rows={rows} timezone={meta.timezone} timezoneLabel={meta.timezoneLabel} />}
    </SectionCard>
  );
}

export function Definitions() {
  return (
    <Disclosure>
      <Disclosure.Heading>
        <Button className="w-fit" slot="trigger" size="sm" variant="ghost">
          Как считаются показатели
          <Disclosure.Indicator />
        </Button>
      </Disclosure.Heading>
      <Disclosure.Content>
        <Disclosure.Body className="grid gap-4 rounded-2xl bg-surface p-4 text-sm leading-relaxed text-muted shadow-surface md:grid-cols-2 md:p-6">
          <p>
            Клики и лиды берутся из трекера (API или S2S-постбэки) по датам. Открытие фиксируется, когда страница начала загружаться в браузере. Разница между кликами и открытиями: люди, закрывшие страницу до загрузки, и браузеры без JavaScript. Для мобильного трафика это обычно 20–40% кликов.
          </p>
          <p>
            Досмотр: проигрывание дошло до последних 5% ролика, и посмотрено не меньше 70% его длины. Глубина и удержание считаются только по реально проигранным участкам. Если ролик сам запускается без звука, это превью: до включения звука оно не входит в запуски, глубину, удержание и досмотры. Такие сессии показаны в строке «Автозапуск без звука». Если зритель включил звук без перемотки на начало, беззвучная часть до этого считается просмотром. «–» означает, что данных для расчёта нет. Отправка формы на странице не подтверждает принятый лид: лиды и апрув берутся только из трекера.
          </p>
          <p>
            Если плеер лендинга предлагает вернувшемуся зрителю продолжить с места остановки, такая сессия начинается с середины ролика. Она входит в запуски, время просмотра и досмотры (если дошла до конца), но не входит в удержание, глубину и «где уходят»: иначе один человек считался бы дважды, второй раз как новый зритель с середины. В разборе лидов для неё берётся самая дальняя точка просмотра.
          </p>
          <p>
            Связь с лидами идёт по click ID / sub_id трекера. Поддерживаются Keitaro, Binom, RedTrack, Voluum, BeMob и любые кастомные трекеры через S2S-постбэки или адаптеры. Доступны последние 30 дней с учётом выбранного часового пояса.
          </p>
        </Disclosure.Body>
      </Disclosure.Content>
    </Disclosure>
  );
}
