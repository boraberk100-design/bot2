import asyncio
import hashlib
import hmac
import json
import random
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qsl

import aiosqlite
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    Message, CallbackQuery, WebAppInfo,
    InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice, PreCheckoutQuery
)
from aiogram.client.default import DefaultBotProperties

# ================= НАСТРОЙКИ =================
import os
BOT_TOKEN = os.getenv("9055547038:AAGE9Jhopu9FshIZLW4q4Fc15ZoKiE7eUFQ")
WEBAPP_URL = "https://ВАШ_САЙТ/index.html"
API_PORT = 8080
DB_PATH = "minedrop.db"

STARS_PRICE = 50
CRYSTALS_PER_PACK = 100
CASE_PRICE = 100
PREMIUM_CASE_PRICE = 300
DAILY_BONUS = 50
DAILY_COOLDOWN_HOURS = 24
START_BONUS = 100

# ================= ЛУТ =================
LOOT_TABLE = [
    ("Дерево",           "🪵", "common", 20),
    ("Хлеб",             "🍞", "common", 15),
    ("Камень",           "🪨", "common", 15),
    ("Уголь",            "⚫", "common", 10),
    ("Железный меч",     "⚔️", "rare", 10),
    ("Золотая броня",    "🛡️", "rare", 9),
    ("Лук",              "🏹", "rare", 8),
    ("Алмаз",            "💎", "epic", 4),
    ("Зачарованный меч", "🗡️", "epic", 3.5),
    ("Зелье силы",       "🧪", "epic", 2.5),
    ("Корона MineDrop",  "👑", "legendary", 2),
    ("Незеритовый меч",  "🔱", "legendary", 1),
]
PREMIUM_LOOT = [
    ("Алмаз",            "💎", "epic", 15),
    ("Зачарованный меч", "🗡️", "epic", 10),
    ("Зелье силы",       "🧪", "epic", 5),
    ("Корона MineDrop",  "👑", "legendary", 8),
    ("Незеритовый меч",  "🔱", "legendary", 4),
    ("Железный меч",     "⚔️", "rare", 20),
    ("Золотая броня",    "🛡️", "rare", 18),
]

# ================= БАЗА =================
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                crystals INTEGER DEFAULT 0,
                last_daily TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                name TEXT,
                emoji TEXT,
                rarity TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()

async def get_or_create_user(user_id: int, username: str = ""):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT crystals, last_daily FROM users WHERE user_id=?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        if not row:
            await db.execute(
                "INSERT INTO users (user_id, crystals) VALUES (?, ?)",
                (user_id, START_BONUS)
            )
            await db.commit()
            return {"crystals": START_BONUS, "last_daily": None, "is_new": True}
        return {"crystals": row[0], "last_daily": row[1], "is_new": False}

async def update_crystals(user_id: int, delta: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET crystals = crystals + ? WHERE user_id=?",
            (delta, user_id)
        )
        await db.commit()
        async with db.execute(
            "SELECT crystals FROM users WHERE user_id=?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else 0

async def set_crystals(user_id: int, amount: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET crystals = ? WHERE user_id=?", (amount, user_id)
        )
        await db.commit()
        return amount

async def add_item(user_id: int, name: str, emoji: str, rarity: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO items (user_id, name, emoji, rarity) VALUES (?,?,?,?)",
            (user_id, name, emoji, rarity)
        )
        await db.commit()

async def get_items(user_id: int, limit: int = 50):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT id, name, emoji, rarity FROM items WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit)
        ) as cur:
            rows = await cur.fetchall()
        return [{"id": r[0], "name": r[1], "emoji": r[2], "rarity": r[3]} for r in rows]

async def set_last_daily(user_id: int, ts: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET last_daily=? WHERE user_id=?", (ts, user_id)
        )
        await db.commit()

# ================= ПРОВЕРКА initData =================
def verify_init_data(init_data: str) -> dict | None:
    """Проверяет подпись Telegram WebApp initData."""
    try:
        parsed = dict(parse_qsl(init_data, strict_parsing=True))
    except ValueError:
        return None
    if "hash" not in parsed:
        return None
    received_hash = parsed.pop("hash")
    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(parsed.items())
    )
    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
    ).digest()
    calculated = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(calculated, received_hash):
        return None
    if "user" in parsed:
        parsed["user"] = json.loads(parsed["user"])
    return parsed

# ================= ЛОГИКА КЕЙСОВ =================
def roll_case(premium: bool = False):
    table = PREMIUM_LOOT if premium else LOOT_TABLE
    weights = [x[3] for x in table]
    item = random.choices(table, weights=weights, k=1)[0]
    return {"name": item[0], "emoji": item[1], "rarity": item[2]}

# ================= API =================
routes = web.RouteTableDef()

def get_user_id_from_request(request: web.Request) -> int | None:
    init_data = request.headers.get("X-Init-Data", "")
    parsed = verify_init_data(init_data)
    if not parsed or "user" not in parsed:
        return None
    return parsed["user"]["id"]

def json_ok(data: dict) -> web.Response:
    return web.json_response({"ok": True, **data})

