import {Button, Chip, DateField, DateRangePicker, Label, Link, RangeCalendar, ToggleButton, ToggleButtonGroup} from '@heroui/react';
import {parseDate, type DateValue} from '@internationalized/date';
import {useEffect, useState, type ReactNode} from 'react';
import {post, resumePageRequests, stopPageRequests, type ApiError} from '../lib/api';
import {customRangeError, earliestDay, PRESETS, presetRange, rangeCaption, type Range} from '../lib/dates';
import {stamp} from '../lib/format';
import {DEMO_QUICK_OFFERS} from '../lib/demoData';
import {DEFAULT_META, type AppMeta} from '../lib/meta';
import {BrandMark, IconArrowLeft, IconClock, IconGrid, IconLogout, IconRefresh} from '../lib/icons';

export interface Status {
  text: string;
  error?: boolean;
  updated?: number | null;
}
export type Report = (status: Status) => void;

export function AppHeader({report, meta = DEFAULT_META}: {report: Report; meta?: AppMeta}) {
  const [leaving, setLeaving] = useState(false);
  async function logout() {
    setLeaving(true);
    stopPageRequests();
    try {
      await post('/logout', undefined, {own: true});
      location.assign('/_vsl/login');
    } catch (error) {
      if (!(error as ApiError).auth) {
        resumePageRequests();
        report({text: 'Не удалось завершить сеанс. Повторите выход.', error: true});
        setLeaving(false);
      }
    }
  }
  return (
    <header className="sticky top-0 z-30 border-b border-separator bg-surface/85 backdrop-blur supports-[backdrop-filter]:bg-surface/70">
      <div className="flex h-16 w-full items-center gap-3 px-4 md:px-8">
        <a className="flex items-center gap-3 rounded-lg focus-visible:outline-2 focus-visible:outline-accent" href="#/">
          <BrandMark size={34} />
          <span className="flex flex-col leading-tight">
            <span className="text-base font-semibold">{meta.brandName}</span>
            <span className="hidden text-xs text-muted sm:block">{meta.brandSubtitle}</span>
          </span>
        </a>
        <nav aria-label="Разделы" className="ml-2 hidden md:block">
          <Link className="inline-flex items-center gap-2 rounded-lg bg-default px-3 py-1.5 text-sm font-medium text-foreground no-underline" href="#/">
            <IconGrid size={16} />
            Офферы
          </Link>
        </nav>
        <div className="ml-auto flex items-center gap-2">
          {meta.demoMode && (
            <Chip color="accent" size="sm" variant="soft">
              <Chip.Label>Live Demo</Chip.Label>
            </Chip>
          )}
          <Chip className="hidden sm:inline-flex" size="sm" variant="soft">
            <IconClock size={14} />
            <Chip.Label>Время {meta.timezoneLabel}</Chip.Label>
          </Chip>
          {meta.demoMode ? (
            <a
              className="inline-flex h-8 items-center rounded-lg border border-border bg-surface px-3 text-xs font-medium text-foreground no-underline hover:bg-default"
              href="https://github.com/Leontev-E/vsl-analytics"
              rel="noreferrer"
              target="_blank"
            >
              GitHub
            </a>
          ) : (
            <Button isPending={leaving} size="sm" variant="ghost" onPress={logout}>
              <IconLogout size={16} />
              <span className="hidden sm:inline">Выйти</span>
              <span className="sr-only sm:hidden">Выйти</span>
            </Button>
          )}
        </div>
      </div>
    </header>
  );
}

