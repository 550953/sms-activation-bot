#!/usr/bin/env python3
"""
Minimal personal Telegram bot for SMS Gateway.
- Only allowed Telegram user IDs can use it
- Multiple concurrent orders (each waits up to 8 min)
- Menu "Мои коды" shows only numbers that already received SMS
- No database, everything in memory
- Safe for public GitHub (secrets only via env)
"""

import html
import json
import logging
import re
import os
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from collections import namedtuple
from typing import Dict, List, Optional, Tuple

import telebot
from telebot import types
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Config from environment
# ---------------------------------------------------------------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SMS_API_KEY = os.getenv("SMS_API_KEY", "").strip()
BASE_URL = os.getenv("SMS_BASE_URL", "https://89.124.118.5").rstrip("/")
ALLOWED_RAW = os.getenv("ALLOWED_USER_IDS", "").strip()
ALLOWED_IDS = {int(x.strip()) for x in ALLOWED_RAW.split(",") if x.strip().isdigit()}

POST_TIMEOUT = 90
MAX_WAIT = 480  # 8 minutes
PAGE_SIZE = 8

if not BOT_TOKEN or not SMS_API_KEY:
    raise SystemExit("BOT_TOKEN and SMS_API_KEY must be set")

if not ALLOWED_IDS:
    logging.warning("ALLOWED_USER_IDS is empty — bot will reject everyone")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("sms-bot")

