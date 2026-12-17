"""End-to-end browser check of the VSL panel (app/, React + HeroUI).

Usage: VSL_PANEL_PASSWORD=... python3 tools/panel_browser.py BASE [--shots DIR] [--offer NAME] [--no-wrong-password]
  BASE  e.g. http://127.0.0.1:18877/_vsl (local preview) or https://vsl.example.com/_vsl
Logs in twice (desktop 1440 and phone 390), walks catalog, offer, charts,
period and logout, and fails on console errors or CSP violations.
The server allows 10 login attempts per 15 minutes for everybody: on production
use --no-wrong-password and run it once.
Prints one line per check and a final ВЕРДИКТ line.
"""
import argparse
import asyncio
import datetime
import os
import re
import sys

from playwright.async_api import async_playwright, expect

parser = argparse.ArgumentParser()
parser.add_argument('base')
parser.add_argument('--shots')
parser.add_argument('--no-wrong-password', action='store_true')
parser.add_argument('--offer', default='GlucoCare')
ARGS = parser.parse_args()
BASE, OUT = ARGS.base.rstrip('/'), ARGS.shots
PASSWORD = os.environ.get('VSL_PANEL_PASSWORD', '')
if not PASSWORD:
    sys.exit('ВЕРДИКТ: BLOCKED set VSL_PANEL_PASSWORD')
OFFER_NAME = ARGS.offer
results = []


def check(name, ok, info=''):
    results.append((name, bool(ok), info))
    print(('OK   ' if ok else 'FAIL ') + name + ('  [' + str(info) + ']' if info != '' else ''), flush=True)


async def press(pg, name):
    """ToggleButton renders as radio in single selection; fall back to button."""
    radio = pg.get_by_role('radio', name=name)
    if await radio.count():
        await radio.first.click()
    else:
        await pg.get_by_role('button', name=name).first.click()


