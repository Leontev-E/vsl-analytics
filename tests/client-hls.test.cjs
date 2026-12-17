'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname, '..');
const core = fs.readFileSync(path.join(root, 'web/client-core.js'), 'utf8');
const client = fs.readFileSync(path.join(root, 'web/client.js'), 'utf8');
const provenanceFile = path.join(root, 'tests/fixtures/client-provenance-legacy.js');
const manifest = 'https://vz-00000000-abc.b-cdn.net/11111111-2222-3333-4444-555555555555/playlist.m3u8?token=unchanged';
const second = manifest.replace('11111111', '22222222');

// Boundary doubles model DOM and native media values only; playback/queue/activation
// execute the production Core unchanged. They do not assert real Bunny behavior.
function harness(options = {}) {
  let now = 1000, nextId = 0;
  const timers = new Map(), listeners = {}, mutations = [], ios = [];
  const nodes = [], sent = [], calls = [], writes = [], state = new WeakMap();
  function element(tag, attrs = {}, parent = null) {
    return { tagName: tag.toUpperCase(), attrs, parentElement: parent, style: {}, listeners: {},
      rect: { width: 640, height: 360, top: 10, left: 10, right: 650, bottom: 370 },
      getAttribute(k) { return this.attrs[k] || null; },
      getBoundingClientRect() { return this.rect; },
      setAttribute() { writes.push('attribute'); throw Error('DOM write forbidden'); },
      contains(other) { for (; other; other = other.parentElement) if (other === this) return true; return false; },
      addEventListener(type, cb) { (this.listeners[type] ||= []).push(cb); },
      removeEventListener(type, cb) { this.listeners[type] = (this.listeners[type] || []).filter(f => f !== cb); },
      querySelectorAll(sel) { return nodes.filter(n => n.tagName === sel.toUpperCase() && n.parentElement === this); },
    };
  }
  class HTMLMediaElement {}
  const html = element('html'), body = element('body', {}, html), wrapper = element('div', {}, body);
  function video(src = manifest, attrs = {}, parent = wrapper) {
    const el = Object.assign(new HTMLMediaElement(), element('video', { src, ...attrs }, parent));
    const values = { currentSrc: src, src, paused: true, ended: false, currentTime: 0, duration: 100,
      muted: false, volume: 1, playbackRate: 1, readyState: 1, seeking: false };
    state.set(el, values);
    for (const key of Object.keys(values)) Object.defineProperty(el, key, {
      get: () => values[key], set() { writes.push(key); throw Error('media write forbidden'); }, configurable: true,
    });
    for (const method of ['play', 'pause', 'load', 'fastSeek']) el[method] = () => { calls.push(method); throw Error('player command forbidden'); };
    nodes.push(el); return el;
  }
  const config = { token: 'fixture', endpoint: '/collect', selector: 'auto-bunny', discovery: true, ...options.config };
  const document = { hidden: false, documentElement: html, body, baseURI: 'https://fixture.test/',
    currentScript: { src: 'https://fixture.test/_vsl/client.js', getAttribute: k => k === 'data-vsl' ? JSON.stringify(config) : null },
    querySelectorAll(sel) { return nodes.filter(n => sel.split(',').some(s => s.trim().toUpperCase() === n.tagName)); },
    addEventListener(type, cb) { (listeners[type] ||= []).push(cb); },
    removeEventListener(type, cb) { listeners[type] = (listeners[type] || []).filter(f => f !== cb); },
  };
  const window = { document, HTMLMediaElement, innerWidth: 1000, innerHeight: 800,
    getComputedStyle: el => ({ display: 'block', visibility: 'visible', opacity: '1', ...el.style }),
    addEventListener: document.addEventListener, removeEventListener: document.removeEventListener };
  const context = vm.createContext({ window, self: window, document, URL, isFinite, Blob,
    Date: { now: () => now }, navigator: {},
    fetch: (url, opts) => { sent.push(JSON.parse(opts.body)); return { then: cb => cb({ ok: true }) }; },
    setInterval(fn, ms) { const id = ++nextId; timers.set(id, { fn, at: now + ms, ms }); return id; },
    clearInterval: id => timers.delete(id),
    setTimeout(fn, ms) { const id = ++nextId; timers.set(id, { fn, at: now + ms }); return id; },
    clearTimeout: id => timers.delete(id),
    MutationObserver: class { constructor(cb) { this.cb = cb; this.active = false; mutations.push(this); } observe() { this.active = true; } disconnect() { this.active = false; } },
    IntersectionObserver: class { constructor(cb) { this.cb = cb; ios.push(this); } observe(el) { this.el = el; } disconnect() { this.disconnected = true; } },
  });
  function tick(ms) {
    const end = now + ms;
    for (;;) {
      let due;
      for (const entry of timers) if (entry[1].at <= end && (!due || entry[1].at < due[1].at)) due = entry;
      if (!due) break;
      const [id, timer] = due; now = timer.at;
      if (timer.ms) timer.at += timer.ms; else timers.delete(id);
      timer.fn();
    }
    now = end;
  }
  const h = { window, document, nodes, wrapper, body, sent, timers, mutations, ios, calls, writes, element, video, tick,
    media(el, values) { Object.assign(state.get(el), values); if ('src' in values) el.attrs.src = values.src; },
    emit(el, type, extra = {}) { for (const cb of [...(el.listeners[type] || [])]) cb({ type, target: el, ...extra }); },
    fire(type, target = body, extra = {}) { for (const cb of [...(listeners[type] || [])]) cb({ target, isTrusted: true, ...extra }); },
    mutate() { for (const observer of mutations) if (observer.active) observer.cb([]); },
    all() { h.tick(5000); return sent.flatMap(p => p.events); },
    events() { h.fire('pagehide'); return sent.flatMap(p => p.events); },
    bootstrap() { if (fs.existsSync(provenanceFile)) vm.runInContext(fs.readFileSync(provenanceFile, 'utf8'), context); },
    boot() { vm.runInContext(core, context); vm.runInContext(client, context); },
    Hls() {
      class Hls {
        loadSource(src, extra) { calls.push(['loadSource', this, src, extra]); if (this.throwLoad) throw this.throwLoad; this.url = src; return 'loaded'; }
        attachMedia(media, extra) { calls.push(['attachMedia', this, media, extra]); if (this.throwAttach) throw this.throwAttach; if (this.falseAttach) return false; this.media = media;
          h.media(media, { src: 'blob:fixture/' + (++nextId), currentSrc: 'blob:fixture/' + nextId }); return 'attached'; }
        detachMedia() { calls.push(['detachMedia', this]); this.media = null; return 'detached'; }
        destroy() { this.media = null; return 'destroyed'; }
      }
      return Hls;
    },
  };
  return h;
}
function of(events, type) { return events.filter(e => e.type === type); }
function playing(h, v, t) { h.media(v, { paused: false, currentTime: t }); h.emit(v, 'play'); }