# ---------------------------------------------------------------------------
# Routes
# Номер маршрута = позиция в списке (1, 2, 3 …). Новые маршруты добавляй
# В КОНЕЦ списка — тогда номера старых не сдвигаются и привычные "12" не ломаются.
# Поля: MCC, MNC, страна, оператор, сервис (svc), код страны API, заметка.
# ---------------------------------------------------------------------------
A = "Amazon, Telegram"
Route = namedtuple("Route", "id mcc mnc country op svc cc note")
_RAW = [
    ("250", "1", "Russia", "MTS", "drp", "0", ""),
    ("250", "2", "Russia", "Megafon", "oth", "0", ""),
    ("250", "11", "Russia", "Yota", "mt", "0", ""),
    ("437", "9", "Kyrgyzstan", "Nurtelecom", "oth", "11", "Wildberries, Telegram, Apple"),
    ("437", "1", "Kyrgyzstan", "Skymobile", "sdek", "11", ""),
    ("436", "1", "Tajikistan", "Tcell", "oth", "143", ""),
    ("401", "77", "Kazakhstan", "Tele2", "oth", "2", "Letoile запрет, любой RU-сервис не более 20 в час"),
    ("434", "7", "Uzbekistan", "UMS", "oth", "40", A),
    ("255", "7+4", "Ukraine", "3Mob + Intertelecom", "oth", "1", A),
    ("410", "6", "Pakistan", "Telenor", "oth", "66", A),
    ("410", "3", "Pakistan", "Ufone", "am", "66", A),
    ("410", "1", "Pakistan", "Jazz", "aor", "66", A),
    ("708", "2", "Honduras", "Tigo", "oth", "88", A),
    ("470", "1", "Bangladesh", "Grameenphone", "fb", "60", A),
    ("470", "3", "Bangladesh", "Banglalink", "am", "60", A),
    ("470", "2", "Bangladesh", "Robi", "oth", "60", A),
    ("640", "9", "Tanzania", "Halotel", "oth", "9", A),
    ("334", "3", "Mexico", "Telefonica + AT&T + Altan", "oth", "54", A),
    ("515", "2", "Philippines", "Globe", "oth", "4", A),
    ("609", "10", "Mauritania", "Moov", "oth", "114", A),
    ("284", "1", "Bulgaria", "A1", "oth", "83", A),
    ("220", "5", "Serbia", "A1", "oth", "29", A),
    ("425", "19", "Israel", "Telzar", "oth", "13", A),
    ("414", "5", "Myanmar", "U9", "oth", "5", A),
    ("734", "4", "Venezuela", "Telefonica", "who", "70", A),
    ("400", "4+2+1", "Azerbaijan", "Azerphone + Bakcell + Azercell", "who", "35", A),
    ("636", "2", "Ethiopia", "Safaricom", "who", "71", A),
    ("510", "11+1+10+89", "Indonesia", "XL + Indosat + Telkomsel + Hutchison", "who", "6", A),
    ("257", "1+4+2", "Belarus", "A1 + BeST + MTS", "who", "51", A),
    ("255", "1+3+6", "Ukraine", "Vodafone + Kyivstar + Lifecell", "who", "1", A),
    ("410", "5+4", "Pakistan", "SCO + ZONG", "who", "66", A),
    ("639", "1", "Kenya", "Safaricom", "who", "8", A),
    ("283", "5+10", "Armenia", "Vivacell + Orange", "who", "148", A),
    ("282", "2+5+4", "Georgia", "Magticom + Silknet + VEON", "who", "128", A),
    ("614", "3", "Niger", "Telecel", "who", "139", A),
    ("434", "5+8+10", "Uzbekistan", "Ucell + Uzmobile + Humans", "who", "40", A),
    ("515", "66+3", "Philippines", "Dito + Smart", "who", "4", A),
    ("401", "2+7+77", "Kazakhstan", "Kcell + Altel + Tele2", "who", "2", A),
    ("621", "20", "Nigeria", "Airtel", "who", "19", A),
    ("602", "2", "Egypt", "Vodafone", "who", "21", A),
    ("293", "70", "Slovenia", "Telemach", "who", "59", A),
    ("424", "2", "United Arab Emirates", "Etisalat", "who", "95", A),
    ("502", "12", "Malaysia", "Maxis", "who", "7", A),
    ("620", "1", "Ghana", "MTN", "who", "38", A),
    ("284", "3+5", "Bulgaria", "Vivacom + Telenor", "who", "83", A),
    ("620", "1+2", "Ghana", "Scancom + Vodafone", "who", "38", A),
    ("604", "1", "Morocco", "MarocTelecom", "who", "37", A),
    ("437", "1", "Kyrgyzstan", "Beeline", "who", "11", A),
    ("634", "7", "Sudan", "Sudantel", "who", "98", A),
    ("436", "1+2", "Tajikistan", "Indigo North + Indigo South (Tcell)", "who", "143", A),
    ("642", "82", "Burundi", "Orascom", "who", "118", A),
    ("624", "5", "Cameroon", "Camtel", "who", "41", A),
    ("457", "7", "Laos", "BestTelecom", "who", "25", A),
    ("414", "9", "Myanmar", "Mytel", "who", "5", A),
    ("350", "1", "Bermuda", "Telecommunications", "who", "190", A),
    ("640", "2", "Tanzania", "MIC", "who", "9", A),
    ("428", "91", "Mongolia", "Skytel", "who", "72", A),
    ("437", "5", "Kyrgyzstan", "Megacom (Alfa)", "lf", "11", A),
    # из старого списка бота, в таблице его нет — MCC/MNC проверь
    ("415", "1", "Lebanon", "Alfa", "who", "153", A),
]
ROUTES: List[Route] = [Route(i, *r) for i, r in enumerate(_RAW, 1)]
BY_ID: Dict[int, Route] = {r.id: r for r in ROUTES}

ISO = {
    "Armenia": ("AM", "+374"), "Azerbaijan": ("AZ", "+994"), "Bangladesh": ("BD", "+880"),
    "Belarus": ("BY", "+375"), "Bermuda": ("BM", "+1"), "Bulgaria": ("BG", "+359"),
    "Burundi": ("BI", "+257"), "Cameroon": ("CM", "+237"), "Egypt": ("EG", "+20"),
    "Ethiopia": ("ET", "+251"), "Georgia": ("GE", "+995"), "Ghana": ("GH", "+233"),
    "Honduras": ("HN", "+504"), "Indonesia": ("ID", "+62"), "Israel": ("IL", "+972"),
    "Kazakhstan": ("KZ", "+7"), "Kenya": ("KE", "+254"), "Kyrgyzstan": ("KG", "+996"),
    "Laos": ("LA", "+856"), "Lebanon": ("LB", "+961"), "Malaysia": ("MY", "+60"),
    "Mauritania": ("MR", "+222"), "Mexico": ("MX", "+52"), "Mongolia": ("MN", "+976"),
    "Morocco": ("MA", "+212"), "Myanmar": ("MM", "+95"), "Niger": ("NE", "+227"),
    "Nigeria": ("NG", "+234"), "Pakistan": ("PK", "+92"), "Philippines": ("PH", "+63"),
    "Russia": ("RU", "+7"), "Serbia": ("RS", "+381"), "Slovenia": ("SI", "+386"),
    "Sudan": ("SD", "+249"), "Tajikistan": ("TJ", "+992"), "Tanzania": ("TZ", "+255"),
    "Ukraine": ("UA", "+380"), "United Arab Emirates": ("AE", "+971"),
    "Uzbekistan": ("UZ", "+998"), "Venezuela": ("VE", "+58"),
}

