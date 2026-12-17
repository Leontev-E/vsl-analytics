'use strict';

// TDD tests for the passive VSL analytics browser client (web/client-core.js).
// Pure logic only: playback interval validation, activation (conscious) window,
// event queue caps / sequence dedup. DOM + playerjs wiring is exercised by the
// parent's browser QA on real template copies, not here.
//
// Backend event contract (parent directive 2026-11-09):
//   types: page, player_ready, play, pause, time, seek, ended,
//          form_dom, form_visible, form_focus, form_submit, cta
//   fields (ONLY): seq, type, player, form, t, delta, muted, visible, conscious
//   time: {t: end, delta: end-start, player: 0, muted, visible, conscious},
//         delta <= 10 s, runs drained at bounded <= 5 s.
//   conscious signal: play {player: 0, conscious: true} once.
//   No ts / start / end / via fields. No play_interval / conscious types.
//
// Mock clock: every test advances `st.clock` explicitly before each
// timeupdate so wall-clock deltas are realistic.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const VSLCore = require(path.join(__dirname, '..', 'web', 'client-core.js'));

const CONTRACT_FIELDS = new Set([
  'seq', 'type', 'player', 'form', 't', 'delta', 'muted', 'visible', 'conscious', 'preview',
]);

function makeTracker(overrides) {
  const st = { clock: 0, intervals: [], seeks: [] };
  st.tick = (ms) => { st.clock += ms; };
  st.tr = VSLCore.createPlaybackTracker(Object.assign({
    now: () => st.clock,
    onInterval: (iv) => { st.intervals.push(iv); },
    onSeek: (t) => { st.seeks.push(t); },
  }, overrides || {}));
  return st;
}

function makeMonitor(overrides) {
  const st = { clock: 0, events: [] };
  st.tick = (ms) => { st.clock += ms; };
  st.m = VSLCore.createActivationMonitor(Object.assign({
    now: () => st.clock,
    onConscious: (e) => { st.events.push(e); },
  }, overrides || {}));
  return st;
}

function makeQueue(overrides) {
  const st = { clock: 0, sent: [], failNext: 0 };
  st.tick = (ms) => { st.clock += ms; };
  const send = (payload) => {
    st.sent.push(payload);
    if (st.failNext > 0) { st.failNext -= 1; return false; }
    return true;
  };
  st.q = VSLCore.createEventQueue(Object.assign({
    token: 'tok-1',
    send,
    now: () => st.clock,
  }, overrides || {}));
  return st;
}

const spans = (st) => st.intervals.map((i) => [i.t, i.delta]);

// ---------------------------------------------------------------- playback

test('forward playback accumulates one time interval {t,delta}; unknown mute assumes muted', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(500); st.tr.timeupdate(0.5);
  st.tick(500); st.tr.timeupdate(1);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1]]);
  assert.equal(st.intervals[0].muted, true); // unknown => assume muted
  assert.equal(st.intervals[0].visible, true);
});

test('timeupdate without observed play is ignored (autoplay query is not evidence)', () => {
  const st = makeTracker();
  st.tr.timeupdate(5);
  st.tick(1000); st.tr.timeupdate(6);
  st.tr.drain();
  assert.equal(st.intervals.length, 0);
});

test('pause cuts the run; samples while paused ignored; new play accumulates fresh run', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tr.pause();
  st.tick(1000); st.tr.timeupdate(2); // paused, ignored
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(2);
  st.tick(1000); st.tr.timeupdate(3);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1], [3, 1]]);
});

test('backward media time never counts; seek event with new t; run restarts', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(10);
  st.tick(1000); st.tr.timeupdate(11);
  st.tick(1000); st.tr.timeupdate(8); // backward
  st.tick(1000); st.tr.timeupdate(9);
  st.tr.drain();
  assert.deepEqual(spans(st), [[11, 1], [9, 1]]);
  assert.deepEqual(st.seeks, [8]);
});

test('forward jump beyond wall-clock consistency emits seek with target; jump delta not counted', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tick(500); st.tr.timeupdate(30); // dt 29 >> allowed 1.25 => seek jump
  st.tick(1000); st.tr.timeupdate(31);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1], [31, 1]]);
  assert.deepEqual(st.seeks, [30]);
});