test('source-backed native offer measures an opaque MSE player without Hls globals or hooks', () => {
  const h = harness({config: {nativeMedia: true}}); const v = h.video('blob:private-videojs-player');
  h.boot(); playing(h, v, 0); h.tick(1200); h.media(v, {currentTime: 1.2}); h.emit(v, 'timeupdate');
  const ev = h.events(); assert.equal(of(ev, 'player_ready').length, 1);
  assert.equal(of(ev, 'play').length, 1); assert.ok(of(ev, 'time').length > 0);
  assert.equal(h.window.Hls, undefined); assert.equal(h.window.VSLHlsProvenance, undefined);
  assert.equal(h.calls.length, 0); assert.equal(h.writes.length, 0);
});

test('native offer survives a player MSE reload and does not count the source change as watched time', () => {
  const h = harness({config: {nativeMedia: true}}); const v = h.video('blob:first');
  h.boot(); playing(h, v, 0); h.tick(1000); h.media(v, {currentTime: 1}); h.emit(v, 'timeupdate');
  h.emit(v, 'emptied'); h.media(v, {currentSrc:'blob:recovery',src:'blob:recovery',currentTime:0,paused:true});
  h.emit(v,'loadstart'); h.tick(1000); playing(h,v,0);h.tick(1000);h.media(v,{currentTime:1});h.emit(v,'timeupdate');
  const ev=h.events();assert.ok(of(ev,'play').length>=2);assert.ok(of(ev,'time').length>=2);
  assert.ok(of(ev,'time').reduce((s,e)=>s+e.delta,0)<=2.01);
});

