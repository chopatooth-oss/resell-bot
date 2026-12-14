"""
Бот для поиска выгодных вещей на Bazaraki.

Запускается раз в 10 минут через GitHub Actions:
  1. читает команды из Telegram (/price, /add, /remove, /list, /pause, /start, /test, /help)
  2. ищет новые объявления по категориям
  3. сравнивает цену со средней ценой похожих вещей
  4. присылает в Telegram выгодные находки
Всё состояние хранится в state.json (бот сам сохраняет его в репозиторий).
"""

import html
import json
import os
import re
import statistics
import time
from pathlib import Path
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
STATE_FILE = Path(__file__).with_name("state.json")
BASE = "https://www.bazaraki.com"

# Как Bazaraki ищет по слову. Если поиск перестанет работать, поменяй только эту строку.
SEARCH_URL = BASE + "/ads/?q={q}&ordering=newest"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en,ru;q=0.8",
}

# Категории по умолчанию: название -> слова для поиска
DEFAULT_CATEGORIES = {
    "самокаты": ["scooter", "самокат", "xiaomi scooter"],
    "велики": ["bicycle", "bike", "велосипед"],
    "игры": ["ps5", "ps4", "playstation", "nintendo switch", "xbox"],
    "кроссовки": ["nike", "jordan", "adidas", "sneakers"],
    "lego": ["lego"],
}

DEFAULT_SETTINGS = {
    "max_price": 30,
    "city": "limassol",       # limassol или all
    "min_discount": 35,       # насколько % дешевле рынка, чтобы прислать
    "paused": False,
}

# Объявления "куплю" и прочий мусор пропускаем
SKIP_WORDS = [
    "wanted", "looking for", "куплю", "ищу", "αγοράζω", "ζητείται",
    "repair", "ремонт", "service", "rent", "аренда", "ενοικ",
]
STOP_TOKENS = {
    "for", "sale", "the", "and", "with", "new", "used", "good", "condition",
    "в", "и", "на", "с", "для", "продам", "продаю", "новый", "новая",
    "cheap", "very", "like", "box", "original", "set", "only",
}
LIMASSOL_WORDS = ["limassol", "лимасол", "лимассол", "λεμεσ", "lemesos"]
HISTORY_LIMIT = 300


# ---------------------------------------------------------------- состояние
def load_state():
    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {}
    else:
        state = {}
    state.setdefault("settings", dict(DEFAULT_SETTINGS))
    for k, v in DEFAULT_SETTINGS.items():
        state["settings"].setdefault(k, v)
    state.setdefault("categories", {k: list(v) for k, v in DEFAULT_CATEGORIES.items()})
    state.setdefault("seen", [])           # id объявлений, которые уже видели
    state.setdefault("history", {})        # слово -> [[токены, цена], ...]
    state.setdefault("owner", os.environ.get("TELEGRAM_CHAT_ID") or None)
    state.setdefault("update_offset", 0)
    state.setdefault("last_errors", [])
    return state


def save_state(state):
    state["seen"] = state["seen"][-3000:]
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- telegram
def tg(method, **params):
    if not TOKEN:
        print("Нет TELEGRAM_TOKEN")
        return None
    try:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=params, timeout=20)
        return r.json()
    except Exception as e:  # noqa: BLE001
        print("Telegram ошибка:", e)
        return None


def send(state, text):
    if state.get("owner"):
        tg("sendMessage", chat_id=state["owner"], text=text,
           parse_mode="HTML", disable_web_page_preview=False)


HELP = (
    "🤖 <b>Команды</b>\n"
    "/price 30 — максимальная цена вещи\n"
    "/add самокаты — добавить категорию (любое слово для поиска)\n"
    "/add игры ps5 — добавить слово в категорию\n"
    "/remove кроссовки — убрать категорию\n"
    "/list — текущие настройки\n"
    "/discount 35 — на сколько % дешевле рынка присылать\n"
    "/city limassol или /city all — только Лимассол или весь Кипр\n"
    "/pause — выключить уведомления, /start — включить\n"
    "/test — проверить, работает ли поиск\n\n"
    "⏱ Бот читает команды раз в ~10 минут, так что ответ придёт не сразу."
)


