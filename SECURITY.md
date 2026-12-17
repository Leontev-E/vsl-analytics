# Security Policy

## Reporting a Vulnerability

If you discover a security issue, please report it privately rather than opening a public issue:
- Telegram: [@boostclicks](https://t.me/boostclicks)
- Website: [boostclicks.tech](https://boostclicks.tech/)

## Hardening Checklist for Production Deployments

1. **Keep secrets outside webroots and git**: store `config.json`, `client.json`, and tracker credentials in `/etc/vsl-analytics/` (`0600` / `0640`), never inside `/var/www/html` or any served folder.
2. **Always run behind HTTPS**: bind `backend/server.py` to `127.0.0.1:18876` and proxy `/_vsl/` through Nginx or Apache with TLS (`secure_cookie: true` in `config.json`).
3. **Strip visitor IPs at the proxy**: the included `deploy/nginx.conf.example` and `deploy/apache.conf.example` clear `X-Real-IP` and `X-Forwarded-For` so no PII reaches the collector.
4. **Block sensitive extensions**: keep dotfiles (`/.env`, `/.git`), backups (`*.bak`, `*.old`, `*.save`), and database files (`*.sqlite3`, `*.sql`) returning `403` or `404` at the reverse proxy.
5. **Rotate postback and token secrets**: generate fresh 32-byte hex keys using `python3 tools/init_config.py`.
6. **CSP and anti-sniffing headers**: keep `script-src 'self'` and `Cache-Control: no-store, no-transform` intact on `/_vsl/login` and `/_vsl/dashboard` so third-party proxies do not inject inline scripts.
