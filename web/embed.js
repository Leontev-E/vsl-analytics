/**
 * Universal 1-tag loader for static HTML, CDN, WordPress, Webflow, or external trackers.
 * Usage:
 *   <script defer src="https://vsl.example.com/_vsl/embed.js"
 *           data-offer="de-glucocare-vsl"
 *           data-clickid-param="subid"></script>
 */
(function () {
  'use strict';
  var tag = document.currentScript;
  if (!tag) return;
  var offer = (tag.getAttribute('data-offer') || '').trim();
  if (!offer) return;

  var srcUrl;
  try {
    srcUrl = new URL(tag.src, location.href);
  } catch (e) {
    return;
  }
  var baseUrl = srcUrl.href.replace(/\/embed\.js(?:\?.*)?$/i, '');
  var clickParam = (tag.getAttribute('data-clickid-param') || '').trim();
  var rawMacro = (tag.getAttribute('data-clickid') || '').trim();

  function pickClickId() {
    if (rawMacro && /^[A-Za-z0-9._-]{4,64}$/.test(rawMacro) && !/^[{\[]/.test(rawMacro)) {
      return rawMacro;
    }
    try {
      var qs = new URLSearchParams(location.search);
      var candidates = clickParam ? [clickParam, 'subid', 'clickid', 'click_id', 'cid'] : ['subid', 'clickid', 'click_id', 'cid'];
      for (var i = 0; i < candidates.length; i++) {
        var val = (qs.get(candidates[i]) || '').trim();
        if (/^[A-Za-z0-9._-]{4,64}$/.test(val)) return val;
      }
    } catch (e) {}
    return '';
  }

  function loadScript(url, attrs, onload) {
    var s = document.createElement('script');
    s.src = url;
    s.async = false;
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k)) s.setAttribute(k, attrs[k]);
      }
    }
    if (onload) s.onload = onload;
    (document.head || document.documentElement).appendChild(s);
  }

  fetch(baseUrl + '/token?offer=' + encodeURIComponent(offer), {
    method: 'GET',
    credentials: 'omit',
    cache: 'no-store'
  })
    .then(function (r) {
      if (!r.ok) throw new Error('token');
      return r.json();
    })
    .then(function (tok) {
      if (!tok || typeof tok.token !== 'string') return;
      var endpoint = baseUrl + '/events';
      var kt = pickClickId();
      var pageEv = { seq: 1, type: 'page' };
      if (kt) pageEv.kt = kt;
      var payload = JSON.stringify({ token: tok.token, events: [pageEv] });
      if (navigator.sendBeacon) {
        navigator.sendBeacon(endpoint, new Blob([payload], { type: 'application/json' }));
      } else {
        fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
          keepalive: true,
          credentials: 'omit'
        }).catch(function () {});
      }

      var cfg = {
        token: tok.token,
        kt: kt || '',
        selector: tag.getAttribute('data-selector') || 'auto-bunny',
        activationSelector: tag.getAttribute('data-activation-selector') || '',
        formSelector: tag.getAttribute('data-form-selector') || 'form',
        nativeMedia: tag.getAttribute('data-native-media') !== 'false',
        discovery: tag.getAttribute('data-discovery') !== 'false',
        endpoint: endpoint
      };
      loadScript(baseUrl + '/bunny-bridge.js', null, function () {
        loadScript(baseUrl + '/client-core.js', null, function () {
          loadScript(baseUrl + '/client.js', { 'data-vsl': JSON.stringify(cfg) });
        });
      });
    })
    .catch(function () {
      /* fail-open */
    });
})();