for (const transition of ['hidden', 'removed']) test(`form submission is retained after the player is ${transition}`, () => {
  const h=harness({config:{nativeMedia:true}});const v=h.video('blob:opaque');
  const form=h.element('form',{},h.body);h.nodes.push(form);h.boot();playing(h,v,0);
  h.tick(1200);h.media(v,{currentTime:1.2});h.emit(v,'timeupdate');
  if(transition==='hidden')v.style.display='none';else h.nodes.splice(h.nodes.indexOf(v),1);
  h.mutate();h.tick(300);h.emit(form,'submit');const ev=h.events();
  assert.equal(of(ev,'page').length,1);assert.equal(of(ev,'form_submit').length,1);
  assert.equal(h.calls.length,0);assert.equal(h.writes.length,0);
});

test('a native player inserted after three minutes still starts measurement',()=>{
  const h=harness({config:{nativeMedia:true}});h.boot();h.tick(180000);
  const v=h.video('blob:late-private');h.mutate();h.tick(300);playing(h,v,0);
  const ev=h.events();assert.equal(of(ev,'player_ready').length,1);assert.equal(of(ev,'play').length,1);
});

test('native player retirement removes every analytics media subscription',()=>{
 const h=harness({config:{nativeMedia:true}});const v=h.video('blob:private');h.boot();
 v.style.display='none';h.mutate();h.tick(300);
 assert.equal(Object.values(v.listeners).reduce((n,callbacks)=>n+callbacks.length,0),0);
});

test('native metadata may arrive after thirty seconds and temporary empty MSE src does not retire the player',()=>{
 const h=harness({config:{nativeMedia:true}});const v=h.video('');h.media(v,{readyState:0,duration:NaN});h.boot();h.tick(30000);
 assert.equal(h.sent.flatMap(p=>p.events).filter(e=>e.type==='player_ready').length,0);
 h.media(v,{readyState:1,duration:60,currentSrc:'blob:first',src:'blob:first'});h.emit(v,'loadedmetadata');playing(h,v,0);
 h.emit(v,'emptied');h.media(v,{readyState:0,currentSrc:'',src:'',paused:true});h.mutate();h.tick(1000);
 h.media(v,{readyState:1,currentSrc:'blob:recovered',src:'blob:recovered'});h.emit(v,'loadedmetadata');playing(h,v,0);
 const ev=h.events();assert.equal(of(ev,'player_ready').length,1);assert.ok(of(ev,'play').length>=2);
});

test('retiring native video before metadata removes its readiness subscriptions',()=>{
 const h=harness({config:{nativeMedia:true}});const v=h.video(manifest);h.media(v,{readyState:0});h.boot();
 v.style.display='none';h.mutate();h.tick(300);
 assert.equal(Object.values(v.listeners).reduce((n,callbacks)=>n+callbacks.length,0),0);
});

for (const kind of ['src', 'source', 'data-src', 'source-data-src']) test(`native direct Bunny ${kind} is discovered without playerjs or selectors`, () => {
  const h = harness(); const v = h.video(kind === 'src' ? manifest : '');
  if (kind === 'source' || kind === 'source-data-src') h.nodes.push(h.element('source', { [kind === 'source' ? 'src' : 'data-src']: manifest }, v));
  if (kind === 'data-src') v.attrs['data-src'] = manifest;
  h.media(v, { currentSrc: kind.includes('data-src') ? '' : manifest }); h.boot();
  const ev = h.events(); assert.equal(of(ev, 'player_ready').length, 1); assert.equal(of(ev, 'duration')[0]?.t, 100);
});