COUNTRIES = sorted({r.country for r in ROUTES})


def flag(country: str) -> str:
    iso = ISO.get(country, ("", ""))[0]
    if len(iso) != 2:
        return ""
    return "".join(chr(0x1F1E6 + ord(ch) - 65) for ch in iso)


def esc(x) -> str:
    return html.escape(str(x), quote=False)


def rlabel(r: Route) -> str:
    return f"{flag(r.country)} {r.country} · {r.op}"

# ---------------------------------------------------------------------------
# SSL
# ---------------------------------------------------------------------------
def _ssl_ctx():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx

SSL_CTX = _ssl_ctx()

# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def api(method: str, path: str, body: Optional[dict] = None, timeout: int = 30):
    import urllib.request
    import urllib.error

    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {SMS_API_KEY}")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def error_text(status: int, data: dict) -> str:
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return f"{err.get('code')} — {err.get('message')}"
    return f"HTTP {status}: {data}"


# ---------------------------------------------------------------------------
# In-memory state
# order fields:
#   act_id, rid (номер маршрута), phone, country, ops, svc, started, chat_id,
#   msg_id, stop, code (None until received), finished
# ---------------------------------------------------------------------------
ACTIVE: Dict[int, List[dict]] = {}
RECENT: Dict[int, List[int]] = {}   # user_id -> последние номера маршрутов
ACTIVE_LOCK = threading.Lock()
MAX_BATCH = 3      # максимум номеров за один "×N"
RECENT_N = 6
ALL_PAGE = 20

# ---------------------------------------------------------------------------
# Bot
# ---------------------------------------------------------------------------
bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

BTN_COUNTRIES = "🌍 Страны"
BTN_REPEAT = "🔁 Повтор"
BTN_RECENT = "⭐ Недавние"
BTN_ALL = "📋 Все номера"
BTN_CODES = "📬 Мои коды"
BTN_WAIT = "⏳ Ожидают"
BTN_HELP = "ℹ️ Помощь"
BUTTONS = {BTN_COUNTRIES, BTN_REPEAT, BTN_RECENT, BTN_ALL, BTN_CODES, BTN_WAIT, BTN_HELP}


def is_allowed(user_id: int) -> bool:
    return user_id in ALLOWED_IDS


def deny(message_or_call):
    try:
        if hasattr(message_or_call, "message"):
            bot.answer_callback_query(message_or_call.id, "Access denied", show_alert=True)
        else:
            bot.reply_to(message_or_call, "⛔ Access denied")
    except Exception:
        pass


# ---------- Query parsing ----------

QTY_RE = re.compile(r"^#?(\d{1,3})\s*[x×*хХ]\s*(\d{1,2})$", re.I)


def parse_query(text: str):
    """'12' -> ('id', 12, 1); '12x3' -> ('id', 12, 3); иначе ('search', text, 1)."""
    t = text.strip()
    m = QTY_RE.match(t)
    if m and int(m.group(1)) in BY_ID:
        return "id", int(m.group(1)), max(1, min(int(m.group(2)), MAX_BATCH))
    m = re.fullmatch(r"#?(\d{1,3})", t)
    if m and int(m.group(1)) in BY_ID:
        return "id", int(m.group(1)), 1
    return "search", t, 1


