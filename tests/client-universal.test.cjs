'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname, '..');
const coreSource = fs.readFileSync(path.join(root, 'web/client-core.js'), 'utf8');
const clientSource = fs.readFileSync(path.join(root, 'web/client.js'), 'utf8');
const bunny = 'https://iframe.mediadelivery.net/embed/123/12345678-1234-1234-1234-123456789abc';

// Small DOM/clock boundary; the real unchanged Core runs inside the VM.
function harness(options = {}) {
  let now = 1000, nextId = 0;
  const timers = new Map(), listeners = {}, mutations = [], intersections = [];
  const nodes = [], players = [], sent = [], calls = [];
  function element(tag, attrs = {}, parent = null) {
    const el = { tagName: tag.toUpperCase(), parentElement: parent, attrs, style: {},
      rect: { width: 640, height: 360, top: 10, left: 10, right: 650, bottom: 370 },
      getBoundingClientRect() { return this.rect; },
      getAttribute(k) { return this.attrs[k] || null; },
      setAttribute() { throw new Error('DOM write forbidden'); },
      contains(other) { for (; other; other = other.parentElement) { if (other === this) return true; } return false; },
      closest(sel) { for (let n = this; n; n = n.parentElement) { if (n.attrs.id && sel === '#' + n.attrs.id) return n; } return null; },
      addEventListener(type, cb) { (this.listeners[type] ||= []).push(cb); }, listeners: {} };
    return el;
  }
  const html = element('html'), body = element('body', {}, html);
  const wrapper = element('div', { id: 'wrapper' }, body);
  function addFrame(url = bunny, parent = wrapper, attrs = {}) {
    const el = element('iframe', { src: url, ...attrs }, parent); nodes.push(el); return el;
  }
  const config = { token: 'test-token', endpoint: '/collect', selector: 'auto-bunny', discovery: true, ...options.config };
  const document = { hidden: false, documentElement: html, body,
    currentScript: { src: 'https://fixture.test/_vsl/client.js', getAttribute: k => k === 'data-vsl' ? JSON.stringify(config) : null },
    querySelectorAll(sel) {
      if (sel === 'iframe' || sel === 'iframe[src], iframe[data-src]') return nodes.filter(n => n.tagName === 'IFRAME');
      if (sel === 'form') return nodes.filter(n => n.tagName === 'FORM');
      if (sel === '#chosen') return nodes.filter(n => n.attrs.id === 'chosen');
      if (sel === 'auto-bunny') return [];
      return [];
    },
    addEventListener(type, cb) { (listeners[type] ||= []).push(cb); },
    removeEventListener(type, cb) { listeners[type] = (listeners[type] || []).filter(f => f !== cb); } };
  class Player {
    constructor(el) { this.el = el; this.handlers = {}; this.paused = options.paused ?? true; this.time = options.time ?? 0; players.push(this); }
    on(type, cb) { (this.handlers[type] ||= []).push(cb); if (type === 'ready' && options.immediateReady) cb(); }
    off(type, cb) { this.handlers[type] = (this.handlers[type] || []).filter(f => f !== cb); }
    emit(type, data) { for (const cb of [...(this.handlers[type] || [])]) cb(data); }
    getDuration(cb) { calls.push('getDuration'); cb(options.duration ?? 100); if (options.doubleDuration) cb(200); }
    getPaused(cb) { calls.push('getPaused'); cb(this.paused); }
    getCurrentTime(cb) { calls.push('getCurrentTime'); cb(this.time); }
    getMuted(cb) { calls.push('getMuted'); cb(false); }
    getPlaybackRate(cb) { calls.push('getPlaybackRate'); cb(1); }
  }
  for (const method of ['play', 'pause', 'mute', 'unmute', 'setVolume', 'setCurrentTime', 'setMuted', 'setLoop', 'setPlaybackRate']) {
    Player.prototype[method] = () => { calls.push(method); throw new Error('player control forbidden'); };
  }
  const window = { document, playerjs: { Player }, innerWidth: 1000, innerHeight: 800,
    getComputedStyle: el => ({ display: 'block', visibility: 'visible', opacity: '1', ...el.style }),
    addEventListener(type, cb) { (listeners[type] ||= []).push(cb); },
    removeEventListener: document.removeEventListener };
  const context = { window, document, self: window, URL, isFinite, Blob,
    Date: { now: () => now }, navigator: options.navigator || {},
    fetch: options.fetch || ((url, opts) => { sent.push(JSON.parse(opts.body)); return { then: cb => cb({ ok: true }) }; }),
    setInterval(fn, ms) { const id = ++nextId; timers.set(id, { fn, ms, at: now + ms, interval: true }); return id; },
    clearInterval: id => timers.delete(id),
    setTimeout(fn, ms) { const id = ++nextId; timers.set(id, { fn, ms, at: now + ms, interval: false }); return id; },
    clearTimeout: id => timers.delete(id),
    MutationObserver: class { constructor(cb) { this.cb = cb; this.active = false; mutations.push(this); } observe() { this.active = true; } disconnect() { this.active = false; } },
    IntersectionObserver: class { constructor(cb) { this.cb = cb; intersections.push(this); } observe(el) { this.el = el; } disconnect() { this.disconnected = true; } } };
  function tick(ms) {
    const end = now + ms;
    for (;;) {
      let found;
      for (const [id, timer] of timers) if (timer.at <= end && (!found || timer.at < found[1].at)) found = [id, timer];
      if (!found) break;
      const [id, timer] = found; now = timer.at;
      if (timer.interval) timer.at += timer.ms; else timers.delete(id);
      timer.fn();
    }
    now = end;
  }
  const h = { nodes, players, calls, sent, timers, mutations, intersections, document, window, wrapper, body,
    element, addFrame, tick,
    mutate() { for (const m of mutations) if (m.active) m.cb([]); },
    fire(type, target, trusted = true, extra = {}) { for (const cb of [...(listeners[type] || [])]) cb({ target, isTrusted: trusted, ...extra }); },
    events() { h.fire('pagehide', body); return sent.flatMap(p => p.events); },
    boot() { vm.createContext(context); vm.runInContext(coreSource, context); vm.runInContext(clientSource, context); },
  };
  return h;
}