test('native events use observed media properties, never event payloads or setters', () => {
  const h = harness(); const v = h.video(); h.boot(); playing(h, v, 40);
  h.emit(v, 'timeupdate', { seconds: 999 }); h.tick(1000); h.media(v, { currentTime: 41 }); h.emit(v, 'timeupdate', { seconds: 999 });
  h.media(v, { paused: true }); h.emit(v, 'pause'); h.emit(v, 'pause');
  const ev = h.events(); assert.equal(of(ev, 'play').length, 1); assert.equal(of(ev, 'pause').length, 1);
  assert.ok(of(ev, 'time').some(e => e.t === 41 && e.delta === 1));
  assert.ok(of(ev, 'time').every(e => e.t - e.delta >= 40)); assert.deepEqual(h.writes, []); assert.deepEqual(h.calls, []);
});

test('native fake play when actually paused does not fabricate a play', () => {
  const h = harness(); const v = h.video(); h.boot(); h.emit(v, 'play'); assert.equal(of(h.events(), 'play').length, 0);
});

test('native autoplay starts at observed time and remains unconscious', () => {
  const h = harness(); const v = h.video(); h.media(v, { paused: false, currentTime: 70 }); h.boot();
  h.tick(1000); h.media(v, { currentTime: 71 }); h.emit(v, 'timeupdate');
  const ev = h.events(); assert.equal(of(ev, 'play').length, 1); assert.ok(of(ev, 'play').every(e => !e.conscious));
  assert.ok(of(ev, 'time').some(e => e.t === 71 && e.delta === 1));
});

test('native trusted nearby activation, real volumechange and ratechange are observed', () => {
  const h = harness(); const v = h.video(); h.media(v, { muted: true }); h.boot(); h.fire('click', v); playing(h, v, 0); h.emit(v, 'timeupdate');
  h.media(v, { muted: false, playbackRate: 2 }); h.emit(v, 'volumechange'); h.emit(v, 'ratechange');
  h.tick(1000); h.media(v, { currentTime: 2 }); h.emit(v, 'timeupdate');
  const ev = h.events(); assert.equal(of(ev, 'play').filter(e => e.conscious).length, 1); assert.ok(of(ev, 'time').some(e => e.muted === false));
});

test('native seeking cuts playback; seeked reports exact target even while paused', () => {
  const h = harness(); const v = h.video(); h.boot(); playing(h, v, 0); h.emit(v, 'timeupdate');
  h.tick(1000); h.media(v, { currentTime: 1 }); h.emit(v, 'timeupdate');
  h.media(v, { seeking: true, currentTime: 70 }); h.emit(v, 'seeking'); h.emit(v, 'timeupdate');
  h.media(v, { seeking: false }); h.emit(v, 'seeked'); h.media(v, { paused: true }); h.emit(v, 'pause');
  h.media(v, { currentTime: 30 }); h.emit(v, 'seeked');
  const ev = h.events(); assert.deepEqual(of(ev, 'seek').map(e => e.t), [70, 30]); assert.ok(of(ev, 'time').reduce((n, e) => n + e.delta, 0) <= 1);
});

test('native ended is observed once, invalid metadata is retried not fabricated', () => {
  const h = harness(); const v = h.video(); h.media(v, { duration: 0 }); h.boot(); assert.equal(of(h.all(), 'duration').length, 0);
  h.media(v, { duration: 120 }); h.emit(v, 'durationchange'); playing(h, v, 0);
  h.media(v, { paused: true, ended: true, currentTime: 120 }); h.emit(v, 'ended'); h.emit(v, 'ended');
  const ev = h.events(); assert.equal(of(ev, 'duration').length, 1); assert.equal(of(ev, 'duration')[0].t, 120); assert.equal(of(ev, 'ended').length, 1);
});