def json_err(msg: str, status: int = 400) -> web.Response:
    return web.json_response({"ok": False, "error": msg}, status=status)

@routes.post("/api/state")
async def api_state(request: web.Request):
    user_id = get_user_id_from_request(request)
    if not user_id:
        return json_err("unauthorized", 401)
    body = await request.json() if request.can_read_body else {}
    user = await get_or_create_user(user_id)
    items = await get_items(user_id)
    return json_ok({
        "crystals": user["crystals"],
        "last_daily": user["last_daily"],
        "items": items,
        "is_new": user["is_new"],
        "daily_bonus": DAILY_BONUS,
        "case_price": CASE_PRICE,
        "premium_case_price": PREMIUM_CASE_PRICE,
    })

@routes.post("/api/open_case")
async def api_open_case(request: web.Request):
    user_id = get_user_id_from_request(request)
    if not user_id:
        return json_err("unauthorized", 401)
    body = await request.json()
    premium = bool(body.get("premium", False))
    price = PREMIUM_CASE_PRICE if premium else CASE_PRICE
    user = await get_or_create_user(user_id)
    if user["crystals"] < price:
        return json_err("Недостаточно кристаллов")
    new_balance = await update_crystals(user_id, -price)
    item = roll_case(premium)
    await add_item(user_id, item["name"], item["emoji"], item["rarity"])
    return json_ok({"item": item, "crystals": new_balance})

@routes.post("/api/daily")
async def api_daily(request: web.Request):
    user_id = get_user_id_from_request(request)
    if not user_id:
        return json_err("unauthorized", 401)
    user = await get_or_create_user(user_id)
    now = datetime.utcnow()
    if user["last_daily"]:
        last = datetime.fromisoformat(user["last_daily"])
        if now - last < timedelta(hours=DAILY_COOLDOWN_HOURS):
            left = timedelta(hours=DAILY_COOLDOWN_HOURS) - (now - last)
            return json_err(f"Бонус через {int(left.total_seconds()//60)} мин")
    await set_last_daily(user_id, now.isoformat())
    new_balance = await update_crystals(user_id, DAILY_BONUS)
    return json_ok({"bonus": DAILY_BONUS, "crystals": new_balance})

@routes.post("/api/topup")
async def api_topup(request: web.Request):
    """Возвращает ссылку на оплату через бота."""
    return json_ok({
        "bot_username": (await bot.me()).username,
        "stars": STARS_PRICE,
        "crystals": CRYSTALS_PER_PACK
    })

# ================= AIOGRAM =================
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()

def main_menu(user_id: int, crystals: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🎮 Играть",
            web_app=WebAppInfo(url=WEBAPP_URL)
        )],
        [InlineKeyboardButton(
            text=f"💎 {CRYSTALS_PER_PACK} кристаллов за {STARS_PRICE} ⭐",
            callback_data="buy"
        )],
        [InlineKeyboardButton(
            text=f"💰 Баланс: {crystals} 💎",
            callback_data="balance"
        )],
    ])

@dp.message(CommandStart())
async def cmd_start(message: Message):
    await get_or_create_user(message.from_user.id)
    user = await get_or_create_user(message.from_user.id)
    await message.answer(
        f"👋 Привет, <b>{message.from_user.first_name}</b>!\n\n"
        f"Добро пожаловать в <b>MineDrop Mini</b>!\n"
        f"Баланс: <b>{user['crystals']} 💎</b>",
        reply_markup=main_menu(message.from_user.id, user["crystals"])
    )

@dp.callback_query(F.data == "balance")
async def cb_balance(call: CallbackQuery):
    user = await get_or_create_user(call.from_user.id)
    await call.answer(f"💰 Твой баланс: {user['crystals']} 💎", show_alert=True)

@dp.callback_query(F.data == "buy")
async def cb_buy(call: CallbackQuery):
    await bot.send_invoice(
        chat_id=call.message.chat.id,
        title=f"{CRYSTALS_PER_PACK} 💎 Кристаллов",
        description="Набор кристаллов для MineDrop Mini",
        payload=f"crystals_{CRYSTALS_PER_PACK}",
        currency="XTR",
        prices=[LabeledPrice(label="Кристаллы", amount=STARS_PRICE)],
        provider_token=""
    )
    await call.answer()

@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)

@dp.message(F.successful_payment)
async def on_payment(message: Message):
    new_balance = await update_crystals(message.from_user.id, CRYSTALS_PER_PACK)
    await message.answer(
        f"✅ Оплата прошла!\n"
        f"Ты получил <b>{CRYSTALS_PER_PACK} 💎</b>\n"
        f"Баланс: <b>{new_balance} 💎</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="🎮 Вернуться в игру",
                web_app=WebAppInfo(url=WEBAPP_URL)
            )]
        ])
    )

# ================= ЗАПУСК =================
async def main():
    await init_db()
    app = web.Application()
    app.add_routes(routes)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", API_PORT)
    await site.start()
    print(f"✅ API запущено на порту {API_PORT}")
    print(f"✅ Бот запущен")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())