def find_routes(text: str) -> List[Route]:
    """Поиск по стране, оператору, svc, ISO, MCC, MNC, коду (+7 / 996)."""
    tokens = text.lower().replace("+", " +").split()
    out = []
    for r in ROUTES:
        hay = f"{r.country} {r.op} {r.svc} {ISO.get(r.country, ('',''))[0]}".lower()
        dial = ISO.get(r.country, ("", ""))[1].lstrip("+")
        ok = True
        for w in tokens:
            if w.startswith("+") and w[1:].isdigit():
                ok = ok and w[1:] == dial
            elif w.isdigit():
                ok = ok and (w == r.mcc or w in r.mnc.split("+") or w == dial)
            else:
                ok = ok and w in hay
        if ok:
            out.append(r)
    return out


# ---------- Keyboards ----------

def main_kb() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(BTN_REPEAT, BTN_RECENT)
    kb.add(BTN_COUNTRIES, BTN_ALL)
    kb.add(BTN_CODES, BTN_WAIT)
    return kb


def countries_kb(page: int = 0) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    start = page * PAGE_SIZE
    buttons = []
    for c in COUNTRIES[start:start + PAGE_SIZE]:
        ops = [r for r in ROUTES if r.country == c]
        label = f"{flag(c)} {c}"
        label = f"#{ops[0].id} {label}" if len(ops) == 1 else f"{label} ({len(ops)})"
        buttons.append(types.InlineKeyboardButton(label, callback_data=f"c:{c}"))
    kb.add(*buttons)

    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️", callback_data=f"p:{page-1}"))
    if start + PAGE_SIZE < len(COUNTRIES):
        nav.append(types.InlineKeyboardButton("➡️", callback_data=f"p:{page+1}"))
    if nav:
        kb.row(*nav)
    return kb


def routes_kb(routes: List[Route], back: bool = False) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=1)
    for r in routes:
        kb.add(types.InlineKeyboardButton(
            f"#{r.id} {r.op} ({r.svc})" if back else f"#{r.id} {flag(r.country)} {r.op} ({r.svc})",
            callback_data=f"r:{r.id}",
        ))
    if back:
        kb.add(types.InlineKeyboardButton("« Назад", callback_data="p:0"))
    return kb


def order_kb(act_id: str, rid: int) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("🔄 Проверить", callback_data=f"check:{act_id}"),
        types.InlineKeyboardButton("❌ Стоп", callback_data=f"stop:{act_id}"),
    )
    kb.row(
        types.InlineKeyboardButton(f"➕ Ещё #{rid}", callback_data=f"again:{rid}"),
        types.InlineKeyboardButton(f"×{MAX_BATCH}", callback_data=f"x:{rid}:{MAX_BATCH}"),
    )
    return kb


def again_kb(rid: int) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton(f"➕ Ещё номер #{rid}", callback_data=f"again:{rid}"),
        types.InlineKeyboardButton(f"×{MAX_BATCH}", callback_data=f"x:{rid}:{MAX_BATCH}"),
    )
    return kb


# ---------- Helpers for lists ----------

def get_orders(user_id: int) -> List[dict]:
    with ACTIVE_LOCK:
        return list(ACTIVE.get(user_id, []))


def find_order(user_id: int, act_id: str) -> Optional[dict]:
    for o in get_orders(user_id):
        if o["act_id"] == act_id:
            return o
    return None


def rid_of(user_id: int, act_id: str) -> Optional[int]:
    o = find_order(user_id, act_id)
    return o["rid"] if o else None


def received_orders(user_id: int) -> List[dict]:
    return [o for o in get_orders(user_id) if o.get("code")]


def waiting_orders(user_id: int) -> List[dict]:
    return [o for o in get_orders(user_id) if not o.get("finished") and not o.get("code")]


def remember(user_id: int, rid: int):
    with ACTIVE_LOCK:
        lst = [x for x in RECENT.get(user_id, []) if x != rid]
        RECENT[user_id] = ([rid] + lst)[:RECENT_N]


