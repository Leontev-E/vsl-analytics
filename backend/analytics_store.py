"""Compact VSL analytics; stdlib/Python 3.9, no network or raw-event writes.

One active row contains a 4096-bit dedup bitmap and merged playback intervals,
never an event list. Positions/durations use 0.1 seconds; percentage histograms
use 0.01 percent. Medians are weighted session medians, including zero watch.
Only player 0, or the lowest actually started player when 0 did not start, is
reported: multiple players are never concatenated into a fictitious timeline.
All ranges are half-open [start_ts, end_ts), with MSK calendar bounds supplied
by the caller. Session cohorts belong to token expiry minus 7200 seconds;
legacy cohorts use their first page timestamp, or first event as a fallback.
"""
import contextlib
import datetime
import json
import math
import pathlib
import sqlite3
import re
import threading
import time

try:
    from zoneinfo import ZoneInfo
    MSK = ZoneInfo('Europe/Moscow')
except (ImportError, KeyError):
    ZoneInfo = None
    MSK = datetime.timezone(datetime.timedelta(hours=3), 'Europe/Moscow')


def resolve_tz(tz_name='Europe/Moscow'):
    if not tz_name or tz_name == 'Europe/Moscow':
        return MSK
    if tz_name.upper() == 'UTC':
        return datetime.timezone.utc
    if ZoneInfo is not None:
        return ZoneInfo(tz_name)
    raise ValueError('ZoneInfo unavailable for %s' % tz_name)


MAX_SEQ = 4096
IDLE_SECONDS = 90
KT_RE = re.compile(r'[A-Za-z0-9._-]{4,64}')
# Completion: the whole video by actual playback, or the final 5% reached by
# playback with at least COMPLETE_MIN_WATCH of the video actually watched.
# Some VSL files contain a forward jump; strict 95% union alone hid nearly
# every real viewer who reached the end.
COMPLETE_END = 95
COMPLETE_MIN_WATCH = 70
DEPTH_BUCKETS = ((0, 10), (10, 25), (25, 50), (50, 75), (75, 90), (90, 101))
_BATCH = 200
_TYPES = {'page', 'player_ready', 'play', 'pause', 'time', 'seek', 'ended',
          'form_dom', 'form_visible', 'form_focus', 'form_submit', 'cta',
          'duration', 'heartbeat', 'leave'}
_COUNTS = ('opens', 'plays', 'completions', 'form_views', 'ended', 'conscious',
           'watch_ticks', 'active_sessions', 'form_dom', 'form_focus', 'form_submit',
           'previews', 'preview_heard', 'continued')
# A muted lead-in counts as watched when the sound playback starts within
# HANDOFF_TICKS of its end (sound turned on without a restart).
HANDOFF_TICKS = 10
# Watching that starts later than this (and later than 1% of the video) is a
# continuation: the landing player offered "continue where you stopped" to a
# returning visitor. It is a play, but not a new viewer of the video start.
CONTINUE_TICKS = 100
MAX_PREVIEW_INTERVALS = 64
_HISTS = ('watch', 'depth', 'exit', 'duration', 'form')
_BINS = ('retention', 'depth_bins', 'exit_bins')


class StorageLimitError(OverflowError):
    """The collector can map this durable-storage capacity failure to HTTP 429."""


def _dump(value):
    return json.dumps(value, separators=(',', ':'), allow_nan=False)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _ticks(value):
    return int(math.floor(value * 10 + 0.5))


def _day(ts):
    return datetime.datetime.fromtimestamp(ts, MSK).date()


def _midnight(day):
    return datetime.datetime.combine(day, datetime.time(), MSK).timestamp()


def _empty():
    out = {key: 0 for key in _COUNTS}
    out.update({key: {} for key in _HISTS})
    out.update({key: [0] * 100 for key in _BINS})
    return out


def _hist_add(hist, value, count=1):
    key = str(value)
    hist[key] = hist.get(key, 0) + count


def _median(hist, unit):
    size = sum(hist.values())
    if not size:
        return None
    lo, hi = (size - 1) // 2, size // 2
    seen, first = 0, None
    for key, count in sorted((int(k), v) for k, v in hist.items()):
        seen += count
        if first is None and seen > lo:
            first = key
        if seen > hi:
            return round((first + key) / (2 * unit), 2)


