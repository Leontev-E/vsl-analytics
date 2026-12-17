/*
 * Isolated passive Bunny Player.js protocol bridge.
 * Protocol compatibility with Embed.ly Player.js (BSD-3-Clause), see
 * vendor/PLAYERJS-LICENSE.txt. This bridge exposes no player-control methods.
 * Never writes window.playerjs, iframe attributes or event-handler properties.
 */
(function () {
  'use strict';
  if (window.VSLBunnyBridge) { return; }
  var EVENTS = ['ready', 'play', 'pause', 'ended', 'timeupdate', 'seeked'];
  var GETTERS = ['getPaused', 'getMuted', 'getDuration', 'getCurrentTime', 'getPlaybackRate'];
  var counter = 0;
  function Player(frame) {
    var parsed;
    try { parsed = new URL(frame.src); } catch (e) { throw new Error('Unsupported iframe'); }
    if (frame.tagName !== 'IFRAME' || parsed.protocol !== 'https:' || parsed.username || parsed.password || parsed.port ||
        !/^(player|iframe)\.mediadelivery\.net$/.test(parsed.hostname) ||
        !/^\/(embed|play)\/[0-9]+\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/?$/i.test(parsed.pathname)) {
      throw new Error('Unsupported iframe');
    }
    var src = frame.src, origin = parsed.origin, target = frame.contentWindow;
    var records = [], closed = false, ready = false, attempts = 0, retry;
    function current() {
      if (closed) { return false; }
      if (frame.src !== src || frame.contentWindow !== target) { destroy(); return false; }
      return true;
    }
    function id() { counter++; return 'vsl-' + Date.now().toString(36) + '-' + counter.toString(36) + '-' + Math.random().toString(36).slice(2); }
    function send(method, value, listener) {
      if (!current()) { return; }
      var data = {context: 'player.js', version: '0.0.11', method: method, listener: listener};
      if (value !== undefined) { data.value = value; }
      try { target.postMessage(JSON.stringify(data), origin); } catch (e) { /* fail open */ }
    }
    function subscribe(rec) { send('addEventListener', rec.event, rec.id); }
    function retryReady() {
      if (!current() || ready || ++attempts > 15) { clearInterval(retry); return; }
      for (var i = 0; i < records.length; i++) { if (records[i].event === 'ready') { subscribe(records[i]); } }
    }
    function receive(event) {
      if (!current() || event.origin !== origin || event.source !== target) { return; }
      var data;
      try {
        if (typeof event.data !== 'string' || event.data.length > 65536) { return; }
        data = JSON.parse(event.data);
      } catch (e) { return; }
      if (!data || data.context !== 'player.js' || typeof data.event !== 'string') { return; }
      if (data.event === 'ready') {
        // A receiver announces readiness even before a subscription, and replies
        // to a ready subscription after loading. Both require source+origin.
        if (data.value && data.value.src && data.value.src !== src) { return; }
        if (!ready) {
          ready = true; clearInterval(retry);
          var pending = records.slice();
          for (var n = 0; n < pending.length; n++) {
            var rec = pending[n];
            if (rec.event === 'ready') {
              var at = records.indexOf(rec); if (at >= 0) { records.splice(at, 1); }
              try { rec.callback(true); } catch (e) {}
            }
          }
        }
        return;
      }
      for (var i = 0; i < records.length; i++) {
        var item = records[i];
        if (data.listener !== item.id || data.event !== item.event) { continue; }
        if (item.once) { records.splice(i, 1); }
        try { item.callback(data.value); } catch (e) {}
        break;
      }
    }
    function destroy() {
      if (closed) { return; }
      // off/destroy never issue player commands, only subscription cleanup.
      if (frame.src === src && frame.contentWindow === target) {
        records.forEach(function (rec) { if (!rec.once || rec.event === 'ready') { send('removeEventListener', rec.event, rec.id); } });
      }
      closed = true; records = []; clearInterval(retry);
      window.removeEventListener('message', receive, false);
      frame.removeEventListener('load', retryReady, false);
    }
    this.on = function (event, callback) {
      if (EVENTS.indexOf(event) < 0 || typeof callback !== 'function') { throw new Error('Unsupported passive event'); }
      if (!current()) { return; }
      if (event === 'ready' && ready) { callback(true); return; }
      if (records.length >= 64) { return; }
      var rec = {event: event, callback: callback, id: id(), once: event === 'ready'};
      records.push(rec); subscribe(rec);
    };
    this.off = function (event, callback) {
      var remove = records.filter(function (rec) { return rec.event === event && (!callback || rec.callback === callback); });
      records = records.filter(function (rec) { return remove.indexOf(rec) < 0; });
      remove.forEach(function (rec) { send('removeEventListener', rec.event, rec.id); });
    };
    this.destroy = destroy;
    this._vslPassiveBridge = true;
    GETTERS.forEach(function (method) {
      this[method] = function (callback) {
        if (!current() || !ready || typeof callback !== 'function') { return; }
        // One outstanding callback per getter; a nonresponsive frame cannot
        // accumulate closures across five-second polling for two hours.
        if (records.some(function (rec) { return rec.once && rec.event === method; })) { return; }
        var rec = {event: method, callback: callback, id: id(), once: true};
        records.push(rec); send(method, undefined, rec.id);
      };
    }, this);
    window.addEventListener('message', receive, false);
    frame.addEventListener('load', retryReady, false);
    retry = setInterval(retryReady, 1000);
  }
  window.VSLBunnyBridge = {Player: Player};
}());