def recent_routes(user_id: int) -> List[Route]:
    with ACTIVE_LOCK:
        ids = list(RECENT.get(user_id, []))
    return [BY_ID[i] for i in ids if i in BY_ID]


def format_received(orders: List[dict]) -> str:
    if not orders:
        return "Пока нет полученных кодов."
    lines = ["📬 <b>Полученные коды</b>\n"]
    for i, o in enumerate(reversed(orders[-20:]), 1):
        lines.append(
            f"<b>{i}.</b> {flag(o['country'])} <code>+{o['phone']}</code>\n"
            f"Код: <code>{esc(o['code'])}</code>\n"
            f"#{o['rid']} {esc(o['country'])} · {esc(o['ops'])} · {esc(o['svc'])}\n"
            f"<code>{o['act_id']}</code>\n"
        )
    return "\n".join(lines)


def format_waiting(orders: List[dict]) -> str:
    if not orders:
        return "Сейчас ничего не ожидается."
    lines = ["⏳ <b>Ожидают SMS</b>\n"]
    now = time.time()
    for i, o in enumerate(orders, 1):
        left = max(0, int(MAX_WAIT - (now - o["started"])))
        lines.append(
            f"<b>{i}.</b> {flag(o['country'])} <code>+{o['phone']}</code>\n"
            f"#{o['rid']} {esc(o['country'])} · {esc(o['ops'])} · {esc(o['svc'])}\n"
            f"осталось ~{left // 60}м {left % 60}с\n"
            f"<code>{o['act_id']}</code>\n"
        )
    return "\n".join(lines)


def all_text(page: int) -> str:
    pages = (len(ROUTES) + ALL_PAGE - 1) // ALL_PAGE
    page = max(0, min(page, pages - 1))
    chunk = ROUTES[page * ALL_PAGE:(page + 1) * ALL_PAGE]
    lines = [f"📋 <b>Все номера</b> ({page + 1}/{pages})",
             "Напиши номер (<code>12</code>) или <code>12x3</code> — закажу сразу.\n"]
    for r in chunk:
        lines.append(
            f"<code>{r.id:>2}</code> {flag(r.country)} {esc(r.country)} · {esc(r.op)} "
            f"<i>{r.mcc}/{r.mnc} · {r.svc}</i>"
        )
    return "\n".join(lines)


def all_kb(page: int) -> types.InlineKeyboardMarkup:
    pages = (len(ROUTES) + ALL_PAGE - 1) // ALL_PAGE
    kb = types.InlineKeyboardMarkup()
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️", callback_data=f"L:{page-1}"))
    if page < pages - 1:
        nav.append(types.InlineKeyboardButton("➡️", callback_data=f"L:{page+1}"))
    if nav:
        kb.row(*nav)
    return kb


HELP_TEXT = (
    "<b>Быстро руками:</b>\n"
    "• Напиши <b>номер маршрута</b>: <code>12</code> — закажу сразу\n"
    f"• <code>12x3</code> — три подряд (максимум {MAX_BATCH})\n"
    "• Или ищи текстом: <code>kg</code>, <code>pakistan</code>, <code>437</code>, "
    "<code>437 1</code>, <code>+996</code>, <code>beeline</code>\n"
    "• Если совпал один маршрут — закажу сразу, если несколько — дам кнопки\n\n"
    f"{BTN_REPEAT} — ещё номер по последнему маршруту\n"
    f"{BTN_RECENT} — последние маршруты одной кнопкой\n"
    f"{BTN_ALL} — список с номерами\n"
    f"{BTN_COUNTRIES} — выбор кнопками\n"
    f"Под каждым номером: <b>➕ Ещё</b> — тот же оператор, новый номер."
)


# ---------- Handlers ----------

