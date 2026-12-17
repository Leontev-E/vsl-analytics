import {Button, Chip, EmptyState, Label, ListBox, Pagination, SearchField, Select, Skeleton, Switch, Table} from '@heroui/react';
import {useEffect, useRef, useState} from 'react';
import {isAbort, post, request, type ApiError} from '../lib/api';
import type {Range} from '../lib/dates';
import {count, DASH, fmt, ratio, showCount, stamp} from '../lib/format';
import {IconChevronRight, IconSync} from '../lib/icons';
import {DEFAULT_META, type AppMeta} from '../lib/meta';
import type {CatalogItem, CatalogResponse} from '../lib/types';
import {routeFor} from './hooks';
import {identity, loadPrefs, loadRecent, savePrefs, SORTS, type Prefs, type Sort} from './recent';
import type {Report} from './Shell';

const LIMIT = 12;

interface Props {
  range: Range;
  expired: boolean;
  tick: number;
  report: Report;
  setBusy: (busy: boolean) => void;
  meta?: AppMeta;
}

type Phase = 'loading' | 'ready' | 'error' | 'expired';

interface Row {
  key: string;
  id: string;
  name: string;
  clicks: string;
  opens: string;
  openShare: string;
  playShare: string;
  plays: string;
  leads: string;
  cr: string;
  hasLeads: boolean;
  sales: string;
  last: string;
  aria: string;
}

export function catalogRow(offer: CatalogItem, meta: AppMeta = DEFAULT_META): Row {
  const label = identity(offer);
  const kt = offer.keitaro && typeof offer.keitaro === 'object' ? offer.keitaro : null;
  const openShare = kt ? ratio(offer.opens, kt.clicks) : null;
  const playShare = ratio(offer.plays, offer.opens);
  const cr = kt && count(kt.clicks) && count(kt.conversions) !== null ? ratio(kt.conversions, kt.clicks) : null;
  return {
    key: label.key,
    id: label.id,
    name: label.name,
    clicks: kt ? showCount(kt.clicks) : DASH,
    opens: showCount(offer.opens),
    openShare: openShare === null ? '' : fmt(Math.min(openShare, 100)) + '% кликов',
    playShare: playShare === null ? DASH : fmt(playShare) + '%',
    plays: count(offer.plays) ? showCount(offer.plays) + ' сессий' : '',
    leads: kt ? showCount(kt.conversions) : DASH,
    cr: cr === null ? '' : 'CR ' + fmt(cr) + '%',
    hasLeads: !!kt && (count(kt.conversions) ?? 0) > 0,
    sales: kt ? showCount(kt.sales) : DASH,
    last: stamp(offer.last_seen, meta.timezone, meta.timezoneLabel),
    aria:
      'ID ' + label.id + ' · ' + label.name + '. Клики: ' + (kt ? showCount(kt.clicks) : 'нет данных') +
      ', открытия: ' + showCount(offer.opens) + ', лиды: ' + (kt ? showCount(kt.conversions) : 'нет данных'),
  };
}

function pageList(page: number, pages: number): (number | 'gap')[] {
  if (pages <= 7) return Array.from({length: pages}, (_, i) => i + 1);
  const list: (number | 'gap')[] = [1];
  if (page > 3) list.push('gap');
  for (let i = Math.max(2, page - 1); i <= Math.min(pages - 1, page + 1); i++) list.push(i);
  if (page < pages - 2) list.push('gap');
  list.push(pages);
  return list;
}

function Num({main, sub, tone}: {main: string; sub?: string; tone?: 'success' | 'muted'}) {
  return (
    <span className="flex flex-col items-end leading-tight">
      <span className={'font-semibold tabular-nums ' + (tone === 'success' ? 'text-success' : tone === 'muted' ? 'text-muted' : '')}>{main}</span>
      {sub && <span className="text-xs text-muted">{sub}</span>}
    </span>
  );
}

