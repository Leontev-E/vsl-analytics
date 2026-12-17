#!/usr/bin/env python3
"""Local preview server for the real Python backend with synthetic VSL data.

Usage:
  python tools/demo_server.py [--port 18876] [--password demo]
Open http://127.0.0.1:18876/_vsl/login
"""
import argparse
import hashlib
import math
import pathlib
import random
import secrets
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import server  # noqa: E402


OFFERS = [
    ('de-glucocare-plus-vsl', 101, 'DE GlucoCare Plus - VSL HLS', 1120, 0.76, 85),
    ('pl-flexovita-pro-bunny', 102, 'PL FlexoVita Pro - Bunny Stream', 910, 0.68, 60),
    ('fr-cardiobalance-mp4', 103, 'FR CardioBalance - Native MP4', 750, 0.72, 48),
]


def seed_data(app: server.App, pb_secret: str) -> None:
    rng = random.Random(42)
    now = int(time.time())
    for key, oid, _name, duration, form_pct, sessions in OFFERS:
        for i in range(sessions):
            sid = f'{oid:04x}{i:028x}'
            click_id = f'demo_{oid}_{i}'
            days_ago = rng.randint(0, 6)
            started = now - days_ago * 86400 - rng.randint(60, 14000)
            exp = started + 7200
            evs = [{'seq': 1, 'type': 'page', 'kt': click_id}, {'seq': 2, 'type': 'duration', 'player': 0, 't': duration}]
            seq = 3
            if rng.random() < 0.72:
                evs.append({'seq': seq, 'type': 'play', 'player': 0, 'conscious': True})
                seq += 1
                depth_pct = min(100.0, max(5.0, rng.gauss(58.0 if oid == 101 else 42.0, 26.0)))
                watched = int(duration * (depth_pct / 100.0))
                t = 10
                while t <= watched:
                    evs.append({'seq': seq, 'type': 'time', 'player': 0, 't': float(t), 'delta': 10.0, 'muted': False, 'visible': True})
                    seq += 1
                    t += 10
                if depth_pct >= form_pct * 100:
                    evs.append({'seq': seq, 'type': 'form_visible', 'form': 0})
                    seq += 1
                if depth_pct >= 96:
                    evs.append({'seq': seq, 'type': 'ended', 'player': 0})
                    seq += 1
            app.store._now = lambda ts=started + 20: ts
            app.store.ingest(key, sid, False, evs, exp)
            if depth_pct if len(evs) > 2 else False:
                cr = 0.09 if depth_pct >= 70 else 0.02
                if rng.random() < cr:
                    status = 's' if rng.random() < 0.6 else 'l'
                    app.store.record_postback(key, click_id, status, payout=32.0 if status == 's' else 0.0, cost=0.45, ts=started + 900)
    app.store._now = time.time
    app.store.cleanup(now=now)


def main():
    ap = argparse.ArgumentParser(description='Run VSL Analytics backend locally with synthetic demo data')
    ap.add_argument('--port', type=int, default=18876)
    ap.add_argument('--password', default='demo')
    args = ap.parse_args()

    tmp = tempfile.TemporaryDirectory()
    salt = secrets.token_hex(16)
    pb_secret = 'demo-postback-secret'
    registry = {
        key: {
            'name': f'{oid} · {name}',
            'offer_id': oid,
            'offer_name': name,
            'duration': duration,
            'selector': 'auto-bunny',
            'formSelector': 'form',
        }
        for key, oid, name, duration, _, _ in OFFERS
    }
    cfg = {
        'brand_name': 'VSL-аналитика',
        'brand_subtitle': 'Локальный стенд (S2S Postback)',
        'tracker_name': 'Трекер',
        'timezone': 'Europe/Moscow',
        'timezone_label': 'МСК',
        'token_secret': secrets.token_hex(32),
        'cookie_secret': secrets.token_hex(32),
        'password_salt': salt,
        'password_hash': hashlib.scrypt(
            args.password.encode('utf-8'), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=32
        ).hex(),
        'postback_secret': pb_secret,
        'catalog_socket': '',
        'registry': registry,
        'db_path': str(pathlib.Path(tmp.name) / 'events.sqlite3'),
        'secure_cookie': False,
    }
    app = server.App(cfg)
    seed_data(app, pb_secret)
    httpd = server.make_server(app, port=args.port, host='127.0.0.1')
    print(f'Demo backend running at http://127.0.0.1:{args.port}/_vsl/login (password: {args.password})', flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        app.close()
        tmp.cleanup()


if __name__ == '__main__':
    main()