test('native ready waits for observed metadata rather than data-src alone', () => {
  const h = harness(); const v = h.video('', { 'data-src': manifest }); h.media(v, { readyState: 0, duration: NaN }); h.boot();
  assert.equal(of(h.all(), 'player_ready').length, 0);
  h.media(v, { readyState: 1, currentSrc: manifest, src: manifest, duration: 100 }); h.emit(v, 'loadedmetadata');
  assert.equal(of(h.events(), 'player_ready').length, 1);
});

test('late native video and source appear inside the bounded initial discovery window', () => {
  const h = harness(); h.boot(); h.tick(60000); const v = h.video(); h.mutate(); h.tick(300); playing(h, v, 0);
  assert.equal(of(h.events(), 'player_ready').length, 1);
});

test('unrelated URL mentions/data-bunny-src cannot attribute a visible blob', () => {
  const h = harness(); const v = h.video('blob:unrelated', { 'data-bunny-src': manifest, 'data-src': manifest });
  h.window.anyConfig = { src: manifest }; h.bootstrap(); h.boot(); playing(h, v, 0);
  assert.equal(of(h.events(), 'player_ready').length, 0);
});

test('early hooks bind a private Hls instance to the exact video without exposing that instance globally', () => {
  const h = harness(); h.bootstrap(); h.window.Hls = h.Hls(); const instance = new h.window.Hls(); const v = h.video('');
  instance.loadSource(manifest); instance.attachMedia(v); h.boot(); playing(h, v, 4); h.emit(v, 'timeupdate');
  h.tick(1000); h.media(v, { currentTime: 5 }); h.emit(v, 'timeupdate');
  const ev = h.events(); assert.equal(of(ev, 'player_ready').length, 1); assert.ok(of(ev, 'time').some(e => e.t === 5));
  assert.deepEqual(h.writes, []); assert.deepEqual(h.calls.map(c => c[0]), ['loadSource', 'attachMedia']);
});

test('Hls attach-before-load and already loaded window.Hls are supported', () => {
  const h = harness(); h.window.Hls = h.Hls(); h.bootstrap(); const instance = new h.window.Hls(); const v = h.video('');
  instance.attachMedia(v); instance.loadSource(manifest); h.boot(); assert.equal(of(h.events(), 'player_ready').length, 1);
});

test('Hls bound hidden decoy never attributes a different visible unrelated blob', () => {
  const h = harness(); h.bootstrap(); h.window.Hls = h.Hls(); const instance = new h.window.Hls(); const decoy = h.video('');
  decoy.style.display = 'none'; instance.loadSource(manifest); instance.attachMedia(decoy); h.video('blob:unrelated'); h.boot();
  assert.equal(of(h.events(), 'player_ready').length, 0);
});

test('native direct/source swaps invalidate attribution immediately before callbacks', () => {
  for (const source of [second, 'https://other.test/video.m3u8', 'blob:unknown']) {
    const h = harness(); const v = h.video(); h.boot(); assert.equal(of(h.all(), 'player_ready').length, 1); h.media(v, { src: source, currentSrc: source }); playing(h, v, 80);
    const ev = h.events(); assert.equal(of(ev, 'play').length, 0, source); assert.equal(h.timers.size, 0);
  }
});

for (const operation of ['loadSource', 'detachMedia', 'destroy', 'replace-media', 'replace-blob']) test(`Hls ${operation} invalidates prior selected provenance`, () => {
  const h = harness(); h.bootstrap(); h.window.Hls = h.Hls(); const instance = new h.window.Hls(); const v = h.video('');
  instance.loadSource(manifest); instance.attachMedia(v); h.boot(); assert.equal(of(h.all(), 'player_ready').length, 1);
  if (operation === 'loadSource') instance.loadSource(second);
  else if (operation === 'replace-media') instance.media = h.video('blob:other');
  else if (operation === 'replace-blob') h.media(v, { src: 'blob:other', currentSrc: 'blob:other' });
  else instance[operation]();
  playing(h, v, 80); assert.equal(of(h.events(), 'play').length, 0); assert.equal(h.timers.size, 0);
});

