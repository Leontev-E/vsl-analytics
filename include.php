<?php
// Independent analytics only. Never alter the player, lead handler, or response headers.
(function () {
    try {
        $path = getenv('VSL_CONFIG');
        if (!$path) {
            $path = is_readable('/etc/vsl-analytics/client.json')
                ? '/etc/vsl-analytics/client.json'
                : '/etc/keitaro-vsl/client.json';
        }
        if (!is_readable($path)) return;
        $config = json_decode(@file_get_contents($path), true);
        if (!is_array($config) || !isset($config['registry'], $config['token_secret'])) return;
        $trace = debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS, 2);
        $file = isset($trace[1]['file']) ? $trace[1]['file'] : '';
        $folder = basename(dirname($file));
        if (!preg_match('~\A[A-Za-z0-9_ .()-]{1,255}\z~D', $folder) || $folder === '.' || $folder === '..') return;
        // A new canonical include measures the very first page. In Keitaro/catalog mode,
        // the collector quarantines it until the catalog daemon validates the identity.
        $entry = isset($config['registry'][$folder]) ? $config['registry'][$folder] : array(
            'selector'=>'auto-bunny', 'discovery'=>true, 'nativeMedia'=>true,
            'activationSelector'=>'', 'formSelector'=>'form');
        if (!is_array($entry) || empty($entry['selector'])) return;
        $secret = @hex2bin($config['token_secret']);
        if ($secret === false || strlen($secret) !== 32) return;
        $payload = array('offer'=>$folder, 'sid'=>bin2hex(random_bytes(16)), 'exp'=>time()+7200, 'test'=>false);
        $encoded = rtrim(strtr(base64_encode(json_encode($payload)), '+/', '-_'), '=');
        $token = $encoded.'.'.hash_hmac('sha256', $encoded, $secret);

        $basePath = isset($config['base_path']) && is_string($config['base_path']) ? '/'.trim($config['base_path'], '/') : '/_vsl';
        if ($basePath === '/') $basePath = '';
        $macro = isset($config['click_id_macro']) && is_string($config['click_id_macro']) && $config['click_id_macro'] !== ''
            ? $config['click_id_macro'] : '{subid}';

        // Resolve asset/endpoint origin: explicit VSL_ORIGIN or public_origin -> HTTP_HOST -> relative path.
        $originCfg = getenv('VSL_ORIGIN') ?: (isset($config['public_origin']) && is_string($config['public_origin']) ? $config['public_origin'] : '');
        $originCfg = rtrim($originCfg, '/');
        $host = isset($_SERVER['HTTP_HOST']) ? $_SERVER['HTTP_HOST'] : '';
        if ($originCfg !== '' && preg_match('~\Ahttps?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?\z~D', $originCfg)) {
            $assetOrigin = $originCfg;
        } elseif (preg_match('~\A[A-Za-z0-9.-]+(?::[0-9]{1,5})?\z~D', $host)) {
            $https = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
                || (isset($_SERVER['HTTP_X_FORWARDED_PROTO']) && $_SERVER['HTTP_X_FORWARDED_PROTO'] === 'https')
                || !isset($_SERVER['HTTPS']);
            $assetOrigin = ($https ? 'https://' : 'http://').$host;
        } else {
            $assetOrigin = '';
        }

        $endpoint = ($originCfg !== '' ? $originCfg : '') . $basePath . '/events';
        // Trackers substitute {subid} (or configured macro) in the rendered page.
        // The browser sends it only if it looks like a real click ID, falling back
        // to URL query parameters (subid/clickid/click_id/cid) when unrendered.
        $client = array('token'=>$token, 'kt'=>$macro,
            'selector'=>$entry['selector'], 'activationSelector'=>isset($entry['activationSelector']) ? $entry['activationSelector'] : '',
            'formSelector'=>isset($entry['formSelector']) ? $entry['formSelector'] : 'form',
            'nativeMedia'=>!empty($entry['nativeMedia']) || (isset($entry['signal']) && $entry['signal'] === 'direct_bunny_hls') || $entry['selector'] === 'auto-bunny',
            'discovery'=>!empty($entry['discovery']), 'endpoint'=>$endpoint);
        $flags = JSON_HEX_TAG|JSON_HEX_APOS|JSON_HEX_AMP|JSON_HEX_QUOT;
        $json = json_encode($client, $flags);
        $tokenJson = json_encode($token, $flags);
        $macroJson = json_encode($macro, $flags);
        $epJson = json_encode($endpoint, $flags);
        if ($json === false || $tokenJson === false || $macroJson === false || $epJson === false) return;

        // Each release directory gets its own cacheable asset URLs.
        $version = '?v='.substr(sha1(__DIR__), 0, 12);
        $prefix = $assetOrigin.$basePath;
        $tags = '<script defer src="'.$prefix.'/bunny-bridge.js'.$version.'"></script><script defer src="'.$prefix.'/client-core.js'.$version.'"></script><script defer src="'.$prefix.'/client.js'.$version.'" data-vsl="'.htmlspecialchars($json, ENT_QUOTES, 'UTF-8').'"></script>';
        // The page open is reported while the head is parsed, before styles and
        // the deferred client: visitors closing a slow page in 1-3 s still count.
        // Same token and seq 1 as the client's own page event (deduplicated).
        $early = '<script>(function(){try{var k='.$macroJson.',e={seq:1,type:"page"};'
            .'if(!k||/^[{\\[]/.test(k)){var qs=new URLSearchParams(location.search);k=qs.get("subid")||qs.get("clickid")||qs.get("click_id")||qs.get("cid")||"";}'
            .'if(/^[A-Za-z0-9._-]{4,64}$/.test(k)&&!/^[{\\[]/.test(k))e.kt=k;'
            .'var b=JSON.stringify({token:'.$tokenJson.',events:[e]}),ep='.$epJson.',u=/^https?:\\/\\//.test(ep)?ep:(location.origin+ep);'
            .'if(navigator.sendBeacon&&navigator.sendBeacon(u,new Blob([b],{type:"application/json"})))return;'
            .'if(window.fetch)fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:b,keepalive:true,credentials:"omit"})["catch"](function(){})}catch(x){}})();</script>';
        // Do not output before the template can redirect/set cookies. Inject only a full HTML head.
        // No HTML/head (redirect/empty/error/stream) remains byte-for-byte unmodified.
        @ob_start(function ($body) use ($tags, $early) {
            foreach (headers_list() as $header) {
                if (stripos($header, 'Location:') === 0) return $body;
            }
            if (stripos($body, '</head>') === false) return $body;
            if (!preg_match('~<head\b[^>]*>~i', $body, $open, PREG_OFFSET_CAPTURE)) return $body;
            $body = preg_replace_callback('~</head>~i', function ($m) use ($tags) {
                return $tags.$m[0];
            }, $body, 1);
            // After <meta charset> when present (it must stay in the first 1024
            // bytes), otherwise right after <head>.
            $at = $open[0][1] + strlen($open[0][0]);
            $close = stripos($body, '</head>', $at);
            if (preg_match('~<meta\b[^>]*charset[^>]*>~i', $body, $meta, PREG_OFFSET_CAPTURE, $at) && $meta[0][1] < $close) {
                $at = $meta[0][1] + strlen($meta[0][0]);
            }
            return substr($body, 0, $at).$early.substr($body, $at);
        });
    } catch (Throwable $e) {
        // Fail open, including missing configuration and randomness failures. No PII logs.
    }
})();