function types(h, type) { return h.events().filter(e => e.type === type); }

test('auto-bunny discovers a late data-src iframe after a trusted poster click', () => {
  const h = harness(); const poster = h.element('button', { id: 'vidThumb' }, h.wrapper);
  h.boot(); assert.equal(h.players.length, 0);
  h.fire('click', poster);
  h.addFrame('', h.wrapper, { 'data-src': bunny }); h.mutate(); h.tick(300);
  assert.equal(h.players.length, 1);
  h.players[0].emit('ready'); h.players[0].paused = false; h.players[0].emit('play');
  assert.equal(types(h, 'play').filter(e => e.conscious).length, 1);
});

test('poster removal after capture retains only its nearby wrapper activation', () => {
  const h = harness(); const poster = h.element('button', { id: 'vidThumb' }, h.wrapper);
  h.boot(); h.fire('click', poster); poster.parentElement = null;
  h.addFrame(); h.mutate(); h.tick(300); assert.equal(h.players.length, 1);
  h.players[0].paused = false; h.players[0].emit('ready');
  assert.equal(types(h, 'play').filter(e => e.conscious).length, 1);
});

test('universal form discovery needs no per-offer form selector', () => {
  const h = harness(); h.nodes.push(h.element('form', {}, h.body)); h.boot();
  assert.equal(types(h, 'form_visible').length, 1);
});

test('hidden decoy rejected; exactly one visible supported Bunny iframe selected', () => {
  const h = harness(); const hidden = h.addFrame(); hidden.style.opacity = '0'; const real = h.addFrame(bunny.replace('/embed/', '/play/'));
  h.boot(); assert.equal(h.players.length, 1); assert.equal(h.players[0].el, real);
});

test('two visible Bunny players are ambiguous and remain unattributed', () => {
  const h = harness(); h.addFrame(); h.addFrame(); h.boot(); h.tick(1000);
  assert.equal(h.players.length, 0); assert.equal(types(h, 'player_ready').length, 0);
});

test('duration is passively read on ready and emitted once even for duplicate callbacks', () => {
  const h = harness({ doubleDuration: true }); h.addFrame(); h.boot();
  const p = h.players[0]; assert.ok(p); p.emit('ready'); p.emit('ready'); h.tick(6000);
  const duration = types(h, 'duration'); assert.equal(duration.length, 1); assert.equal(duration[0].t, 100); assert.equal(duration[0].player, 0);
  assert.equal(h.calls.filter(c => c === 'getDuration').length, 1);
});