test('two exact Hls owners of one media are ambiguous rather than newest-wins', () => {
  const h = harness(); h.bootstrap(); h.window.Hls = h.Hls(); const v = h.video('');
  for (let i = 0; i < 2; i++) { const instance = new h.window.Hls(); instance.loadSource(i ? second : manifest); instance.attachMedia(v); }
  h.boot(); assert.equal(of(h.events(), 'player_ready').length, 0);
});

test('one iframe plus one supported native video are ambiguous', () => {
  const h = harness(); h.video(); h.nodes.push(h.element('iframe', { src: 'https://iframe.mediadelivery.net/embed/123/11111111-2222-3333-4444-555555555555' }, h.wrapper));
  h.boot(); assert.equal(of(h.events(), 'player_ready').length, 0);
});

test('currentSrc of non-Bunny media cannot be disguised by Bunny source attributes', () => {
  const h = harness(); const v = h.video(manifest, { 'data-src': manifest }); h.media(v, { currentSrc: 'https://other.test/real.m3u8' }); h.boot();
  assert.equal(of(h.events(), 'player_ready').length, 0);
});

test('malformed/insecure/custom/lookalike direct HLS URLs remain unsupported', () => {
  for (const src of [manifest.replace('https:', 'http:'), manifest.replace('.b-cdn.net', '.b-cdn.net.evil.test'), manifest.replace('vz-', 'custom-'), manifest.replace('/playlist.m3u8', '/video.mp4'), manifest.replace('https://', 'https://u:p@'), manifest.replace('.net/', '.net:444/')]) {
    const h = harness(); h.video(src); h.boot(); assert.equal(of(h.events(), 'player_ready').length, 0, src);
  }
});

test('hidden native decoys are ignored; new ambiguity after 120 seconds ends observation', () => {
  const h = harness(); const decoy = h.video(); decoy.style.display = 'none'; const v = h.video(); h.boot();
  assert.equal(of(h.all(), 'player_ready').length, 1); h.tick(121000); h.video(second); playing(h, v, 50); assert.equal(of(h.events(), 'play').length, 0); assert.equal(h.timers.size, 0);
});

test('native removal stops measurement and detaches all native listeners', () => {
  const h = harness(); const v = h.video(); h.boot(); assert.equal(of(h.all(), 'player_ready').length, 1); h.nodes.splice(h.nodes.indexOf(v), 1); playing(h, v, 50);
  assert.equal(of(h.events(), 'play').length, 0); assert.equal(Object.values(v.listeners).flat().length, 0);
});

test('native exit flushes observed intervals; late callbacks are inert and forms remain passive', () => {
  const h = harness(); const v = h.video(); const form = h.element('form', {}, h.body); h.nodes.push(form); h.boot();
  playing(h, v, 0); h.emit(v, 'timeupdate'); h.tick(1000); h.media(v, { currentTime: 1 }); h.emit(v, 'timeupdate'); h.emit(form, 'submit');
  const ev = h.events(); assert.ok(of(ev, 'time').some(e => e.delta === 1)); assert.equal(of(ev, 'form_submit').length, 1);
  assert.equal(h.timers.size, 0); const count = h.sent.flatMap(p => p.events).length; h.emit(v, 'play'); h.tick(5000);
  assert.equal(h.sent.flatMap(p => p.events).length, count); assert.deepEqual(h.writes, []);
});

test('hook wrappers preserve args, this, returns and identical thrown errors; throws revoke evidence', () => {
  const h = harness(); h.bootstrap(); h.window.Hls = h.Hls(); const instance = new h.window.Hls(); const v = h.video('');
  assert.equal(instance.loadSource(manifest, 17), 'loaded'); assert.equal(instance.attachMedia(v, 18), 'attached');
  assert.ok(h.window.VSLHlsProvenance?.forMedia(v));
  const error = new Error('landing error'); instance.throwLoad = error;
  assert.throws(() => instance.loadSource(second, 19), e => e === error); assert.equal(h.window.VSLHlsProvenance.forMedia(v), null);
  assert.equal(h.calls[0][1], instance); assert.equal(h.calls[0][3], 17); assert.equal(h.calls[1][3], 18);
});

