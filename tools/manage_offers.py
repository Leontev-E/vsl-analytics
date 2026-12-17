#!/usr/bin/env python3
"""Manage standalone offers in config.json and client.json without a catalog daemon."""
import argparse
import json
import pathlib


def load(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def save(path: pathlib.Path, data: dict) -> None:
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(description='Manage VSL Analytics offer registry')
    ap.add_argument('--config', default='config/config.json')
    ap.add_argument('--client', default='config/client.json')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_add = sub.add_parser('add', help='Add or update an offer')
    p_add.add_argument('--key', required=True, help='Folder/slug key (e.g. de-glucocare-vsl)')
    p_add.add_argument('--id', type=int, default=None, help='Optional numeric tracker offer ID')
    p_add.add_argument('--name', required=True, help='Human-readable offer title')
    p_add.add_argument('--selector', default='auto-bunny', help='Player CSS selector or auto-bunny')
    p_add.add_argument('--form-selector', default='form', help='Order form CSS selector')
    p_add.add_argument('--activation-selector', default='', help='Sound/play overlay selector')

    sub.add_parser('list', help='List registered offers')

    p_rm = sub.add_parser('remove', help='Remove an offer by key')
    p_rm.add_argument('--key', required=True)

    args = ap.parse_args()
    cfg_path = pathlib.Path(args.config)
    cli_path = pathlib.Path(args.client)
    cfg = load(cfg_path)
    cli = load(cli_path) if cli_path.exists() else None

    if args.cmd == 'list':
        for k, v in sorted(cfg.get('registry', {}).items()):
            print(f"{k:32} id={v.get('offer_id') or '-':6} name={v.get('offer_name') or v.get('name')}")
        return

    if args.cmd == 'add':
        display = f"{args.id} · {args.name}" if args.id else args.name
        entry = {
            'name': display,
            'offer_id': args.id,
            'offer_name': args.name,
            'selector': args.selector,
            'formSelector': args.form_selector,
            'activationSelector': args.activation_selector,
            'discovery': True,
            'nativeMedia': True,
        }
        cfg.setdefault('registry', {})[args.key] = entry
        save(cfg_path, cfg)
        if cli is not None:
            cli.setdefault('registry', {})[args.key] = entry
            save(cli_path, cli)
        print(f'Saved offer {args.key} ({display})')
        return

    if args.cmd == 'remove':
        removed = cfg.get('registry', {}).pop(args.key, None)
        save(cfg_path, cfg)
        if cli is not None:
            cli.get('registry', {}).pop(args.key, None)
            save(cli_path, cli)
        print(f'Removed {args.key}' if removed else f'Offer {args.key} not found')


if __name__ == '__main__':
    main()