test('zero duration at ready retries after play and emits exactly one positive duration', () => {
  const h = harness({ duration: 0 }); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready');
  assert.equal(h.sent.flatMap(p => p.events).filter(e => e.type === 'duration').length, 0);
  let calls = 0; p.getDuration = cb => { calls++; cb(100); cb(200); };
  p.emit('play'); h.tick(10000);
  const duration = types(h, 'duration'); assert.equal(duration.length, 1); assert.equal(duration[0].t, 100); assert.equal(calls, 1);
});

test('unanswered duration getter has only one outstanding request', () => {
  const h = harness(); h.addFrame(); h.boot(); const p = h.players[0]; let calls = 0;
  p.getDuration = () => { calls++; }; p.emit('ready'); p.emit('play'); h.tick(20000);
  assert.equal(calls, 1); assert.equal(types(h, 'duration').length, 0);
});

test('already-running autoplay anchors at observed time, never fabricates past playback or consciousness', () => {
  const h = harness({ paused: false, time: 70 }); h.addFrame(); h.boot();
  assert.ok(h.players[0]); const p = h.players[0]; p.emit('ready');
  h.tick(5000); p.time = 75; p.emit('timeupdate', { seconds: 75 });
  // The poll ran at time 70, so use the next observed interval after the new sample.
  h.tick(1000); p.time = 76; p.emit('timeupdate', { seconds: 76 });
  const events = h.events(); const time = events.filter(e => e.type === 'time');
  assert.ok(time.length); assert.ok(time.every(e => e.t - e.delta >= 70));
  assert.ok(time.reduce((s, e) => s + e.delta, 0) <= 6);
  assert.equal(events.filter(e => e.type === 'play').length, 1);
  assert.ok(events.filter(e => e.type === 'play').every(e => !e.conscious));
});

test('poll and player events do not duplicate play, pause, or identical media samples', () => {
  const h = harness({ paused: false, time: 10 }); h.addFrame(); h.boot(); const p = h.players[0]; assert.ok(p); p.emit('ready'); p.emit('play');
  h.tick(1000); p.time = 11; p.emit('timeupdate', { seconds: 11 }); p.emit('timeupdate', { seconds: 11 });
  p.paused = true; p.emit('pause'); p.emit('pause');
  const ev = h.events(); assert.equal(ev.filter(e => e.type === 'play').length, 1); assert.equal(ev.filter(e => e.type === 'pause').length, 1);
  assert.equal(ev.filter(e => e.type === 'seek').length, 0);
});

test('explicit selectors stay supported without universal discovery flags', () => {
  const h = harness({ config: { selector: '#chosen', discovery: false, activationSelector: '#chosen' } });
  h.addFrame('https://other.test/embed', h.wrapper, { id: 'chosen' }); h.boot(); assert.equal(h.players.length, 1);
  h.players[0].emit('ready'); assert.equal(types(h, 'player_ready').length, 1);
});

test('form visibility is rechecked after CSS reveal even without a new intersection callback', () => {
  const h = harness({ config: { formSelector: 'form' } }); const form = h.element('form', {}, h.body); form.style.display = 'none'; h.nodes.push(form);
  Object.defineProperty(form, 'value', { get() { throw new Error('never read values'); } });
  h.boot(); const io = h.intersections.find(i => i.el === form);
  if (io) io.cb([{ isIntersecting: true, intersectionRatio: 1 }]);
  h.tick(2000); assert.equal(h.sent.flatMap(p => p.events).filter(e => e.type === 'form_visible').length, 0);
  form.style.display = 'block'; h.tick(2000);
  assert.equal(types(h, 'form_visible').length, 1);
});

test('getter-only integration never controls the player or rewrites iframe attributes', () => {
  const h = harness(); h.addFrame(); h.boot(); assert.ok(h.players[0]); h.players[0].emit('ready'); h.tick(20000);
  assert.ok(h.calls.length); assert.ok(h.calls.every(c => c.startsWith('get')));
});

test('discovery rejects malformed, insecure, lookalike, hidden-ancestor and zero-size players', () => {
  for (const url of [bunny.replace('https:', 'http:'), bunny.replace('iframe.mediadelivery.net', 'iframe.mediadelivery.net.evil.test'), bunny.replace('/123/', '/abc/'), bunny.replace('123456789abc', 'bad'), 'https://user:pass@iframe.mediadelivery.net/embed/123/12345678-1234-1234-1234-123456789abc']) {
    const h = harness(); h.addFrame(url); h.boot(); assert.equal(h.players.length, 0, url);
  }
  const h = harness(); h.wrapper.style.visibility = 'hidden'; h.addFrame(); h.boot(); assert.equal(h.players.length, 0);
  const z = harness(); z.addFrame().rect.width = 0; z.boot(); assert.equal(z.players.length, 0);
});