def _video_length(hist):
    """Dominant played file length (s) and the share of sessions near it.

    Each Keitaro offer has exactly one video (a new video means a new offer),
    so the dominant length is the video length. The share guards against a
    broken player measurement; the dashboard falls back to percent below 50%.
    """
    total = sum(hist.values())
    if not total:
        return {'video_duration': None, 'video_duration_share': None}
    mode = max(((int(k), v) for k, v in hist.items()), key=lambda kv: (kv[1], -kv[0]))[0]
    tolerance = max(20, mode // 100)  # 2 s or 1% of the length, in 0.1 s ticks
    near = sum(v for k, v in hist.items() if abs(int(k) - mode) <= tolerance)
    return {'video_duration': round(mode / 10, 1),
            'video_duration_share': round(100 * near / total, 1)}


def _merge_intervals(existing, a, b):
    """Insert one interval into a sorted, disjoint union, bounded by MAX_SEQ."""
    if b <= a:
        return existing
    result, inserted = [], False
    for start, end in existing:
        if end < a:
            result.append([start, end])
        elif b < start:
            if not inserted:
                result.append([a, b])
                inserted = True
            result.append([start, end])
        else:
            a, b = min(a, start), max(b, end)
    if not inserted:
        result.append([a, b])
    return result


def _primary(state):
    players = state['players']
    started = [int(key) for key, p in players.items() if p['started']]
    if started:
        return players[str(0 if 0 in started else min(started))]
    return players.get('0')


def _apply(state, event, received):
    seq, typ = event['seq'], event['type']
    if typ == 'page':
        state['page'] = True
        kt = event.get('kt')
        if 'kt' not in state and isinstance(kt, str) and KT_RE.fullmatch(kt):
            state['kt'] = kt
    if typ in ('form_dom', 'form_focus', 'form_submit'):
        state[typ] = True
    if typ == 'form_visible':
        state['form_seen'] = True
        if _number(event.get('t')) and 0 <= event['t'] <= 86400:
            previous = state.get('form_position')
            if previous is None or seq < previous[0]:
                state['form_position'] = [seq, _ticks(event['t'])]
    if typ == 'leave':
        state['leave'] = max(state['leave'], seq)
    if typ not in {'play', 'pause', 'time', 'seek', 'ended', 'duration', 'heartbeat', 'leave'}:
        return
    if typ == 'time' and not (
            _number(event.get('t')) and 0 <= event['t'] <= 86400 and
            _number(event.get('delta')) and 0 < event['delta'] <= 10 and
            event['delta'] <= event['t'] + .01):
        return
    key = str(event.get('player', 0))
    p = state['players'].setdefault(key, {'started': False, 'duration': 0,
        'intervals': [], 'position': None, 'life': [0, ''], 'activity': 0,
        'ended': False, 'conscious': False})
    if typ == 'duration':
        if _number(event.get('t')) and 0 < event['t'] <= 86400:
            # Legacy observations also used the maximum positive duration.
            p['duration'] = max(p['duration'], max(1, _ticks(event['t'])))
        return
    # Muted autoplay before the first sound (a teaser under a "tap to
    # listen" overlay) is a preview: it is counted separately and never
    # starts the session or adds watched time, depth or retention.
    preview = typ in ('play', 'time') and event.get('preview') is True
    if preview:
        p['preview'] = True
    elif typ in ('play', 'time'):
        p['started'] = True
        p['conscious'] = p['conscious'] or event.get('conscious') is True
    if typ == 'time' and not preview:
        p['intervals'] = _merge_intervals(p['intervals'],
            _ticks(max(0, event['t'] - event['delta'])), _ticks(event['t']))
    elif typ == 'time':
        lead = _merge_intervals(p.get('preview_iv', []),
            _ticks(max(0, event['t'] - event['delta'])), _ticks(event['t']))
        if len(lead) <= MAX_PREVIEW_INTERVALS:
            p['preview_iv'] = lead
    if typ == 'ended':
        p['ended'] = True
    # Liveness telemetry is not a playback transition. In particular, the
    # client's periodic heartbeat must not reopen an ended/left session.
    # Only a later explicit play or validated positive interval resumes it;
    # keeping the transition sequence also makes delivery order irrelevant.
    if typ in ('play', 'time', 'ended', 'leave') and seq > p['life'][0]:
        p['life'] = [seq, typ]
    p['activity'] = max(p['activity'], received)
    if _number(event.get('t')) and 0 <= event['t'] <= 86400:
        if p['position'] is None or seq > p['position'][0]:
            p['position'] = [seq, _ticks(event['t'])]


def _fold(target, source):
    for key in _COUNTS:
        target[key] += source.get(key, 0)
    for key in _HISTS:
        for value, count in source[key].items():
            _hist_add(target[key], value, count)
    for key in _BINS:
        target[key] = [a + b for a, b in zip(target[key], source[key])]


def _completed(p, intervals, watched, duration, continued=False):
    if not duration:
        return False
    if watched * 100 >= duration * COMPLETE_END:
        return True
    reached = p['ended'] or (bool(intervals) and max(b for _, b in intervals) * 100 >= duration * COMPLETE_END)
    # A continuation watched the earlier part in a previous visit.
    return reached and (continued or watched * 100 >= duration * COMPLETE_MIN_WATCH)


def _view(p):
    """Watched intervals of a started player and whether it is a continuation.

    Sound playback plus a muted lead-in that ran straight into it. A view
    whose first watched point is past CONTINUE_TICKS and 1% of the video
    resumed a previous visit (landing "continue watching" prompt).
    """
    duration = p['duration']
    cap = duration or 864000
    merged = [list(iv) for iv in p['intervals']]
    starts = [a for a, _ in p['intervals']]
    for a, b in p.get('preview_iv', ()):
        if any(a < s and abs(b - s) <= HANDOFF_TICKS for s in starts):
            merged = _merge_intervals(merged, a, b)
    intervals = [(a, min(b, cap)) for a, b in merged if a < cap]
    # Sessions stored before preview intervals were kept lost their lead-in.
    legacy_lead = p.get('preview') is True and 'preview_iv' not in p
    first = min((a for a, _ in intervals), default=0)
    continued = bool(duration) and not legacy_lead and first > max(CONTINUE_TICKS, duration // 100)
    return intervals, continued


def _summary(state):
    """One session for lead attribution: played, depth %, completion, form."""
    p = _primary(state)
    form = int(bool(state.get('form_seen'))) | (2 if state.get('form_submit') else 0)
    if p is None or not p['started']:
        return 0, None, 0, form
    duration = p['duration']
    if not duration:
        return 1, None, 0, form
    intervals, continued = _view(p)
    watched = sum(b - a for a, b in intervals)
    # A continuation saw the part before its resume point in a previous visit:
    # its depth for lead attribution is the furthest point it reached.
    reach = max((b for _, b in intervals), default=0) if continued else watched
    return 1, min(100, int(reach * 100 // duration)), int(_completed(p, intervals, watched, duration, continued)), form


def _sample(target, state, expires, now):
    if not state['page']:
        return
    target['opens'] += 1
    target['form_views'] += int(state['form_seen'])
    for key in ('form_dom', 'form_focus', 'form_submit'):
        target[key] += int(state.get(key, False))
    p = _primary(state)
    if p is None:
        return
    duration = p['duration']
    form_position = state.get('form_position')
    if duration and form_position is not None:
        _hist_add(target['form'], min(10000, round(form_position[1] * 10000 / duration)))
    target['previews'] += int(p.get('preview') is True)
    if not p['started']:
        return
    target['preview_heard'] += int(p.get('preview') is True)
    target['plays'] += 1
    target['ended'] += int(p['ended'])
    target['conscious'] += int(p['conscious'])
    exited = (expires <= now or now - p['activity'] > IDLE_SECONDS or
              p['life'][1] in ('ended', 'leave') or state['leave'] >= p['life'][0])
    target['active_sessions'] += int(not exited)
    intervals, continued = _view(p)
    watched = sum(b - a for a, b in intervals)
    target['watch_ticks'] += watched
    target['continued'] += int(continued)
    # Distributions describe viewers from the video start; a continuation
    # would count a returning visitor again as a new viewer mid-video.
    if not continued:
        _hist_add(target['watch'], watched)
    if not duration:
        return
    _hist_add(target['duration'], duration)
    if continued:
        target['completions'] += int(_completed(p, intervals, watched, duration, True))
        return
    depth = min(10000, round(watched * 10000 / duration))
    _hist_add(target['depth'], depth)
    target['depth_bins'][min(99, depth // 100)] += 1
    target['completions'] += int(_completed(p, intervals, watched, duration))
    covered = set()
    for a, b in intervals:
        covered.update(range(a * 100 // duration, min(100, (b * 100 + duration - 1) // duration)))
    for index in covered:
        target['retention'][index] += 1
    position = p['position'][1] if p['position'] is not None else None
    if p['life'][1] == 'ended':
        position = duration
    if exited and position is not None:
        value = min(10000, round(position * 10000 / duration))
        _hist_add(target['exit'], value)
        target['exit_bins'][min(99, value // 100)] += 1


class AnalyticsStore:
    def __init__(self, db_path, now=time.time, retention_days=30, max_db_bytes=268435456, tz_name='Europe/Moscow'):
        if type(retention_days) is not int or not 1 <= retention_days <= 365:
            raise ValueError('invalid retention')
        self.db_path = pathlib.Path(db_path)
        self._now, self.retention_days, self.max_db_bytes = now, retention_days, max_db_bytes
        self.tz_name = tz_name or 'Europe/Moscow'
        self.tz = resolve_tz(self.tz_name)
        self.max_active_sessions = 8192
        self._lock, self._closed = threading.RLock(), False
        if str(db_path) != ':memory:':
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._c = sqlite3.connect(str(db_path), timeout=15, check_same_thread=False)
        self._c.row_factory = sqlite3.Row
        try:
            self._c.execute('PRAGMA journal_mode=WAL')
            # WAL+NORMAL survives process crashes; only an OS crash can lose
            # the last commits. FULL fsynced every beacon on a slow disk.
            self._c.execute('PRAGMA synchronous=NORMAL')
            self._c.execute('PRAGMA wal_autocheckpoint=256')
            self._c.execute('PRAGMA cache_size=-2048')
            with self._c:
                self._c.execute('CREATE TABLE IF NOT EXISTS vsl_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL)')
                self._c.execute('''CREATE TABLE IF NOT EXISTS vsl_active (
                    offer TEXT NOT NULL,sid TEXT NOT NULL,test INTEGER NOT NULL,
                    started REAL NOT NULL,expires REAL NOT NULL,last_seen REAL NOT NULL,
                    page INTEGER NOT NULL,played INTEGER NOT NULL,seen BLOB NOT NULL,state TEXT NOT NULL,
                    PRIMARY KEY(offer,sid))''')
                self._c.execute('CREATE INDEX IF NOT EXISTS vsl_active_range ON vsl_active(offer,test,started)')
                self._c.execute('CREATE INDEX IF NOT EXISTS vsl_active_expiry ON vsl_active(expires)')
                self._c.execute('''CREATE TABLE IF NOT EXISTS vsl_daily (
                    offer TEXT NOT NULL,test INTEGER NOT NULL,day TEXT NOT NULL,started REAL NOT NULL,
                    opens INTEGER NOT NULL,plays INTEGER NOT NULL,last_seen REAL NOT NULL,data TEXT NOT NULL,
                    PRIMARY KEY(offer,test,day))''')
                self._c.execute('CREATE INDEX IF NOT EXISTS vsl_daily_range ON vsl_daily(offer,test,started)')
                # Per-session rows only for sessions linked to a Keitaro click
                # (sub_id): joined with Keitaro conversions, never with PII.
                self._c.execute('''CREATE TABLE IF NOT EXISTS vsl_session (
                    offer TEXT NOT NULL,test INTEGER NOT NULL,started REAL NOT NULL,kt TEXT NOT NULL,
                    played INTEGER NOT NULL,depth INTEGER,completed INTEGER NOT NULL,form INTEGER NOT NULL)''')
                self._c.execute('CREATE INDEX IF NOT EXISTS vsl_session_range ON vsl_session(offer,test,started)')
                self._c.execute('''CREATE TABLE IF NOT EXISTS vsl_postbacks (
                    offer TEXT NOT NULL,click_id TEXT NOT NULL,status TEXT NOT NULL,
                    payout REAL,cost REAL,created REAL NOT NULL,
                    PRIMARY KEY(offer,click_id))''')
                self._c.execute('CREATE INDEX IF NOT EXISTS vsl_postbacks_range ON vsl_postbacks(offer,created)')
            self._migrate()
            self.cleanup()
        except BaseException:
            self._c.close()
            raise

    def _day(self, ts):
        return datetime.datetime.fromtimestamp(ts, self.tz).date()

    def _midnight(self, day):
        return datetime.datetime.combine(day, datetime.time(), self.tz).timestamp()

    @contextlib.contextmanager
    def _transaction(self):
        with self._lock, self._c:
            if self._closed:
                raise ValueError('store is closed')
            self._c.execute('BEGIN IMMEDIATE')
            yield self._c

    def _cutoff(self, now):
        return self._midnight(self._day(now) - datetime.timedelta(days=self.retention_days - 1))

    def _bytes(self):
        if str(self.db_path) == ':memory:':
            return self._c.execute('PRAGMA page_count').fetchone()[0] * self._c.execute('PRAGMA page_size').fetchone()[0]
        return sum(p.stat().st_size for p in (self.db_path, pathlib.Path(str(self.db_path) + '-wal')) if p.exists())

    def _put(self, c, offer, sid, test, started, expires, last_seen, seen, state):
        p = _primary(state)
        c.execute('INSERT OR REPLACE INTO vsl_active VALUES (?,?,?,?,?,?,?,?,?,?)',
                  (offer, sid, int(test), started, expires, last_seen, int(state['page']),
                   int(p is not None and p['started']), bytes(seen), _dump(state)))

    def ingest(self, offer, sid, test, events, expires_at):
        now = self._now()
        if not _number(expires_at) or expires_at <= now:
            raise ValueError('expired session')
        if not isinstance(events, (list, tuple)) or len(events) > MAX_SEQ:
            raise ValueError('invalid batch')
        for event in events:
            if (not isinstance(event, dict) or type(event.get('seq')) is not int or
                    not 1 <= event['seq'] <= MAX_SEQ or event.get('type') not in _TYPES or
                    type(event.get('player', 0)) is not int or not 0 <= event.get('player', 0) <= 7):
                raise ValueError('invalid event')
        accepted = 0
        try:
            with self._transaction() as c:
                row = c.execute('SELECT * FROM vsl_active WHERE offer=? AND sid=?', (offer, sid)).fetchone()
                if row:
                    state, seen = json.loads(row['state']), bytearray(row['seen'])
                    started, expires, test = row['started'], row['expires'], row['test']
                    if expires <= now:
                        raise ValueError('expired session')
                else:
                    state = {'page': False, 'form_seen': False, 'leave': 0, 'players': {}}
                    seen, started, expires = bytearray(MAX_SEQ // 8), expires_at - 7200, expires_at
                for event in events:
                    index, bit = divmod(event['seq'] - 1, 8)
                    if seen[index] & (1 << bit):
                        continue
                    seen[index] |= 1 << bit
                    accepted += 1
                    _apply(state, event, now)
                if accepted:
                    if not row and c.execute('SELECT 1 FROM vsl_active LIMIT 1 OFFSET ?',
                                             (self.max_active_sessions - 1,)).fetchone():
                        raise StorageLimitError('active session capacity reached')
                    if self._bytes() >= self.max_db_bytes:
                        raise StorageLimitError('analytics storage capacity reached')
                    self._put(c, offer, sid, test, started, expires, now, seen, state)
                    # Include the prospective row in the budget before durable ACK.
                    pages = c.execute('PRAGMA page_count').fetchone()[0]
                    page_size = c.execute('PRAGMA page_size').fetchone()[0]
                    if pages * page_size > self.max_db_bytes:
                        raise StorageLimitError('analytics storage capacity reached')
        except sqlite3.OperationalError as error:
            if 'full' in str(error).lower():
                raise StorageLimitError('analytics storage capacity reached') from error
            raise
        return {'accepted': accepted, 'duplicates': len(events) - accepted}

    def _archive(self, c, row, state, now):
        if not state['page'] or row['started'] < self._cutoff(now):
            return
        day = self._day(row['started'])
        previous = c.execute('SELECT * FROM vsl_daily WHERE offer=? AND test=? AND day=?',
                             (row['offer'], row['test'], day.isoformat())).fetchone()
        # Rollups written by an older release may lack newer counters:
        # fold them into the current shape instead of updating in place.
        aggregate = _empty()
        if previous:
            _fold(aggregate, json.loads(previous['data']))
        _sample(aggregate, state, row['expires'], now)
        if state.get('kt'):
            c.execute('INSERT INTO vsl_session VALUES (?,?,?,?,?,?,?,?)',
                      (row['offer'], row['test'], row['started'], state['kt']) + _summary(state))
        c.execute('INSERT OR REPLACE INTO vsl_daily VALUES (?,?,?,?,?,?,?,?)',
                  (row['offer'], row['test'], day.isoformat(), self._midnight(day), aggregate['opens'],
                   aggregate['plays'], max(row['last_seen'], previous['last_seen'] if previous else 0),
                   _dump(aggregate)))

    def cleanup(self, now=None):
        now = self._now() if now is None else now
        # Each commit contains both the daily merge and active-state deletion.
        # Release the writer lock between finite batches for concurrent collectors.
        while True:
            with self._transaction() as c:
                rows = c.execute('SELECT * FROM vsl_active WHERE expires<=? ORDER BY expires LIMIT ?',
                                 (now, _BATCH)).fetchall()
                for row in rows:
                    self._archive(c, row, json.loads(row['state']), now)
                    c.execute('DELETE FROM vsl_active WHERE offer=? AND sid=?', (row['offer'], row['sid']))
            if len(rows) < _BATCH:
                break
        for table, col in (('vsl_daily', 'started'), ('vsl_session', 'started'), ('vsl_postbacks', 'created')):
            while True:
                with self._transaction() as c:
                    count = c.execute('DELETE FROM ' + table + ' WHERE rowid IN '
                        '(SELECT rowid FROM ' + table + ' WHERE ' + col + '<? LIMIT ?)', (self._cutoff(now), _BATCH * 10)).rowcount
                if count < _BATCH * 10:
                    break
        with self._lock:
            self._c.execute('PRAGMA wal_checkpoint(PASSIVE)')

    def _migrate(self):
        """Crash-resumable legacy scan: at most 200 sessions per transaction.

        Source rows are never updated or deleted. The cursor and each merged
        session commit together, so reopening cannot archive a session twice.
        """
        while True:
            with self._transaction() as c:
                if c.execute("SELECT 1 FROM vsl_meta WHERE key='legacy_done'").fetchone():
                    return
                if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone():
                    c.execute("INSERT OR REPLACE INTO vsl_meta VALUES ('legacy_done','1')")
                    return
                cursor = c.execute("SELECT value FROM vsl_meta WHERE key='legacy_cursor'").fetchone()
                args, where = [], ''
                if cursor:
                    offer, sid = json.loads(cursor['value'])
                    where = 'WHERE offer>? OR (offer=? AND sid>?)'
                    args = [offer, offer, sid]
                groups = c.execute('SELECT offer,sid,MIN(created) first_event,'
                    "MIN(CASE WHEN type='page' THEN created END) first_page FROM events " + where +
                    ' GROUP BY offer,sid ORDER BY offer,sid LIMIT ?', args + [_BATCH]).fetchall()
                for group in groups:
                    offer, sid = group['offer'], group['sid']
                    existing = c.execute('SELECT * FROM vsl_active WHERE offer=? AND sid=?', (offer, sid)).fetchone()
                    if existing:
                        state, seen = json.loads(existing['state']), bytearray(existing['seen'])
                    else:
                        state = {'page': False, 'form_seen': False, 'leave': 0, 'players': {}}
                        seen = bytearray(MAX_SEQ // 8)
                    started = group['first_page'] if group['first_page'] is not None else group['first_event']
                    last_seen, cohort = started, None
                    for event in c.execute('SELECT * FROM events WHERE offer=? AND sid=? ORDER BY seq', (offer, sid)):
                        if cohort is None:
                            cohort = event['test']
                        last_seen = max(last_seen, event['created'])
                        seq = event['seq']
                        if type(seq) is not int or not 1 <= seq <= MAX_SEQ:
                            continue
                        index, bit = divmod(seq - 1, 8)
                        if seen[index] & (1 << bit):
                            continue
                        seen[index] |= 1 << bit
                        value = dict(event)
                        value['player'] = event['player'] or 0
                        value['conscious'] = event['conscious'] == 1
                        _apply(state, value, event['created'])
                    self._put(c, offer, sid, existing['test'] if existing else cohort,
                              existing['started'] if existing else started,
                              existing['expires'] if existing else started + 7200,
                              max(last_seen, existing['last_seen'] if existing else 0), seen, state)
                    row = c.execute('SELECT * FROM vsl_active WHERE offer=? AND sid=?', (offer, sid)).fetchone()
                    if row['expires'] <= self._now():
                        self._archive(c, row, state, self._now())
                        c.execute('DELETE FROM vsl_active WHERE offer=? AND sid=?', (offer, sid))
                    c.execute("INSERT OR REPLACE INTO vsl_meta VALUES ('legacy_cursor',?)", (_dump([offer, sid]),))
                if len(groups) < _BATCH:
                    c.execute("INSERT OR REPLACE INTO vsl_meta VALUES ('legacy_done','1')")
                    return

    def _range(self, start, end):
        if not _number(start) or not _number(end) or start >= end:
            raise ValueError('invalid range')
        if end - start > (self.retention_days + 1) * 86400:
            raise ValueError('range exceeds retention')

    def stats(self, offer, start_ts, end_ts, test=False, now=None):
        self._range(start_ts, end_ts)
        now = self._now() if now is None else now
        aggregate, daily = _empty(), {}
        with self._lock, self._c:
            # Explicit read transaction gives rollups and live rows one snapshot.
            self._c.execute('BEGIN')
            for row in self._c.execute('SELECT * FROM vsl_daily WHERE offer=? AND test=? AND started>=? AND started<?',
                                      (offer, int(test), start_ts, end_ts)):
                part = json.loads(row['data'])
                _fold(aggregate, part)
                daily[row['day']] = {key: part[key] for key in ('opens', 'plays', 'completions', 'form_views')}
            for row in self._c.execute('SELECT * FROM vsl_active WHERE offer=? AND test=? AND started>=? AND started<?',
                                      (offer, int(test), start_ts, end_ts)):
                part = _empty()
                _sample(part, json.loads(row['state']), row['expires'], now)
                _fold(aggregate, part)
                point = daily.setdefault(self._day(row['started']).isoformat(),
                                         dict.fromkeys(('opens', 'plays', 'completions', 'form_views'), 0))
                for key in point:
                    point[key] += part[key]
        metrics = {key: aggregate[key] for key in ('opens', 'plays', 'completions', 'form_views',
                                                   'ended', 'conscious', 'active_sessions',
                                                   'form_dom', 'form_focus', 'form_submit',
                                                   'previews', 'preview_heard', 'continued')}
        metrics['form_visible'] = metrics['form_views']
        for key, numerator, denominator in [('play_rate', 'plays', 'opens'),
                                            ('completion_rate', 'completions', 'plays'),
                                            ('form_rate', 'form_views', 'opens')]:
            metrics[key] = round(100 * aggregate[numerator] / aggregate[denominator], 2) if aggregate[denominator] else None
        metrics.update(median_watch_seconds=_median(aggregate['watch'], 10),
                       median_depth_pct=_median(aggregate['depth'], 100),
                       median_exit_pct=_median(aggregate['exit'], 100),
                       median_duration=_median(aggregate['duration'], 10),
                       watch_seconds=round(aggregate['watch_ticks'] / 10, 1))
        metrics.update(_video_length(aggregate['duration']))
        known = sum(aggregate['depth'].values())
        retention = {'sample_size': known, 'points': [
            {'progress': i + .5, 'viewers': viewers, 'rate': round(100 * viewers / known, 2)}
            for i, viewers in enumerate(aggregate['retention'])] if known else []}
        charts = {'retention': retention, 'markers': {'form_pct': _median(aggregate['form'], 100)}}
        for key in ('depth', 'exit'):
            size = sum(aggregate[key].values())
            charts['exits' if key == 'exit' else key] = {
                'sample_size': size, 'median_pct': _median(aggregate[key], 100),
                'bins': [{'start': i, 'end': i + 1, 'count': count}
                         for i, count in enumerate(aggregate[key + '_bins'])] if size else []}
        points, day, final_day = [], self._day(start_ts), self._day(end_ts - .001)
        while day <= final_day:
            point = daily.get(day.isoformat(), dict.fromkeys(('opens', 'plays', 'completions', 'form_views'), 0))
            points.append(dict(date=day.isoformat(), **point))
            day += datetime.timedelta(days=1)
        charts['daily'] = {'points': points}
        return {'metrics': metrics, 'charts': charts}

    def record_postback(self, offer, click_id, status, payout=None, cost=None, ts=None):
        """Record or upgrade a universal S2S conversion postback ('l', 's', 'r')."""
        if status not in ('l', 's', 'r') or not isinstance(click_id, str) or not KT_RE.fullmatch(click_id):
            raise ValueError('invalid postback')
        created = float(self._now() if ts is None else ts)
        if not _number(created) or created <= 0:
            raise ValueError('invalid timestamp')
        rank = {'s': 3, 'l': 2, 'r': 1}
        p_val = round(float(payout), 2) if _number(payout) else None
        c_val = round(float(cost), 2) if _number(cost) else None
        with self._transaction() as c:
            if self._bytes() >= self.max_db_bytes:
                raise StorageLimitError('analytics storage capacity reached')
            prev = c.execute(
                'SELECT status, payout, cost, created FROM vsl_postbacks WHERE offer=? AND click_id=?',
                (offer, click_id),
            ).fetchone()
            if prev:
                next_status = status if rank[status] >= rank.get(prev['status'], 0) else prev['status']
                next_payout = p_val if p_val is not None else prev['payout']
                next_cost = c_val if c_val is not None else prev['cost']
                c.execute(
                    'UPDATE vsl_postbacks SET status=?, payout=?, cost=? WHERE offer=? AND click_id=?',
                    (next_status, next_payout, next_cost, offer, click_id),
                )
            else:
                c.execute(
                    'INSERT INTO vsl_postbacks VALUES (?,?,?,?,?,?)',
                    (offer, click_id, status, p_val, c_val, created),
                )
        return {'ok': True, 'offer': offer, 'click_id': click_id, 'status': status}

    def postback_catalog(self, keys, start_ts, end_ts):
        self._range(start_ts, end_ts)
        result = {}
        keys = list(keys)
        with self._lock, self._c:
            self._c.execute('BEGIN')
            for offset in range(0, len(keys), 400):
                chunk = keys[offset:offset + 400]
                placeholder = ','.join('?' for _ in chunk)
                sql = (
                    'SELECT offer, COUNT(*) conversions, '
                    "SUM(CASE WHEN status='s' THEN 1 ELSE 0 END) sales, "
                    "SUM(CASE WHEN status='r' THEN 1 ELSE 0 END) rejected "
                    'FROM vsl_postbacks WHERE created>=? AND created<? AND offer IN (' + placeholder + ') GROUP BY offer'
                )
                for row in self._c.execute(sql, [start_ts, end_ts] + chunk):
                    result[row['offer']] = {
                        'clicks': None,
                        'conversions': row['conversions'],
                        'sales': row['sales'],
                        'rejected': row['rejected'],
                    }
        return result

    def postback_traffic(self, offer, start_ts, end_ts):
        self._range(start_ts, end_ts)
        totals = {'conversions': 0, 'leads': 0, 'sales': 0, 'rejected': 0, 'revenue': 0.0, 'cost': 0.0}
        has_money = {'revenue': False, 'cost': False}
        by_day = {}
        with self._lock, self._c:
            self._c.execute('BEGIN')
            for row in self._c.execute(
                'SELECT status, payout, cost, created FROM vsl_postbacks WHERE offer=? AND created>=? AND created<?',
                (offer, start_ts, end_ts),
            ):
                d = self._day(row['created']).isoformat()
                pt = by_day.setdefault(d, {'date': d, 'clicks': None, 'conversions': 0, 'sales': 0, 'rejected': 0, 'revenue': None, 'cost': None})
                totals['conversions'] += 1
                pt['conversions'] += 1
                if row['status'] == 's':
                    totals['sales'] += 1
                    pt['sales'] += 1
                elif row['status'] == 'l':
                    totals['leads'] += 1
                elif row['status'] == 'r':
                    totals['rejected'] += 1
                    pt['rejected'] += 1
                if row['payout'] is not None:
                    has_money['revenue'] = True
                    totals['revenue'] += row['payout']
                    pt['revenue'] = round((pt['revenue'] or 0.0) + row['payout'], 2)
                if row['cost'] is not None:
                    has_money['cost'] = True
                    totals['cost'] += row['cost']
                    pt['cost'] = round((pt['cost'] or 0.0) + row['cost'], 2)
        rev = round(totals['revenue'], 2) if has_money['revenue'] else None
        cst = round(totals['cost'], 2) if has_money['cost'] else None
        prof = round((totals['revenue'] if has_money['revenue'] else 0.0) - (totals['cost'] if has_money['cost'] else 0.0), 2) if (has_money['revenue'] or has_money['cost']) else None
        return {
            'status': 'ready',
            'source': 'S2S Postback',
            'clicks': None,
            'unique_clicks': None,
            'conversions': totals['conversions'],
            'leads': totals['leads'],
            'sales': totals['sales'],
            'rejected': totals['rejected'],
            'revenue': rev,
            'cost': cst,
            'profit': prof,
            'daily': sorted(by_day.values(), key=lambda x: x['date']),
        }

    def postback_conversions(self, offer, start_ts, end_ts, limit=20000):
        self._range(start_ts, end_ts)
        items = []
        with self._lock, self._c:
            self._c.execute('BEGIN')
            rows = self._c.execute(
                'SELECT click_id, status FROM vsl_postbacks WHERE offer=? AND created>=? AND created<? ORDER BY created DESC LIMIT ?',
                (offer, start_ts, end_ts, limit + 1),
            ).fetchall()
        truncated = len(rows) > limit
        for row in rows[:limit]:
            items.append([row['click_id'], row['status']])
        return {'status': 'ready', 'items': items, 'truncated': truncated}

    def attribution(self, offer, start_ts, end_ts, test=False):
        """[(kt, played, depth|None, completed, form)] for linked sessions in range."""
        self._range(start_ts, end_ts)
        rows = []
        with self._lock, self._c:
            self._c.execute('BEGIN')
            for row in self._c.execute('SELECT kt,played,depth,completed,form FROM vsl_session '
                                      'WHERE offer=? AND test=? AND started>=? AND started<?',
                                      (offer, int(test), start_ts, end_ts)):
                rows.append(tuple(row))
            for row in self._c.execute('SELECT state FROM vsl_active WHERE offer=? AND test=? AND page=1 '
                                      'AND started>=? AND started<?', (offer, int(test), start_ts, end_ts)):
                state = json.loads(row['state'])
                if state.get('kt'):
                    rows.append((state['kt'],) + _summary(state))
        return rows

    def catalog(self, keys, start_ts, end_ts, test=False):
        self._range(start_ts, end_ts)
        result = {key: {'opens': 0, 'plays': 0, 'last_seen': None} for key in keys}
        keys = list(result)
        with self._lock, self._c:
            self._c.execute('BEGIN')
            for offset in range(0, len(keys), 400):
                chunk = keys[offset:offset + 400]
                placeholder = ','.join('?' for _ in chunk)
                args = [int(test), start_ts, end_ts] + chunk
                for table, opens, plays, extra in [('vsl_daily', 'opens', 'plays', ''),
                                                   ('vsl_active', 'page', 'played', ' AND page=1')]:
                    sql = ('SELECT offer,SUM(' + opens + ') opens,SUM(' + plays + ') plays,MAX(last_seen) last_seen FROM ' +
                           table + ' WHERE test=? AND started>=? AND started<? AND offer IN (' + placeholder + ')' +
                           extra + ' GROUP BY offer')
                    for row in self._c.execute(sql, args):
                        entry = result[row['offer']]
                        entry['opens'] += row['opens']
                        entry['plays'] += row['plays']
                        entry['last_seen'] = max(entry['last_seen'] or 0, row['last_seen'])
        return result

    def close(self):
        with self._lock:
            if not self._closed:
                self._c.close()
                self._closed = True
