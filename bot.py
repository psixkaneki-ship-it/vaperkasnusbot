# bot.py — стабильный: flat-бренды для "Снюс", короткие ID (iid/scid/bid), пагинация pg:{page}:{scid}, /web
from __future__ import annotations
import asyncio
import json
import logging
import os
import re
import orders_store as O
from io import BytesIO
from typing import Optional, Callable
from datetime import datetime
from time import monotonic

from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, Router, F
from aiogram.enums import ContentType, ParseMode
from aiogram.filters import Command, StateFilter
from aiogram.filters.command import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, BotCommand,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    BufferedInputFile, WebAppInfo,
)

# Optional: CopyTextButton (aiogram 3.22+)
try:
    from aiogram.types.copy_text_button import CopyTextButton
    HAS_COPYBTN = True
except Exception:
    HAS_COPYBTN = False

# =================== ENV / BASE ===================
load_dotenv()
logging.basicConfig(level=logging.INFO)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("⚠️ В .env нет TELEGRAM_BOT_TOKEN")

ADMIN_IDS: list[int] = []
raw_admins = os.getenv("ADMIN_IDS", "").strip()
if raw_admins:
    for part in raw_admins.split(","):
        part = part.strip()
        if part:
            try:
                ADMIN_IDS.append(int(part))
            except Exception:
                pass
if ADMIN_IDS:
    print(f"✅ ADMIN_IDS загружены: {ADMIN_IDS}")
else:
    print("⚠️ В .env нет ADMIN_IDS — уведомления админов/поддержка будут урезаны")

BOT_USERNAME = os.getenv("BOT_USERNAME", "").strip() or None
WEBAPP_URL = os.getenv("WEBAPP_URL", "http://127.0.0.1:8080").strip()

# ВАЖНО: webapp подцепится сюда и будет получать статусы
ORDER_STATUS_HOOK: Optional[Callable[..., bool]] = None  # сигнатуры см. в webapp.notify_order_update_from_bot

KZT = "₸"
ORDERS_FILE = "orders.json"
ITEMS_PER_PAGE = 5

# =================== ORDERS_STORE WRAPPERS (единая БД с webapp) ===================
def save_order(order: dict) -> None:
    """Сохраняем заказ в ту же базу, что читает webapp."""
    db = O.load_db() or {}
    oid = order.get("order_id")
    if not oid:
        return
    db[oid] = order
    O.save_db(db)

def get_order(order_id: str) -> Optional[dict]:
    return (O.load_db() or {}).get(str(order_id))

def update_order_status(order_id: str, new_status: str) -> bool:
    db = O.load_db() or {}
    if order_id not in db:
        return False
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db[order_id]["status"] = new_status
    db[order_id].setdefault("status_history", []).append({"at": now, "status": new_status})
    O.save_db(db)
    return True

def get_user_orders(user_id: int) -> list[dict]:
    return O.get_user_orders(int(user_id))

def archive_user_orders(user_id: int) -> None:
    O.archive_user_orders(int(user_id))

