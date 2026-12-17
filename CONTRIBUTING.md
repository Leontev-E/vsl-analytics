# Contributing

Contributions, bug reports, and tracker adapter PRs are welcome!

## Development Setup

```bash
# Backend & client tests
python3 -m unittest discover -s tests -p "test_*.py"
node --test tests/*.test.cjs

# Frontend (React 19 + HeroUI + Vite)
cd app
npm ci
npm test
npm run build
npm run build:demo
```

## Guidelines

1. Keep the Python backend zero-dependency (Python 3.9+ stdlib only) and the browser tracker lightweight and fail-open.
2. Never collect visitor PII (IPs, User-Agents, form inputs, emails, phone numbers) in analytics events.
3. Add unit tests for every new tracker adapter, endpoint, or metric calculation.
4. Do not commit secrets, real campaign IDs, or production hostnames.