test('untrusted activation and unrelated parent clicks never make autoplay conscious', () => {
  for (const trusted of [false, true]) {
    const h = harness({ paused: false, time: 10 }); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready');
    h.fire('click', trusted ? h.element('button', {}, h.body) : h.element('button', {}, h.wrapper), trusted);
    h.tick(1000); p.emit('timeupdate', { seconds: 11 });
    assert.ok(types(h, 'play').every(e => !e.conscious));
  }
});

test('invalid metadata is never emitted as duration', () => {
  for (const duration of [0, -1, 86401, NaN, Infinity, '100']) {
    const h = harness({ duration }); h.addFrame(); h.boot(); h.players[0].emit('ready');
    assert.equal(types(h, 'duration').length, 0);
  }
});

test('late playerjs and mutation storms use a bounded/coalesced rescan', () => {
  const h = harness(); h.addFrame(); const lib = h.window.playerjs; h.window.playerjs = null; h.boot();
  for (let i = 0; i < 100; i++) h.mutate();
  assert.ok(h.timers.size < 10); h.window.playerjs = lib; h.tick(1000); assert.equal(h.players.length, 1);
  h.tick(120000); assert.ok(h.mutations.some(m => m.active));
  h.fire('pagehide',h.body); assert.ok(h.mutations.every(m => !m.active));
});

test('a second visible player appearing after discovery expires stops attribution', () => {
  const h = harness({ paused: false, time: 10 }); h.addFrame(); h.boot(); h.players[0].emit('ready'); h.tick(121000);
  h.addFrame(); h.tick(5000); const calls = h.calls.length; h.tick(5000);
  assert.equal(h.calls.length, calls);
});

test('stale asynchronous getters cannot overwrite newer play or time events', () => {
  const h = harness({ paused: true }); h.addFrame(); h.boot(); const p = h.players[0];
  let pausedReply, timeReply;
  p.getPaused = cb => { pausedReply = cb; }; p.getCurrentTime = cb => { timeReply = cb; };
  p.emit('ready'); p.emit('play'); pausedReply(true); // stale pause loses to the play event
  h.tick(5000); pausedReply(false); p.emit('timeupdate', { seconds: 50 }); timeReply(20);
  h.tick(1000); p.emit('timeupdate', { seconds: 51 });
  const events = h.events(); assert.equal(events.filter(e => e.type === 'pause').length, 0); assert.equal(events.filter(e => e.type === 'seek').length, 0);
});

test('pending paused callback rejects newly ambiguous players after discovery expires', () => {
  const h = harness(); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready'); h.tick(121000);
  let reply; p.getPaused = cb => { reply = cb; }; h.tick(5000); assert.ok(reply);
  h.addFrame(); reply(false);
  assert.equal(types(h, 'play').length, 0);
});

test('pending time callback rejects newly ambiguous players after discovery expires', () => {
  const h = harness({ paused: false, time: 10 }); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready'); h.tick(121000);
  let reply; p.getCurrentTime = cb => { reply = cb; }; h.tick(5000); assert.ok(reply);
  h.addFrame(); reply(11);
  assert.equal(types(h, 'time').length, 0);
});

test('pending muted/rate callbacks never mutate tracker after post-window ambiguity', () => {
  for (const getter of ['getMuted', 'getPlaybackRate']) {
    const h = harness(); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready'); h.tick(121000);
    let reply; p[getter] = cb => { reply = cb; }; h.tick(5000); assert.ok(reply);
    h.addFrame(); reply(getter === 'getMuted' ? false : 2);
    // Player attribution stops immediately; the page/form queue remains alive.
    const calls=h.calls.length;h.tick(10000);assert.equal(h.calls.length,calls,getter);
    assert.ok(h.mutations.every(m=>!m.active));
  }
});

test('pending duration callback rejects newly ambiguous players after discovery expires', () => {
  const h = harness(); h.addFrame(); h.boot(); const p = h.players[0]; let reply;
  p.getDuration = cb => { reply = cb; }; p.emit('ready'); h.tick(121000); assert.ok(reply);
  h.addFrame(); reply(100); const calls=h.calls.length;h.tick(10000);assert.equal(h.calls.length,calls); assert.equal(types(h, 'duration').length, 0);
});

test('ready with newly ambiguous players produces no player metadata', () => {
  const h = harness(); h.addFrame(); h.boot(); h.addFrame(); h.players[0].emit('ready');
  assert.equal(types(h, 'player_ready').length, 0);
});