test('media dt hard cap 10s applies even with huge wall time; jump emits seek', () => {
  const st = makeTracker();
  st.tr.setRate(2);
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(100000); st.tr.timeupdate(11); // allowed 300.5 but capped at 10 => rejected
  st.tick(1000); st.tr.timeupdate(12);
  st.tr.drain();
  assert.deepEqual(spans(st), [[12, 1]]);
  assert.deepEqual(st.seeks, [11]);
});

test('known rate 2 accepts faster dt; unknown rate assumes 1 and rejects it', () => {
  const fast = makeTracker();
  fast.tr.setRate(2);
  fast.tr.play();
  fast.tick(1000); fast.tr.timeupdate(0);
  fast.tick(1000); fast.tr.timeupdate(2.5); // dt 2.5, wall 1s, allowed 3.5 => ok
  fast.tr.drain();
  assert.deepEqual(spans(fast), [[2.5, 2.5]]);

  const unknown = makeTracker();
  unknown.tr.play();
  unknown.tick(1000); unknown.tr.timeupdate(0);
  unknown.tick(1000); unknown.tr.timeupdate(2.5); // allowed 2.0 => rejected
  unknown.tick(1000); unknown.tr.timeupdate(3.5);
  unknown.tr.drain();
  assert.deepEqual(spans(unknown), [[3.5, 1]]);
});

test('dt exactly at the allowed bound is accepted (<=)', () => {
  const st = makeTracker();
  st.tr.play();
  st.tr.timeupdate(0);       // clock 0
  st.tick(500); st.tr.timeupdate(1.25); // wall 0.5s, allowed 0.5*1.5+0.5 = 1.25
  st.tr.drain();
  assert.deepEqual(spans(st), [[1.25, 1.25]]);
});

test('time intervals are split into chunks of at most 10 seconds (drain cadence isolated)', () => {
  const st = makeTracker({ drainEveryMs: 100000 }); // drain cadence off: chunks form only at drain()
  st.tr.setRate(4);
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(4);
  st.tick(1000); st.tr.timeupdate(8);
  st.tick(1000); st.tr.timeupdate(12);
  st.tick(1000); st.tr.timeupdate(16);
  st.tick(1000); st.tr.timeupdate(20); // 20s contiguous valid playback
  st.tr.drain();
  assert.deepEqual(spans(st), [[10, 10], [20, 10]]);
});

test('drain mid-run emits the accumulated so far and the run continues seamlessly', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(2);
  st.tr.drain(); // bounded <=5s drain
  assert.deepEqual(spans(st), [[2, 2]]);
  st.tick(1000); st.tr.timeupdate(4);
  st.tr.drain();
  assert.deepEqual(spans(st), [[2, 2], [4, 2]]);
});

test('explicit seeked(): run cut, seek event carries the next observed position', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tr.seeked();
  st.tick(4000); st.tr.timeupdate(5); // first sample after seek
  st.tick(1000); st.tr.timeupdate(6);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1], [6, 1]]);
  assert.deepEqual(st.seeks, [5]);
});

test('explicit seeked() with small forward jump still cuts (never counted as playback)', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tr.seeked();
  st.tick(1000); st.tr.timeupdate(2); // forward +1 within tolerance, but seeked
  st.tick(1000); st.tr.timeupdate(3);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1], [3, 1]]);
  assert.deepEqual(st.seeks, [2]);
});

test('mute flag change splits the run into separately flagged intervals', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tr.setMuted(false);
  st.tick(1000); st.tr.timeupdate(2);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1], [2, 1]]);
  assert.deepEqual(st.intervals.map((i) => i.muted), [true, false]);
});

test('page visibility change cuts the run; hidden playback flagged visible=false', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tr.setHidden(true);
  st.tick(1000); st.tr.timeupdate(2);
  st.tick(1000); st.tr.timeupdate(3);
  st.tr.setHidden(false);
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1], [3, 2]]);
  assert.deepEqual(st.intervals.map((i) => i.visible), [true, false]);
});

