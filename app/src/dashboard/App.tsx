import {useEffect, useState} from 'react';
import {presetRange, rangeCaption, rangeExpired, rollRange, todayInTz, type Range} from '../lib/dates';
import {useMeta} from '../lib/meta';
import {Catalog} from './Catalog';
import {useHashRoute, useRefreshTick} from './hooks';
import {OfferDetail} from './OfferDetail';
import {AppHeader, DemoBanner, PageHeading, PeriodToolbar, StatusLine, type Status} from './Shell';

export function App() {
  const meta = useMeta();
  const route = useHashRoute();
  const {tick, today, bump} = useRefreshTick(30000, meta.timezone);
  const [range, setRange] = useState<Range>(() => presetRange('today', todayInTz(new Date(), meta.timezone)));
  const [status, setStatus] = useState<Status>({text: 'Загрузка данных…'});
  const [busy, setBusy] = useState(false);

  // Preset periods follow the configured calendar across midnight.
  useEffect(() => {
    setRange(current => {
      const next = rollRange(current, today);
      return next.from === current.from && next.to === current.to ? current : next;
    });
  }, [today]);
  useEffect(() => {
    if (!route.key) document.title = 'Офферы · ' + meta.brandName;
  }, [route.key, meta.brandName]);

  const expired = rangeExpired(range, today);
  const detail = route.key !== null || route.invalid;
  return (
    <div className="min-h-dvh bg-background text-foreground">
      <a
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-surface focus:px-4 focus:py-2 focus:shadow-overlay"
        href="#main"
        onClick={event => {
          event.preventDefault();
          document.getElementById('main')?.focus();
        }}
      >
        К содержимому
      </a>
      <AppHeader meta={meta} report={setStatus} />
      <main className="flex w-full min-w-0 flex-col gap-5 px-4 py-6 outline-none md:px-8 md:py-8" id="main" tabIndex={-1}>
        {meta.demoMode && <DemoBanner activeKey={route.key} />}
        <PageHeading busy={busy} detail={detail} onRefresh={bump} />
        <PeriodToolbar expired={expired} meta={meta} range={range} today={today} onChange={setRange} />
        <StatusLine meta={meta} status={status} />
        {detail ? (
          <OfferDetail key={route.key ?? '#invalid'} expired={expired} meta={meta} offerKey={route.key} range={range} report={setStatus} setBusy={setBusy} tick={tick} />
        ) : (
          <Catalog expired={expired} meta={meta} range={range} report={setStatus} setBusy={setBusy} tick={tick} />
        )}
        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-separator pt-4 text-xs text-muted">
          <span>
            {meta.brandName} · {meta.brandSubtitle}
            {meta.demoMode && (
              <>
                {' · '}
                <a className="text-accent no-underline hover:underline" href="https://t.me/boostclicks" rel="noreferrer" target="_blank">
                  Telegram
                </a>
                {' · '}
                <a className="text-accent no-underline hover:underline" href="https://boostclicks.tech/" rel="noreferrer" target="_blank">
                  boostclicks.tech
                </a>
              </>
            )}
          </span>
          <span>{rangeCaption(range, meta.timezoneLabel, meta.timezone)}</span>
        </footer>
      </main>
    </div>
  );
}