export function DemoBanner({activeKey}: {activeKey: string | null}) {
  return (
    <section
      aria-label="Интерактивный обзор"
      className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-accent/25 bg-accent/5 px-4 py-3 text-sm"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-foreground">Интерактивный обзор:</span>
        <a
          className={
            'rounded-full px-2.5 py-1 text-xs font-medium no-underline transition ' +
            (activeKey === null ? 'bg-accent text-accent-foreground' : 'bg-surface text-foreground hover:bg-default')
          }
          href="#/"
        >
          Все офферы
        </a>
        {DEMO_QUICK_OFFERS.map(item => (
          <a
            key={item.key}
            className={
              'rounded-full px-2.5 py-1 text-xs font-medium no-underline transition ' +
              (activeKey === item.key ? 'bg-accent text-accent-foreground' : 'bg-surface text-foreground hover:bg-default')
            }
            href={'#/offers/' + encodeURIComponent(item.key)}
          >
            {item.label}
          </a>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
        <a className="font-medium text-accent no-underline hover:underline" href="https://t.me/boostclicks" rel="noreferrer" target="_blank">
          Канал @boostclicks
        </a>
        <a className="font-medium text-accent no-underline hover:underline" href="https://boostclicks.tech/" rel="noreferrer" target="_blank">
          boostclicks.tech
        </a>
      </div>
    </section>
  );
}

export function PageHeading({detail, busy, onRefresh}: {detail: boolean; busy: boolean; onRefresh: () => void}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1">
        {detail && (
          <Link className="inline-flex w-fit items-center gap-1.5 text-sm text-muted no-underline hover:text-foreground" href="#/">
            <IconArrowLeft size={16} />
            Все офферы
          </Link>
        )}
        {!detail && (
          <>
            <h1 className="text-3xl font-semibold tracking-tight">Офферы</h1>
            <p className="text-sm text-muted">Клики трекера, открытия, просмотр видео, форма и лиды по каждому лендингу.</p>
          </>
        )}
      </div>
      <Button isPending={busy} variant="secondary" onPress={onRefresh}>
        {!busy && <IconRefresh size={16} />}
        Обновить
      </Button>
    </div>
  );
}

export function PeriodToolbar({range, today, expired, onChange, meta = DEFAULT_META}: {range: Range; today: string; expired: boolean; onChange: (range: Range) => void; meta?: AppMeta}) {
  const [error, setError] = useState<string | null>(null);
  // Typing a date passes through invalid intermediate values (20.11 before the
  // end is changed); they stay in the field with a hint and apply once valid.
  const [draft, setDraft] = useState<{start: DateValue; end: DateValue} | null>(null);
  useEffect(() => setDraft(null), [range.from, range.to]);
  const message = error || (expired ? 'Выбранный период вышел за последние 30 дней. Укажите новую дату начала.' : null);
  return (
    <section aria-label="Период статистики" className="flex flex-col gap-2 rounded-2xl bg-surface p-3 shadow-surface md:p-4">
      <div className="flex flex-wrap items-center gap-3">
        <ToggleButtonGroup
          disallowEmptySelection
          aria-label="Быстрый выбор периода"
          className="max-w-full overflow-x-auto"
          selectedKeys={range.preset === 'custom' ? [] : [range.preset]}
          selectionMode="single"
          size="sm"
          onSelectionChange={keys => {
            const key = [...keys][0];
            if (typeof key !== 'string') return;
            setError(null);
            onChange(presetRange(key as (typeof PRESETS)[number]['id'], today));
          }}
        >
          {PRESETS.map((preset, i) => (
            <ToggleButton key={preset.id} id={preset.id}>
              {i > 0 && <ToggleButtonGroup.Separator />}
              {preset.label}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
        <DateRangePicker
          aria-label="Свой период"
          className="w-full sm:w-auto"
          isInvalid={!!message}
          maxValue={parseDate(today)}
          minValue={parseDate(earliestDay(today))}
          value={draft ?? {start: parseDate(range.from), end: parseDate(range.to)}}
          onChange={value => {
            if (!value) return;
            const from = value.start.toString(), to = value.end.toString();
            const problem = customRangeError(from, to, today);
            setError(problem);
            if (problem) setDraft(value);
            else if (from !== range.from || to !== range.to) onChange({from, to, preset: 'custom'});
            else setDraft(null);
          }}
        >
          <Label className="sr-only">Свой период</Label>
          <DateField.Group fullWidth>
            <DateField.Input slot="start">{segment => <DateField.Segment segment={segment} />}</DateField.Input>
            <DateRangePicker.RangeSeparator />
            <DateField.Input slot="end">{segment => <DateField.Segment segment={segment} />}</DateField.Input>
            <DateField.Suffix>
              <DateRangePicker.Trigger aria-label="Открыть календарь">
                <DateRangePicker.TriggerIndicator />
              </DateRangePicker.Trigger>
            </DateField.Suffix>
          </DateField.Group>
          <DateRangePicker.Popover>
            <RangeCalendar aria-label="Период статистики" maxValue={parseDate(today)} minValue={parseDate(earliestDay(today))}>
              <RangeCalendar.Header>
                <RangeCalendar.Heading />
                <RangeCalendar.NavButton slot="previous" />
                <RangeCalendar.NavButton slot="next" />
              </RangeCalendar.Header>
              <RangeCalendar.Grid>
                <RangeCalendar.GridHeader>{day => <RangeCalendar.HeaderCell>{day}</RangeCalendar.HeaderCell>}</RangeCalendar.GridHeader>
                <RangeCalendar.GridBody>{date => <RangeCalendar.Cell date={date} />}</RangeCalendar.GridBody>
              </RangeCalendar.Grid>
            </RangeCalendar>
          </DateRangePicker.Popover>
        </DateRangePicker>
        <span className="text-sm text-muted md:ml-auto">{rangeCaption(range, meta.timezoneLabel, meta.timezone)}</span>
      </div>
      {message && (
        <p className="text-sm text-danger" role="alert">
          {message}
        </p>
      )}
    </section>
  );
}

export function StatusLine({status, meta = DEFAULT_META}: {status: Status; meta?: AppMeta}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
      <p aria-live="polite" className={'flex items-center gap-2 ' + (status.error ? 'text-danger' : 'text-muted')} role="status">
        <span aria-hidden="true" className={'size-1.5 rounded-full ' + (status.error ? 'bg-danger' : 'bg-success')} />
        {status.text}
      </p>
      <p className="text-muted">{status.updated ? 'Обновлено ' + stamp(status.updated, meta.timezone, meta.timezoneLabel) : 'Даты и время: ' + meta.timezoneLabel}</p>
    </div>
  );
}

export function SectionCard({title, description, aside, children, className = ''}: {title: ReactNode; description?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string}) {
  return (
    <section className={'flex min-w-0 flex-col gap-4 rounded-2xl bg-surface p-4 shadow-surface md:p-6 ' + className}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h3 className="text-lg font-semibold tracking-tight md:text-xl">{title}</h3>
          {description && <p className="text-sm text-muted">{description}</p>}
        </div>
        {aside}
      </div>
      {children}
    </section>
  );
}