test('ended cuts the run and stops playing', () => {
  const st = makeTracker();
  st.tr.play();
  st.tick(1000); st.tr.timeupdate(0);
  st.tick(1000); st.tr.timeupdate(1);
  st.tr.ended();
  st.tick(1000); st.tr.timeupdate(2); // ignored
  st.tr.drain();
  assert.deepEqual(spans(st), [[1, 1]]);
  assert.equal(st.tr.playing(), false);
});

test('currentMuted(): null => true, explicit values reflected', () => {
  const st = makeTracker();
  assert.equal(st.tr.currentMuted(), true);
  st.tr.setMuted(false);
  assert.equal(st.tr.currentMuted(), false);
  st.tr.setMuted(null);
  assert.equal(st.tr.currentMuted(), true);
});

// ---------------------------------------------------- activation (conscious)

test('activation then play within 3s fires conscious once only', () => {
  const st = makeMonitor();
  st.m.activation(0);
  st.m.notePlay(1000);
  st.m.activation(2000);
  st.m.notePlay(3000); // already fired, no second event
  assert.equal(st.events.length, 1);
  assert.equal(st.events[0].via, 'play');
  assert.equal(st.m.fired(), true);
});

test('play outside the 3s window does not fire conscious', () => {
  const st = makeMonitor();
  st.m.activation(0);
  st.m.notePlay(3500);
  assert.equal(st.events.length, 0);
  assert.equal(st.m.fired(), false);
});

test('unmuted time sample within window fires conscious', () => {
  const st = makeMonitor();
  st.m.activation(0);
  st.m.notePlaybackSample(2000, true);
  assert.equal(st.events.length, 1);
  assert.equal(st.events[0].via, 'sample');
});

test('muted sample does not fire; late play outside window does not fire', () => {
  const st = makeMonitor();
  st.m.activation(0);
  st.m.notePlaybackSample(1000, false);
  st.m.notePlay(3500);
  assert.equal(st.events.length, 0);
});

test('observed unmute within window fires conscious', () => {
  const st = makeMonitor();
  st.m.activation(0);
  st.m.noteUnmute(2500);
  assert.equal(st.events.length, 1);
  assert.equal(st.events[0].via, 'unmute');
});

// ------------------------------------------------------------------- queue

test('flush sends {token, events} with monotonic seq and empties queue', () => {
  const st = makeQueue();
  assert.equal(st.q.push('page'), 1);
  assert.equal(st.q.push('player_ready', { player: 0 }), 2);
  st.q.push('form_dom', { form: 0 });
  st.q.flush();
  assert.equal(st.sent.length, 1);
  assert.equal(st.sent[0].token, 'tok-1');
  assert.deepEqual(st.sent[0].events.map((e) => e.seq), [1, 2, 3]);
  assert.deepEqual(st.sent[0].events.map((e) => e.type), ['page', 'player_ready', 'form_dom']);
  st.q.flush();
  assert.equal(st.sent.length, 1); // nothing pending
});

test('serialized events use ONLY backend contract fields; no ts', () => {
  const st = makeQueue();
  st.q.push('page');
  st.q.push('player_ready', { player: 0 });
  st.q.push('play', { player: 0, conscious: false });
  st.q.push('time', { t: 1.5, delta: 1.5, player: 0, muted: true, visible: true, conscious: true });
  st.q.push('pause', { player: 0 });
  st.q.push('seek', { t: 5, player: 0 });
  st.q.push('ended', { player: 0 });
  st.q.push('form_dom', { form: 0 });
  st.q.push('form_visible', { form: 0 });
  st.q.push('form_focus', { form: 0 });
  st.q.push('form_submit', { form: 0 });
  st.q.push('cta', {});
  st.q.flush();
  assert.equal(st.sent[0].events.length, 12);
  for (const ev of st.sent[0].events) {
    for (const k of Object.keys(ev)) {
      assert.ok(CONTRACT_FIELDS.has(k), 'unexpected field "' + k + '" on ' + ev.type);
    }
    assert.ok(!('ts' in ev), 'ts must not be serialized');
    assert.ok(!('start' in ev) && !('end' in ev) && !('via' in ev));
  }
});