@bot.message_handler(commands=["start", "menu"])
def cmd_start(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    bot.send_message(
        message.chat.id,
        "Личный SMS-бот.\nНапиши номер маршрута (<code>12</code>) или страну/оператора, "
        "либо выбери кнопкой.",
        reply_markup=main_kb(),
    )


@bot.message_handler(commands=["help"])
def cmd_help(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    bot.send_message(message.chat.id, HELP_TEXT, reply_markup=main_kb())


@bot.message_handler(func=lambda m: m.text == BTN_COUNTRIES)
def btn_countries(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    bot.send_message(message.chat.id, "Выбери страну:", reply_markup=countries_kb(0))


@bot.message_handler(func=lambda m: m.text == BTN_ALL)
def btn_all(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    bot.send_message(message.chat.id, all_text(0), reply_markup=all_kb(0))


@bot.message_handler(func=lambda m: m.text == BTN_RECENT)
def btn_recent(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    routes = recent_routes(message.from_user.id)
    if not routes:
        bot.send_message(message.chat.id, "Пока пусто. Закажи первый номер.", reply_markup=main_kb())
        return
    bot.send_message(message.chat.id, "Последние маршруты, тап — новый номер:",
                     reply_markup=routes_kb(routes))


@bot.message_handler(func=lambda m: m.text == BTN_REPEAT)
def btn_repeat(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    routes = recent_routes(message.from_user.id)
    if not routes:
        bot.send_message(message.chat.id, "Пока нечего повторять. Напиши номер маршрута.",
                         reply_markup=main_kb())
        return
    spawn_orders(message.from_user.id, message.chat.id, routes[0].id, 1)


@bot.message_handler(func=lambda m: m.text == BTN_CODES)
def btn_codes(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    orders = received_orders(message.from_user.id)
    bot.send_message(message.chat.id, format_received(orders), reply_markup=main_kb())


@bot.message_handler(func=lambda m: m.text == BTN_WAIT)
def btn_waiting(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    orders = waiting_orders(message.from_user.id)
    bot.send_message(message.chat.id, format_waiting(orders), reply_markup=main_kb())


@bot.message_handler(func=lambda m: m.text == BTN_HELP)
def btn_help(message: types.Message):
    cmd_help(message)


# Свободный текст: номер маршрута, "12x3" или поиск. Регистрируется ПОСЛЕ кнопок.
@bot.message_handler(content_types=["text"],
                     func=lambda m: bool(m.text) and not m.text.startswith("/") and m.text not in BUTTONS)
def on_text(message: types.Message):
    if not is_allowed(message.from_user.id):
        return deny(message)
    kind, val, qty = parse_query(message.text)
    if kind == "id":
        spawn_orders(message.from_user.id, message.chat.id, val, qty)
        return
    found = find_routes(val)
    if not found:
        bot.send_message(message.chat.id,
                         "Ничего не нашёл. Попробуй номер, <code>kg</code>, <code>437</code> "
                         f"или «{BTN_ALL}».")
    elif len(found) == 1:
        spawn_orders(message.from_user.id, message.chat.id, found[0].id, 1)
    else:
        bot.send_message(message.chat.id, f"Нашлось {len(found)}, выбери:",
                         reply_markup=routes_kb(found[:30]))


@bot.callback_query_handler(func=lambda c: True)
def on_callback(call: types.CallbackQuery):
    if not is_allowed(call.from_user.id):
        return deny(call)

    data = call.data or ""
    bot.answer_callback_query(call.id)
    uid, chat_id = call.from_user.id, call.message.chat.id

    if data.startswith("p:"):
        bot.edit_message_text("Выбери страну:", chat_id, call.message.message_id,
                              reply_markup=countries_kb(int(data.split(":")[1])))
        return

    if data.startswith("L:"):
        page = int(data.split(":")[1])
        bot.edit_message_text(all_text(page), chat_id, call.message.message_id,
                              reply_markup=all_kb(page))
        return

    if data.startswith("c:"):
        country = data[2:]
        ops = [r for r in ROUTES if r.country == country]
        if len(ops) == 1:
            spawn_orders(uid, chat_id, ops[0].id, 1, edit_msg=call.message.message_id)
        elif ops:
            bot.edit_message_text(
                f"<b>{flag(country)} {esc(country)}</b>\nВыбери оператора:",
                chat_id, call.message.message_id, reply_markup=routes_kb(ops, back=True))
        return

    if data.startswith("r:"):
        rid = int(data[2:])
        if rid in BY_ID:
            spawn_orders(uid, chat_id, rid, 1, edit_msg=call.message.message_id)
        return

    if data.startswith("again:"):
        rid = int(data[6:])
        if rid in BY_ID:
            spawn_orders(uid, chat_id, rid, 1)
        return

    if data.startswith("x:"):
        _, rid, n = data.split(":")
        if int(rid) in BY_ID:
            spawn_orders(uid, chat_id, int(rid), min(int(n), MAX_BATCH))
        return

    if data.startswith("check:"):
        check_sms(call, data[6:])
        return

    if data.startswith("stop:"):
        act_id = data[5:]
        rid = rid_of(uid, act_id)
        stop_order(uid, act_id)
        try:
            bot.edit_message_reply_markup(chat_id, call.message.message_id, reply_markup=None)
        except Exception:
            pass
        bot.send_message(chat_id, f"Ожидание остановлено.\nID: <code>{act_id}</code>",
                         reply_markup=again_kb(rid) if rid else None)
        return


# ---------- Ordering ----------

def spawn_orders(user_id: int, chat_id: int, rid: int, qty: int = 1, edit_msg: Optional[int] = None):
    """Заказ идёт в отдельном потоке: POST может висеть до 90 с и не должен блокировать обработчики."""
    threading.Thread(target=place_many, args=(user_id, chat_id, rid, qty, edit_msg), daemon=True).start()


def place_many(user_id: int, chat_id: int, rid: int, qty: int, edit_msg: Optional[int]):
    for i in range(qty):
        ok = place_order(user_id, chat_id, BY_ID[rid], edit_msg if i == 0 else None)
        if not ok:
            break  # при ошибке остальные не заказываем и ничего не повторяем сами
        if i < qty - 1:
            time.sleep(1)


def _show(chat_id: int, msg_id: Optional[int], text: str, kb=None) -> Optional[int]:
    """Редактирует сообщение, если есть msg_id, иначе шлёт новое. Возвращает message_id."""
    if msg_id:
        m = bot.edit_message_text(text, chat_id, msg_id, reply_markup=kb)
    else:
        m = bot.send_message(chat_id, text, reply_markup=kb)
    return getattr(m, "message_id", msg_id)


def place_order(user_id: int, chat_id: int, r: Route, msg_id: Optional[int] = None) -> bool:
    head = f"<b>#{r.id} {flag(r.country)} {esc(r.country)}</b> / {esc(r.op)}\n"
    sub = f"<code>{esc(r.svc)}</code> · country={r.cc} · MCC {r.mcc}/{r.mnc}\n"
    remember(user_id, r.id)

    msg_id = _show(chat_id, msg_id, f"⏳ Запрашиваю номер…\n{head}{sub}")

    try:
        status, data = api("POST", "/v1/activations",
                           body={"service": r.svc, "country": str(r.cc)}, timeout=POST_TIMEOUT)
    except Exception as e:
        _show(chat_id, msg_id,
              f"❌ Сетевая ошибка: {esc(e)}\n{head}"
              "Номер мог быть выдан. Не повторяй запрос автоматически.", again_kb(r.id))
        log.error("ORDER network error: %s", e)
        return False

    if status != 200:
        _show(chat_id, msg_id, f"❌ {esc(error_text(status, data))}\n{head}", again_kb(r.id))
        log.warning("ORDER fail: %s", error_text(status, data))
        return False

    act_id = data.get("activation_id", "")
    phone = data.get("phone_number", "")
    note = f"<i>{esc(r.note)}</i>\n" if r.note else ""

    text = (
        f"{head}{sub}{note}"
        f"ID: <code>{act_id}</code>\n\n"
        f"<code>+{phone}</code>\n"
        f"<code>{phone}</code>\n\n"
        f"⏳ Ожидаю SMS (до 8 мин)…"
    )
    msg_id = _show(chat_id, msg_id, text, order_kb(act_id, r.id))

    order = {
        "act_id": act_id, "rid": r.id, "phone": phone,
        "country": r.country, "ops": r.op, "svc": r.svc,
        "started": time.time(), "chat_id": chat_id, "msg_id": msg_id,
        "stop": False, "code": None, "finished": False,
    }
    with ACTIVE_LOCK:
        ACTIVE.setdefault(user_id, []).append(order)

    threading.Thread(target=wait_sms, args=(user_id, order), daemon=True).start()
    log.info("ORDER ok user=%s route=#%s phone=+%s id=%s", user_id, r.id, phone, act_id)
    return True


def check_sms(call: types.CallbackQuery, act_id: str):
    try:
        status, data = api("GET", f"/v1/activations/{act_id}")
    except Exception as e:
        bot.answer_callback_query(call.id, f"Ошибка сети: {e}", show_alert=True)
        return

    if status != 200:
        bot.answer_callback_query(call.id, error_text(status, data), show_alert=True)
        return

    st = data.get("status")
    code = data.get("sms_code")

    if st == "sms_received" and code:
        uid = call.from_user.id
        rid = rid_of(uid, act_id)
        mark_received(uid, act_id, code)
        bot.send_message(
            call.message.chat.id,
            f"✅ <b>КОД:</b> <code>{esc(code)}</code>\n"
            f"Номер: <code>+{data.get('phone_number', '')}</code>\n"
            f"ID: <code>{act_id}</code>",
            reply_markup=again_kb(rid) if rid else None,
        )
    else:
        bot.answer_callback_query(call.id, f"Статус: {st}", show_alert=False)


def mark_received(user_id: int, act_id: str, code: str):
    with ACTIVE_LOCK:
        for o in ACTIVE.get(user_id, []):
            if o["act_id"] == act_id:
                o["code"] = code
                o["finished"] = True
                o["stop"] = True
                break


def stop_order(user_id: int, act_id: str):
    with ACTIVE_LOCK:
        for o in ACTIVE.get(user_id, []):
            if o["act_id"] == act_id:
                o["stop"] = True
                o["finished"] = True
                break


def wait_sms(user_id: int, order: dict):
    act_id = order["act_id"]
    phone = order["phone"]
    started = order["started"]
    chat_id = order["chat_id"]
    kb = again_kb(order["rid"])

    poll = 5
    while time.time() - started < MAX_WAIT:
        if order.get("stop"):
            return
        time.sleep(poll)
        try:
            status, data = api("GET", f"/v1/activations/{act_id}")
        except Exception:
            continue

        if status != 200:
            if status in (401, 404):
                return
            continue

        st = data.get("status")
        code = data.get("sms_code")

        if st == "sms_received" and code:
            mark_received(user_id, act_id, code)
            bot.send_message(
                chat_id,
                f"✅ <b>КОД:</b> <code>{esc(code)}</code>\n"
                f"Номер: <code>+{phone}</code>\n"
                f"ID: <code>{act_id}</code>\n\n"
                f"(сохранён в «{BTN_CODES}»)",
                reply_markup=kb,
            )
            log.info("CODE received id=%s code=%s", act_id, code)
            return

        if st in ("failed", "expired", "closed"):
            stop_order(user_id, act_id)
            bot.send_message(
                chat_id,
                f"⚠️ Заказ завершён без кода (status={esc(st)})\nID: <code>{act_id}</code>",
                reply_markup=kb,
            )
            return

        poll = max(3, int(data.get("poll_after_seconds") or 5))

    stop_order(user_id, act_id)
    bot.send_message(chat_id, f"⏰ Время ожидания вышло (8 мин)\nID: <code>{act_id}</code>", reply_markup=kb)


# ---------------------------------------------------------------------------
# Health server for Render
# ---------------------------------------------------------------------------
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        pass


def run_health_server():
    port = int(os.getenv("PORT", "8080"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    log.info("Health server on :%s", port)
    server.serve_forever()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    log.info("Starting bot… allowed users: %s", ALLOWED_IDS)
    threading.Thread(target=run_health_server, daemon=True).start()

    # Clear any previous webhook / concurrent getUpdates to avoid 409 Conflict
    try:
        bot.delete_webhook(drop_pending_updates=True)
        log.info("Webhook deleted, pending updates dropped")
    except Exception as e:
        log.warning("delete_webhook failed: %s", e)

    bot.infinity_polling(timeout=30, long_polling_timeout=25)