export function Catalog({range, expired, tick, report, setBusy, meta = DEFAULT_META}: Props) {
  const [prefs, setPrefs] = useState<Prefs>(loadPrefs);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<CatalogResponse | null>(null);
  // The count label describes the filter the shown data was loaded with.
  const [loadedFilter, setLoadedFilter] = useState({search: '', trafficOnly: true});
  const [phase, setPhase] = useState<Phase>('loading');
  const [poll, setPoll] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const recent = useState(loadRecent)[0];
  const polls = useRef({sync: 0, kt: 0});
  const loadedKey = useRef('');
  const revealPage = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);

  // Typing waits 240 ms; the list shows a loading state meanwhile.
  useEffect(() => {
    const timer = setTimeout(() => setSearch(query.trim()), 240);
    return () => clearTimeout(timer);
  }, [query]);
  useEffect(() => setOffset(0), [search, range.from, range.to, prefs.sort, prefs.trafficOnly]);

  const key = [range.from, range.to, search, offset, prefs.sort, prefs.trafficOnly].join('|');
  useEffect(() => {
    if (expired) {
      setPhase('expired');
      setBusy(false);
      report({text: data ? 'Период нужно обновить. Показаны ранее загруженные данные.' : 'Период нужно обновить, чтобы загрузить данные.', error: true});
      return;
    }
    const controller = new AbortController();
    const soft = loadedKey.current === key;
    if (!soft) setPhase('loading');
    setBusy(true);
    report({text: 'Обновление каталога…'});
    let timer: ReturnType<typeof setTimeout> | undefined;
    const params = new URLSearchParams({
      from: range.from, to: range.to, q: search, offset: String(offset), limit: String(LIMIT),
      sort: prefs.sort, traffic: prefs.trafficOnly ? '1' : '0',
    });
    request<CatalogResponse>('/api/offers?' + params, controller.signal)
      .then(response => {
        if (!response || !Array.isArray(response.items) || count(response.total) === null) throw new Error('Некорректный ответ каталога');
        const total = count(response.total) ?? 0;
        if (total > 0 && offset >= total) {
          setOffset(Math.floor((total - 1) / LIMIT) * LIMIT);
          return;
        }
        loadedKey.current = key;
        setData(response);
        setLoadedFilter({search, trafficOnly: prefs.trafficOnly});
        setPhase('ready');
        const pending = response.sync?.status === 'pending';
        report({text: pending ? 'Каталог обновляется. Новые офферы появятся автоматически.' : 'Показатели за выбранный период · диагностические сессии исключены', updated: response.generated_at ?? null});
        // New offers and Keitaro numbers arrive from background jobs: re-read a few times.
        if (!pending) polls.current.sync = 0;
        if (pending && polls.current.sync < 5) {
          polls.current.sync++;
          timer = setTimeout(() => setPoll(n => n + 1), 3000);
        } else if (response.keitaro_status === 'pending' && polls.current.kt < 3) {
          polls.current.kt++;
          timer = setTimeout(() => setPoll(n => n + 1), 2500);
        } else if (response.keitaro_status !== 'pending') polls.current.kt = 0;
        if (revealPage.current) {
          revealPage.current = false;
          heading.current?.focus({preventScroll: true});
          heading.current?.scrollIntoView({block: 'start'});
        }
      })
      .catch(error => {
        if (isAbort(error) || (error as ApiError).auth) return;
        report({text: 'Не удалось обновить каталог. Повторите запрос.', error: true});
        if (!soft) setPhase('error');
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false);
      });
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
    // `data` is read only to word the expired-period message, not a trigger.
  }, [key, expired, tick, poll, report, setBusy]);

  function updatePrefs(next: Prefs) {
    setPrefs(next);
    savePrefs(next);
  }
  async function sync() {
    setSyncing(true);
    polls.current.sync = 0;
    try {
      await post('/api/sync');
      report({text: 'Каталог обновляется…'});
      setPoll(n => n + 1);
    } catch (error) {
      if (!(error as ApiError).auth) report({text: 'Не удалось запросить обновление каталога.', error: true});
    } finally {
      setSyncing(false);
    }
  }
  function goTo(page: number) {
    revealPage.current = true;
    setOffset((page - 1) * LIMIT);
  }

  const typing = query.trim() !== search;
  const items = (data?.items ?? []).filter(item => item && typeof item.key === 'string').slice(0, LIMIT);
  const rows = items.map(item => catalogRow(item, meta));
  const total = count(data?.total) ?? 0;
  const loading = phase === 'loading' || typing;
  const page = Math.floor(offset / LIMIT) + 1, pages = Math.max(1, Math.ceil(total / LIMIT));
  // A new filter or page shows "loading" until its own answer arrives: the old
  // total must not appear under the new filter's label.
  const pendingNew = typing || (phase === 'loading' && loadedKey.current !== key);
  const countText =
    phase === 'expired' ? 'Период недоступен' : pendingNew || !data ? 'Загрузка каталога…' : phase === 'error' ? 'Данные не загружены' :
    (loadedFilter.search ? 'Найдено: ' : loadedFilter.trafficOnly ? 'С трафиком за период: ' : 'Подключено: ') + fmt(total);

  let empty: {title: string; text: string; retry?: boolean} | null = null;
  if (phase === 'expired') empty = {title: 'Выберите новый период', text: 'Доступны последние 30 дней. Измените дату начала выше.'};
  else if (phase === 'error') empty = {title: 'Каталог недоступен', text: 'Не удалось получить список офферов. Попробуйте ещё раз.', retry: true};
  else if (!loading && !rows.length)
    empty = search
      ? {title: 'Ничего не найдено', text: 'Измените ID или название в поиске.'}
      : prefs.trafficOnly
        ? {title: 'За этот период трафика нет', text: 'Выключите «Только с трафиком», чтобы увидеть все подключённые офферы.'}
        : {title: 'Каталог пока пуст', text: 'Новые офферы появятся после первого визита на лендинг с подключённым кодом.'};

  return (
    <section aria-labelledby="catalog-heading" className="flex min-w-0 flex-col gap-4 rounded-2xl bg-surface p-4 shadow-surface md:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 ref={heading} className="text-xl font-semibold tracking-tight outline-none" id="catalog-heading" tabIndex={-1}>
            Выберите оффер
          </h2>
          <p className="text-sm text-muted">{countText}</p>
        </div>
        <Button isPending={syncing} size="sm" variant="ghost" onPress={sync}>
          {!syncing && <IconSync size={16} />}
          Проверить новые офферы
        </Button>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <SearchField aria-label="Поиск по ID или названию" className="w-full md:w-80" value={query} onChange={setQuery}>
          <SearchField.Group>
            <SearchField.SearchIcon />
            <SearchField.Input maxLength={160} placeholder="ID или название" />
            <SearchField.ClearButton />
          </SearchField.Group>
        </SearchField>
        <Switch isSelected={prefs.trafficOnly} onChange={value => updatePrefs({...prefs, trafficOnly: value})}>
          <Switch.Content>
            <Switch.Control>
              <Switch.Thumb />
            </Switch.Control>
            Только с трафиком
          </Switch.Content>
        </Switch>
        <Select
          aria-label="Сортировка"
          className="w-full sm:w-56 md:ml-auto"
          value={prefs.sort}
          onChange={value => {
            if (typeof value === 'string' && SORTS.some(s => s.id === value)) updatePrefs({...prefs, sort: value as Sort});
          }}
        >
          <Label className="sr-only">Сортировка</Label>
          <Select.Trigger>
            <Select.Value />
            <Select.Indicator />
          </Select.Trigger>
          <Select.Popover>
            <ListBox>
              {SORTS.map(sort => (
                <ListBox.Item key={sort.id} id={sort.id} textValue={sort.label}>
                  {sort.label}
                  <ListBox.ItemIndicator />
                </ListBox.Item>
              ))}
            </ListBox>
          </Select.Popover>
        </Select>
      </div>

      {recent.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-muted">Недавние</span>
          {recent.map(item => (
            <a key={item.key} className="max-w-full rounded-full focus-visible:outline-2 focus-visible:outline-accent" href={routeFor(item.key)} title={item.name}>
              <Chip className="max-w-[18rem]" size="sm" variant="secondary">
                <Chip.Label className="truncate">
                  {item.id} · {item.name}
                </Chip.Label>
              </Chip>
            </a>
          ))}
        </div>
      )}

      {empty ? (
        <EmptyState className="flex flex-col items-center gap-2 rounded-xl bg-surface-secondary px-6 py-12 text-center">
          <h3 className="text-base font-semibold">{empty.title}</h3>
          <p className="max-w-md text-sm text-muted">{empty.text}</p>
          {empty.retry && (
            <Button size="sm" variant="secondary" onPress={() => setPoll(n => n + 1)}>
              Повторить
            </Button>
          )}
        </EmptyState>
      ) : loading && !rows.length ? (
        <div aria-busy="true" className="flex flex-col gap-3" aria-label="Загрузка каталога">
          {Array.from({length: 5}, (_, i) => (
            <div key={i} className="flex items-center gap-4 rounded-xl bg-surface-secondary p-4">
              <Skeleton className="h-6 w-16 rounded-md" />
              <Skeleton className="h-4 w-2/5 rounded" />
              <Skeleton className="ml-auto h-4 w-24 rounded" />
            </div>
          ))}
        </div>
      ) : (
        <>
          <div className={'hidden md:block ' + (loading ? 'opacity-60' : '')} aria-busy={loading}>
            <Table>
              <Table.ScrollContainer>
                <Table.Content aria-label="Офферы">
                  <Table.Header>
                    <Table.Column isRowHeader>Оффер</Table.Column>
                    <Table.Column className="text-right">Клики</Table.Column>
                    <Table.Column className="text-right">Открыли</Table.Column>
                    <Table.Column className="text-right">Видео</Table.Column>
                    <Table.Column className="text-right">Лиды</Table.Column>
                    <Table.Column className="text-right">Апрув</Table.Column>
                    <Table.Column className="text-right">Активность</Table.Column>
                  </Table.Header>
                  <Table.Body>
                    {rows.map(row => (
                      <Table.Row key={row.key} aria-label={row.aria} className="cursor-pointer" href={routeFor(row.key)} id={row.key}>
                        <Table.Cell>
                          <span className="flex min-w-0 items-center gap-3">
                            <Chip className="shrink-0 font-mono" color="accent" size="sm" variant="soft">
                              {row.id}
                            </Chip>
                            <span className="truncate font-medium" title={row.name}>
                              {row.name}
                            </span>
                          </span>
                        </Table.Cell>
                        <Table.Cell><Num main={row.clicks} tone="muted" /></Table.Cell>
                        <Table.Cell><Num main={row.opens} sub={row.openShare} /></Table.Cell>
                        <Table.Cell><Num main={row.playShare} sub={row.plays} /></Table.Cell>
                        <Table.Cell><Num main={row.leads} sub={row.cr} tone={row.hasLeads ? 'success' : undefined} /></Table.Cell>
                        <Table.Cell><Num main={row.sales} /></Table.Cell>
                        <Table.Cell><span className="block text-right text-xs text-muted">{row.last}</span></Table.Cell>
                      </Table.Row>
                    ))}
                  </Table.Body>
                </Table.Content>
              </Table.ScrollContainer>
            </Table>
          </div>
          <ul aria-label="Офферы" className={'flex flex-col gap-2 md:hidden ' + (loading ? 'opacity-60' : '')}>
            {rows.map(row => (
              <li key={row.key}>
                <a aria-label={row.aria} className="flex flex-col gap-3 rounded-xl bg-surface-secondary p-4 focus-visible:outline-2 focus-visible:outline-accent" href={routeFor(row.key)}>
                  <span className="flex items-start gap-2">
                    <Chip className="shrink-0 font-mono" color="accent" size="sm" variant="soft">
                      {row.id}
                    </Chip>
                    <span className="line-clamp-2 font-medium">{row.name}</span>
                    <IconChevronRight className="ml-auto shrink-0 text-muted" size={18} />
                  </span>
                  <span className="grid grid-cols-4 gap-2 text-sm">
                    {([['Клики', row.clicks, ''], ['Открыли', row.opens, row.openShare.replace(' кликов', '')], ['Видео', row.playShare, ''], ['Лиды', row.leads, row.cr]] as const).map(([label, main, sub]) => (
                      <span key={label} className="flex flex-col">
                        <span className="text-xs text-muted">{label}</span>
                        <span className={'font-semibold tabular-nums ' + (label === 'Лиды' && row.hasLeads ? 'text-success' : '')}>{main}</span>
                        {sub && <span className="text-xs text-muted">{sub}</span>}
                      </span>
                    ))}
                  </span>
                </a>
              </li>
            ))}
          </ul>
        </>
      )}

      {phase === 'ready' && total > 0 && (
        <Pagination className="flex-wrap justify-between gap-3">
          <Pagination.Summary>
            {fmt(offset + 1)}–{fmt(offset + rows.length)} из {fmt(total)}
          </Pagination.Summary>
          <Pagination.Content>
            <Pagination.Item>
              <Pagination.Previous aria-label="Предыдущая страница" isDisabled={offset === 0} onPress={() => goTo(page - 1)}>
                <Pagination.PreviousIcon />
                <span className="hidden sm:inline">Назад</span>
              </Pagination.Previous>
            </Pagination.Item>
            {pageList(page, pages).map((p, i) =>
              p === 'gap' ? (
                <Pagination.Item key={'gap' + i}>
                  <Pagination.Ellipsis />
                </Pagination.Item>
              ) : (
                <Pagination.Item key={p}>
                  <Pagination.Link aria-label={'Страница ' + p} isActive={p === page} onPress={() => goTo(p)}>
                    {p}
                  </Pagination.Link>
                </Pagination.Item>
              ),
            )}
            <Pagination.Item>
              <Pagination.Next aria-label="Следующая страница" isDisabled={!data?.has_more} onPress={() => goTo(page + 1)}>
                <span className="hidden sm:inline">Далее</span>
                <Pagination.NextIcon />
              </Pagination.Next>
            </Pagination.Item>
          </Pagination.Content>
        </Pagination>
      )}
    </section>
  );
}