async def run(b, label, viewport, mobile):
    ctx = await b.new_context(viewport=viewport, locale='ru-RU', is_mobile=mobile, has_touch=mobile)
    pg = await ctx.new_page()
    errors, api = [], []
    pg.on('console', lambda m: errors.append(m.text[:160]) if m.type == 'error' and 'status of 403' not in m.text else None)
    pg.on('pageerror', lambda e: errors.append('pageerror ' + str(e)[:200]))
    pg.on('request', lambda r: api.append(r.url) if '/api/' in r.url else None)
    await pg.add_init_script("document.addEventListener('securitypolicyviolation', e => console.error('CSPV ' + e.violatedDirective), true);")

    def t(name):
        return label + ': ' + name

    # login
    await pg.goto(BASE + '/login')
    if not ARGS.no_wrong_password:
        await pg.fill('input[name=password]', 'definitely-wrong')
        await pg.keyboard.press('Enter')
        await expect(pg.get_by_text('Неверный пароль')).to_be_visible(timeout=8000)
        check(t('wrong password shows an error'), True)
    await pg.fill('input[name=password]', PASSWORD)
    await pg.keyboard.press('Enter')
    await pg.wait_for_url('**/dashboard*', timeout=15000)
    check(t('login opens the dashboard'), True)

    # catalog
    await expect(pg.get_by_text(re.compile(r'С трафиком за период: \d+'))).to_be_visible(timeout=15000)
    rows = pg.locator('ul[aria-label="Офферы"] li') if mobile else pg.locator('[role=grid] [role=row]').filter(has=pg.locator('[role=rowheader]'))
    await expect(rows.first).to_be_visible(timeout=15000)
    await pg.wait_for_timeout(800)
    n = await rows.count()
    listed = int(re.search(r'(\d+)$', await pg.get_by_text(re.compile(r'С трафиком за период: \d+')).inner_text()).group(1))
    check(t('catalog lists every offer of the page'), n == min(listed, 12), str(n) + ' of ' + str(listed))
    search = pg.get_by_role('searchbox')
    await search.fill(OFFER_NAME)
    await expect(pg.get_by_text('Найдено: 1')).to_be_visible(timeout=10000)
    check(t('search narrows to one offer'), True)
    await search.fill('')
    await expect(pg.get_by_text(re.compile(r'С трафиком за период: \d+'))).to_be_visible(timeout=10000)
    await pg.get_by_text('Только с трафиком').click()
    connected = pg.get_by_text(re.compile(r'Подключено: \d+'))
    await expect(connected).to_be_visible(timeout=10000)
    total = int(re.search(r'Подключено: (\d+)', await connected.inner_text()).group(1))
    check(t('traffic switch shows all connected offers'), total >= n, total)
    if total > 12:
        await pg.get_by_role('button', name='Страница 2').click()
        await expect(pg.get_by_text(re.compile(r'13–\d+ из \d+'))).to_be_visible(timeout=10000)
        check(t('pagination opens page 2'), True)
    await pg.get_by_text('Только с трафиком').click()
    await expect(pg.get_by_text(re.compile(r'С трафиком за период: \d+'))).to_be_visible(timeout=10000)
    await pg.get_by_role('button', name=re.compile('По активности')).first.click()
    await pg.get_by_role('option', name='По кликам').click()
    await pg.wait_for_timeout(1200)
    check(t('sort by clicks requests sort=clicks'), any('sort=clicks' in u for u in api))

    # open the offer from its row
    if mobile:
        await pg.locator('ul[aria-label="Офферы"] a').filter(has_text=OFFER_NAME).first.click()
    else:
        await pg.locator('[role=row]').filter(has_text=OFFER_NAME).first.click()
    await pg.wait_for_url(re.compile(r'#/offers/'), timeout=10000)
    await expect(pg.locator('#detail-title')).to_contain_text(OFFER_NAME, timeout=15000)
    check(t('row opens the offer'), True)
    await expect(pg.get_by_text(re.compile(r'уникальных \d+'))).to_be_visible(timeout=20000)
    check(t('Keitaro clicks arrive'), True)
    await expect(pg.get_by_text(re.compile(r'\d+ сессий с кликом'))).to_be_visible(timeout=20000)
    check(t('leads by depth arrive'), True)

    # retention chart: pointer or touch, then keyboard
    svg = pg.locator('svg[aria-label^="Удержание по позиции видео"]')
    await svg.scroll_into_view_if_needed()
    box = await svg.bounding_box()
    if mobile:
        await pg.touchscreen.tap(box['x'] + box['width'] * 0.6, box['y'] + box['height'] / 2)
    else:
        await pg.mouse.move(box['x'] + box['width'] * 0.6, box['y'] + box['height'] / 2)
    await expect(svg.locator('.chart-bubble-head')).to_contain_text('Смотрят', timeout=5000)
    pill = (await svg.locator('.chart-axis-pill-text').text_content()).strip()
    check(t('chart bubble and time pill'), re.fullmatch(r'\d+:\d\d', pill), pill)
    if not mobile:  # a dismissed label must not come back on the next data refresh
        await pg.mouse.move(5, 5)
        await pg.get_by_role('button', name='Обновить').click()
        await pg.wait_for_timeout(2500)
        check(t('dismissed chart label stays hidden after refresh'), await svg.locator('.chart-bubble-head').count() == 0)
    await svg.focus()
    await pg.keyboard.press('End')
    caption_id = await svg.get_attribute('aria-describedby')
    caption = await pg.locator('[id="' + caption_id + '"]').inner_text()
    check(t('keyboard End selects the last bin'), '–100%' in caption, caption[:70])
    await press(pg, re.compile('50–75% ролика'))
    await expect(pg.locator('svg[aria-label^="Удержание по позиции видео 50–75%"]')).to_be_visible(timeout=5000)
    check(t('scope 50–75% redraws the chart'), True)
    strip = pg.locator('svg[aria-label^="Удержание каждого"]')
    await strip.scroll_into_view_if_needed()
    sb = await strip.bounding_box()
    await pg.mouse.click(sb['x'] + sb['width'] * 0.1, sb['y'] + sb['height'] / 2)
    await expect(pg.locator('svg[aria-label^="Удержание по позиции видео 0–100%"]')).to_be_visible(timeout=5000)
    check(t('heat strip outside the scope widens to full'), True)
    await pg.get_by_role('button', name=re.compile('Как считается: досмотрели')).click()
    await expect(pg.get_by_text('Перемотка в конец не считается', exact=False)).to_be_visible(timeout=5000)
    check(t('help popover opens on press'), True)
    await pg.keyboard.press('Escape')

    # period
    api.clear()
    await press(pg, 'Вчера')
    await pg.wait_for_timeout(1500)
    y = (datetime.datetime.utcnow() + datetime.timedelta(hours=3) - datetime.timedelta(days=1)).date().isoformat()
    check(t('"Вчера" requests yesterday'), any('from=' + y in u and 'to=' + y in u for u in api), y)
    await pg.get_by_role('button', name='Открыть календарь').click()
    grid = pg.get_by_role('grid').last
    await expect(grid).to_be_visible(timeout=5000)
    months = ['', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
    msk = (datetime.datetime.utcnow() + datetime.timedelta(hours=3)).date()
    future = msk + datetime.timedelta(days=1)
    blocked = await grid.locator('[aria-label*="' + str(future.day) + ' ' + months[future.month] + '"]').count()
    if blocked:
        state = await grid.locator('[aria-label*="' + str(future.day) + ' ' + months[future.month] + '"]').first.evaluate('e => e.getAttribute("aria-disabled") || e.dataset.disabled || e.dataset.unavailable || ""')
        check(t('future days cannot be picked'), state not in ('', 'false', None), state)
    d1, d2 = msk - datetime.timedelta(days=3), msk - datetime.timedelta(days=1)
    api.clear()
    for d in (d1, d2):
        await grid.locator('[role=button][aria-label*="' + str(d.day) + ' ' + months[d.month] + ' ' + str(d.year) + '"]').first.click()
    await pg.wait_for_timeout(1500)
    cnt = d1.isoformat() + '..' + d2.isoformat()
    custom = any('from=' + d1.isoformat() in u and 'to=' + d2.isoformat() in u for u in api)
    check(t('calendar range selection loads a custom period'), custom, cnt)
    # typing passes through invalid intermediate dates and applies once valid
    if not mobile:
        await pg.keyboard.press('Escape')
        a, z = msk - datetime.timedelta(days=25), msk - datetime.timedelta(days=20)
        api.clear()
        segments = pg.locator('[data-type="day"]')
        await segments.nth(0).click()
        await pg.keyboard.type(a.strftime('%d%m%Y'))
        await segments.nth(1).click()
        await pg.keyboard.type(z.strftime('%d%m%Y'))
        await pg.wait_for_timeout(1500)
        typed = any('from=' + a.isoformat() in u and 'to=' + z.isoformat() in u for u in api)
        check(t('a custom period can be typed with the keyboard'), typed, a.isoformat() + '..' + z.isoformat())
    if OUT:
        await pg.screenshot(path=OUT + '/panel-' + label + '.png', full_page=False)
    over = await pg.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    check(t('no horizontal page scroll'), over <= 1, over)

    # logout
    await pg.get_by_role('button', name='Выйти').click()
    await pg.wait_for_url('**/login', timeout=10000)
    check(t('logout returns to login'), True)
    check(t('no console errors or CSP violations'), not errors, errors[:3])
    await ctx.close()


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for label, vp, mobile in [('desk', {'width': 1440, 'height': 900}, False), ('mob', {'width': 390, 'height': 844}, True)]:
            try:
                await run(b, label, vp, mobile)
            except Exception as e:  # report the step that broke, keep the other viewport
                check(label + ': scenario finished', False, repr(e)[:400])
        await b.close()
    bad = [r for r in results if not r[1]]
    print('ВЕРДИКТ: ' + ('OK' if not bad else 'FAIL') + ' %d/%d' % (len(results) - len(bad), len(results)))


asyncio.run(main())