test('failed flush retains the same seq batch; retry resends identical seqs (dedup)', () => {
  const st = makeQueue();
  st.q.push('page');
  st.q.push('player_ready', { player: 0 });
  st.failNext = 1;
  st.q.flush();
  st.q.flush();
  assert.equal(st.sent.length, 2);
  assert.deepEqual(st.sent[0].events.map((e) => e.seq), [1, 2]);
  assert.deepEqual(st.sent[1].events.map((e) => e.seq), [1, 2]);
});

test('bounded retries: after maxAttempts failed flushes the batch is dropped, seq continues', () => {
  const st = makeQueue({ maxAttempts: 3 });
  st.q.push('page');
  st.q.push('player_ready', { player: 0 });
  st.failNext = 999;
  st.q.flush();
  st.q.flush();
  st.q.flush();
  assert.equal(st.q.stats().dropped, 2);
  assert.equal(st.q.stats().pending, 0);
  st.failNext = 0;
  st.q.push('form_dom', { form: 0 });
  st.q.flush();
  assert.equal(st.sent.length, 4);
  assert.deepEqual(st.sent[3].events.map((e) => e.seq), [3]);
});

test('queue cap: newest events dropped when full (autoFlush off); maxEvents stops counting', () => {
  const st = makeQueue({ maxQueue: 3, maxEvents: 5, autoFlush: false });
  st.q.push('page');
  st.q.push('player_ready', { player: 0 });
  st.q.push('form_dom', { form: 0 });
  assert.equal(st.q.push('form_focus', { form: 0 }), 4); // counted, dropped from queue
  assert.equal(st.q.push('form_submit', { form: 0 }), 5); // counted, dropped from queue
  assert.equal(st.q.push('cta', {}), null);               // page cap reached
  st.q.flush();
  assert.equal(st.sent[0].events.length, 3);
  assert.equal(st.q.stats().total, 5);
  assert.equal(st.q.stats().dropped, 2);
});

test('queue overflow triggers an immediate flush (autoFlush on)', () => {
  const st = makeQueue({ maxQueue: 3 });
  st.q.push('page');
  st.q.push('player_ready', { player: 0 });
  st.q.push('form_dom', { form: 0 }); // hits cap => auto flush
  assert.equal(st.sent.length, 1);
  assert.equal(st.sent[0].events.length, 3);
  assert.equal(st.q.stats().pending, 0);
});

test('start() wires the periodic flush timer with flushMs', () => {
  let captured = null;
  const timers = {
    setInterval: (fn, ms) => { captured = { fn, ms }; return 7; },
    clearInterval: () => {},
  };
  const st = makeQueue({ timers, flushMs: 10000 });
  st.q.start();
  assert.equal(captured.ms, 10000);
  st.q.push('page');
  captured.fn();
  assert.equal(st.sent.length, 1);
  st.q.stop();
});

