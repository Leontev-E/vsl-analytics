/*!
 * VSL passive analytics client bootstrap (client.js)
 * PHP emits TWO defer tags, in this order:
 *   <script defer src="/_vsl/client-core.js"></script>
 *   <script defer src="/_vsl/client.js" data-vsl="<JSON-escaped config>"></script>
 * (defer tags execute in document order, so window.VSLCore is present.)
 * A single-tag deployment also works: client.js lazily injects
 * client-core.js from its own directory before booting.
 *
 * Config (attribute-escaped JSON): {token, selector, activationSelector,
 * formSelector, endpoint}. Read from document.currentScript at evaluation
 * time (defer => DOM ready). Exact selectors remain supported; opt-in
 * selector:'auto-bunny', discovery:true enables bounded Bunny discovery.
 *
 * Backend event contract: types page, player_ready, duration, play, pause, time,
 * seek, ended, form_dom, form_visible, form_focus, form_submit, cta;
 * fields seq, type, player, form, t, delta, muted, visible, conscious.
 * time = {t, delta<=10, player:0, muted, visible, conscious}, runs
 * drained at bounded <=5 s. conscious signal = play {player:0,
 * conscious:true} once. preview:true marks play/time of a known-muted
 * autoplay before any sound. No ts in serialized events.
 *
 * Fail-open: any instrumentation error silently disables the client and
 * never touches the landing page, its players, or its forms. No commands
 * to the player. No form field values. No storage/cookies.
 */