def settings_text(state):
    s = state["settings"]
    cats = html.escape("\n".join(f"• {name}: {', '.join(words)}" for name, words in state["categories"].items()))
    return (
        f"⚙️ <b>Настройки</b>\n"
        f"Макс. цена: €{s['max_price']}\n"
        f"Дешевле рынка минимум на: {s['min_discount']}%\n"
        f"Город: {s['city']}\n"
        f"Статус: {'⏸ на паузе' if s['paused'] else '▶️ работает'}\n\n"
        f"<b>Категории</b>\n{cats or 'нет'}"
    )


def handle_commands(state):
    res = tg("getUpdates", offset=state["update_offset"], timeout=0)
    if not res or not res.get("ok"):
        return False
    want_test = False
    for upd in res.get("result", []):
        state["update_offset"] = upd["update_id"] + 1
        msg = upd.get("message") or {}
        chat_id = str(msg.get("chat", {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not chat_id or not text.startswith("/"):
            continue
        # Первый, кто написал боту, становится владельцем. Остальных игнорируем.
        if not state["owner"]:
            state["owner"] = chat_id
        if chat_id != str(state["owner"]):
            continue

        parts = text.split()
        cmd = parts[0].split("@")[0].lower()
        args = parts[1:]
        s = state["settings"]

        if cmd == "/start":
            s["paused"] = False
            send(state, "▶️ Бот работает.\n\n" + HELP)
        elif cmd == "/help":
            send(state, HELP)
        elif cmd == "/pause":
            s["paused"] = True
            send(state, "⏸ Уведомления на паузе. /start — включить.")
        elif cmd == "/list":
            send(state, settings_text(state))
        elif cmd == "/price" and args and args[0].isdigit():
            s["max_price"] = int(args[0])
            send(state, f"✅ Макс. цена теперь €{s['max_price']}")
        elif cmd == "/discount" and args and args[0].isdigit():
            s["min_discount"] = max(5, min(90, int(args[0])))
            send(state, f"✅ Присылаю вещи дешевле рынка на {s['min_discount']}% и больше")
        elif cmd == "/city" and args and args[0].lower() in ("limassol", "all"):
            s["city"] = args[0].lower()
            send(state, f"✅ Город: {s['city']}")
        elif cmd == "/add" and args:
            name = args[0].lower()
            words = [" ".join(args[1:]).lower()] if len(args) > 1 else [name]
            cat = state["categories"].setdefault(name, [])
            for w in words:
                if w not in cat:
                    cat.append(w)
            send(state, html.escape(f"✅ {name}: {', '.join(cat)}"))
        elif cmd == "/remove" and args:
            name = args[0].lower()
            if state["categories"].pop(name, None) is not None:
                send(state, f"🗑 Категория «{name}» удалена")
            else:
                send(state, f"Нет категории «{name}». /list — посмотреть все")
        elif cmd == "/test":
            want_test = True
        else:
            send(state, "Не понял команду.\n\n" + HELP)
    return want_test


# ---------------------------------------------------------------- bazaraki
PRICE_RE = re.compile(r"€\s*([\d][\d.,\s]*)|([\d][\d.,\s]*)\s*€")


def parse_price(text):
    m = PRICE_RE.search(text or "")
    if not m:
        return None
    raw = (m.group(1) or m.group(2)).replace(" ", "").replace("\xa0", "")
    # "1.200" -> 1200, "12,50" -> 12.5
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", raw):
        raw = re.sub(r"[.,]", "", raw)
    else:
        raw = raw.replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def parse_listings(html):
    """Достаёт объявления со страницы поиска: id, название, цена, ссылка, текст карточки."""
    soup = BeautifulSoup(html, "html.parser")
    items = {}
    cards = soup.select(".js-item-listing")
    if not cards:
        # запасной вариант, если Bazaraki поменял вёрстку
        cards = [a.find_parent(["li", "div", "article"]) or a for a in soup.select('a[href*="/adv/"]')]
    for card in cards:
        link = card.select_one("a.advert__content-title") or card.select_one('a[href*="/adv/"]')
        if card.name == "a":
            link = card
        if not link or not link.get("href"):
            continue
        href = link["href"]
        m = re.search(r"/adv/(\d+)_", href)
        if not m:
            continue
        ad_id = m.group(1)
        title = link.get_text(" ", strip=True)
        if not title:
            title = href.split("_", 1)[-1].strip("/").replace("-", " ")
        price_el = card.select_one("a.advert__content-price span, .advert__content-price")
        price = parse_price(price_el.get_text(" ", strip=True) if price_el else card.get_text(" ", strip=True))
        url = href if href.startswith("http") else BASE + href
        url = url.split("?")[0]
        if ad_id in items and items[ad_id]["price"] is not None:
            continue
        items[ad_id] = {
            "id": ad_id,
            "title": title[:120],
            "price": price,
            "url": url,
            "text": card.get_text(" ", strip=True).lower()[:600],
        }
    return list(items.values())


def fetch(word):
    url = SEARCH_URL.format(q=quote_plus(word))
    r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return parse_listings(r.text)


# ---------------------------------------------------------------- оценка
def tokens(title):
    words = re.findall(r"[a-zа-яё0-9α-ω]+", title.lower())
    return [w for w in words if len(w) > 1 and w not in STOP_TOKENS]


def market_price(history, title_tokens):
    """Медиана цен похожих объявлений (совпадает хотя бы 2 слова, или 1 если название короткое)."""
    need = 2 if len(title_tokens) >= 3 else 1
    tset = set(title_tokens)
    similar = [p for toks, p in history if len(tset & set(toks)) >= need]
    if len(similar) < 4:
        return None, len(similar)
    return statistics.median(similar), len(similar)


def resale_chance(discount, samples):
    if discount >= 50 and samples >= 8:
        return "🔥 высокий"
    if discount >= 40 or samples >= 8:
        return "👍 средний"
    return "🤏 так себе"


# ---------------------------------------------------------------- main
def run_search(state, report=False):
    s = state["settings"]
    seen = set(state["seen"])
    first_run = not state["seen"]
    deals, stats, errors = [], [], []

    for cat, words in state["categories"].items():
        for word in words:
            try:
                listings = fetch(word)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{word}: {e}")
                continue
            finally:
                time.sleep(2)  # не долбим сайт

            hist = state["history"].setdefault(word, [])
            stats.append(f"{word}: {len(listings)}")
            for it in listings:
                text = it["text"] + " " + it["title"].lower()
                if any(w in text for w in SKIP_WORDS):
                    continue
                if it["price"] is None or it["price"] <= 0:
                    continue
                toks = tokens(it["title"])
                if it["id"] in seen:
                    continue
                seen.add(it["id"])
                state["seen"].append(it["id"])
                hist_before = list(hist)
                hist.append([toks, it["price"]])

                if first_run:
                    continue
                if it["price"] > s["max_price"]:
                    continue
                if s["city"] == "limassol" and not any(w in text for w in LIMASSOL_WORDS):
                    # если город в карточке не указан, всё равно пропускаем — так меньше мусора
                    continue
                market, n = market_price(hist_before, toks)
                if not market:
                    continue
                discount = round((1 - it["price"] / market) * 100)
                if discount < s["min_discount"]:
                    continue
                deals.append({**it, "cat": cat, "market": market, "discount": discount, "n": n})
            state["history"][word] = hist[-HISTORY_LIMIT:]

    state["last_errors"] = errors[-10:]

    if report:
        msg = "🧪 <b>Тест поиска</b>\nНайдено объявлений:\n" + "\n".join(stats or ["ничего"])
        if errors:
            msg += "\n\n⚠️ Ошибки:\n" + html.escape("\n".join(errors[:5]))
        if stats and all(x.endswith(": 0") for x in stats):
            msg += "\n\n⚠️ Везде 0 — похоже, Bazaraki поменял сайт или блокирует бота."
        send(state, msg)
    elif first_run:
        send(state, "✅ Бот запущен. Собираю цены, первые находки придут со следующих проверок.\n\n" + HELP)

    if s["paused"]:
        return
    deals.sort(key=lambda d: -d["discount"])
    for d in deals[:10]:
        profit = d["market"] - d["price"]
        send(state, (
            f"💰 <b>{html.escape(d['title'])}</b>\n"
            f"Цена: <b>€{d['price']:.0f}</b>\n"
            f"Обычно: ~€{d['market']:.0f} (по {d['n']} похожим)\n"
            f"Выгода: ~€{profit:.0f} (−{d['discount']}%)\n"
            f"Шанс перепродать: {resale_chance(d['discount'], d['n'])}\n"
            f"Категория: {d['cat']}\n"
            f"{d['url']}"
        ))
        time.sleep(1)


def main():
    state = load_state()
    want_test = handle_commands(state)
    save_state(state)
    run_search(state, report=want_test)
    save_state(state)


if __name__ == "__main__":
    main()
