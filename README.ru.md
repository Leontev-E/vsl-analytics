[English](README.md) | [Русский](README.ru.md)

# VSL Funnel Analytics

[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![React 19 + HeroUI](https://img.shields.io/badge/UI-React%2019%20%2B%20HeroUI%20v3-006FEE?logo=react&logoColor=white)](app/)
[![Docker](https://img.shields.io/badge/Deploy-Docker%20%7C%20Systemd-2496ED?logo=docker&logoColor=white)](#-быстрый-старт)
[![CI](https://github.com/Leontev-E/vsl-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/Leontev-E/vsl-analytics/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-GitHub%20Pages-16a34a?logo=githubpages&logoColor=white)](https://leontev-e.github.io/vsl-analytics/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**VSL Funnel Analytics** - автономный сборщик аналитики и дашборд для **VSL-воронок** (Video Sales Letter), который легко интегрируется в **любой трекер** (Keitaro, Binom, RedTrack, Voluum, BeMob или собственный бэкенд). Показывает посекундное удержание видео, точки резкого спада, разделение беззвучного автозапуска и повторных просмотров, показы формы заказа и связку **глубины просмотра с реальными лидами и апрувами**.

> **Интерактивный Live Demo на GitHub Pages:** **[Открыть живой дашборд](https://leontev-e.github.io/vsl-analytics/)** - покликайте по 6 синтетическим офферам (`DE GlucoCare Plus`, `PL FlexoVita Pro`, `FR CardioBalance` и др.), наведите курсор на график удержания (синяя плашка со временем ролика и подсказка), переключите периоды (`Сегодня`, `Вчера`, `7 дней`, `30 дней`) и сравните CR по глубине просмотра.

> **Разворачиваете с помощью ИИ-ассистента?** Передайте файл [AI_SETUP_GUIDE.ru.md](AI_SETUP_GUIDE.ru.md) ([English](AI_SETUP_GUIDE.md)) в Claude, Codex, Gemini, ChatGPT или Cursor. Внутри готовый мастер-промпт и подробные рецепты интеграции для **Keitaro, Binom, RedTrack, Voluum, BeMob и кастомных трекеров**.

---

## Скриншоты

| Каталог офферов (`#/`) | График удержания и воронка (`#/offers/...`) |
| :---: | :---: |
| ![Catalog Desktop](docs/screenshots/catalog-desktop.png) | ![Offer Retention](docs/screenshots/offer-retention-desktop.png) |

| Лиды по глубине просмотра (`#/offers/...`) | Карточка показателей оффера (`#/offers/...`) |
| :---: | :---: |
| ![Offer Analytics](docs/screenshots/offer-analytics-desktop.png) | ![Offer Overview](docs/screenshots/offer-overview-desktop.png) |

<details>
<summary>Мобильная версия и экран входа</summary>

| Мобильный каталог (390px) | Мобильная карточка (390px) | Экран входа |
| :---: | :---: | :---: |
| ![Mobile Catalog](docs/screenshots/mobile-catalog.png) | ![Mobile Detail](docs/screenshots/mobile-detail.png) | ![Login](docs/screenshots/login.png) |

</details>

---

## Зачем это нужно на VSL-лендингах?

Обычный трекер видит только **Клик -> Лид**. На 15-25-минутном VSL-ролике без телеметрии невозможно понять, почему просел конверт: люди закрывают страницу до загрузки, отваливаются на крючке на `02:15`, автозапуск без звука накручивает фейковые просмотры или форма заказа появляется слишком поздно.

- **Ранний маячок в `<head>`**: событие `page` (`seq=1`) уходит до загрузки тяжёлых стилей, скриптов и видео, фиксируя отвалы в мобильных in-app браузерах за 1-3 секунды.
- **Без обрыва на 15-й минуте**: регулярные пачки каждые 5 секунд отправляются обычным `fetch()` с чтением ответа (без упирания в лимит 64 КБ `keepalive` в Chromium, который молча режет длинные сессии на ~15-й минуте) и `sendBeacon` при уходе со страницы.
- **Отделение беззвучного автозапуска (`preview`)**: пока ролик крутится без звука, он не искажает запуски, глубину, удержание и досмотры. Если зритель включает звук без перемотки на старт, беззвучный отрезок учитывается в просмотре.
- **Детект продолжений (`continued`)**: возврат зрителя с окна «Продолжить просмотр?» (`> max(10с, 1%)`) попадает в запуски, время просмотра и досмотры, но не ломает график удержания с начала ролика.
- **Честный досмотр**: засчитывается, только если проигрывание дошло до последних 5% (`>= 95%`) И реально просмотрено не меньше 70% длины (перемотка в конец не считается).
- **Видимость формы и лиды по глубине**: `IntersectionObserver` фиксирует показ формы (`>= 50%` площади или экрана), а связка по click ID (`{subid}`, `clickid`, `cid`) строит CR по интервалам просмотра (`0-10%` ... `90-100%`).
- **Приватность и ноль PII**: прокси очищает IP посетителя; в SQLite WAL (`events.sqlite3`) хранятся только битовые карты дедупликации, склеенные интервалы и дневные агрегаты с автоочисткой через 30 дней.

---

## Архитектура

```mermaid
flowchart LR
    LP["VSL-лендинг<br/>(include.php или embed.js)"] -->|"Ранний маячок + батчи 5с<br/>HMAC-SHA256 токен"| COL["Сборщик и панель<br/>(backend/server.py :18876)"]
    COL -->|"WAL битовые карты и интервалы"| DB[("SQLite<br/>events.sqlite3")]
    TRK["Любой трекер<br/>(Keitaro / Binom / RedTrack / Voluum / BeMob)"] -->|"S2S-постбэк<br/>/_vsl/api/postback"| COL
    SYNC["Опциональный демон каталога<br/>(tools/catalog_sync.py)"] -->|"TrackerAdapter<br/>Admin API"| TRK
    SYNC -->|"Приватный Unix-сокет"| COL
    UI["Дашборд React 19 + HeroUI<br/>(/_vsl/dashboard)"] --> COL
```

---

## Быстрый старт

### Вариант 1: Docker Compose (универсальный S2S-режим для любого трекера)

Подходит для **любого трекера** (Binom, RedTrack, Voluum, BeMob, Keitaro, самопис) и **любого хостинга** (PHP или статический HTML/CDN через `embed.js`):

```bash
git clone https://github.com/Leontev-E/vsl-analytics.git
cd vsl-analytics

# 1. Сгенерируйте секреты, пароль панели и базовые конфиги
python3 tools/init_config.py --config config/config.json --client config/client.json \
  --postback-secret auto --auto-register
cp .env.example .env

# 2. Запустите контейнер на 127.0.0.1:18876
mkdir -p data && docker compose up -d --build
curl -sS http://127.0.0.1:18876/health
```

Поставьте перед `127.0.0.1:18876` Nginx или Apache с HTTPS по шаблонам [deploy/nginx.conf.example](deploy/nginx.conf.example) / [deploy/apache.conf.example](deploy/apache.conf.example) и откройте `https://your-domain.example/_vsl/login`.

### Вариант 2: Локальный предпросмотр (Python 3.9+)

```bash
python3 tools/demo_server.py --port 18876 --password demo
# Откройте http://127.0.0.1:18876/_vsl/login (пароль: demo)
```

---

## Интеграция с трекерами и плеерами

### Подключение трекеров

| Трекер | Макрос Click ID | Передача лидов и кликов | Подключение на лендинге |
| :--- | :--- | :--- | :--- |
| **Keitaro** | `{subid}` | Встроенный `KeitaroAdapter` (`tools/catalog_sync.py`) ИЛИ S2S-постбэк | `include.php` или `embed.js` |
| **Binom** | `{clickid}` | S2S-постбэк (`/_vsl/api/postback`) или свой `TrackerAdapter` | `include.php` или `embed.js` |
| **RedTrack** | `{clickid}` | S2S-постбэк (`/_vsl/api/postback`) | `include.php` или `embed.js` |
| **Voluum** | `{clickid}` | S2S-постбэк (`/_vsl/api/postback`) | `include.php` или `embed.js` |
| **BeMob** | `{clickId}` | S2S-постбэк (`/_vsl/api/postback`) | `include.php` или `embed.js` |
| **Свой трекер / БД** | Любой GET-параметр (`subid`, `clickid`, `cid`) | S2S-постбэк ИЛИ [backend/trackers/base.py](backend/trackers/base.py) | `include.php` или `embed.js` |

<details>
<summary>Интеграция 1 тегом для статики, CDN, Webflow и WordPress (embed.js)</summary>

Включите `public_token_origins` и `cors_origins` в `config/config.json`:

```json
{
  "auto_register": true,
  "cors_origins": ["https://landing.example.com"],
  "public_token_origins": ["https://landing.example.com"]
}
```

Вставьте один тег в `<head>` лендинга:

```html
<script defer src="https://analytics.example.com/_vsl/embed.js"
        data-offer="de-glucocare-vsl"
        data-clickid-param="subid"></script>
```

</details>

<details>
<summary>Интеграция 1 строкой для PHP-лендингов и локальных офферов Keitaro (include.php)</summary>

Добавьте на первую строку `index.php` вашего лендинга (скрипт не вмешивается в работу плеера и формы заказа):

```php
<?php @include "/opt/vsl-analytics/include.php"; ?>
```

</details>

<details>
<summary>Универсальный S2S-постбэк для лидов и апрувов (любой трекер)</summary>

Настройте в трекере или ПП отправку `GET` или `POST` постбэка на:

```text
https://analytics.example.com/_vsl/api/postback?secret=ВАШ_СЕКРЕТ&subid={subid}&offer=de-glucocare-vsl&status={status}&payout={payout}
```

Поддерживаемые статусы: `lead` / `pending` / `hold` -> Лид, `sale` / `approved` / `confirmed` -> Апрув, `reject` / `rejected` / `declined` -> Отказ.

</details>

### Поддерживаемые видеоплееры

- **Bunny Stream (`iframe.mediadelivery.net` / `player.mediadelivery.net`)**: пассивный мост `postMessage` (`web/bunny-bridge.js`)
- **Bunny HLS / прямой `.m3u8` / `hls.js`**: автоматическое наблюдение за MSE и `<video>` (`web/client.js`)
- **Нативный HTML5 `<video>` и кастомные плееры (клоны vTurb и др.)**: автоматический учёт видимости, снятия mute, пауз и перемоток
- **PlayerJS**: пассивная подписка без перезаписи коллбэков лендинга

Полные пошаговые инструкции и мастер-промпт для ИИ находятся в [AI_SETUP_GUIDE.ru.md](AI_SETUP_GUIDE.ru.md).

---

## Тестирование

```bash
# 1. Юнит-тесты бэкенда, каталога и S2S-постбэков
PYTHONPATH=backend:tools python3 -m unittest discover -s tests -p "test_*.py" -v

# 2. Тесты браузерного трекера и Bunny-моста (Node 20+)
node --test tests/*.test.cjs

# 3. Тесты и сборка фронтенда (production + demo)
cd app && npm test && npm run build && npm run build:demo
```

---

## Навигация по документации

- **Русский**: [README.ru.md](README.ru.md) | [AI_SETUP_GUIDE.ru.md](AI_SETUP_GUIDE.ru.md)
- **English**: [README.md](README.md) | [AI_SETUP_GUIDE.md](AI_SETUP_GUIDE.md) | [METRICS.md](docs/METRICS.md) | [ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Прочее**: [SECURITY.md](SECURITY.md) | [CONTRIBUTING.md](CONTRIBUTING.md) | [LICENSE](LICENSE)

---

## Автор и ссылки

- **Live Demo**: [leontev-e.github.io/vsl-analytics](https://leontev-e.github.io/vsl-analytics/)
- **Telegram-канал**: [t.me/boostclicks](https://t.me/boostclicks)
- **Сайт**: [boostclicks.tech](https://boostclicks.tech/)