(function () {
  'use strict';

  var MAX_FORMS = 8;          // sequential form ids 0..7
  var PLAYER_RETRY_MS = 1000; // playerjs readiness retry
  var PLAYER_RETRY_MAX = 15;  // 15 s total, then give up silently
  var POLL_MS = 5000;         // passive getter poll period
  var DISCOVERY_MS = 7200000; // late players, bounded by the signed-token horizon
  var LIFETIME_MS = 7200000;  // signed-token horizon: support long VSL/forms
  var RESCAN_MS = 250;        // coalesce DOM mutations
  var POLL_MAX = 1440;        // bounded poll count (~2 hours)
  var ACTIVATION_WINDOW_MS = 3000;

  var script = (typeof document !== 'undefined' && document.currentScript) || null;
  var config = null;
  try {
    config = script && script.getAttribute('data-vsl') ? JSON.parse(script.getAttribute('data-vsl')) : null;
  } catch (e) { config = null; }
  if (!config || typeof config.token !== 'string' || !config.token ||
      typeof config.selector !== 'string' || !config.selector ||
      typeof config.endpoint !== 'string' || !config.endpoint) {
    return; // inert: bad or missing configuration
  }

  function coreUrl() {
    try {
      var src = script && script.src;
      if (!src) { return null; }
      return src.replace(/[^\/]*$/, 'client-core.js');
    } catch (e) { return null; }
  }

  function boot(Core) {
    try { orchestrate(Core); } catch (e) { /* fail-open: silently disable */ }
  }

  if (typeof window.VSLCore === 'object' && window.VSLCore) {
    boot(window.VSLCore);
    return;
  }

  (function loadCore() {
    var url = coreUrl();
    if (!url || typeof document === 'undefined') { return; }
    try {
      var s = document.createElement('script');
      s.src = url;
      s.async = false;
      s.onload = function () {
        if (typeof window.VSLCore === 'object' && window.VSLCore) { boot(window.VSLCore); }
      };
      s.onerror = function () { /* fail-open */ };
      (document.head || document.documentElement).appendChild(s);
    } catch (e) { /* fail-open */ }
  }());

  // ------------------------------------------------------------------

  function orchestrate(Core) {
    var disabled = false;
    var playerEl = null;
    var api = null;
    var playerReady = false;
    var playerInView = true; // actual player viewport visibility (IO)
    var polls = 0;
    var pollTimer = null;
    var knownMuted = null;
    var universal = config.selector === 'auto-bunny' && config.discovery === true;
    var readyTimer = null;
    var discoveryTimer = null;
    var discoveryEnd = null;
    var rescanTimer = null;
    var discoveryObserver = null;
    var playerObserver = null;
    var lifetimeTimer = null;
    var pendingActivation = null;
    var discoveryOpen = universal;
    var eventBindings = [];
    var nativeIdentity = null;
    var playerRetired = false;
    var lastPosition = null;
    var heartbeatTimer = null;

    // ---- transport ------------------------------------------------
    function noop() {}
    function post(payload, keepalive) {
      return fetch(config.endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        keepalive: keepalive,
        credentials: 'omit',
        cache: 'no-store',
      });
    }
    function beaconOnly(payload) {
      try {
        if (typeof navigator === 'undefined' || typeof navigator.sendBeacon !== 'function') { return false; }
        var blob = new Blob([JSON.stringify(payload)], { type: 'application/json' });
        return navigator.sendBeacon(config.endpoint, blob) === true;
      } catch (e) { return false; }
    }

    // Periodic batches use a plain fetch. keepalive requests share a 64 KB
    // in-flight budget per page, and in-app browsers do not give it back:
    // with a batch every 5 s every send failed after ~15 minutes (~180
    // batches), cutting retention, completion and form events at 14:30-15:00.
    function fetchSend(payload) {
      if (typeof fetch !== 'function') { return beaconOnly(payload); }
      try {
        return post(payload, false).then(function (r) {
          try { if (r && typeof r.text === 'function') { r.text().then(noop, noop); } } catch (e) {} // an unread body holds resources
          return !!(r && r.ok); // HTTP errors keep the bounded retry
        }, function () { return beaconOnly(payload); }); // network-level failure: hand the batch to the beacon
      } catch (e) { return beaconOnly(payload); }
    }

    // The page may be leaving (open, submit, hide, pagehide): beacon first,
    // a keepalive fetch only when the beacon is unavailable or refused.
    function beaconSend(payload) {
      if (beaconOnly(payload)) { return true; }
      if (typeof fetch !== 'function') { return false; }
      try {
        return post(payload, true).then(function (r) {
          try { if (r && typeof r.text === 'function') { r.text().then(noop, noop); } } catch (e) {} // releases the keepalive budget
          return !!(r && r.ok);
        }, function () { return false; });
      } catch (e) { return false; }
    }

    var queue = Core.createEventQueue({
      token: config.token,
      send: fetchSend,
      flushMs: 5000,   // aggregate flush: 5 s
      maxEvents: 4096, // two-hour playback plus lifecycle and form observations
      maxQueue: 50,
      maxAttempts: 12,
    });
    queue.start();
    // Keitaro click sub_id (rendered {subid} macro) links the session to its
    // conversion. An unrendered macro or anything else is never sent.
    var kt = (typeof config.kt === 'string' && /^[0-9a-z]{6,32}$/.test(config.kt)) ? config.kt : null;
    queue.push('page', kt ? { kt: kt } : undefined); // once per page, seq 1
    // Send the open at once: in-app browsers often close without pagehide,
    // so waiting for the 5 s aggregate flush lost short visits.
    queue.flush(beaconSend);
    var urgentTimer = null;
    function flushSoon() { // first play / form signals: deliver within ~1 s
      if (urgentTimer !== null) { return; }
      urgentTimer = setTimeout(function () { urgentTimer = null; if (!disabled) { queue.flush(); } }, 800);
    }
    heartbeatTimer = setInterval(function () {
      if (!disabled && !document.hidden) { queue.push('heartbeat'); }
    }, 30000);

    function retirePlayer() {
      if (playerRetired) { return; }
      playerRetired = true;
      // Losing a player must not discard page/form events. A VSL commonly
      // hides or removes its media element when it reveals the order form.
      try { tracker.pause(); } catch (e) {}
      clearInterval(pollTimer); clearInterval(readyTimer);
      clearInterval(discoveryTimer); clearTimeout(discoveryEnd); clearTimeout(rescanTimer);
      discoveryOpen = false; pendingActivation = null;
      if (discoveryObserver) { discoveryObserver.disconnect(); }
      if (playerObserver) { playerObserver.disconnect(); }
      for (var j = 0; j < eventBindings.length; j++) {
        try { if (api && typeof api.off === 'function') { api.off(eventBindings[j].type, eventBindings[j].fn); } } catch (e) {}
      }
      eventBindings = [];
      try { if (api && api._vslPassiveBridge === true && typeof api.destroy === 'function') { api.destroy(); } } catch (e) {}
    }

    function fail() { // fail-open: stop everything, keep the page intact
      disabled = true;
      try { queue.stop(); } catch (e) {}
      try {
        clearInterval(pollTimer);
        clearInterval(readyTimer);
        clearInterval(discoveryTimer);
        clearInterval(formMutationTimer);
        clearInterval(heartbeatTimer);
        clearTimeout(urgentTimer);
        clearTimeout(discoveryEnd);
        clearTimeout(rescanTimer);
        clearTimeout(formEndTimer);
        clearTimeout(lifetimeTimer);
        if (discoveryObserver) { discoveryObserver.disconnect(); }
        if (playerObserver) { playerObserver.disconnect(); }
        for (var i = 0; forms && i < forms.length; i++) {
          if (forms[i].observer) { forms[i].observer.disconnect(); }
        }
        for (var j = 0; j < eventBindings.length; j++) {
          if (api && typeof api.off === 'function') { api.off(eventBindings[j].type, eventBindings[j].fn); }
        }
        if (api && api._vslPassiveBridge === true && typeof api.destroy === 'function') { api.destroy(); }
        if (window.VSLHlsProvenance && typeof window.VSLHlsProvenance.stop === 'function') { window.VSLHlsProvenance.stop(); }
      } catch (e) {}
    }
    // Queue/observation lifetime is bounded too, not just getter retries.
    lifetimeTimer = setTimeout(onHide, LIFETIME_MS);

    // ---- activation (created before the tracker: time events carry it) --
    var monitor = Core.createActivationMonitor({
      windowMs: ACTIVATION_WINDOW_MS,
      onConscious: function (e) {
        // conscious via play is carried by the play event itself
        if (e.via !== 'play') {
          queue.push('play', { player: 0, conscious: true }); // once
          flushSoon();
        }
      },
    });

    // ---- playback: time / seek events -----------------------------
    var tracker = Core.createPlaybackTracker({
      drainEveryMs: 5000, // bounded <=5 s drain => delta <= 10 s time events
      maxChunk: 10,
      onInterval: function (iv) { // iv = {t, delta, muted, visible[, preview]}
        var ev = {
          t: iv.t, delta: iv.delta, player: 0,
          muted: iv.muted, visible: iv.visible,
          conscious: monitor.fired(),
        };
        if (iv.preview === true) { ev.preview = true; } // muted autoplay before any sound
        queue.push('time', ev);
      },
      onSeek: function (t) {
        lastPosition = t;
        queue.push('seek', { t: t, player: 0 });
      },
    });

    // ---- visibility: actual player viewport, not merely document.hidden
    function hiddenNow() {
      return (typeof document !== 'undefined' && document.hidden === true) || !playerInView;
    }
    function onVisChange() {
      if (disabled) { return; }
      try {
        tracker.setHidden(hiddenNow());
        if (document.hidden) { tracker.drain(); queue.flush(beaconSend, { final: true }); }
      } catch (e) {}
    }
    document.addEventListener('visibilitychange', onVisChange, true);

    // ---- activation capture (trusted only, inside player wrapper) --
    var activationSel = typeof config.activationSelector === 'string' ? config.activationSelector : null;

    function activationFrom(ev) {
      if (disabled || !ev.isTrusted) { return; }
      if (universal) {
        if (ev.target && ev.target !== document.body && ev.target !== document.documentElement) {
          pendingActivation = { target: ev.target, parent: ev.target.parentElement, at: Date.now() };
          applyPendingActivation();
          scheduleDiscovery(); // capture precedes landing click handlers/insertion
        }
        return;
      }
      if (!activationSel || !playerEl) { return; }
      var el = null;
      try { el = ev.target && ev.target.closest ? ev.target.closest(activationSel) : null; } catch (e) { return; }
      if (!el) { return; }
      var wrapper = playerEl.parentElement;
      var inside = wrapper && (wrapper === el || wrapper.contains(el) || el.contains(playerEl));
      if (!inside) { return; }
      monitor.activation(Date.now());
      // already playing and audible: tag via a sample immediately
      if (tracker.playing() && tracker.currentMuted() === false) {
        monitor.notePlaybackSample(Date.now(), true);
      }
    }

    function applyPendingActivation() {
      if (!pendingActivation || !playerEl || Date.now() - pendingActivation.at > ACTIVATION_WINDOW_MS) { return; }
      var wrapper = playerEl.parentElement;
      if (!wrapper || wrapper === document.body || wrapper === document.documentElement ||
          !(wrapper.contains(pendingActivation.target) || wrapper === pendingActivation.parent)) { return; }
      monitor.activation(pendingActivation.at);
      pendingActivation = null;
      if (tracker.playing() && tracker.currentMuted() === false) { monitor.notePlaybackSample(Date.now(), true); }
    }

    document.addEventListener('click', function (ev) {
      try { if (universal) { activationFrom(ev); } } catch (e) {}
    }, true);
    document.addEventListener('pointerdown', function (ev) {
      try { activationFrom(ev); } catch (e) {}
    }, true);
    document.addEventListener('keydown', function (ev) {
      try {
        if (ev.key === ' ' || ev.key === 'Enter' || ev.keyCode === 32 || ev.keyCode === 13) {
          activationFrom(ev);
        }
      } catch (e) {}
    }, true);

    // ---- player wiring (playerjs iframe; no commands ever sent) ----
    function pickPlayer() {
      try {
        var all = universal ? Array.prototype.slice.call(document.querySelectorAll('iframe')).concat(
          Array.prototype.slice.call(document.querySelectorAll('video'))) : document.querySelectorAll(config.selector);
        if (all.length > 200) { return null; } // bounded scan; never guess from a prefix
        var match = null;
        for (var i = 0; i < all.length; i++) {
          if (!hasDimensions(all[i]) || !stylesVisible(all[i])) { continue; }
          if (!universal) { return all[i]; }
          if (!(isBunny(all[i]) || nativeEvidence(all[i]))) { continue; }
          if (match) { return null; } // ambiguity => no attribution
          match = all[i];
        }
        return match;
      } catch (e) { return null; }
    }

    function isBunny(el) {
      if (el.tagName !== 'IFRAME') { return false; }
      var src = el.getAttribute('src');
      var lazy = el.getAttribute('data-src');
      function supported(value) {
        if (!value) { return false; }
        try {
          var u = new URL(value);
          return u.protocol === 'https:' && !u.username && !u.password && !u.port &&
            /^(player|iframe)\.mediadelivery\.net$/.test(u.hostname) &&
            /^\/(embed|play)\/[0-9]+\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/?$/i.test(u.pathname);
        } catch (e) { return false; }
      }
      // A real non-Bunny src must not be disguised by a lazy Bunny URL.
      if (src && src !== 'about:blank') { return supported(src); }
      return supported(lazy);
    }

    function hlsUrl(value) {
      if (typeof value !== 'string' || value.length > 4096) { return null; }
      try {
        var u = new URL(value, document.baseURI);
        if (u.protocol !== 'https:' || u.username || u.password || u.port ||
            !/^vz-[a-z0-9]+(?:-[a-z0-9]+)*\.b-cdn\.net$/.test(u.hostname) ||
            !/^\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/(?:playlist|(?:[0-9]{2,4}p\/)?video)\.m3u8$/i.test(u.pathname)) { return null; }
        return u.href;
      } catch (e) { return null; }
    }

    function nativeEvidence(el) {
      if (!el || el.tagName !== 'VIDEO' || typeof el.addEventListener !== 'function') { return null; }
      try {
        if (typeof window.HTMLMediaElement === 'function' && !(el instanceof window.HTMLMediaElement)) { return null; }
        var actual = el.currentSrc;
        var src = actual || el.getAttribute('src') || el.src;
        // The server catalog verified a live Bunny HLS source for this offer.
        // Observe its one visible media element, including private video.js/VHS
        // and MSE players, without modifying player globals or network methods.
        if (config.nativeMedia === true) {
          // A private MSE player may clear src while recovering. Readiness is
          // still based on metadata, never on the presence of this candidate.
          return { native: true, source: 'observed-media' };
        }
        if (src && src !== 'about:blank') {
          if (src.indexOf('blob:') === 0) {
            var provenance = window.VSLHlsProvenance;
            var proof = provenance && typeof provenance.forMedia === 'function' && provenance.forMedia(el);
            var source = proof && hlsUrl(proof.source);
            return source && proof.media === el && proof.blob === src ?
              { source: source, instance: proof.instance, generation: proof.generation, blob: proof.blob } : null;
          }
          var direct = hlsUrl(src);
          return direct ? { source: direct } : null;
        }
        // Lazy declarations identify a candidate, never manufacture readiness.
        var lazy = el.getAttribute('data-src') || el.getAttribute('data-bunny-src');
        var candidate = lazy ? hlsUrl(lazy) : null;
        if (lazy && !candidate) { return null; }
        var sources = el.querySelectorAll('source');
        if (sources.length > 20) { return null; }
        for (var i = 0; i < sources.length; i++) {
          var declared = sources[i].getAttribute('src') || sources[i].getAttribute('data-src');
          var valid = declared && hlsUrl(declared);
          if (!valid || (candidate && valid !== candidate)) { return null; }
          candidate = valid;
        }
        return candidate ? { source: candidate } : null;
      } catch (e) { return null; }
    }

    function selectedStillCurrent() {
      if (playerRetired) { return false; }
      if (universal && pickPlayer() !== playerEl) { return false; }
      if (nativeIdentity) {
        if (nativeIdentity.native === true) { return true; }
        var now = nativeEvidence(playerEl);
        if (!now || now.source !== nativeIdentity.source || now.instance !== nativeIdentity.instance ||
            now.generation !== nativeIdentity.generation || now.blob !== nativeIdentity.blob) { return false; }
      }
      return true;
    }

    // A local read-only adapter, not a replacement for the landing's player.
    function nativeApi(media) {
      var bindings = [];
      return {
        on: function (type, fn) {
          var names = type === 'ready' ? ['loadedmetadata', 'canplay', 'durationchange'] : [type];
          var callback = function () {
            if (type === 'ready') { if (media.readyState >= 1) { fn(); } }
            else if (type === 'play' || type === 'playing') { if (media.paused === false && media.ended !== true) { fn(); } }
            else if (type === 'pause') { if (media.paused === true && media.ended !== true) { fn(); } }
            else if (type === 'timeupdate') { if (!media.seeking) { fn({ seconds: media.currentTime }); } }
            else if (type === 'ended') { if (media.ended === true) { fn(); } }
            else { fn(); }
          };
          for (var i = 0; i < names.length; i++) { media.addEventListener(names[i], callback); }
          bindings.push({ type: type, fn: fn, names: names, callback: callback });
          if (type === 'ready' && media.readyState >= 1) { callback(); }
        },
        off: function (type, fn) {
          for (var i = bindings.length - 1; i >= 0; i--) {
            var b = bindings[i];
            if (b.type !== type || b.fn !== fn) { continue; }
            for (var j = 0; j < b.names.length; j++) { media.removeEventListener(b.names[j], b.callback); }
            bindings.splice(i, 1);
          }
        },
        getDuration: function (cb) { cb(media.duration); },
        getPaused: function (cb) { cb(media.paused || media.ended === true); },
        getCurrentTime: function (cb) { if (!media.seeking) { cb(media.currentTime); } },
        getMuted: function (cb) { cb(media.muted === true || media.volume === 0); },
        getPlaybackRate: function (cb) { cb(media.playbackRate); },
      };
    }

    function wirePlayer() {
      if (disabled || api) { return; }
      playerEl = pickPlayer();
      if (!playerEl) { return; }
      nativeIdentity = universal ? nativeEvidence(playerEl) : null;
      var bridge = window.VSLBunnyBridge && window.VSLBunnyBridge.Player;
      var Player = typeof bridge === 'function' ? bridge : (window.playerjs && window.playerjs.Player);
      if (!nativeIdentity && (playerEl.tagName !== 'IFRAME' || typeof Player !== 'function')) { return; }

      // player viewport visibility feeds the `visible` flag on time events
      try {
        playerObserver = new IntersectionObserver(function (entries) {
          if (disabled) { return; }
          var e = entries[entries.length - 1];
          playerInView = !!(e && e.isIntersecting);
          tracker.setHidden(hiddenNow());
        }, { threshold: [0] });
        playerObserver.observe(playerEl);
      } catch (e) { /* IO unavailable: visible stays document-level */ }

      try {
        api = nativeIdentity ? nativeApi(playerEl) : new Player(playerEl);
      } catch (e) {
        api = null;
        if (playerObserver) { playerObserver.disconnect(); }
        return;
      }
      applyPendingActivation();

      var durationSent = false;
      var durationBusy = false;
      var durationAttempts = 0;
      var lastSample = null;
      var stateVersion = 0;
      var sampleVersion = 0;
      var pollBusy = false;
      var endedSent = false;
      var readyAttached = false;
      var readyExpired = false;
      var readyTimers = 0;
      var readyLimit = nativeIdentity && nativeIdentity.native === true
        ? Math.ceil(LIFETIME_MS / PLAYER_RETRY_MS) : PLAYER_RETRY_MAX;
      readyTimer = setInterval(function () {
        readyTimers++;
        if (playerReady || readyTimers >= readyLimit) {
          clearInterval(readyTimer);
          if (!playerReady) { readyExpired = true; }
        } else {
          attach(); // retry only if registration previously threw
        }
      }, PLAYER_RETRY_MS);

      function attach() {
        if (readyAttached) { return; }
        try {
          var ready = function () {
            if (playerReady || readyExpired || disabled) { return; }
            if (!selectedStillCurrent()) { retirePlayer(); return; }
            playerReady = true;
            clearInterval(readyTimer);
            queue.push('player_ready', { player: 0 }); // once
            bindEvents();
            poll(); // includes metadata read; zero duration is not ready media
            if (!disabled) { pollTimer = setInterval(poll, POLL_MS); }
          };
          api.on('ready', ready);
          readyAttached = true;
          eventBindings.push({ type: 'ready', fn: ready });
        } catch (e) {}
      }
      attach();

      function currentPlayer() {
        if (disabled) { return false; }
        if (!selectedStillCurrent()) { retirePlayer(); return false; }
        return true;
      }

      function readDuration() {
        if (disabled || durationSent || durationBusy || durationAttempts >= POLL_MAX) { return; }
        if (!selectedStillCurrent()) { return; }
        durationAttempts++;
        durationBusy = true;
        var completed = false;
        try {
          api.getDuration(function (v) {
            if (completed) { return; }
            completed = true; durationBusy = false;
            if (!currentPlayer()) { return; }
            if (!durationSent && typeof v === 'number' && isFinite(v) && v > 0 && v <= 86400) {
              durationSent = true;
              queue.push('duration', { t: v, player: 0 });
            }
          });
        } catch (e) { completed = true; durationBusy = false; }
      }

      function observedState(playing) {
        if (playing === tracker.playing()) { return; }
        if (playing) {
          tracker.play();
          monitor.notePlay(Date.now());
          var started = { player: 0, conscious: monitor.fired() };
          if (tracker.previewing()) { started.preview = true; } // muted autoplay is not a start
          queue.push('play', started);
          flushSoon();
        } else {
          tracker.pause();
          lastSample = null;
          queue.push('pause', { player: 0 });
        }
      }
      function sample(s) {
        if (disabled || !tracker.playing() || typeof s !== 'number' || !isFinite(s) || s < 0 || s > 86400 || s === lastSample) { return; }
        lastSample = s;
        lastPosition = s;
        tracker.timeupdate(s); // first sample anchors here, never at zero
        if (tracker.currentMuted() === false) { monitor.notePlaybackSample(Date.now(), true); }
      }
      function on(type, fn) {
        var guarded = function (data) {
          if (disabled) { return; }
          if (!selectedStillCurrent()) { retirePlayer(); return; }
          fn(data);
        };
        try { api.on(type, guarded); eventBindings.push({ type: type, fn: guarded }); } catch (e) {}
      }
      function bindEvents() {
        on('play', function () { stateVersion++; endedSent = false; observedState(true); readDuration(); if (nativeIdentity) { sample(playerEl.currentTime); } });
        on('pause', function () { stateVersion++; observedState(false); });
        on('seeked', function () {
          sampleVersion++; lastSample = null;
          if (nativeIdentity && !tracker.playing()) {
            var t = playerEl.currentTime;
            if (typeof t === 'number' && isFinite(t) && t >= 0 && t <= 86400) { lastPosition = t; queue.push('seek', { t: t, player: 0 }); }
          } else { tracker.seeked(); if (nativeIdentity) { sample(playerEl.currentTime); } }
        });
        on('ended', function () {
          if (endedSent) { return; } endedSent = true;
          stateVersion++;
          tracker.ended(); lastSample = null;
          var ended = { player: 0 };
          if (lastPosition !== null) { ended.t = lastPosition; }
          queue.push('ended', ended);
        });
        on('timeupdate', function (data) {
          sampleVersion++;
          sample(data && data.seconds);
        });
        if (nativeIdentity) {
          on('playing', function () { stateVersion++; endedSent = false; observedState(!playerEl.paused); sample(playerEl.currentTime); });
          on('seeking', function () { sampleVersion++; lastSample = null; tracker.reset(); });
          on('volumechange', poll); on('ratechange', poll);
          on('loadedmetadata', readDuration); on('durationchange', readDuration);
          on('emptied', function () { stateVersion++; sampleVersion++; tracker.pause(); lastSample = null; });
          on('loadstart', function () { stateVersion++; sampleVersion++; tracker.pause(); lastSample = null; });
        }
      }

      function poll() { // bounded periodic read-only getters
        if (disabled || !playerReady || polls >= POLL_MAX) {
          if (pollTimer) { clearInterval(pollTimer); }
          return;
        }
        if (!selectedStillCurrent()) { retirePlayer(); return; }
        polls++;
        readDuration();
        try {
          api.getMuted(function (v) {
            if (!currentPlayer()) { return; }
            var m = (v === true || v === false) ? v : null;
            if (knownMuted === true && m === false) {
              monitor.noteUnmute(Date.now()); // observed unmute, may fire conscious
            }
            knownMuted = m;
            tracker.setMuted(m);
          });
        } catch (e) {}
        try {
          api.getPlaybackRate(function (v) {
            if (!currentPlayer()) { return; }
            tracker.setRate(typeof v === 'number' ? v : null);
          });
        } catch (e) {}
        if (pollBusy) { return; } // a non-responding getter cannot accumulate requests
        pollBusy = true;
        var version = stateVersion;
        try {
          api.getPaused(function (paused) {
            if (!currentPlayer()) { return; }
            if (version !== stateVersion || (paused !== true && paused !== false)) { pollBusy = false; return; }
            observedState(!paused);
            if (paused) { pollBusy = false; return; }
            var samples = sampleVersion;
            try {
              api.getCurrentTime(function (s) {
                pollBusy = false;
                if (!currentPlayer()) { return; }
                if (version === stateVersion && samples === sampleVersion) { sample(s); }
              });
            } catch (e) { pollBusy = false; }
          });
        } catch (e) { pollBusy = false; }
      }
    }

    function discover() {
      if (disabled || !discoveryOpen) { return; }
      if (api && !selectedStillCurrent()) { retirePlayer(); return; }
      wirePlayer();
    }
    function scheduleDiscovery() {
      if (!discoveryOpen || disabled || rescanTimer) { return; }
      rescanTimer = setTimeout(function () { rescanTimer = null; discover(); }, RESCAN_MS);
    }
    wirePlayer();
    if (universal) {
      try {
        discoveryObserver = new MutationObserver(scheduleDiscovery);
        discoveryObserver.observe(document.documentElement, {
          subtree: true, childList: true, attributes: true,
          attributeFilter: ['src', 'data-src', 'class', 'style', 'hidden'],
        });
      } catch (e) {}
      discoveryTimer = setInterval(discover, PLAYER_RETRY_MS);
      discoveryEnd = setTimeout(function () {
        discoveryOpen = false; pendingActivation = null;
        clearInterval(discoveryTimer); clearTimeout(rescanTimer);
        if (discoveryObserver) { discoveryObserver.disconnect(); }
      }, DISCOVERY_MS);
    }

    // ---- forms (presence / visibility / trusted focus / submit) ---
    var formSel = typeof config.formSelector === 'string' ? config.formSelector : (universal ? 'form' : null);
    var forms = []; // {el, id, visible, focus, submit}
    var formMutationTimer = null;
    var formEndTimer = null;
    var formsOpen = true;

    function stylesVisible(el) {
      try {
        var node = el;
        while (node) {
          var cs = window.getComputedStyle(node);
          if (!cs) { return false; }
          if (cs.display === 'none') { return false; }
          if (cs.visibility === 'hidden' || cs.visibility === 'collapse') { return false; }
          var op = parseFloat(cs.opacity);
          if (!isNaN(op) && op <= 0) { return false; }
          node = node.parentElement;
        }
        return true;
      } catch (e) { return false; }
    }

    function hasDimensions(el) {
      try {
        var r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      } catch (e) { return false; }
    }

    function visibleForm(rec) {
      if (disabled || !formsOpen || rec.visible || document.hidden || !stylesVisible(rec.el)) { return; }
      try {
        var r = rec.el.getBoundingClientRect();
        var w = window.innerWidth || document.documentElement.clientWidth;
        var h = window.innerHeight || document.documentElement.clientHeight;
        var area = r.width * r.height;
        var clipped = Math.max(0, Math.min(r.right, w) - Math.max(r.left, 0)) *
          Math.max(0, Math.min(r.bottom, h) - Math.max(r.top, 0));
        // Half of the form, or half of the screen for a form taller than the
        // viewport (mobile order forms often are; 50% of them never fits).
        if (!(r.width > 0 && r.height > 0 && clipped / Math.min(area, w * h) >= 0.5)) { return; }
        rec.visible = true;
        var position = { form: rec.id };
        if (lastPosition !== null) { position.t = lastPosition; position.player = 0; }
        queue.push('form_visible', position);
        flushSoon();
        if (rec.observer) { rec.observer.disconnect(); }
      } catch (e) {}
    }

    function registerForms() {
      if (disabled || !formsOpen || !formSel) { return; }
      for (var n = 0; n < forms.length; n++) { visibleForm(forms[n]); }
      if (forms.length >= MAX_FORMS) { return; }
      var found;
      try { found = document.querySelectorAll(formSel); } catch (e) { return; }
      for (var i = 0; i < found.length && forms.length < MAX_FORMS; i++) {
        var el = found[i];
        var known = false;
        for (var j = 0; j < forms.length; j++) { if (forms[j].el === el) { known = true; break; } }
        if (known) { continue; }
        var rec = { el: el, id: forms.length, visible: false, focus: false, submit: false };
        forms.push(rec);
        queue.push('form_dom', { form: rec.id }); // once each
        watchForm(rec);
      }
      // Keep visibility checks alive for hidden forms even at the form cap.
    }

    function watchForm(rec) {
      visibleForm(rec);
      try {
        rec.observer = new IntersectionObserver(function () { visibleForm(rec); }, { threshold: [0.5] });
        if (!rec.visible) { rec.observer.observe(rec.el); }
      } catch (e) { /* bounded geometry poll still works without IO */ }

      try {
        rec.el.addEventListener('focusin', function (ev) {
          if (disabled || rec.focus || !ev.isTrusted) { return; }
          var t = ev.target;
          if (!t || !rec.el.contains(t)) { return; }
          var tag = t.tagName;
          if (tag !== 'INPUT' && tag !== 'SELECT' && tag !== 'TEXTAREA') { return; }
          rec.focus = true;
          queue.push('form_focus', { form: rec.id }); // once each, no values, no field names
        }, true);
      } catch (e) {}

      try {
        rec.el.addEventListener('submit', function () {
          if (disabled || rec.submit) { return; }
          rec.submit = true;
          queue.push('form_submit', { form: rec.id }); // observed only, never intercepted
          queue.flush(beaconSend); // the page usually navigates right after submit
        }, true);
      } catch (e) {}
    }

    if (formSel) {
      registerForms();
      // Bounded registration/geometry checks for long-VSL late forms.
      try {
        formMutationTimer = setInterval(registerForms, 2000);
        formEndTimer = setTimeout(function () {
          formsOpen = false;
          clearInterval(formMutationTimer);
          for (var i = 0; i < forms.length; i++) {
            if (forms[i].observer) { forms[i].observer.disconnect(); }
          }
        }, LIFETIME_MS);
      } catch (e) {}
    }

    // ---- CTA (explicit [data-vsl-cta] opt-in only) -----------------
    try {
      document.addEventListener('click', function (ev) {
        if (disabled || !ev.isTrusted) { return; }
        var el = null;
        try { el = ev.target && ev.target.closest ? ev.target.closest('[data-vsl-cta]') : null; } catch (e) { return; }
        if (!el) { return; }
        queue.push('cta', {});
      }, true);
    } catch (e) {}

    // ---- unload ----------------------------------------------------
    function onHide() {
      if (disabled) { return; }
      try {
        tracker.drain();
        var leave = { player: 0 };
        if (lastPosition !== null) { leave.t = lastPosition; }
        queue.push('leave', leave);
        queue.flush(beaconSend, { final: true }); // never retried
      } catch (e) {}
      fail(); // event callbacks become inert; no player commands
    }
    window.addEventListener('pagehide', onHide);
  }
}());
