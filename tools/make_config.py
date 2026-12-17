#!/usr/bin/env python3
"""Generate initial protected config once; credentials never printed or committed."""
import argparse
import hashlib
import json
import os
import secrets

REGISTRY = {
    'de-glucocare-vsl': {
        'code': '101',
        'name': '101 · DE GlucoCare Plus - VSL HLS',
        'offer_id': 101,
        'offer_name': 'DE GlucoCare Plus - VSL HLS',
        'selector': 'auto-bunny',
        'activationSelector': '#soundBtn',
        'formSelector': 'form[action="api.php"]',
        'discovery': True,
        'nativeMedia': True,
    },
    'pl-flexovita-vsl': {
        'code': '102',
        'name': '102 · PL FlexoVita Pro - Bunny Stream',
        'offer_id': 102,
        'offer_name': 'PL FlexoVita Pro - Bunny Stream',
        'selector': 'auto-bunny',
        'activationSelector': '.vsl-tap-layer,.vsl-center-btn',
        'formSelector': 'form[action="api.php"]',
        'discovery': True,
        'nativeMedia': True,
    },
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--output', required=True)
    p.add_argument('--credentials', required=True)
    p.add_argument('--development', action='store_true')
    a = p.parse_args()
    password = secrets.token_urlsafe(24)
    salt = secrets.token_hex(16)
    cfg = {
        'token_secret': secrets.token_hex(32),
        'cookie_secret': secrets.token_hex(32),
        'password_salt': salt,
        'password_hash': hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=32
        ).hex(),
        'registry': REGISTRY,
        'db_path': '/var/lib/vsl-analytics/events.sqlite3',
        'secure_cookie': not a.development,
    }
    for path, data in [(a.output, cfg), (a.credentials, {'username': 'owner', 'password': password, 'config': a.output})]:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    print('Protected configuration and credentials created; no values printed.')


if __name__ == '__main__':
    main()
