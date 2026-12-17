#!/usr/bin/env python3
"""Initialize config.json and client.json with generated secrets and password hash."""
import argparse
import hashlib
import json
import os
import pathlib
import secrets


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode('utf-8'),
        salt=bytes.fromhex(salt),
        n=16384, r=8, p=1, dklen=32,
    ).hex()
    return salt, digest


def main():
    ap = argparse.ArgumentParser(description='Create initial VSL Analytics config files')
    ap.add_argument('--config', default='config/config.json', help='Backend config.json output path')
    ap.add_argument('--client', default='config/client.json', help='PHP client.json projection path')
    ap.add_argument('--db', default='/var/lib/vsl-analytics/events.sqlite3', help='SQLite database path')
    ap.add_argument('--password', default=None, help='Dashboard password (random if omitted)')
    ap.add_argument('--timezone', default='Europe/Moscow', help='IANA timezone (e.g. Europe/Moscow, UTC)')
    ap.add_argument('--timezone-label', default='', help='Short UI label (e.g. МСК, UTC)')
    ap.add_argument('--tracker-name', default='Tracker', help='Display name of your tracker')
    ap.add_argument('--postback-secret', default='', help='S2S postback secret (generated if "auto")')
    ap.add_argument('--auto-register', action='store_true', help='Auto-register offers on first beacon')
    ap.add_argument('--dev', action='store_true', help='Allow HTTP cookies for local testing')
    ap.add_argument('--force', action='store_true', help='Overwrite existing config files')
    args = ap.parse_args()

    cfg_path = pathlib.Path(args.config)
    cli_path = pathlib.Path(args.client)
    if (cfg_path.exists() or cli_path.exists()) and not args.force:
        raise SystemExit('Config file already exists. Pass --force to overwrite.')

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cli_path.parent.mkdir(parents=True, exist_ok=True)

    password = args.password or secrets.token_urlsafe(18)
    salt, pw_hash = hash_password(password)
    token_secret = secrets.token_hex(32)
    cookie_secret = secrets.token_hex(32)
    pb_secret = secrets.token_hex(16) if args.postback_secret == 'auto' else args.postback_secret

    cfg = {
        'brand_name': 'VSL-аналитика',
        'brand_subtitle': 'Воронки и удержание',
        'tracker_name': args.tracker_name,
        'timezone': args.timezone,
        'timezone_label': args.timezone_label or ('МСК' if args.timezone == 'Europe/Moscow' else args.timezone),
        'token_secret': token_secret,
        'cookie_secret': cookie_secret,
        'password_salt': salt,
        'password_hash': pw_hash,
        'postback_secret': pb_secret,
        'auto_register': bool(args.auto_register),
        'auto_registry_path': str(cfg_path.parent / 'auto-registry.json') if args.auto_register else '',
        'catalog_socket': '',
        'cors_origins': [],
        'public_token_origins': [],
        'db_path': args.db,
        'secure_cookie': not args.dev,
        'registry': {},
    }
    client = {
        'token_secret': token_secret,
        'public_origin': '',
        'base_path': '/_vsl',
        'click_id_macro': '{subid}',
        'registry': {},
    }

    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    cli_path.write_text(json.dumps(client, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if os.name == 'posix':
        os.chmod(cfg_path, 0o600)
        os.chmod(cli_path, 0o640)

    print('Initialized:')
    print('  config:', cfg_path)
    print('  client:', cli_path)
    if not args.password:
        print('  generated password:', password)
    if args.postback_secret == 'auto':
        print('  generated postback_secret:', pb_secret)


if __name__ == '__main__':
    main()