test('default timers survive receiver-sensitive native setInterval (Illegal invocation regression)', () => {
  // In Chromium, window.setInterval is receiver-sensitive: calling it as a
  // plain object method (this === that object) throws TypeError
  // "Illegal invocation". The default timers must wrap the natives so the
  // call receiver stays the global object.
  const vm = require('node:vm');
  const fs = require('node:fs');
  const src = fs.readFileSync(path.join(__dirname, '..', 'web', 'client-core.js'), 'utf8');
  const ctx = { module: { exports: {} } };
  const intervals = [];
  let cleared = null;
  ctx.setInterval = function (fn, ms) {
    // WebIDL receiver semantics: undefined/null this from a bare call is
    // replaced with globalThis; any other non-global receiver throws.
    if (this !== globalThis && this != null) { throw new TypeError('Illegal invocation'); }
    intervals.push(ms);
    return 4242;
  };
  ctx.clearInterval = function (id) {
    if (this !== globalThis && this != null) { throw new TypeError('Illegal invocation'); }
    cleared = id;
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  const Core = ctx.module.exports;
  assert.ok(Core && Core.createEventQueue, 'core exported in vm context');

  const st = makeQueue();
  const q = Core.createEventQueue({
    token: 'tok-1',
    send: () => true, // default timers: no injection
    now: () => 0,
  });
  assert.doesNotThrow(() => { q.start(); }, 'Illegal invocation must not happen');
  assert.deepEqual(intervals, [5000]); // default flushMs
  assert.doesNotThrow(() => { q.stop(); });
  assert.equal(cleared, 4242);
});

test('final (pagehide/beacon) flush never retries: failure drops batch', () => {
  const beacons = [];
  const beacon = (payload) => { beacons.push(payload); return false; };
  const st = makeQueue({ autoFlush: false });
  st.q.push('page');
  st.q.push('player_ready', { player: 0 });
  st.q.flush(beacon, { final: true });
  assert.equal(beacons.length, 1);
  assert.equal(beacons[0].token, 'tok-1');
  assert.equal(st.q.stats().dropped, 2);
  st.q.flush(); // nothing retained
  assert.equal(st.q.stats().pending, 0);
});

// ------------------------------------------------------------- end-to-end

test('end-to-end contract flow: page, player_ready, play(conscious), time, pause', () => {
  const env = makeQueue();
  const q = env.q;
  q.push('page');
  q.push('player_ready', { player: 0 });
  const mon = VSLCore.createActivationMonitor({
    now: () => env.clock,
    onConscious: (e) => { if (e.via !== 'play') q.push('play', { player: 0, conscious: true }); },
  });
  const tr = VSLCore.createPlaybackTracker({
    now: () => env.clock,
    onInterval: (iv) => q.push('time', {
      t: iv.t, delta: iv.delta, player: 0,
      muted: iv.muted, visible: iv.visible, conscious: mon.fired(),
    }),
    onSeek: (t) => q.push('seek', { t: t, player: 0 }),
  });
  // trusted activation then play (client.js play-handler order)
  mon.activation(env.clock);
  env.clock = 500;
  tr.play();
  mon.notePlay(env.clock); // fires conscious via play => carried by the play event
  q.push('play', { player: 0, conscious: mon.fired() });
  env.clock = 1000; tr.timeupdate(0);
  env.clock = 1500; tr.timeupdate(0.5);
  env.clock = 2000; tr.timeupdate(1);
  tr.pause();
  q.push('pause', { player: 0 });
  q.flush();
  assert.equal(env.sent.length, 1);
  const evs = env.sent[0].events;
  assert.deepEqual(evs.map((e) => e.type), ['page', 'player_ready', 'play', 'time', 'pause']);
  assert.equal(evs[2].conscious, true);
  const time = evs[3];
  assert.deepEqual(Object.keys(time).sort(),
    ['conscious', 'delta', 'muted', 'player', 'seq', 't', 'type', 'visible']);
  assert.equal(time.t, 1);
  assert.equal(time.delta, 1);
  assert.equal(time.player, 0);
  assert.equal(time.conscious, true);
  assert.equal(time.muted, true);
  assert.equal(time.visible, true);
});

test('end-to-end: unconscious muted playback, later conscious via unmute emits play{conscious:true}', () => {
  const env = makeQueue();
  const q = env.q;
  q.push('page');
  const mon = VSLCore.createActivationMonitor({
    now: () => env.clock,
    onConscious: (e) => { if (e.via !== 'play') q.push('play', { player: 0, conscious: true }); },
  });
  const tr = VSLCore.createPlaybackTracker({
    now: () => env.clock,
    onInterval: (iv) => q.push('time', {
      t: iv.t, delta: iv.delta, player: 0,
      muted: iv.muted, visible: iv.visible, conscious: mon.fired(),
    }),
    onSeek: () => {},
  });
  // autoplay muted, no activation: play event carries conscious:false
  env.clock = 1000; tr.play();
  mon.notePlay(env.clock);
  q.push('play', { player: 0, conscious: mon.fired() });
  env.clock = 2000; tr.timeupdate(0);
  env.clock = 3000; tr.timeupdate(1);
  // user clicks sound: activation, then observed unmute within window
  env.clock = 3200; mon.activation(env.clock);
  env.clock = 3500; tr.setMuted(false); // interval split
  mon.noteUnmute(env.clock); // conscious via unmute => extra play event
  env.clock = 4000; tr.timeupdate(2); // first unmuted sample
  env.clock = 5000; tr.timeupdate(3);
  tr.drain();
  q.flush();
  const evs = env.sent[0].events;
  assert.deepEqual(evs.map((e) => e.type), ['page', 'play', 'time', 'play', 'time']);
  assert.equal(evs[1].conscious, false);
  assert.equal(evs[3].conscious, true);
  assert.equal(evs[2].muted, true);
  assert.equal(evs[4].muted, false);
  assert.equal(evs[4].conscious, true);
  assert.equal(evs[4].t, 3);
  assert.equal(evs[4].delta, 2); // contiguous unmuted run 1->3 after the split
});

test('core exposes version for contract diagnostics', () => {
  assert.equal(typeof VSLCore.version, 'string');
});

test('async failed batch and concurrent pending never exceed transport cap', async () => {
  let resolve; const batches=[];
  const q=VSLCore.createEventQueue({token:'t',maxQueue:50,send:p=>{batches.push(p.events);return new Promise(r=>{resolve=r;});}});
  for(let i=0;i<100;i++)q.push('page');
  assert.equal(q.stats().pending,50);resolve(false);await Promise.resolve();await Promise.resolve();
  assert.ok(q.stats().pending<=50,'total retained queue bounded after failure');
  q.flush();assert.ok(batches.every(b=>b.length<=50));resolve(true);await Promise.resolve();await Promise.resolve();
  q.flush(()=>true,{final:true});assert.ok(batches.every(b=>b.length<=50));
  assert.ok(q.stats().dropped>=50,'capacity drops explicit instead of oversized retry');
  assert.deepEqual(batches[1].map(e=>e.seq),batches[0].map(e=>e.seq),'retry preserves original seq');
});

test('pagehide sends the final tail while an earlier fetch is unresolved', async () => {
  let resolve;
  const q = VSLCore.createEventQueue({token:'x',autoFlush:false,send:()=>new Promise(r=>{resolve=r;})});
  q.push('page');q.flush();q.push('time',{t:5,delta:5});q.push('form_visible');q.push('leave',{t:5});
  const beacons=[];
  assert.equal(q.flush(payload=>{beacons.push(payload);return true;},{final:true}),true);
  const events=beacons.flatMap(x=>x.events);
  assert.ok(events.some(x=>x.type==='leave'));assert.ok(events.some(x=>x.type==='form_visible'));
  assert.deepEqual(events.map(x=>x.seq),[1,2,3,4]);
  assert.equal(q.stats().pending,0);assert.ok(beacons.every(x=>x.events.length<=50));
  resolve(true);await Promise.resolve();assert.equal(q.stats().pending,0);
});

test('tracker: known-muted playback before any sound is a preview, sound ends it for good', () => {
  const st = makeTracker({ muted: true });
  st.tr.play(); st.tr.timeupdate(0);
  assert.equal(st.tr.previewing(), true);
  st.tick(1000); st.tr.timeupdate(1);
  st.tick(1000); st.tr.timeupdate(2);
  st.tr.setMuted(false); // the viewer taps "listen"
  st.tick(1000); st.tr.timeupdate(3);
  st.tr.setMuted(true); // muting later is still watching
  st.tick(1000); st.tr.timeupdate(4);
  st.tr.drain();
  assert.deepEqual(st.intervals.map(iv => [iv.t, iv.muted, iv.preview === true]),
    [[2, true, true], [3, false, false], [4, true, false]]);
  assert.equal(st.tr.previewing(), false);
});

test('tracker: an unknown mute state is never a preview, so existing players are unchanged', () => {
  const st = makeTracker();
  st.tr.play(); st.tr.timeupdate(0); st.tick(1000); st.tr.timeupdate(1); st.tr.drain();
  assert.equal(st.intervals.length, 1);
  assert.equal(st.intervals[0].muted, true);
  assert.ok(!('preview' in st.intervals[0]));
  assert.equal(st.tr.previewing(), false);
});