test('failed/false attach never retains prior evidence', () => {
  for (const throws of [false, true]) {
    const h = harness(); h.bootstrap(); h.window.Hls = h.Hls(); const instance = new h.window.Hls(); const v = h.video('');
    instance.loadSource(manifest); instance.attachMedia(v);
    if (throws) instance.throwAttach = new Error('attach failed'); else instance.falseAttach = true;
    try { instance.attachMedia(v); } catch (e) { assert.equal(e, instance.throwAttach); }
    assert.equal(h.window.VSLHlsProvenance?.forMedia(v), null);
  }
});

test('duplicate bootstrap does not double wrap; stop restores wrappers and future Hls assignment', () => {
  const h = harness(); const Hls = h.Hls(); const original = Hls.prototype.loadSource; h.bootstrap(); h.window.Hls = Hls;
  const wrapped = Hls.prototype.loadSource; h.bootstrap(); assert.notEqual(wrapped, original); assert.equal(Hls.prototype.loadSource, wrapped);
  h.window.VSLHlsProvenance.stop(); assert.equal(Hls.prototype.loadSource, original); assert.equal(h.window.Hls, Hls);
  const replacement = h.Hls(); h.window.Hls = replacement; assert.equal(h.window.Hls, replacement);
});

test('nonconfigurable/accessor Hls globals fail open without replacing owner descriptors', () => {
  for (const accessor of [true, false]) {
    const h = harness(); const Hls = h.Hls(); let reads = 0;
    const descriptor = accessor ? { get() { reads++; return Hls; }, configurable: false } : { value: Hls, writable: false, configurable: false };
    Object.defineProperty(h.window, 'Hls', descriptor); const before = Object.getOwnPropertyDescriptor(h.window, 'Hls'); h.bootstrap();
    assert.deepEqual(Object.getOwnPropertyDescriptor(h.window, 'Hls'), before); assert.equal(reads, 0);
  }
});

module.exports = { harness, manifest };

test('native muted autoplay is a preview until the viewer turns the sound on and restarts', () => {
  const h = harness({ config: { nativeMedia: true } }); const v = h.video('blob:local-hls');
  h.media(v, { muted: true, paused: false, currentTime: 0, duration: 848 }); h.boot();
  for (let s = 1; s <= 20; s++) { h.tick(1000); h.media(v, { currentTime: s }); h.emit(v, 'timeupdate'); }
  h.fire('click', v); h.media(v, { muted: false }); h.emit(v, 'volumechange'); // tap "listen"
  h.media(v, { seeking: true, currentTime: 0 }); h.emit(v, 'seeking');
  h.media(v, { seeking: false }); h.emit(v, 'seeked');
  for (let s = 1; s <= 10; s++) { h.tick(1000); h.media(v, { currentTime: s }); h.emit(v, 'timeupdate'); }
  const ev = h.events(), plays = of(ev, 'play'), times = of(ev, 'time');
  assert.equal(plays[0].preview, true, 'the muted autoplay start is a preview');
  assert.ok(plays.some(e => e.conscious === true && e.preview !== true), 'the tap starts the view');
  const preview = times.filter(e => e.preview === true), watched = times.filter(e => e.preview !== true);
  assert.ok(preview.every(e => e.muted === true));
  assert.ok(Math.max(...preview.map(e => e.t)) >= 19, 'the teaser is reported as preview');
  assert.ok(watched.length > 0 && watched.every(e => e.muted === false && e.t <= 10));
  assert.ok(Math.max(...watched.map(e => e.t)) >= 9, 'playback with sound after the restart is watching');
});