# =================== CATALOG (пример; замени на свой при желании) ===================
ASSORTMENTS = {
    "Одноразовые вейпы": {
        "WAKA": {
            "soPro DM8000i": [
                {"name": "WAKA DM 8000i Арбузный лёд", "price": 8500, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-sopro-dm-8000-i-arbuz-watermelon-chill-ustroystvo-waka-club.ru_.webp", "desc": "Арбузный профиль с охлаждением, ~8000 затяжек."},
                {"name": "WAKA DM 8000i Черника", "price": 8600, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/21-waka-sopro-dm-8000-i-chernika-malina-granat-ustroystvo-waka-club.ru_.webp", "desc": "Ягодный профиль (черника), ~8000 затяжек."},
                {"name": "WAKA DM 8000i Вишнёвая шипучка", "price": 8800, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/24-waka-sopro-dm-8000-i-vishnyovaya-shipuchka-ustroystvo-waka-club.ru_.webp", "desc": "Вишнёвый профиль с газированным акцентом, ~8000 затяжек."},
                {"name": "WAKA DM 8000i Тройной манго", "price": 8700, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/8-waka-sopro-dm-8000-i-troynoy-mango-triple-mango-ustroystvo-waka-club.ru_.webp", "desc": "Насыщенный манговый профиль, ~8000 затяжек."},
                {"name": "WAKA DM 8000i Клубника", "price": 8600, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/4-waka-sopro-dm-8000-i-klubnika-strawberry-burst-ustroystvo-waka-club.ru_.webp", "desc": "Клубничный профиль, ~8000 затяжек."},
                {"name": "WAKA DM 8000i Свежая мята", "price": 8800, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/2-waka-sopro-dm-8000-i-svezhaya-myata-fresh-mint-ustroystvo-waka-club.ru_.webp", "desc": "Мятный профиль, чистая свежесть, ~8000 затяжек."},
                {"name": "WAKA DM 8000i Виноград яблоко", "price": 8600, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/7-waka-sopro-dm-8000-i-vinograd-yabloko-grape-apple-ustroystvo-waka-club.ru_.webp", "desc": "Смесь винограда и яблока, ~8000 затяжек."},
                {"name": "WAKA DM 8000i Кофе табак", "price": 8900, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/16-waka-dm-8000-i-kofe-tabak-coffee-tobacco-ustroystvo-waka-club.ru_.webp", "desc": "Кофейно-табачный профиль, ~8000 затяжек."}
            ],

            "soPro PA10000": [
                {"name": "WAKA PA 10000 Клубника с киви", "price": 11900, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-strawberry-kiwi-klubnika-kivi-vid-speredi-waka-club.ru_.webp", "desc": "Клубника с киви, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Тройная ягода", "price": 13200, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-triple-berry-troynaya-yagoda-vid-speredi-waka-club.ru_.webp", "desc": "Ягодный микс, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Какао-банан", "price": 12500, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-cacao-banana-crust-kakao-bananovaya-korochka-vid-speredi-waka-club.ru_.webp", "desc": "Какао-банан, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Арбуз мята", "price": 12100, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-malina-arbuz-vid-speredi-waka-club.ru_.webp", "desc": "Арбуз с мятным послевкусием, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Ягодный кальян", "price": 12700, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-berry-shisha-yagodnyy-kalyan-vid-speredi-waka-club.ru_.webp", "desc": "Ягодный кальян, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Лимон и лайм", "price": 12550, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-lemon-lime-bitters-limon-laym-vid-speredi-waka-club.ru_.webp", "desc": "Цитрусовый профиль (лимон и лайм), ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Вишня и гранат", "price": 12650, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-cherry-pomegranate-vishnya-granat-vid-speredi-waka-club.ru_.webp", "desc": "Вишня и гранат, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Фруктовые пластинки", "price": 12490, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-fruktovye-plastinki-vid-speredi-waka-club.ru_.webp", "desc": "Фруктовый микс, ~10 000 затяжек."},
                {"name": "WAKA PA 10000 Ледяной виноград", "price": 12490, "photo": "https://waka-club.ru/wp-content/uploads/2024/05/1-waka-pa-10000-grape-ice-ledyanoy-vinograd-vid-speredi-waka-club.ru_.webp", "desc": "Виноградный профиль с охлаждением, ~10 000 затяжек."}
            ],

            "soPro 20000": [
                {"name": "WAKA SoPro 20000 Энергетик и смородина", "price": 16000, "photo": "https://waka-club.ru/wp-content/uploads/2024/06/1-waka-sopro-20000-energetik-chyornaya-smorodina-ustroystvo-waka-club.ru_.webp", "desc": "Яркий тоник + ягоды, ~20 000 затяжек."},
                {"name": "WAKA SoPro 20000 Клубника и малина", "price": 15900, "photo": "https://waka-club.ru/wp-content/uploads/2024/06/1-waka-sopro-20000-klubnika-malina-ustroystvo-waka-club.ru_.webp", "desc": "Двойная ягода клубника + малина, ~20 000 затяжек."},
                {"name": "WAKA SoPro 20000 Черника малина с ментолом", "price": 16100, "photo": "https://waka-club.ru/wp-content/uploads/2024/06/1-waka-sopro-20000-chernika-malina-mentol-ustroystvo-waka-club.ru_-1.webp", "desc": "Сладкие ягоды с холодком,  ~20 000 затяжек."},
                {"name": "WAKA SoPro 20000 Вишня", "price": 16100, "photo": "https://waka-club.ru/wp-content/uploads/2024/06/1-waka-sopro-20000-vishnya-ustroystvo-waka-club.ru_.webp", "desc": "Вишня с кислым привкусом,  ~20 000 затяжек."}
            ],

            "JUPITER": [
                {"name": "WAKA JUPITER 30000 Кислый мармелад", "price": 19900, "photo": "https://waka-club.ru/wp-content/uploads/2025/03/40-waka-30000-jupiter-so-vkusom-kislyy-marmelad-ustroystvo-vid-speredi-waka-club.ru_.webp", "desc": "Кислый маррмелад, ~30 000 затяжек."},
                {"name": "WAKA JUPITER 30000 Яблоко груша", "price": 19800, "photo": "https://waka-club.ru/wp-content/uploads/2025/03/30-waka-30000-jupiter-so-vkusom-yabloko-grusha-ustroystvo-vid-speredi-waka-club.ru_.webp", "desc": "Микс яблоко-груша, ~30 000 затяжек."}
            ]
        },

        "ELFBAR": {
            "BC5000": [
                {"name": "ELFBAR BC5000 Арбузный лёд", "price": 6500, "photo": "https://apkua.com/imgs/board/88/509388-1.jpg", "desc": "Арбуз с холодком, ~5000 затяжек."},
                {"name": "ELFBAR BC5000 Синяя малина", "price": 6700, "photo": "https://smoky.in.ua/wp-content/uploads/2022/10/elfbar-bc5000ultra-blue-razz-ice-1000x1000-1.jpeg", "desc": "Яркая синяя малина."},
                {"name": "ELFBAR BC5000 Персик манго арбуз", "price": 6900, "photo": "https://basket-05.wbbasket.ru/vol888/part88899/88899608/images/big/1.webp", "desc": "Трио сочных фруктов."},
                {"name": "ELFBAR BC5000 Клубника банан", "price": 6600, "photo": "https://vapebar.pk/wp-content/uploads/2024/05/Strawberry-Banana-By-ELFBAR-BC5000-Disposable-Pod.jpg", "desc": "Сладкий вкус клубники с бананом."},
                {"name": "ELFBAR BC5000 Ягодный лёд", "price": 6700, "photo": "https://100sliv.com.ua/wp-content/uploads/2022/12/elf-bar-bc5000-ultra-blue-razz-ice-5-650mah-rechargeable-49627632812356.png", "desc": "Ягодный микс с холодком."},
                {"name": "ELFBAR BC5000 Ultra Малина Арбуз", "price": 6800, "photo": "https://100sliv.com.ua/wp-content/uploads/2022/12/Odnorazka-Elf-Bar-Raspberry-Watermelon-Malina-Arbuz-BC5000-ULTRA.jpg", "desc": "Фруктовый дуо арбуз малина."},
                {"name": "ELFBAR BC5000 Кола лёд", "price": 6600, "photo": "https://smoke.com.ua/image/cache/catalog/image/cache/catalog/image/02-product_img/01-elfbar/348-564x564.webp", "desc": "Классический напиток с холодком."}
            ],
            "BC10000": [
                {"name": "ELFBAR BC10000 Клубничный лёд", "price": 9000, "photo": "https://smoke-system.com/wp-content/uploads/2023/11/elfbar_new_bc-10000_0009_elf-bar-bc-10000-puffs-strawberry-ice-polunicya-lid.jpg", "desc": "Клубника с холодком, ~10 000 затяжек."},
                {"name": "ELFBAR BC10000 Виноград лед", "price": 9200, "photo": "https://smokervapes.com/content/images/40/500x500l50nn0/elf-bar-bc-10000-puffs-grape-ice-vynohrad-lid-14236899724930.jpg", "desc": "Насыщенный виноград с холодком, ~10 000 затяжек."},
                {"name": "ELFBAR BC10000 Киви клубника", "price": 9500, "photo": "https://uestore.in.ua/image/cache/catalog/products/Elf-Bar-BC10000-50mg5-10000-Puffs-5-900x900.jpg", "desc": "Сладкое киви и клубника, ~10 000 затяжек."},
                {"name": "ELFBAR BC10000 Лимон лайм", "price": 9800, "photo": "https://smoke.com.ua/image/cache/catalog/image/cache/catalog/image/02-product_img/01-elfbar/420-564x564.webp", "desc": "Цитрусовый дуо лимон и лайм, ~10 000 затяжек."},
                {"name": "ELFBAR BC10000 Арбуз вишня", "price": 9400, "photo": "https://smoke.com.ua/image/cache/catalog/image/cache/catalog/image/02-product_img/01-elfbar/429-564x564.webp", "desc": "Арбуз и вишня, ~10 000 затяжек."},
                {"name": "ELFBAR BC10000 Черника гамми", "price": 9600, "photo": "https://smoke.com.ua/image/cache/catalog/image/cache/catalog/image/02-product_img/01-elfbar/426-564x564.webp", "desc": "Черника с мармеладками мишки, ~10 000 затяжек."}
            ]
        }
    },

    # СНЮС — оставил без изменений
    "Снюс": {
        "Siberia": [
            {"name": "Siberia -80° Белая сухая", "price": 5200, "photo": "https://nico-kz1.com/wp-content/uploads/2023/08/2-7fd8f0.png", "desc": "Сверхкрепкая классика."},
            {"name": "Siberia Красная", "price": 5400, "photo": "https://snus.co.za/wp-content/uploads/2021/06/RED-DRY-WHITE.jpg", "desc": "Крепкий вкус с мятным послевкусием."},
            {"name": "Siberia Синий", "price": 5500, "photo": "https://snus.top/wp-content/uploads/2021/02/siberia-blu-slim-1.jpg", "desc": "Средняя крепость."},
        ],
        "Pablo": [
            {"name": "Pablo Ледяной шторм", "price": 5200, "photo": "https://snus.top/wp-content/uploads/2021/04/pablo-x-ice-cold-snus.jpg.pagespeed.ce.khowpMUI_b.jpg", "desc": "Очень крепкий, мега-холод."},
            {"name": "Pablo жвачка", "price": 5300, "photo": "https://snus.top/wp-content/uploads/2023/04/Pablo-Exclusive-Bubble-Gum.jpg.pagespeed.ce.Sl47amlvHg.jpg", "desc": "Жвачка сладкая."},
            {"name": "Pablo ICE Манго", "price": 5100, "photo": "https://snus.top/wp-content/uploads/2023/04/Pablo-Exclusive-Mango-Ice.jpg.pagespeed.ce.dsShdT8cbK.jpg", "desc": "Манго с холодком."},
            {"name": "Pablo ICE Банана", "price": 5100, "photo": "https://snus.top/wp-content/uploads/2023/04/Pablo-Exclusive-Banana-Ice.jpg.pagespeed.ce.Cm5nMNbmSC.jpg", "desc": "Банан с холодком."}
        ],

    }
}


# Синхронный дамп для webapp (как у тебя)
try:
    with open("catalog.json", "w", encoding="utf-8") as f:
        json.dump({"assortments": ASSORTMENTS, "currency": KZT}, f, ensure_ascii=False, indent=2)
except Exception:
    pass


# ====== FLAT-BRAND support ======
FLAT_SUBCAT = "__ALL__"
BRAND_IS_FLAT: set[tuple[str, str]] = set()

def is_brand_flat(category: str, brand: str) -> bool:
    return isinstance(ASSORTMENTS.get(category, {}).get(brand), list)

# =================== ID REGISTRY (короткие ID для brand/subcat/item) ===================
from itertools import count

def _b36(n: int) -> str:
    """base36 для компактных ID"""
    a = "0123456789abcdefghijklmnopqrstuvwxyz"
    if n == 0:
        return "0"
    s = []
    while n:
        n, r = divmod(n, 36)
        s.append(a[r])
    return "".join(reversed(s))

_c = count(1)

# категории/бренды/линейки
_CAT_ID_BY_NAME: dict[str, str] = {}
_BRAND_ID_BY_NAME: dict[tuple[str, str], str] = {}
_SUBCAT_ID_BY_NAME: dict[tuple[str, str, str], str] = {}

# обратные маппинги
_CATEGORY_BY_ID: dict[str, str] = {}
_BRAND_BY_ID: dict[str, tuple[str, str]] = {}
_SUBCAT_BY_ID: dict[str, tuple[str, str, str]] = {}

# товары
_ITEM_ID_BY_NAME: dict[str, str] = {}
_ITEM_BY_ID: dict[str, str] = {}  # iid -> item_name

def _ensure_id_for_category(category: str) -> str:
    cid = _CAT_ID_BY_NAME.get(category)
    if cid:
        return cid
    cid = f"c{_b36(next(_c))}"
    _CAT_ID_BY_NAME[category] = cid
    _CATEGORY_BY_ID[cid] = category
    return cid

def _ensure_id_for_brand(category: str, brand: str) -> str:
    key = (category, brand)
    bid = _BRAND_ID_BY_NAME.get(key)
    if bid:
        return bid
    bid = f"b{_b36(next(_c))}"
    _BRAND_ID_BY_NAME[key] = bid
    _BRAND_BY_ID[bid] = key
    return bid

def _ensure_id_for_subcat(category: str, brand: str, subcat: str) -> str:
    key = (category, brand, subcat)
    sid = _SUBCAT_ID_BY_NAME.get(key)
    if sid:
        return sid
    sid = f"s{_b36(next(_c))}"
    _SUBCAT_ID_BY_NAME[key] = sid
    _SUBCAT_BY_ID[sid] = key
    return sid

def _ensure_id_for_item(name: str) -> str:
    iid = _ITEM_ID_BY_NAME.get(name)
    if iid:
        return iid
    iid = f"i{_b36(next(_c))}"
    _ITEM_ID_BY_NAME[name] = iid
    _ITEM_BY_ID[iid] = name
    return iid

def _name_from_token(token: str) -> str:
    """iid -> name; если пришло name, вернём как есть (обратная совместимость)."""
    return _ITEM_BY_ID.get(token, token)

# Первичное наполнение реестра (поддержка flat-брендов)
for cat_name, brands in ASSORTMENTS.items():
    _ensure_id_for_category(cat_name)
    for brand_name, sub_or_items in brands.items():
        _ensure_id_for_brand(cat_name, brand_name)
        if isinstance(sub_or_items, list):
            BRAND_IS_FLAT.add((cat_name, brand_name))
            _ensure_id_for_subcat(cat_name, brand_name, FLAT_SUBCAT)
            for it in sub_or_items:
                _ensure_id_for_item(it["name"])
        else:
            for subcat_name, items in sub_or_items.items():
                _ensure_id_for_subcat(cat_name, brand_name, subcat_name)
                for it in items:
                    _ensure_id_for_item(it["name"])

# =================== FSM ===================
class Flow(StatesGroup):
    MENU = State()
    CATEGORY = State()
    BRAND = State()
    SUBCAT = State()
    ITEMS = State()
    CART = State()
    CITY = State()
    CITY_OTHER = State()
    ADDRESS = State()
    PHONE = State()
    CONFIRM = State()
    PAYWAIT = State()
    STATUS_WAIT = State()
    SUPPORT_WAIT = State()



# =================== CART / CATALOG HELPERS ===================
def _iter_all_items():
    """Итерируем все товары каталога: (category, brand, subcat, item_dict)."""
    for cat_name, brands in ASSORTMENTS.items():
        for brand_name, block in brands.items():
            if isinstance(block, list):
                for it in block:
                    yield cat_name, brand_name, FLAT_SUBCAT, it
            else:
                for subcat_name, items in block.items():
                    for it in items:
                        yield cat_name, brand_name, subcat_name, it

def find_item(name: str) -> Optional[dict]:
    for _, _, _, it in _iter_all_items():
        if it.get("name") == name:
            return it
    return None

def item_category_by_name(name: str) -> Optional[str]:
    for cat_name, _, _, it in _iter_all_items():
        if it.get("name") == name:
            return cat_name
    return None

def get_items(category: str, brand: str, subcat: str | None) -> list[dict]:
    block = ASSORTMENTS[category][brand]
    if isinstance(block, list):
        return block
    if not subcat:
        return []
    return block[subcat]

def generate_order_id() -> str:
    return "ORD-" + datetime.now().strftime("%y%m%d-%H%M%S")

def ensure_cart(data: dict) -> dict:
    cart = data.get("cart")
    if not isinstance(cart, dict):
        cart = {}
        data["cart"] = cart
    return cart

def is_disposable_item(name: str) -> bool:
    cat = (item_category_by_name(name) or "").lower()
    return "однораз" in cat

def is_snus_item(name: str) -> bool:
    cat = (item_category_by_name(name) or "").lower()
    return "снюс" in cat

def count_by_type(cart: dict) -> tuple[int, int]:
    snus_qty = 0
    disp_qty = 0
    for name, q in cart.items():
        if q <= 0:
            continue
        if is_snus_item(name):
            snus_qty += q
        if is_disposable_item(name):
            disp_qty += q
    return snus_qty, disp_qty

def snus_rule_ok(cart: dict) -> tuple[bool, str]:
    snus_qty, disp_qty = count_by_type(cart)
    if snus_qty == 0:
        return True, ""
    if snus_qty >= 2:
        return True, ""
    if snus_qty == 1 and disp_qty >= 1:
        return True, ""
    return False, "❗ Снюс продаётся от 2 шт, либо 1 шт вместе с одноразкой."

EXPRESS_CANON = {"алматы", "астана", "шымкент"}
EXPRESS_ALIASES = {"нур султан": "астана", "нурсултан": "астана", "нур-султан": "астана"}

def norm_city(s: Optional[str]) -> str:
    if not s:
        return ""
    c = s.strip().lower().replace("ё", "е")
    c = " ".join(c.replace("-", " ").split())
    return c

def is_express_city(city: Optional[str]) -> bool:
    c = norm_city(city)
    if c in EXPRESS_ALIASES:
        c = EXPRESS_ALIASES[c]
    return c in EXPRESS_CANON

def city_min_rule_ok(cart: dict, city: Optional[str]) -> tuple[bool, str]:
    if not city or is_express_city(city):
        return True, ""
    snus_qty, disp_qty = count_by_type(cart)
    total = sum(q for q in cart.values() if q > 0)
    if total == 1 and disp_qty == 1 and snus_qty == 0:
        return False, ("🚚 Для доставки за пределы Алматы/Астаны/Шымкента: "
                       "одноразовые вейпы — от 2 шт или 1 одноразка вместе со снюсом.")
    return True, ""

def notify_city_phrase(city: str) -> str:
    return "сегодня. Курьер позвонит." if is_express_city(city) else "в течение недели. Курьер позвонит."

def cart_summary(cart: dict):
    lines = []
    total_qty = 0
    total_sum = 0
    for name, qty in cart.items():
        if qty <= 0:
            continue
        it = find_item(name)
        if not it:
            continue
        price = it["price"]
        total_qty += qty
        total_sum += price * qty
        lines.append(f"• {name} × {qty} = {price * qty}{KZT}")
    if not lines:
        lines = ["Корзина пустая."]
    return lines, total_qty, total_sum

def cart_text(cart: dict) -> str:
    lines, _, total_sum = cart_summary(cart)
    return "\n".join(lines) + (f"\n\nИтого: {total_sum}{KZT}" if total_sum else "")

# =================== UI HELPERS ===================
async def safe_replace_message(msg: Message, text: str, kb: Optional[InlineKeyboardMarkup] = None):
    try:
        await msg.edit_text(text, reply_markup=kb)
        return
    except Exception:
        pass
    try:
        await msg.edit_caption(caption=text, reply_markup=kb)
        return
    except Exception:
        pass
    new_msg = await msg.answer(text, reply_markup=kb)
    try:
        await msg.delete()
    except Exception:
        pass
    return new_msg

async def notify_admins(bot: Bot, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None):
    for cid in ADMIN_IDS:
        try:
            await bot.send_message(cid, text, reply_markup=reply_markup)
        except Exception as e:
            logging.warning(f"notify_admin {cid} failed: {e}")

# =================== MEDIA → DOCUMENT (для чеков) ===================
async def _send_as_document(bot: Bot, chat_id: int, m: Message, filename_fallback: str = "receipt.jpg"):
    if m.document:
        await bot.send_document(chat_id, m.document.file_id)
        return
    if m.photo:
        file_id = m.photo[-1].file_id
    elif m.animation:
        file_id = m.animation.file_id
    elif m.video:
        file_id = m.video.file_id
    elif m.voice:
        file_id = m.voice.file_id
    elif m.audio:
        file_id = m.audio.file_id
    else:
        await bot.send_message(chat_id, "⚠️ Квитанция без файла.")
        return

    fobj = await bot.get_file(file_id)
    buf = BytesIO()
    await bot.download(fobj, buf)
    buf.seek(0)

    fname = filename_fallback
    if m.document and m.document.file_name:
        fname = m.document.file_name
    elif m.photo:
        fname = "receipt.jpg"
    elif m.video:
        fname = "receipt.mp4"
    elif m.animation:
        fname = "receipt.gif"
    elif m.voice:
        fname = "receipt.ogg"
    elif m.audio:
        fname = m.audio.file_name or "receipt.mp3"

    await bot.send_document(chat_id, BufferedInputFile(buf.read(), fname))

# =================== KEYBOARDS ===================
def kb_main(uid: int | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for cat in ASSORTMENTS.keys():
        rows.append([InlineKeyboardButton(text=cat, callback_data=f"cat:{cat}")])

    web_url = WEBAPP_URL
    if uid:
        sep = "&" if "?" in web_url else "?"
        web_url = f"{web_url}{sep}tg={uid}"
    rows.append([InlineKeyboardButton(text="🌐 Открыть магазин (WebApp)", web_app=WebAppInfo(url=web_url))])
    rows.append([InlineKeyboardButton(text="🆘 Поддержка", callback_data="support:open")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_brands(category: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for b in ASSORTMENTS.get(category, {}).keys():
        bid = _ensure_id_for_brand(category, b)
        rows.append([InlineKeyboardButton(text=b, callback_data=f"brand:{bid}")])
    rows.append([InlineKeyboardButton(text="⬅️ К категориям", callback_data="back:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_subcats(category: str, brand: str) -> InlineKeyboardMarkup:
    if is_brand_flat(category, brand):
        sid = _ensure_id_for_subcat(category, brand, FLAT_SUBCAT)
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📦 Показать все товары", callback_data=f"sub:{sid}")],
            [InlineKeyboardButton(text="⬅️ К брендам", callback_data="back:brands")],
        ])
    rows: list[list[InlineKeyboardButton]] = []
    subcats = ASSORTMENTS.get(category, {}).get(brand, {})
    for s in subcats.keys():
        sid = _ensure_id_for_subcat(category, brand, s)
        rows.append([InlineKeyboardButton(text=s, callback_data=f"sub:{sid}")])
    rows.append([InlineKeyboardButton(text="⬅️ К брендам", callback_data="back:brands")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_items_paged(category: str, brand: str, subcat: str, cart: dict, page: int = 0) -> InlineKeyboardMarkup:
    items = get_items(category, brand, subcat)
    total_pages = max(1, (len(items) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start, end = page * ITEMS_PER_PAGE, (page + 1) * ITEMS_PER_PAGE

    scid = _ensure_id_for_subcat(category, brand, subcat)
    rows: list[list[InlineKeyboardButton]] = []

    for it in items[start:end]:
        name, price = it["name"], it["price"]
        iid = _ensure_id_for_item(name)
        qty = cart.get(name, 0)
        rows.append([InlineKeyboardButton(text=f"{name} — {price}{KZT}", callback_data=f"add:{iid}")])
        rows.append([
            InlineKeyboardButton(text="➕", callback_data=f"add:{iid}"),
            InlineKeyboardButton(text=str(qty), callback_data=f"noop:q:{iid}"),
            InlineKeyboardButton(text="➖", callback_data=f"rem:{iid}"),
            InlineKeyboardButton(text="ℹ️", callback_data=f"info:{iid}"),
        ])

    # пагинация: pg:{page}:{scid}
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"pg:{page-1}:{scid}"))
    nav.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data=f"noop:pg:{page}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="➡️ Далее", callback_data=f"pg:{page+1}:{scid}"))
    rows.append(nav)

    rows.append([InlineKeyboardButton(text="🛒 Корзина", callback_data="cart:open")])
    if is_brand_flat(category, brand):
        rows.append([InlineKeyboardButton(text="⬅️ К брендам", callback_data="back:brands")])
    else:
        rows.append([InlineKeyboardButton(text="⬅️ К подкатегориям", callback_data="back:subcats")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_item_card(name: str, qty: int) -> InlineKeyboardMarkup:
    iid = _ensure_id_for_item(name)
    rows: list[list[InlineKeyboardButton]] = []
    rows.append([InlineKeyboardButton(text="💳 Купить", callback_data=f"buy:{iid}")])
    if qty <= 0:
        rows.append([InlineKeyboardButton(text="➕ Добавить в корзину", callback_data=f"addc:{iid}")])
    else:
        rows.append([
            InlineKeyboardButton(text="➕", callback_data=f"addc:{iid}"),
            InlineKeyboardButton(text=str(qty), callback_data=f"noop:qty:{iid}"),
            InlineKeyboardButton(text="➖", callback_data=f"remc:{iid}"),
        ])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back:items")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_item_card_need_more(name: str, qty: int) -> InlineKeyboardMarkup:
    iid = _ensure_id_for_item(name)
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="➕", callback_data=f"addc:{iid}"),
            InlineKeyboardButton(text=str(qty), callback_data=f"noop:qty:{iid}"),
            InlineKeyboardButton(text="➖", callback_data=f"remc:{iid}"),
        ],
        [InlineKeyboardButton(text="🛒 Перейти в корзину", callback_data="cart:open")],
        [InlineKeyboardButton(text="⬅️ Продолжить покупки", callback_data="back:items")],
    ])

def kb_item_card_confirm(name: str, qty: int) -> InlineKeyboardMarkup:
    iid = _ensure_id_for_item(name)
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="➕", callback_data=f"addc:{iid}"),
            InlineKeyboardButton(text=str(qty), callback_data=f"noop:qty:{iid}"),
            InlineKeyboardButton(text="➖", callback_data=f"remc:{iid}"),
        ],
        [InlineKeyboardButton(text="💳 Оформить сейчас", callback_data=f"go:city:{iid}")],
        [InlineKeyboardButton(text="🛒 Перейти в корзину", callback_data="cart:open")],
        [InlineKeyboardButton(text="⬅️ Продолжить покупки", callback_data="back:items")],
    ])

def kb_cart(cart: Optional[dict] = None) -> InlineKeyboardMarkup:
    cart = cart or {}
    has_items = any(qty > 0 for qty in cart.values())
    rows = []
    if has_items:
        rows.append([InlineKeyboardButton(text="✅ Купить", callback_data="cart:buy")])
    else:
        rows.append([InlineKeyboardButton(text="❌ Корзина пуста", callback_data="noop:empty")])
    rows.append([InlineKeyboardButton(text="🗑️ Обнулить корзину", callback_data="cart:clear")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back:items")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_admin_status(order_id: str) -> InlineKeyboardMarkup:
    labels = [
        ("Оплачено", "paid"),
        ("Упаковывается", "packing"),
        ("Скоро передадут курьеру", "to_courier"),
        ("У курьера", "with_courier"),
        ("Доставлено", "delivered"),
        ("Отменён", "cancelled"),
    ]
    rows = [[InlineKeyboardButton(text=t, callback_data=f"admst:{order_id}:{code}")] for t, code in labels]
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_support_alert(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Понятно", callback_data=f"warn:{code}")]])

# =================== ANTI-SPAM ===================
_last_click: dict[int, float] = {}
DEBOUNCE_SEC = 0.5
def _is_spam_click(uid: int) -> bool:
    now = monotonic()
    prev = _last_click.get(uid, 0.0)
    _last_click[uid] = now
    return (now - prev) < DEBOUNCE_SEC

def _is_command(txt: str) -> bool:
    return isinstance(txt, str) and txt.startswith("/")

# =================== START & /web ===================
r = Router()
r_contact = Router(name="contact")
r_admin = Router(name="admin")

@r.message(Command("start"))
async def start(m: Message, state: FSMContext):
    try:
        data = await state.get_data()
        mid = data.pop("card_msg_id", None)
        data.pop("await_city_other", None)
        await state.set_data(data)
        if mid:
            await m.bot.delete_message(chat_id=m.chat.id, message_id=mid)
    except Exception:
        pass

    await state.clear()
    await m.answer(
        "Здравствуйте! Это магазин. 🇰🇿 Доставка только по Казахстану.\nВыберите категорию:",
        reply_markup=kb_main(m.from_user.id)
    )
    await state.set_state(Flow.MENU)

@r.message(Command("web"))
async def cmd_web(message: Message):
    """Открыть веб-витрину через WebApp (прокидываем tg uid в URL)"""
    if not WEBAPP_URL:
        await message.answer("⚠️ WEBAPP_URL не задан в .env")
        return
    url = WEBAPP_URL
    uid = message.from_user.id if message.from_user else None
    if uid:
        url += ("&" if "?" in url else "?") + f"tg={uid}"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="🛍️ Открыть витрину", web_app=WebAppInfo(url=url))
        ]]
    )
    await message.answer("🛒 <b>ТАБАЧКА HUB</b>\n\nНажми, чтобы открыть магазин:", reply_markup=kb, parse_mode="HTML")

# =================== NAVIGATION ===================
async def _remember_card(state: FSMContext, sent_msg: Message) -> None:
    data = await state.get_data()
    data["card_msg_id"] = sent_msg.message_id
    await state.set_data(data)

async def _delete_card(bot: Bot, state: FSMContext, chat_id: int) -> None:
    data = await state.get_data()
    mid = data.pop("card_msg_id", None)
    await state.set_data(data)
    if mid:
        try:
            await bot.delete_message(chat_id, mid)
        except Exception:
            pass

@r.callback_query(F.data.startswith("cat:"))
async def choose_cat(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    category = cq.data.split(":", 1)[1]
    await state.update_data(category=category)
    await safe_replace_message(cq.message, f"Категория: {category}\nВыберите бренд:", kb_brands(category))
    await state.set_state(Flow.CATEGORY)
    await cq.answer()

@r.callback_query(F.data == "back:menu")
async def back_menu(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    await safe_replace_message(cq.message, "Выберите категорию:", kb_main(cq.from_user.id))
    await state.set_state(Flow.MENU)
    await cq.answer()

@r.callback_query(F.data.startswith("brand:"))
async def choose_brand(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    bid = cq.data.split(":", 1)[1]
    cat_brand = _BRAND_BY_ID.get(bid)
    if not cat_brand:
        await cq.answer("Бренд не найден", show_alert=True); return
    category, brand = cat_brand
    await state.update_data(category=category, brand=brand)

    if is_brand_flat(category, brand):
        data = await state.get_data()
        data["subcat"] = FLAT_SUBCAT
        data["page"] = 0
        cart = ensure_cart(data)
        await state.set_data(data)
        await safe_replace_message(cq.message, f"{category} → {brand}", kb_items_paged(category, brand, FLAT_SUBCAT, cart, 0))
        await state.set_state(Flow.ITEMS)
    else:
        await safe_replace_message(cq.message, f"{category} → {brand}\nВыберите линию:", kb_subcats(category, brand))
        await state.set_state(Flow.BRAND)
    await cq.answer()

@r.callback_query(F.data == "back:brands")
async def back_brands(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    data = await state.get_data()
    await safe_replace_message(cq.message, f"Категория: {data.get('category')}\nВыберите бренд:", kb_brands(data.get("category")))
    await state.set_state(Flow.CATEGORY)
    await cq.answer()

@r.callback_query(F.data.startswith("sub:"))
async def choose_sub(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    sid = cq.data.split(":", 1)[1]
    meta = _SUBCAT_BY_ID.get(sid)
    if not meta:
        await cq.answer("Линия не найдена", show_alert=True); return
    category, brand, subcat = meta
    data = await state.get_data()
    data["category"] = category
    data["brand"] = brand
    data["subcat"] = subcat
    data["page"] = 0
    cart = ensure_cart(data)
    await state.set_data(data)
    await safe_replace_message(cq.message, f"{category} → {brand}" + ("" if subcat == FLAT_SUBCAT else f" → {subcat}"),
                               kb_items_paged(category, brand, subcat, cart, 0))
    await state.set_state(Flow.ITEMS)
    await cq.answer()

@r.callback_query(F.data.startswith("pg:"))
async def page_items(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    _, p, scid = cq.data.split(":", 2)
    page = int(p)
    meta = _SUBCAT_BY_ID.get(scid)
    if not meta:
        await cq.answer("Страница не найдена", show_alert=True); return
    category, brand, subcat = meta
    data = await state.get_data()
    data["category"] = category
    data["brand"] = brand
    data["subcat"] = subcat
    data["page"] = page
    cart = ensure_cart(data)
    await state.set_data(data)
    await safe_replace_message(cq.message, f"{category} → {brand}" + ("" if subcat == FLAT_SUBCAT else f" → {subcat}"),
                               kb_items_paged(category, brand, subcat, cart, page))
    await state.set_state(Flow.ITEMS)
    await cq.answer()

@r.callback_query(F.data == "back:subcats")
async def back_subcats(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    data = await state.get_data()
    await safe_replace_message(cq.message, f"{data.get('category')} → {data.get('brand')}\nВыберите линию:",
                               kb_subcats(data.get("category"), data.get("brand")))
    await state.set_state(Flow.BRAND)
    await cq.answer()

@r.callback_query(F.data == "back:items")
async def back_items(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    data = await state.get_data()
    category = data.get("category")
    brand = data.get("brand")
    subcat = data.get("subcat")
    page = int(data.get("page", 0))
    cart = ensure_cart(data)
    if not (category and brand and subcat):
        await safe_replace_message(cq.message, "Выберите категорию:", kb_main(cq.from_user.id))
        await state.set_state(Flow.MENU)
    else:
        await safe_replace_message(cq.message, f"{category} → {brand}" + ("" if subcat == FLAT_SUBCAT else f" → {subcat}"),
                                   kb_items_paged(category, brand, subcat, cart, page))
        await state.set_state(Flow.ITEMS)
    await cq.answer()

@r.callback_query(F.data.startswith("noop"))
async def noop_cb(cq: CallbackQuery):
    await cq.answer(cache_time=2)

# =================== LIST HANDLERS (+ / − / ℹ️) ===================
@r.callback_query(F.data.startswith("add:"))
async def add_item(cq: CallbackQuery, state: FSMContext):
    if _is_spam_click(cq.from_user.id):
        await cq.answer("⏳", cache_time=1); return
    token = cq.data.split(":", 1)[1]
    name = _name_from_token(token)
    data = await state.get_data()
    cart = ensure_cart(data)
    cart[name] = cart.get(name, 0) + 1
    await state.set_data(data)
    try:
        category = data["category"]; brand = data["brand"]; subcat = data["subcat"]; page = int(data.get("page", 0))
        await cq.message.edit_reply_markup(reply_markup=kb_items_paged(category, brand, subcat, cart, page))
    except Exception as e:
        logging.warning(f"add_item redraw failed: {e}")
    await cq.answer("Добавлено в корзину")

@r.callback_query(F.data.startswith("rem:"))
async def rem_item(cq: CallbackQuery, state: FSMContext):
    if _is_spam_click(cq.from_user.id):
        await cq.answer("⏳", cache_time=1); return
    token = cq.data.split(":", 1)[1]
    name = _name_from_token(token)
    data = await state.get_data()
    cart = ensure_cart(data)
    if cart.get(name, 0) > 0:
        cart[name] -= 1
        if cart[name] <= 0:
            cart.pop(name, None)
    await state.set_data(data)
    try:
        category = data["category"]; brand = data["brand"]; subcat = data["subcat"]; page = int(data.get("page", 0))
        await cq.message.edit_reply_markup(reply_markup=kb_items_paged(category, brand, subcat, cart, page))
    except Exception as e:
        logging.warning(f"rem_item redraw failed: {e}")
    await cq.answer("Обновлено")

@r.callback_query((F.data.startswith("info:")) & (F.data != "info:close"))
async def item_info(cq: CallbackQuery, state: FSMContext):
    token = cq.data.split(":", 1)[1]
    name = _name_from_token(token)
    it = find_item(name)
    if not it:
        await cq.answer("Товар не найден", show_alert=True); return

    data = await state.get_data()
    data["last_list_ctx"] = {
        "category": data.get("category"),
        "brand": data.get("brand"),
        "subcat": data.get("subcat"),
        "page": int(data.get("page", 0)),
    }
    cart = ensure_cart(data)
    await state.set_data(data)

    await _delete_card(cq.bot, state, cq.message.chat.id)
    qty = cart.get(name, 0)
    caption = (f"{it['name']}\n{it.get('desc','')}\nЦена: {it['price']}{KZT}").strip()
    kb = kb_item_card(name, qty)

    sent = None
    try:
        url = it.get("photo")
        if isinstance(url, str) and url.lower().startswith("http"):
            sent = await cq.message.answer_photo(photo=url, caption=caption, reply_markup=kb)
    except Exception:
        sent = None
    if not sent:
        sent = await cq.message.answer(caption, reply_markup=kb)

    await _remember_card(state, sent)
    try:
        await cq.message.delete()
    except Exception:
        pass
    await cq.answer()

# =================== CARD HANDLERS (+ / − / BUY) ===================
async def _edit_card(cq: CallbackQuery, name: str, qty: int):
    it = find_item(name)
    if not it:
        return
    cap = (f"{it['name']}\n{it.get('desc','')}\nЦена: {it['price']}{KZT}" + (f"\n\n✅ В корзине: {qty}" if qty > 0 else "")).strip()
    kb = kb_item_card(name, qty)
    try:
        await cq.message.edit_caption(caption=cap, reply_markup=kb); return
    except Exception: pass
    try:
        await cq.message.edit_text(cap, reply_markup=kb); return
    except Exception: pass
    await cq.message.answer(cap, reply_markup=kb)
    try:
        await cq.message.delete()
    except Exception:
        pass

async def _edit_card_need_more(cq: CallbackQuery, name: str, qty: int):
    it = find_item(name)
    if not it:
        return
    cap = (f"{it['name']}\n{it.get('desc','')}\nЦена: {it['price']}{KZT}\n\n✅ В корзине: {qty}\n"
           "⚠️ Чтобы оформить, добавьте ещё 1 снюс или одну одноразку.").strip()
    kb = kb_item_card_need_more(name, qty)
    try:
        await cq.message.edit_caption(caption=cap, reply_markup=kb); return
    except Exception: pass
    try:
        await cq.message.edit_text(cap, reply_markup=kb); return
    except Exception: pass
    await cq.message.answer(cap, reply_markup=kb)
    try:
        await cq.message.delete()
    except Exception:
        pass

async def _edit_card_confirm(cq: CallbackQuery, name: str, qty: int):
    it = find_item(name)
    if not it:
        return
    cap = (f"{it['name']}\n{it.get('desc','')}\nЦена: {it['price']}{KZT}\n\n✅ В корзине: {qty}\n\nЧто дальше сделать?").strip()
    kb = kb_item_card_confirm(name, qty)
    try:
        await cq.message.edit_caption(caption=cap, reply_markup=kb); return
    except Exception: pass
    try:
        await cq.message.edit_text(cap, reply_markup=kb); return
    except Exception: pass
    await cq.message.answer(cap, reply_markup=kb)
    try:
        await cq.message.delete()
    except Exception:
        pass

@r.callback_query(F.data.startswith("addc:"))
async def add_from_card(cq: CallbackQuery, state: FSMContext):
    if _is_spam_click(cq.from_user.id):
        await cq.answer("⏳", cache_time=1); return
    token = cq.data.split(":", 1)[1]
    name = _name_from_token(token)
    data = await state.get_data()
    cart = ensure_cart(data)
    cart[name] = cart.get(name, 0) + 1
    await state.set_data(data)
    cm = data.get("confirm_mode")
    if cm and cm.get("name") == name:
        ok_snus, _ = snus_rule_ok(cart)
        if ok_snus: await _edit_card_confirm(cq, name, cart[name])
        else:       await _edit_card_need_more(cq, name, cart[name])
    else:
        await _edit_card(cq, name, cart[name])
    await cq.answer("Добавлено")

@r.callback_query(F.data.startswith("remc:"))
async def rem_from_card(cq: CallbackQuery, state: FSMContext):
    if _is_spam_click(cq.from_user.id):
        await cq.answer("⏳", cache_time=1); return
    token = cq.data.split(":", 1)[1]
    name = _name_from_token(token)
    data = await state.get_data()
    cart = ensure_cart(data)
    if cart.get(name, 0) > 0:
        cart[name] -= 1
        if cart[name] <= 0:
            cart.pop(name, None)
    await state.set_data(data)
    qty = cart.get(name, 0)
    cm = data.get("confirm_mode")
    if cm and cm.get("name") == name:
        ok_snus, _ = snus_rule_ok(cart)
        if ok_snus: await _edit_card_confirm(cq, name, qty)
        else:       await _edit_card_need_more(cq, name, qty)
    else:
        await _edit_card(cq, name, qty)
    await cq.answer("Обновлено")

@r.callback_query(F.data.startswith("buy:"))
async def buy_from_card(cq: CallbackQuery, state: FSMContext):
    if _is_spam_click(cq.from_user.id):
        await cq.answer("⏳", cache_time=1); return
    token = cq.data.split(":", 1)[1]
    name = _name_from_token(token)
    it = find_item(name)
    if not it:
        await cq.answer("❌ Товар не найден", show_alert=True); return
    data = await state.get_data()
    cart = ensure_cart(data)
    if cart.get(name, 0) <= 0:
        cart[name] = 1
    data["confirm_mode"] = {"name": name}
    await state.set_data(data)
    ok_snus, warn_snus = snus_rule_ok(cart)
    if not ok_snus:
        await cq.answer(warn_snus, show_alert=True)
        await _edit_card_need_more(cq, name, cart.get(name, 0))
        return
    await cq.answer("Вы можете добавить ещё товары или сразу оформить заказ.", show_alert=True)
    await _edit_card_confirm(cq, name, cart.get(name, 0))

@r.callback_query(F.data.startswith("go:city:"))
async def go_city_from_confirm(cq: CallbackQuery, state: FSMContext):
    await _delete_card(cq.bot, state, cq.message.chat.id)
    await safe_replace_message(cq.message, "Выберите свой город (🇰🇿 доставка только по Казахстану):", kb_cities())
    await state.set_state(Flow.CITY)
    await cq.answer()

# =================== CART / BUY FLOW ===================
def kb_cities() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Алматы", callback_data="city:Алматы"),
         InlineKeyboardButton(text="Астана", callback_data="city:Астана"),
         InlineKeyboardButton(text="Шымкент", callback_data="city:Шымкент")],
        [InlineKeyboardButton(text="Другой город (🇰🇿)", callback_data="city:other")],
        [InlineKeyboardButton(text="⬅️ Назад в корзину", callback_data="back:cart")],
    ])

@r.callback_query(F.data == "cart:open")
async def cart_open(cq: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    data.pop("confirm_mode", None)
    await state.set_data(data)
    cart = ensure_cart(data)
    text = cart_text(cart)
    ok1, warn1 = snus_rule_ok(cart)
    ok2, warn2 = city_min_rule_ok(cart, data.get("city"))
    warns = "\n".join([w for w in (warn1, warn2) if w])
    if warns:
        text = f"{text}\n\n{warns}"
    await safe_replace_message(cq.message, text, kb_cart(cart))
    await state.set_state(Flow.CART)
    await cq.answer()

@r.callback_query(F.data == "back:cart")
async def back_cart(cq: CallbackQuery, state: FSMContext):
    await cart_open(cq, state)

@r.callback_query(F.data == "cart:clear")
async def cart_clear(cq: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    data["cart"] = {}
    await state.set_data(data)
    await cart_open(cq, state)

@r.callback_query(F.data == "cart:buy")
async def cart_buy(cq: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cart = ensure_cart(data)
    if not cart or all(qty <= 0 for qty in cart.values()):
        await cq.answer("❌ Корзина пуста!", show_alert=True)
        await state.set_state(Flow.CART); return
    ok_snus, warn_snus = snus_rule_ok(cart)
    if not ok_snus:
        t = cart_text(cart) + (f"\n\n{warn_snus}" if warn_snus else "")
        await safe_replace_message(cq.message, t, kb_cart(cart))
        await cq.answer(warn_snus or "Проверьте корзину", show_alert=True)
        await state.set_state(Flow.CART); return
    await safe_replace_message(cq.message, "Выберите свой город (🇰🇿 доставка только по Казахстану):", kb_cities())
    await state.set_state(Flow.CITY)
    await cq.answer()

@r.callback_query(F.data.startswith("city:"))
async def choose_city(cq: CallbackQuery, state: FSMContext):
    _, city = cq.data.split(":", 1)
    data = await state.get_data()
    cart = ensure_cart(data)
    if city == "other":
        data["await_city_other"] = True
        await state.set_data(data)
        snus_qty, disp_qty = count_by_type(cart)
        total = sum(q for q in cart.values() if q > 0)
        if total == 1 and disp_qty == 1 and snus_qty == 0:
            await cq.answer(
                "Для доставки в другие города: одноразки — от 2 шт или 1 одноразка вместе со снюсом.",
                show_alert=True
            )
            data.pop("city", None)
            data["await_city_other"] = False
            await state.set_data(data)
            await safe_replace_message(cq.message, "Выберите категорию:", kb_main(cq.from_user.id))
            await state.set_state(Flow.MENU)
            return
        await safe_replace_message(cq.message, "Введите название города (🇰🇿):")
        await state.set_state(Flow.CITY_OTHER)
        await cq.answer()
        return

    data["city"] = city
    await state.set_data(data)
    ok_snus, warn_snus = snus_rule_ok(cart)
    ok_city, warn_city = city_min_rule_ok(cart, city)
    if not (ok_snus and ok_city):
        text = cart_text(cart); warns = "\n".join([w for w in (warn_snus, warn_city) if w])
        if warns: text = f"{text}\n\n{warns}"
        await safe_replace_message(cq.message, text, kb_cart(cart))
        await cq.answer(warns or "Проверьте корзину", show_alert=True)
        await state.set_state(Flow.CART); return

    await safe_replace_message(cq.message, f"Город: {city}\nСпасибо! Теперь напишите адрес:")
    await state.set_state(Flow.ADDRESS)
    await cq.answer()

@r.message(StateFilter(Flow.CITY_OTHER), F.text)
async def city_other_text(m: Message, state: FSMContext):
    city = (m.text or "").strip()
    data = await state.get_data()
    cart = ensure_cart(data)
    ok_snus, warn_snus = snus_rule_ok(cart)
    ok_city, warn_city = city_min_rule_ok(cart, city)
    if not (ok_snus and ok_city):
        text = cart_text(cart); warns = "\n".join([w for w in (warn_snus, warn_city) if w])
        await m.answer("⚠️ " + (warns or "Проверьте корзину"))
        await m.answer(text, reply_markup=kb_cart(cart))
        data["await_city_other"] = False
        await state.set_data(data)
        await state.set_state(Flow.CART); return
    data["city"] = city; data["await_city_other"] = False
    await state.set_data(data)
    await m.answer(f"Город: {city}\nСпасибо! Теперь напишите адрес:")
    await state.set_state(Flow.ADDRESS)

@r.message(StateFilter(Flow.ADDRESS), F.text)
async def address_text(m: Message, state: FSMContext):
    if _is_command(m.text):
        await state.clear(); return await start(m, state)
    addr = (m.text or "").strip()
    if len(addr) < 3:
        await m.answer("Адрес слишком короткий. Укажите улицу/дом/кв:"); return
    data = await state.get_data(); data["address"] = addr; await state.set_data(data)
    kb_phone = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить телефон", request_contact=True)]],
        resize_keyboard=True, one_time_keyboard=True
    )
    await m.answer("Укажите номер телефона (или нажмите кнопку, чтобы отправить контакт):", reply_markup=kb_phone)
    await state.set_state(Flow.PHONE)

@r.message(StateFilter(Flow.PHONE), (F.contact | (F.content_type == ContentType.CONTACT)))
async def phone_from_contact(m: Message, state: FSMContext):
    phone = ""
    if m.contact:
        phone = (m.contact.phone_number or "").strip()
        if m.contact.user_id and m.contact.user_id != m.from_user.id:
            try:
                await m.answer("ℹ️ Принял контакт из списка. Если это не ваш номер — введите свой вручную.")
            except Exception:
                pass
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return await m.answer("⚠️ Не смог прочитать номер из контакта. Введите вручную.")
    data = await state.get_data()
    data["phone"] = ("+" if phone.startswith("+") else "") + digits
    await state.set_data(data)
    await m.answer("✅ Телефон сохранён.", reply_markup=None)
    await show_confirm(m, state)

@r.message(StateFilter(Flow.PHONE), F.text)
async def phone_from_text(m: Message, state: FSMContext):
    if isinstance(m.text, str) and m.text.startswith("/"):
        await state.clear(); return await start(m, state)
    raw = (m.text or "").strip()
    digits = re.sub(r"\D", "", raw)
    phone = ("+" if raw.startswith("+") else "") + digits
    if len(digits) < 6:
        return await m.answer("⚠️ Похоже, номер некорректный. Отправьте контакт кнопкой или введите номер вручную.")
    data = await state.get_data(); data["phone"] = phone; await state.set_data(data)
    await m.answer("✅ Телефон сохранён.", reply_markup=None)
    await show_confirm(m, state)

@r.message(F.contact)
async def any_contact_fallback(m: Message, state: FSMContext):
    cur = await state.get_state()
    if cur == Flow.PHONE.state:
        return await phone_from_contact(m, state)
    await m.answer("ℹ️ Контакт получен, но сейчас номер не требуется. Нажмите /start для нового заказа.")

async def show_confirm(m: Message, state: FSMContext):
    data = await state.get_data()
    data.pop("confirm_mode", None)
    await state.set_data(data)
    cart = ensure_cart(data)
    lines, _, total_sum = cart_summary(cart)
    text = (
        "Проверьте данные заказа:\n\n"
        f"Город: {data.get('city','—')}\n"
        f"Адрес: {data.get('address','—')}\n"
        f"Телефон: {data.get('phone','—')}\n\n" +
        ("\n".join(lines) if lines else "—") +
        f"\n\nИтого к оплате: {total_sum}{KZT}\n"
        "⚠️ Доставка только по Казахстану."
    )
    await m.answer(text, reply_markup=kb_confirm())
    await state.set_state(Flow.CONFIRM)

def kb_confirm() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтверждаю заказ", callback_data="confirm:ok")],
        [InlineKeyboardButton(text="✏️ Изменить адрес", callback_data="confirm:edit_address")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="confirm:cancel")],
    ])

@r.callback_query(StateFilter(Flow.CONFIRM), F.data == "confirm:edit_address")
async def confirm_edit(cq: CallbackQuery, state: FSMContext):
    try:
        await cq.message.edit_text("Введите новый адрес сообщением:")
    except Exception:
        await cq.message.answer("Введите новый адрес сообщением:")
    await state.set_state(Flow.ADDRESS)
    await cq.answer()

@r.callback_query(StateFilter(Flow.CONFIRM), F.data == "confirm:cancel")
async def confirm_cancel(cq: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    data.pop("confirm_mode", None)
    await state.set_data(data)
    await safe_replace_message(cq.message, "Заказ отменён.", kb_main(cq.from_user.id))
    await cq.answer()
    await state.clear()

# ⚠️ Регэксп ослаблен: допускает необязательный хвост -NN (как в webapp)
ORDER_RE = re.compile(r"\bORD[-–][0-9]{6}-[0-9]{6}(?:-[0-9]{2})?\b")

async def _mark_paid_and_notify(m: Message, order_id: str):
    db = O.load_db() or {}
    if order_id in db:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db[order_id]["status"] = "paid"
        db[order_id].setdefault("status_history", []).append({"at": now, "status": "paid"})
        O.save_db(db)
        # 🔔 сообщаем webapp/SSE о смене статуса
        try:
            if ORDER_STATUS_HOOK:
                # вариант A (user_id, order_id, status)
                awaitable = ORDER_STATUS_HOOK(m.from_user.id, order_id, "paid")
                # если хук синхронный — просто вызовется; если вернёт корутину — не await'им
        except Exception as e:
            logging.warning(f"ORDER_STATUS_HOOK paid failed: {e}")

    buyer = f"@{m.from_user.username}" if m.from_user.username else f"id:{m.from_user.id}"
    head = f"🧾 Квитанция об оплате (бот)\nЗаказ: {order_id}\nПользователь: {buyer}"
    kb = kb_admin_status(order_id)
    for cid in ADMIN_IDS:
        try:
            await m.bot.send_message(cid, head, reply_markup=kb)
            await _send_as_document(m.bot, cid, m, filename_fallback=f"receipt_{order_id}.jpg")
        except Exception as e:
            logging.warning(f"admin notify {cid} failed: {e}")
    return True

@r.callback_query(StateFilter(Flow.CONFIRM), F.data == "confirm:ok")
async def confirm_ok(cq: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    data.pop("confirm_mode", None)
    await state.set_data(data)

    cart = ensure_cart(data)
    city = data.get("city", "")
    address = (data.get("address") or "").strip()
    phone = (data.get("phone") or "").strip()

    ok_snus, warn_snus = snus_rule_ok(cart)
    ok_city, warn_city = city_min_rule_ok(cart, city)
    if not (ok_snus and ok_city):
        t = cart_text(cart); warns = "\n".join([w for w in (warn_snus, warn_city) if w])
        if warns: t = f"{t}\n\n{warns}"
        await safe_replace_message(cq.message, t, kb_cart(cart))
        await state.set_state(Flow.CART)
        await cq.answer(warns or "Проверьте корзину", show_alert=True)
        return

    if not address or not phone:
        await cq.answer("Нужны адрес и телефон.", show_alert=True); return

    lines, total_qty, total_sum = cart_summary(cart)
    order_id = generate_order_id()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    order = {
        "order_id": order_id,
        "created_at": now,
        "user_id": cq.from_user.id,           # важно для синхры с вебом
        "sid": None,                           # если заказ из бота, sid нет
        "city": city,
        "address": address,
        "phone": phone,
        "items": {k: v for k, v in cart.items() if v > 0},
        "total_qty": total_qty,
        "total_sum": total_sum,
        "status": "awaiting_payment",
        "status_history": [{"at": now, "status": "awaiting_payment"}],
        "archived_for": [],
        "archived_for_sids": [],
    }
    save_order(order)
    data["pending_order"] = order
    await state.set_data(data)

    # 🔔 сообщаем webapp/SSE о создании заказа/статусе awaiting_payment
    try:
        if ORDER_STATUS_HOOK:
            ORDER_STATUS_HOOK(cq.from_user.id, order_id, "awaiting_payment")
    except Exception as e:
        logging.warning(f"ORDER_STATUS_HOOK create failed: {e}")

    buyer = f"@{cq.from_user.username}" if (cq.from_user and cq.from_user.username) else str(cq.from_user.id)
    admin_text = "\n".join([
        "🆕 Новый заказ",
        f"Номер: {order_id}",
        f"Покупатель: {buyer}",
        f"Телефон: {phone}",
        f"Город: {city}",
        f"Адрес: {address}",
        *lines,
        f"Итого: {total_sum}{KZT}",
        "",
        "Статус: awaiting_payment",
    ])
    for cid in ADMIN_IDS:
        try:
            await cq.bot.send_message(cid, admin_text, reply_markup=kb_admin_status(order_id))
        except Exception as e:
            logging.warning(f"notify_admin {cid} failed: {e}")

    note = "Сегодня" if is_express_city(city) else "в течение недели"
    card_number_plain = "4400430304442251"  # замени на свою карту

    pay_text = (
        "💳 <b>Оплата заказа</b>\n\n"
        f"<b>Номер заказа:</b> <code>{order_id}</code>\n"
        f"<b>Сумма к оплате:</b> <b>{total_sum}{KZT}</b>\n\n"
        "📍 <b>Реквизиты для перевода</b>\n"
        "Номер карты:\n"
        f"<pre>{card_number_plain}</pre>\n"
        "Код для платежа:\n"
        f"<pre>{order_id}</pre>\n\n"
        "📤 Отправьте сюда чек/квитанцию.\n"
        f"После подтверждения: доставка {note}."
    )

    if HAS_COPYBTN:
        kb_copy_inline = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 Скопировать реквизиты", copy_text=CopyTextButton(text=card_number_plain))],
            [InlineKeyboardButton(text="💬 Скопировать код", copy_text=CopyTextButton(text=order_id))],
            [InlineKeyboardButton(text="❌ Отменить заказ", callback_data="pay:cancel")],
        ])
    else:
        kb_copy_inline = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отменить заказ", callback_data="pay:cancel")],
        ])

    await cq.message.answer(pay_text, parse_mode="HTML", reply_markup=kb_copy_inline)
    await state.set_state(Flow.PAYWAIT)
    await cq.answer()

@r.callback_query(StateFilter(Flow.PAYWAIT), F.data == "pay:cancel")
async def pay_cancel(cq: CallbackQuery, state: FSMContext):
    await safe_replace_message(cq.message, "Заказ отменён.", kb_main(cq.from_user.id))
    await state.clear()
    await cq.answer()

@r.message(StateFilter(Flow.PAYWAIT), F.photo | F.document | F.video | F.voice | F.audio | F.animation | F.text)
async def pay_received(m: Message, state: FSMContext):
    if _is_command(getattr(m, "text", "") or ""):
        await state.clear(); return await start(m, state)
    data = await state.get_data()
    order = data.get("pending_order")
    if not order:
        await m.answer("Не найден активный заказ. Нажмите /start.")
        await state.clear(); return
    ok = await _mark_paid_and_notify(m, order["order_id"])
    if ok:
        city = order.get("city", "—"); address = order.get("address", "—")
        delivery = f"🚚 Доставка: {notify_city_phrase(city)}"
        await m.answer(
            "✅ Оплата принята!\n\n"
            f"Номер заказа: {order['order_id']}\n"
            f"Город: {city}\nАдрес: {address}\n{delivery}\n\n"
            "Спасибо за заказ! Для нового заказа нажмите /start."
        )
    await state.clear()

@r.message(F.photo | F.document)
async def receipt_anytime(m: Message, state: FSMContext):
    cur = await state.get_state()
    if cur == Flow.PAYWAIT.state:
        return
    order_id = None
    if m.reply_to_message:
        base = (m.reply_to_message.text or "") + "\n" + (m.reply_to_message.caption or "")
        m1 = ORDER_RE.search(base.replace("—", "-"))
        if m1:
            order_id = m1.group(0)
    if not order_id:
        base = (m.caption or "") + "\n" + (m.text or "")
        m1 = ORDER_RE.search((base or "").replace("—", "-"))
        if m1:
            order_id = m1.group(0)
    if not order_id:
        return
    ok = await _mark_paid_and_notify(m, order_id)
    if ok:
        await m.reply(f"✅ Квитанция по {order_id} принята, спасибо!")

# =================== ADMIN STATUS ===================
@r.callback_query(F.data.startswith("admst:"))
async def admin_set_status(cq: CallbackQuery, bot: Bot):
    if cq.message.chat and cq.message.chat.id not in ADMIN_IDS:
        await cq.answer("Недоступно.", show_alert=True); return
    _, order_id, new_status = cq.data.split(":", 2)
    if not update_order_status(order_id, new_status):
        await cq.answer("Заказ не найден.", show_alert=True); return
    order = get_order(order_id)
    try:
        await cq.message.edit_reply_markup(reply_markup=kb_admin_status(order_id))
    except Exception:
        pass
    uid = order.get("user_id") if order else None
    if uid:
        try:
            await bot.send_message(uid, f"🔔 Статус заказа {order_id} обновлён: {new_status}")
        except Exception:
            pass
    # 🔔 уведомим webapp/SSE
    try:
        if ORDER_STATUS_HOOK and uid:
            ORDER_STATUS_HOOK(uid, order_id, new_status)
    except Exception as e:
        logging.warning(f"ORDER_STATUS_HOOK error: {e}")
    await cq.answer("Обновлено.")

# =================== SUPPORT (/support + /reply) ===================
SUPPORT_RX = re.compile(r"^/support(?:@\w+)?$", re.I)

@r.callback_query(F.data == "support:open")
async def support_open(cq: CallbackQuery, state: FSMContext):
    await cq.message.answer(
        "✍️ Опишите проблему/вопрос одним сообщением — ответ придёт сюда.\n"
        "Чтобы вернуться в меню — /start"
    )
    await state.set_state(Flow.SUPPORT_WAIT)
    await cq.answer()

@r.message(Command("support"))
async def support_cmd_entity(m: Message, state: FSMContext):
    await m.answer(
        "✍️ Опишите проблему/вопрос одним сообщением — ответ придёт сюда.\n"
        "Чтобы вернуться в меню — /start"
    )
    await state.set_state(Flow.SUPPORT_WAIT)

@r.message(F.text.regexp(SUPPORT_RX))
async def support_cmd_text(m: Message, state: FSMContext):
    await support_cmd_entity(m, state)

@r.message(
    StateFilter(Flow.SUPPORT_WAIT),
    (F.text & ~F.text.startswith("/")) | F.photo | F.document | F.video |
    F.voice | F.audio | F.animation | F.sticker | F.contact | F.location
)
async def support_collect(m: Message, state: FSMContext):
    user_id = m.from_user.id
    user_ref = (m.from_user.username and f"@{m.from_user.username}") or m.from_user.full_name or str(user_id)
    header = (
        "🆘 <b>Новый запрос в поддержку</b>\n"
        f"👤 {user_ref}\n"
        f"🆔 ID: <code>{user_id}</code>\n\n"
        f"Скопируйте команду для ответа:\n"
        f"<code>/reply {user_id} &lt;текст&gt;</code>"
    )
    for cid in ADMIN_IDS:
        try:
            head = await m.bot.send_message(cid, header, parse_mode="HTML")
            await m.bot.copy_message(chat_id=cid, from_chat_id=m.chat.id, message_id=m.message_id, reply_to_message_id=head.message_id)
        except Exception as e:
            logging.warning(f"support->admin {cid} failed: {e}")
    await m.answer("✅ Спасибо! Мы получили ваше сообщение. Ответ придёт сюда.")
    await state.clear()

RE_CMD = re.compile(r"^\s*/reply(?:@\w+)?\s*(.*)$", re.S)
RX_NUM = re.compile(r"^\s*(\d+)\s+([\s\S]+)$")
RX_SID = re.compile(r"^\s*(?:WEB#)?(?:SID-)?([A-Za-z0-9_\-:.]+)\s+([\s\S]+)$", re.I)

def _reply_parse_tail(tail: str):
    if not tail:
        return None, None, None
    m = RX_NUM.match(tail)
    if m:
        try:
            return "tg", int(m.group(1)), m.group(2).strip()
        except Exception:
            return None, None, None
    m = RX_SID.match(tail)
    if m:
        raw = m.group(1).strip()
        txt = m.group(2).strip()
        if not raw or not txt:
            return None, None, None
        sid = raw if raw.startswith("SID-") else f"SID-{raw}"
        return "web", sid, txt
    return None, None, None

def _reply_push_web(sid: str, text: str) -> bool:
    try:
        import webapp
        if hasattr(webapp, "notify_support_to_web"):
            webapp.notify_support_to_web(sid, text)
            return True
    except Exception as e:
        logging.warning(f"notify_support_to_web failed: {e}")
    return False

async def _reply_core(bot: Bot, where: Message, raw: str):
    m = RE_CMD.match(raw or "")
    if not m:
        return False
    kind, target, text = _reply_parse_tail(m.group(1))
    if not kind or not text:
        await where.answer(
            "Формат:\n"
            "<code>/reply USER_ID текст</code>\n"
            "или\n"
            "<code>/reply WEB#SID-… текст</code>",
            parse_mode="HTML"
        ); return True
    try:
        if kind == "tg":
            await bot.send_message(int(target), f"🤝 Поддержка:\n{text}")
            await where.answer(f"✅ Отправлено пользователю <code>{target}</code>", parse_mode="HTML"); return True
        if kind == "web":
            ok = _reply_push_web(str(target), text)
            if ok:
                await where.answer(f"✅ Отправлено в веб-чат <code>{target}</code>", parse_mode="HTML")
            else:
                await where.answer("❌ Не удалось отправить в веб-чат (webapp недоступен).")
            return True
    except Exception as e:
        await where.answer(f"❌ Не удалось доставить: {e}")
    return True

@r.message(Command("reply"))
async def reply_anywhere_cmd(m: Message, command: CommandObject, bot: Bot):
    tail = (command.args or "").strip()
    if not tail:
        return await m.answer(
            "Формат:\n"
            "<code>/reply USER_ID текст</code>\n"
            "или\n"
            "<code>/reply WEB#SID-… текст</code>",
            parse_mode="HTML"
        )
    await _reply_core(bot, m, f"/reply {tail}")

@r.message(F.text.startswith("/reply"))
async def reply_anywhere_text(m: Message, bot: Bot):
    await _reply_core(bot, m, m.text)

@r.message(F.caption.startswith("/reply"))
async def reply_anywhere_caption(m: Message, bot: Bot):
    await _reply_core(bot, m, m.caption)

@r_admin.message(F.text.startswith("/reply"))
async def reply_admin_text(m: Message, bot: Bot):
    await _reply_core(bot, m, m.text)

@r_admin.message(F.caption.startswith("/reply"))
async def reply_admin_caption(m: Message, bot: Bot):
    await _reply_core(bot, m, m.caption)

@r_admin.channel_post(F.text.startswith("/reply"))
async def reply_admin_channel_text(m: Message, bot: Bot):
    await _reply_core(bot, m, m.text)

@r_admin.channel_post(F.caption.startswith("/reply"))
async def reply_admin_channel_caption(m: Message, bot: Bot):
    await _reply_core(bot, m, m.caption)

# =================== /status & /orders ===================
@r.message(Command("status"))
async def status_cmd(m: Message, state: FSMContext):
    await m.answer("Введите номер заказа (например, ORD-250101-123456):")
    await state.set_state(Flow.STATUS_WAIT)

@r.message(StateFilter(Flow.STATUS_WAIT), F.text)
async def status_lookup(m: Message, state: FSMContext):
    if isinstance(m.text, str) and m.text.startswith("/"):
        await state.clear(); return await start(m, state)
    oid = (m.text or "").strip()
    order = get_order(oid)
    if not order:
        await m.answer("❌ Заказ не найден. Проверьте номер и попробуйте снова."); return
    hist = order.get("status_history", [])
    hist_text = "\n".join([f"  • {h['at']}: {h['status']}" for h in hist]) if hist else "  • —"
    await m.answer(
        "📦 Статус заказа:\n"
        f"Номер: {oid}\n"
        f"Статус: {order.get('status','new')}\n"
        f"Сумма: {order.get('total_sum',0)}{KZT}\n"
        f"История:\n{hist_text}"
    )
    await state.clear()

def _order_items_lines(order: dict, limit: int | None = 5) -> tuple[list[str], bool]:
    items = order.get("items", {}) or {}
    pairs = [(name, qty) for name, qty in items.items() if isinstance(qty, int) and qty > 0]
    pairs.sort(key=lambda kv: kv[0].lower())
    lines = [f"• {name} x{qty}" for name, qty in pairs]
    if limit is not None and len(lines) > limit:
        return lines[:limit], True
    return lines, False

def _order_text_short(order: dict) -> tuple[str, bool]:
    oid = order.get("order_id", "—"); at = order.get("created_at", "—")
    item_lines, has_more = _order_items_lines(order, limit=5)
    body = "\n".join(item_lines) if item_lines else "—"
    text = (f"Номер заказа: {oid}\nВремя: {at}\nТовары:\n{body}")
    return text, has_more

def _order_text_full(order: dict) -> str:
    oid = order.get("order_id", "—"); at = order.get("created_at", "—")
    item_lines, _ = _order_items_lines(order, limit=None)
    body = "\n".join(item_lines) if item_lines else "—"
    return f"Номер заказа: {oid}\nВремя: {at}\nТовары:\n{body}"

def kb_order_short(order_id: str, has_more: bool) -> InlineKeyboardMarkup | None:
    if not has_more:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📄 Полный список", callback_data=f"ord:full:{order_id}")]
    ])

def kb_order_full(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩️ Свернуть", callback_data=f"ord:less:{order_id}")]
    ])

@r.callback_query(F.data.startswith("ord:full:"))
async def cb_order_full(cq: CallbackQuery):
    _, _, oid = cq.data.split(":", 2)
    order = get_order(oid)
    if not order:
        await cq.answer("Заказ не найден.", show_alert=True); return
    text = _order_text_full(order)
    try:
        await cq.message.edit_text(text, reply_markup=kb_order_full(oid))
    except Exception:
        await cq.message.answer(text, reply_markup=kb_order_full(oid))
    await cq.answer()

@r.callback_query(F.data.startswith("ord:less:"))
async def cb_order_less(cq: CallbackQuery):
    _, _, oid = cq.data.split(":", 2)
    order = get_order(oid)
    if not order:
        await cq.answer("Заказ не найден.", show_alert=True); return
    text, has_more = _order_text_short(order)
    kb = kb_order_short(oid, has_more)
    try:
        await cq.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cq.message.answer(text, reply_markup=kb)
    await cq.answer()

@r.message(Command("orders"))
async def orders_cmd(m: Message):
    orders = get_user_orders(m.from_user.id)
    if not orders:
        await m.answer("🗂 У вас пока нет заказов."); return
    try:
        orders.sort(key=lambda o: o.get("created_at", o.get("order_id", "")), reverse=True)
    except Exception:
        pass
    for o in orders:
        text, has_more = _order_text_short(o)
        kb = kb_order_short(o.get("order_id", ""), has_more)
        await m.answer(text, reply_markup=kb)

@r.message(Command("orders_clear"))
async def orders_clear_cmd(m: Message):
    archive_user_orders(m.from_user.id)
    await m.answer("🧹 История ваших заказов скрыта.\nЗаказы не удалены — их статус по номеру доступен через /status.")

# =================== FALLBACKS & WARN ===================
@r.message(StateFilter(None), F.content_type == ContentType.TEXT, ~F.text.startswith("/"))
async def fallback(m: Message):
    await m.answer("Нажмите /start, чтобы открыть меню магазина.")

@r.message(F.content_type == ContentType.TEXT, ~F.text.startswith("/"))
async def city_other_text_backup(m: Message, state: FSMContext):
    data = await state.get_data()
    if not data.get("await_city_other"):
        return
    try:
        await state.set_state(Flow.CITY_OTHER)
    except Exception:
        pass
    await city_other_text(m, state)

@r.callback_query(F.data.startswith("warn:"))
async def warn_alert(cq: CallbackQuery):
    code = cq.data.split(":", 1)[1]
    if code == "city":
        msg = "🚚 Для доставки за пределы Алматы/Астаны/Шымкента одноразовые вейпы продаются от 2 шт."
    elif code == "snus":
        msg = "❗ Снюс продаётся от 2 шт, либо 1 шт вместе с одноразкой."
    else:
        msg = "⚠️ Проверьте состав корзины."
    await cq.answer(msg, show_alert=True)
    try:
        await cq.message.delete()
    except Exception:
        pass

# =================== WEBAPP WIRING (optional) ===================
# === Вставить в bot.py ===
def wire_webapp(bot: Bot):
    """
    Привязывает контекст телеграм-бота к Flask-веб-приложению.
    Передаёт объект bot, текущий event-loop и список админов.
    Также автоматически подключает ORDER_STATUS_HOOK из webapp
    для живой синхронизации заказов (SSE).
    """
    try:
        import webapp
    except Exception as e:
        logging.warning(f"[wire_webapp] ❌ Не удалось импортировать webapp: {e}")
        return

    # Привязка бота и loop в webapp
    try:
        if hasattr(webapp, "set_bot"):
            loop = asyncio.get_event_loop()
            webapp.set_bot(
                bot=bot,
                loop=loop,
                admins=ADMIN_IDS,
            )
            logging.info("[wire_webapp] ✅ webapp.set_bot выполнен успешно")
    except Exception as e:
        logging.warning(f"[wire_webapp] ⚠️ Ошибка в set_bot: {e}")

    # Привязка хука синхронизации статусов заказов
    try:
        if hasattr(webapp, "notify_order_update_from_bot"):
            global ORDER_STATUS_HOOK
            ORDER_STATUS_HOOK = webapp.notify_order_update_from_bot
            logging.info("[wire_webapp] 🔗 ORDER_STATUS_HOOK привязан к webapp.notify_order_update_from_bot")
    except Exception as e:
        logging.warning(f"[wire_webapp] ⚠️ Ошибка при установке ORDER_STATUS_HOOK: {e}")

    # Проверка корректности привязки
    if not callable(globals().get("ORDER_STATUS_HOOK", None)):
        logging.warning("[wire_webapp] ⚠️ ORDER_STATUS_HOOK не установлен (notify_order_update_from_bot не найден)")
    else:
        logging.info("[wire_webapp] ✅ ORDER_STATUS_HOOK активен и готов к использованию")


# =================== RUN (локальный запуск: python bot.py) ===================
async def main():
    bot = Bot(token=TOKEN, parse_mode=ParseMode.HTML)
    dp = Dispatcher()

    # порядок: админ → контакт → user
    dp.include_router(r_admin)
    dp.include_router(r_contact)
    dp.include_router(r)

    await bot.set_my_commands([
        BotCommand(command="start", description="Начать"),
        BotCommand(command="web", description="Открыть витрину"),
        BotCommand(command="status", description="Статус заказа"),
        BotCommand(command="orders", description="Мои заказы"),
        BotCommand(command="orders_clear", description="Очистить историю"),
        BotCommand(command="support", description="Поддержка"),
    ])

    await bot.delete_webhook(drop_pending_updates=True)

    # связка с webapp (если в том же процессе)
    wire_webapp(bot)

    print("✅ Бот запущен")
    await dp.start_polling(
        bot,
        allowed_updates=[
            "message", "callback_query", "channel_post",
            "edited_message", "edited_channel_post"
        ],
    )

if __name__ == "__main__":
    asyncio.run(main())