test('immediate player ready callbacks initialize duration and polling once', () => {
  const h = harness({ immediateReady: true, paused: false, time: 30 }); h.addFrame(); h.boot();
  const ev = h.events(); assert.equal(ev.filter(e => e.type === 'duration').length, 1); assert.equal(ev.filter(e => e.type === 'play').length, 1);
});

test('late player discovery remains available and ends with the two hour lifetime', () => {
  const h = harness(); h.boot(); h.tick(120001); h.addFrame(); h.mutate(); h.fire('click', h.wrapper); h.tick(2000);
  assert.equal(h.players.length, 1); h.tick(1200000); assert.ok(h.timers.size > 0);
  h.tick(7200000); assert.equal(h.timers.size, 0); assert.ok(h.mutations.every(m => !m.active));
});

test('form CSS reveal after 120 seconds and submit after 1200 seconds remain observed', () => {
  const h = harness(); const form = h.element('form', {}, h.body); form.style.display = 'none'; h.nodes.push(form); h.boot();
  h.tick(121000); form.style.display = 'block'; h.tick(2000); h.tick(1000); // detection + urgent flush (<1 s)
  assert.equal(h.sent.flatMap(p => p.events).filter(e => e.type === 'form_visible').length, 1);
  h.tick(5000); assert.equal(h.sent.flatMap(p => p.events).filter(e => e.type === 'form_visible').length, 1);
  h.tick(1100000); for (const cb of form.listeners.submit) cb({});
  assert.equal(types(h, 'form_submit').length, 1);
});

test('late DOM forms are discovered well after the initial player window', () => {
  const h = harness(); h.boot(); h.tick(1300000); h.nodes.push(h.element('form', {}, h.body)); h.tick(2000);
  assert.equal(types(h, 'form_dom').length, 1);
});

test('passive polling and actual intervals still work at 1903 seconds', () => {
  const h = harness({ paused: false, time: 1900 }); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready');
  h.tick(1903000); const calls = h.calls.length; p.time = 1903; p.emit('timeupdate', { seconds: 1903 });
  h.tick(1000); p.time = 1904; p.emit('timeupdate', { seconds: 1904 }); h.tick(5000);
  assert.ok(h.calls.length > calls); assert.ok(types(h, 'time').some(e => e.t === 1904 && e.delta >= 1));
});

test('ready retries never multiply ready handlers and ignore readiness past deadline', () => {
  const h = harness(); h.addFrame(); h.boot(); h.tick(16000);
  assert.equal(h.players[0].handlers.ready.length, 1); h.players[0].emit('ready');
  assert.equal(types(h, 'player_ready').length, 0);
});

test('pagehide teardown stops all timers and ignores subsequent player callbacks', () => {
  const h = harness({ paused: false, time: 10 }); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready');
  const events = h.events(); const count = events.length; assert.equal(h.timers.size, 0);
  p.emit('play'); p.emit('timeupdate', { seconds: 11 }); h.fire('visibilitychange', h.body); h.tick(5000);
  assert.equal(h.sent.flatMap(p => p.events).length, count);
});

test('form-visible requires viewport overlap and does not stop at eight hidden registered forms', () => {
  const h = harness({ config: { formSelector: 'form' } });
  for (let i = 0; i < 8; i++) { const f = h.element('form', {}, h.body); f.style.display = 'none'; h.nodes.push(f); }
  h.boot(); h.nodes[0].style.display = 'block'; h.nodes[0].rect.top = 900; h.nodes[0].rect.bottom = 1260; h.tick(2000);
  assert.equal(h.sent.flatMap(p => p.events).filter(e => e.type === 'form_visible').length, 0);
  h.nodes[0].rect.top = 10; h.nodes[0].rect.bottom = 370; h.tick(2000);
  assert.equal(types(h, 'form_visible').length, 1);
});

test('lifecycle beacons preserve last observed position and heartbeat stops on hide', () => {
  const h = harness({ paused: false, time: 20 }); h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready');
  h.tick(30000); p.time = 23; p.emit('timeupdate', { seconds: 23 });
  const ev = h.events();
  assert.ok(ev.some(e => e.type === 'heartbeat'));
  assert.equal(ev.filter(e => e.type === 'leave').length, 1);
  assert.equal(ev.find(e => e.type === 'leave').t, 23);
  assert.equal(h.timers.size, 0);
});

