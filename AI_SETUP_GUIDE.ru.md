[English](AI_SETUP_GUIDE.md) | [Русский](AI_SETUP_GUIDE.ru.md)

# Полная инструкция по развёртыванию и интеграции VSL Funnel Analytics

Этот документ можно использовать как пошаговое руководство для инженера или напрямую скопировать в контекст ИИ-ассистента (Claude Code, Codex CLI, Gemini, Antigravity, Cursor, ChatGPT). По нему система разворачивается на любом VPS и подключается к **Keitaro, Binom, RedTrack, Voluum, BeMob или собственному трекеру**, как на **PHP**, так и на **статических/CDN лендингах**.

---

## 1. Мастер-промпт для ИИ-агента (скопируйте и вставьте)

Откройте свежий клон репозитория и передайте этот промпт вашему ИИ-ассистенту:

```text
Разверни и настрой VSL Funnel Analytics (https://github.com/Leontev-E/vsl-analytics) под мою инфраструктуру.

Мои параметры:
- Сервер (SSH / ОС): <например, Ubuntu 24.04 VPS>
- Публичный HTTPS-домен аналитики: <https://vsl.example.com>
- Хостинг лендингов: <локальные PHP-офферы в Keitaro ИЛИ статика Nginx/Cloudflare ИЛИ WordPress/Webflow>
- Трекер: <Keitaro ИЛИ Binom / RedTrack / Voluum / BeMob / свой трекер>
- Часовой пояс: <например, Europe/Moscow (МСК) или UTC>
- Видеоплеер на лендингах: <Bunny Stream iframe / Bunny HLS / hls.js / нативный <video> / vTurb / PlayerJS>

Задачи:
1. Изучи `README.ru.md`, `AI_SETUP_GUIDE.ru.md`, `.env.example`, `docker-compose.yml`, `deploy/config.example.json` и `deploy/nginx.conf.example`.
2. Сгенерируй `config.json` и `client.json` через `python3 tools/init_config.py` строго вне вебрутов (например, в `/opt/vsl-analytics/config/`, права `chmod 600`). Никогда не коммить секреты в git.
3. Настрой `timezone`, `timezone_label`, `tracker_name`, `postback_secret` и (если лендинги на других доменах) `cors_origins` + `public_token_origins` + `auto_register: true`.
4. Запусти сервис на `127.0.0.1:18876` через Docker Compose (`docker compose up -d --build`) или systemd (`deploy/vsl-analytics.service`), настрой Nginx/Apache по шаблону из `deploy/` с HTTPS, очисткой `X-Real-IP`/`X-Forwarded-For` и блокировкой `/.env`, `/.git`, `*.bak`, `*.sqlite3` (`403`/`404`).
5. Подключи мой трекер:
   - Для Keitaro API: настрой `tools/catalog_sync.py` (`deploy/vsl-catalog.service`) и добавь `<?php @include "/opt/vsl-analytics/include.php"; ?>` в `index.php` лендингов.
   - Для Binom/RedTrack/Voluum/BeMob/своего трекера: настрой S2S-постбэки на `/_vsl/api/postback` и подключи на лендинги `include.php` или `<script defer src="https://vsl.example.com/_vsl/embed.js" ...>` в `<head>`.
   - Если нужны полные клики из API не-Keitaro трекера, реализуй адаптер в `backend/trackers/` по контракту `backend/trackers/base.py` и покрой тестами.
6. Выполни проверку после деплоя:
   - `PYTHONPATH=backend:tools python3 -m unittest discover -s tests -p "test_*.py"`
   - `node --test tests/*.test.cjs`
   - `curl -sS https://vsl.example.com/_vsl/health` -> `{"ok":true}`
   - `curl -I https://vsl.example.com/.env` и `/config.json` -> `403` или `404`
   - Открой лендинг с `?subid=testclick123`, убедись что `/_vsl/events` отвечает `200`, отправь тестовый постбэк на `/_vsl/api/postback` и проверь появление сессии и лида в `/_vsl/dashboard`.
```

---

## 2. Развёртывание на сервере (Docker или Systemd)

### Требования

- Linux VPS (Ubuntu 22.04/24.04, Debian 12 или CentOS/AlmaLinux 9) с Docker + Compose v2, либо Python 3.9+.
- Домен/поддомен с HTTPS-сертификатом (Let's Encrypt / Cloudflare).
- Никогда не храните `config.json`, `client.json`, `.env` или `events.sqlite3` внутри `/var/www/html` или других публичных папок.

### Установка через Docker Compose

```bash
sudo mkdir -p /opt/vsl-analytics && sudo chown "$USER":"$USER" /opt/vsl-analytics
git clone https://github.com/Leontev-E/vsl-analytics.git /opt/vsl-analytics
cd /opt/vsl-analytics

python3 tools/init_config.py \
  --config config/config.json \
  --client config/client.json \
  --postback-secret auto \
  --auto-register \
  --timezone Europe/Moscow \
  --tracker-name "Binom"

cp .env.example .env
mkdir -p data && chmod 700 data
docker compose up -d --build
curl -sS http://127.0.0.1:18876/health
```

### Настройка прокси (Nginx / Apache)

Скопируйте блок из [deploy/nginx.conf.example](deploy/nginx.conf.example) в ваш HTTPS `server {}` (или используйте [deploy/apache.conf.example](deploy/apache.conf.example)). Конфиг:
1. Проксирует `/_vsl/` на `http://127.0.0.1:18876/`.
2. Обнуляет `X-Real-IP` и `X-Forwarded-For`, чтобы IP пользователей не попадали в сборщик.
3. Закрывает `/.env`, `/.git`, `*.bak`, `*.sql`, `*.sqlite3` кодом `404`/`403`.

---

## 3. Подключение лендингов (`include.php` или `embed.js`)

### Вариант А: PHP-лендинги (`include.php`)

Идеально для локальных офферов Keitaro и PHP-хостинга. Не требует лишнего запроса за токеном перед отправкой раннего маячка.

1. Убедитесь, что файл `/etc/vsl-analytics/client.json` (или путь из `VSL_CONFIG`) доступен на чтение PHP-пользователю (`chmod 640` или `setfacl -m u:www-data:r--`).
2. При необходимости укажите в `client.json`:
   ```json
   {
     "public_origin": "https://vsl.example.com",
     "base_path": "/_vsl",
     "click_id_macro": "{subid}"
   }
   ```
3. Добавьте первой строкой в `index.php` лендинга:
   ```php
   <?php @include "/opt/vsl-analytics/include.php"; ?>
   ```

Что делает `include.php`:
- Вставляет ранний скрипт сразу после `<meta charset>` (событие `page` с `seq=1`, читает `{subid}` или параметры URL `subid`, `clickid`, `click_id`, `cid`).
- Подключает `bunny-bridge.js`, `client-core.js`, `client.js` с `defer` перед `</head>`.

### Вариант Б: 1 тег JS для статики, CDN, Webflow и WordPress (`embed.js`)

Подходит, если лендинги лежат на отдельном домене, Cloudflare Pages, S3 или на конструкторе без PHP.

1. Разрешите домены ваших лендингов в `config/config.json`:
   ```json
   {
     "auto_register": true,
     "cors_origins": ["https://offer-lp1.com", "https://offer-lp2.com"],
     "public_token_origins": ["https://offer-lp1.com", "https://offer-lp2.com"]
   }
   ```
   *(Если у вас десятки сменных доменов, допустимо указать `"*"`, но для строгой безопасности лучше перечислять конкретные домены.)*
2. Вставьте один тег в `<head>` лендинга:
   ```html
   <script defer src="https://vsl.example.com/_vsl/embed.js"
           data-offer="de-glucocare-vsl"
           data-clickid-param="clickid"></script>
   ```
   Дополнительные атрибуты:
   - `data-clickid="{clickid}"` - если трекер подставляет макрос прямо в HTML.
   - `data-selector="#my-video"` - по умолчанию `auto-bunny` (сам находит `<video>` и iframe Bunny).
   - `data-form-selector="form.order-form"` - селектор формы (по умолчанию `form`).
   - `data-activation-selector=".unmute-btn"` - опциональный селектор кнопки включения звука.

---

## 4. Подключение трекеров

### А. Универсальные S2S-постбэки (Binom, RedTrack, Voluum, BeMob, самописный трекер)

Не требует API-ключей трекера и фонового root-демона!

1. Передавайте click ID трекера в URL лендинга (например, `?clickid={clickid}` или через `{subid}` в Keitaro).
2. Настройте в трекере (или ПП) отправку S2S-постбэка на ваш сервер:
   ```text
   https://vsl.example.com/_vsl/api/postback?secret=ВАШ_СЕКРЕТ&clickid={clickid}&offer=de-glucocare-vsl&status={status}&payout={payout}&cost={cost}
   ```
   Либо отправляйте JSON `POST` на `/_vsl/api/postback`:
   ```json
   {
     "secret": "ВАШ_СЕКРЕТ",
     "clickid": "clk_981723a",
     "offer": "de-glucocare-vsl",
     "status": "sale",
     "payout": 34.0,
     "cost": 0.52
   }
   ```
3. **Поддерживаемые параметры**:
   - `clickid` / `subid` / `sub_id` / `click_id` / `cid`: строка формата `[A-Za-z0-9._-]{4,64}`
   - `offer` / `offer_id` / `campaign`: строковый ключ оффера (`de-glucocare-vsl`) ИЛИ числовой `offer_id` (`101`).
   - `status`:
     - Лид / Ожидание: `lead`, `pending`, `hold`, `new`, `reg`, `registration`, `l`
     - Апрув / Продажа: `sale`, `approved`, `approve`, `confirm`, `confirmed`, `buy`, `deposit`, `s`
     - Отказ: `reject`, `rejected`, `decline`, `declined`, `trash`, `cancel`, `cancelled`, `r`
   - Повторный постбэк по тому же `(offer, click_id)` автоматически обновляет статус по приоритету (`sale > lead > rejected`) и пересчитывает `payout`/`cost`.

### Б. Keitaro Admin API v1 (полные клики + автокаталог офферов)

Если система развёрнута на сервере с Keitaro (или имеет доступ к Admin API и папке лендингов):

1. Создайте `/etc/vsl-analytics/tracker-api.json` (`chmod 600`):
   ```json
   {"url": "https://your-keitaro.example", "key": "КЛЮЧ_ADMIN_API_KEITARO"}
   ```
2. Запустите демона `tools/catalog_sync.py` (готовый юнит в [deploy/vsl-catalog.service](deploy/vsl-catalog.service)):
   ```bash
   python3 tools/catalog_sync.py \
     --credentials /etc/vsl-analytics/tracker-api.json \
     --root /var/www/keitaro/lander \
     --config /etc/vsl-analytics/config.json \
     --projection /etc/vsl-analytics/client.json \
     --registry /etc/vsl-analytics/registry.json \
     --ledger /etc/vsl-analytics/catalog-ledger.json \
     --socket /etc/vsl-analytics/catalog.sock \
     --tracker keitaro \
     --timezone Europe/Moscow
   ```
3. Укажите `"catalog_socket": "/etc/vsl-analytics/catalog.sock"` в `config.json`.
   После этого в дашборде появятся общие клики, уники, доход/расход/профит и лиды по глубине прямо из Admin API Keitaro.

### В. Написание собственного Python-адаптера для другого трекера

Чтобы подтягивать не только лиды, но и клики из API Binom, RedTrack, Voluum или собственной БД, реализуйте класс-наследник `TrackerAdapter` из [backend/trackers/base.py](backend/trackers/base.py) (шаблон в [backend/trackers/custom_example.py](backend/trackers/custom_example.py)):

```python
from trackers.base import TrackerAdapter

class MyTrackerAdapter(TrackerAdapter):
    name = 'Binom'
    def fetch_offers(self, creds): ...
    def fetch_traffic(self, creds, offer_id, start, end): ...
    def fetch_catalog_traffic(self, creds, offer_ids, start, end): ...
    def fetch_conversions(self, creds, offer_id, start, end, limit): ...
```

И запустите демон с флагом `--tracker trackers.my_tracker:MyTrackerAdapter`.

---

## 5. Управление офферами вручную (без каталога трекера)

Если не используете `auto_register`, добавляйте/удаляйте офферы одной командой:

```bash
python3 tools/manage_offers.py add --key de-glucocare-vsl --id 101 --name "DE GlucoCare Plus - VSL HLS"
python3 tools/manage_offers.py list
python3 tools/manage_offers.py remove --key de-glucocare-vsl
```

---

## Автор и контакты

- **Интерактивное демо**: [leontev-e.github.io/vsl-analytics](https://leontev-e.github.io/vsl-analytics/)
- **Telegram-канал**: [t.me/boostclicks](https://t.me/boostclicks)
- **Сайт**: [boostclicks.tech](https://boostclicks.tech/)