test('form appearance records the passive player position without reading fields', () => {
  const h = harness({ paused: false, time: 42, config: { formSelector: 'form' } }); h.addFrame();
  const form = h.element('form', {}, h.body); form.style.display = 'none'; h.nodes.push(form);
  h.boot(); h.players[0].emit('ready'); form.style.display = 'block'; h.tick(2000);
  const ev = h.events().find(e => e.type === 'form_visible'); assert.equal(ev.t, 42);
});

module.exports = { harness, bunny };

test('page open is sent immediately with a rendered Keitaro sub_id', () => {
  const h = harness({ config: { kt: '2uc8b0921n5op' } }); h.boot();
  const page = h.sent.flatMap(p => p.events).filter(e => e.type === 'page');
  assert.equal(page.length, 1); assert.equal(page[0].seq, 1); assert.equal(page[0].kt, '2uc8b0921n5op');
});

test('an unrendered {subid} macro or junk is never reported', () => {
  for (const kt of ['{subid}', 'ABC', '12', 'x'.repeat(40), 5]) {
    const h = harness({ config: { kt } }); h.boot();
    const page = h.sent.flatMap(p => p.events).filter(e => e.type === 'page');
    assert.equal(page.length, 1); assert.equal('kt' in page[0], false, String(kt));
  }
});

test('a form taller than the viewport counts once it fills half of the screen', () => {
  const h = harness(); const form = h.element('form', {}, h.body); h.nodes.push(form);
  form.rect = { width: 1000, height: 2000, top: 400, left: 0, right: 1000, bottom: 2400 }; // 400 of 800 px visible
  h.boot(); h.tick(3000);
  assert.equal(types(h, 'form_visible').length, 1);
});

test('a tall form barely scrolled into view is not yet visible', () => {
  const h = harness(); const form = h.element('form', {}, h.body); h.nodes.push(form);
  form.rect = { width: 1000, height: 2000, top: 700, left: 0, right: 1000, bottom: 2700 }; // 100 of 800 px
  h.boot(); h.tick(3000);
  assert.equal(types(h, 'form_visible').length, 0);
});

test('periodic batches never use keepalive and keep flowing past two hundred sends', () => {
  const opts = [], beacons = [];
  const fetch = (url, o) => { opts.push(o); return { then: cb => cb({ ok: true }) }; };
  const h = harness({ paused: false, time: 0, fetch, navigator: { sendBeacon: (u, b) => { beacons.push(b); return true; } } });
  h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready'); p.emit('play');
  for (let s = 1; s <= 1200; s++) { h.tick(1000); p.time = s; p.emit('timeupdate', { seconds: s }); }
  const periodic = opts.filter(o => o.keepalive !== true);
  assert.ok(periodic.length >= 200, 'a 20-minute view sends hundreds of periodic batches: ' + periodic.length);
  assert.equal(opts.filter(o => o.keepalive === true).length, 0, 'keepalive is reserved for a refused beacon');
  const times = periodic.flatMap(o => JSON.parse(o.body).events).filter(e => e.type === 'time');
  assert.ok(Math.max(...times.map(e => e.t)) >= 1190, 'playback after 15 minutes is still sent');
});

test('a network failure hands the batch to the beacon instead of dropping it', () => {
  const beacons = [];
  const fetch = () => ({ then: (ok, fail) => fail(new TypeError('Failed to fetch')) });
  const h = harness({ paused: false, time: 0, fetch, navigator: { sendBeacon: (u, b) => { beacons.push(b); return true; } } });
  h.addFrame(); h.boot(); const p = h.players[0]; p.emit('ready'); p.emit('play');
  for (let s = 1; s <= 20; s++) { h.tick(1000); p.time = s; p.emit('timeupdate', { seconds: s }); }
  assert.ok(beacons.length >= 3, 'failed periodic sends go out as beacons: ' + beacons.length);
});

test('form submit and the first open go out as beacons that survive navigation', () => {
  const beacons = [], opts = [];
  const fetch = (url, o) => { opts.push(o); return { then: cb => cb({ ok: true }) }; };
  const h = harness({ fetch, navigator: { sendBeacon: (u, b) => { beacons.push(b); return true; } }, config: { formSelector: 'form' } });
  const form = h.element('form', {}, h.body); h.nodes.push(form);
  h.boot(); const opened = beacons.length; assert.ok(opened >= 1, 'open is sent by beacon at once');
  for (const cb of form.listeners.submit || []) cb({ target: form, isTrusted: true });
  assert.equal(beacons.length, opened + 1, 'submit is flushed by beacon');
});
