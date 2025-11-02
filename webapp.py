# webapp.py — STABLE (brands w/o lines + price sorting) + sync via orders_store
# + FIX: корректная авторизация Telegram Web (в т.ч. web.telegram.org) и авто-бинд TG UID
from __future__ import annotations
import os, time, json, asyncio, threading, random, secrets
from datetime import datetime
from typing import Dict, Any, Optional, Tuple, List
from flask import Flask, request, jsonify, session, send_from_directory, Response, abort
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

# ========= BOT CONTEXT =========
import bot as tgbot  # константы/клавы/хуки
# ЕДИНЫЙ ИСТОЧНИК ЗАКАЗОВ — через модуль orders_store
import orders_store as O

KZT: str = getattr(tgbot, "KZT", "₸")
ORDERS_FILE: str = os.getenv("ORDERS_FILE", getattr(tgbot, "ORDERS_FILE", "orders.json"))
SUPPORT_FILE: str = os.getenv("SUPPORT_FILE", "support.json")

TG_BOT: Optional[Any] = None
ASYNC_LOOP: Optional[asyncio.AbstractEventLoop] = None
ADMIN_IDS: List[int] = list(getattr(tgbot, "ADMIN_IDS", []))

# user_id -> {sid1, sid2, ...}
USER_SIDS: dict[int, set[str]] = {}
# sid -> {uid1, uid2, ...}
SID_TO_UIDS: dict[str, set[int]] = {}

# ========= THREAD-SAFE IO =========
_orders_lock = threading.Lock()
_support_lock = threading.Lock()

def _safe_read_json(path: str) -> Any:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

# ========= Telegram Web detection / binding =========
def _ua() -> str:
    return (request.headers.get("User-Agent") or "").lower()

def _referer() -> str:
    return (request.headers.get("Referer") or "").lower()

def _is_likely_telegram_web() -> bool:
    ua = _ua()
    ref = _referer()
    # распространённые варианты в Telegram Web / TWA
    markers = (
        "telegramweb", "telegram web", "telegrambot", "twa", "webapp", "tgwebapp",
        "tg-android", "tg-ios", "telegram-android", "telegramios"
    )
    if any(m in ua for m in markers):
        return True
    if "web.telegram.org" in ref:
        return True
    # Заголовки, которые прокидывают некоторые обёртки
    if request.headers.get("X-Telegram-User-Id") or request.headers.get("X-Telegram-WebApp-User-Id"):
        return True
    if request.headers.get("X-Telegram-Init-Data") or request.headers.get("X-Telegram-Init-Data-Unsafe"):
        return True
    return False

def _extract_tg_uid_from_headers() -> Optional[int]:
    """
    Пытаемся вытащить Telegram user_id из заголовков, если фронт не меняем.
    """
    # Прямые заголовки
    for key in ("X-Telegram-User-Id", "X-Telegram-WebApp-User-Id"):
        val = request.headers.get(key)
        if val:
            try:
                return int(str(val).strip())
            except Exception:
                pass

    # Неофициальный, но встречающийся: JSON initData в небезопасном виде
    # Ожидаем структуру вида {"user":{"id":12345, ...}, ...}
    for key in ("X-Telegram-Init-Data-Unsafe", "X-Telegram-Init-Data"):
        raw = request.headers.get(key)
        if raw:
            # это может быть URL-encoded строка initData или JSON (в разных обвязках)
            # попробуем JSON сначала:
            try:
                js = json.loads(raw)
                user = js.get("user") if isinstance(js, dict) else None
                if isinstance(user, dict) and "id" in user:
                    return int(user["id"])
            except Exception:
                pass
            # если не JSON — некоторые проксирующие фронты кладут сюда просто id
            try:
                return int(str(raw).strip())
            except Exception:
                pass

    # Ничего не нашли
    return None

# --- Универсальный SID-геттер + автобинд TG UID ---
def _get_sid_from_request() -> Optional[str]:
    sid = request.cookies.get("sid")
    if sid:
        return sid
    sid = request.headers.get("X-SID") or request.args.get("sid")
    if sid:
        return sid
    if request.method in ("POST", "PUT", "PATCH"):
        js = request.get_json(silent=True) or {}
        if isinstance(js, dict) and js.get("sid"):
            return str(js["sid"])
        sid = (request.form or {}).get("sid")
        if sid:
            return sid
    return None

def _link_sid_uid(sid: Optional[str], uid: Optional[int]) -> None:
    if not sid or not uid:
        return
    try:
        uid = int(uid)
    except Exception:
        return
    USER_SIDS.setdefault(uid, set()).add(str(sid))
    SID_TO_UIDS.setdefault(str(sid), set()).add(uid)

def _bind_uid_to_session(uid: Optional[int], sid: Optional[str]) -> None:
    if not uid or not sid:
        return
    try:
        uid = int(uid)
    except Exception:
        return
    if session.get("tg_user_id") != uid:
        session["tg_user_id"] = uid
    _link_sid_uid(sid, uid)
    # Привязываем «старые» заказы по этому sid к uid (если они без user_id)
    db = _load_orders()
    changed = False
    for o in db.values():
        if o.get("sid") == sid and not o.get("user_id"):
            o["user_id"] = uid
            changed = True
    if changed:
        _save_orders(db)

def _autobind_from_request(sid: Optional[str]) -> None:
    """
    Расширенная логика:
    1) ?tg=... в query (кнопка /web из бота) — приоритетно.
    2) Заголовки X-Telegram-* (см. выше).
    3) Если это Telegram Web по UA/Referer — просто помечаем как is_telegram_web,
       даже если user_id не получили (UID может "доехать" позже).
    """
    if not sid:
        return

    # (1) query-параметр tg
    tg_uid_q = request.args.get("tg")
    if tg_uid_q and not session.get("tg_user_id"):
        try:
            _bind_uid_to_session(int(tg_uid_q), sid)
            return
        except Exception:
            pass

    # (2) заголовки
    hdr_uid = _extract_tg_uid_from_headers()
    if hdr_uid and not session.get("tg_user_id"):
        _bind_uid_to_session(hdr_uid, sid)
        return

    # (3) Ничего не нашли — но отметим, что это Telegram Web (для фронта)
    # само по себе бинд не делает, но позволит корректно показать состояние
    session.setdefault("_is_tg_web_hint", _is_likely_telegram_web())

# ========= APP / CONFIG =========
app = Flask(__name__, static_folder="static", static_url_path="/static")
app.secret_key = os.getenv("FLASK_SECRET", "dev-secret-change-me")
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

FORCE_SECURE = os.getenv("FORCE_SECURE_COOKIES", "1") != "0"
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "").strip()

app.config.update(
    SESSION_COOKIE_NAME="tabachka_sess",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="None" if FORCE_SECURE else "Lax",
    SESSION_COOKIE_SECURE=True if FORCE_SECURE else False,
    JSON_AS_ASCII=False,
    PREFERRED_URL_SCHEME="https",
    MAX_CONTENT_LENGTH=20 * 1024 * 1024,
)

ALLOWED_EXT = {"jpg", "jpeg", "png", "webp", "pdf"}

# ========= CORS/Cache headers =========
@app.after_request
def nocache(resp):
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if any(k in ctype for k in ("text/html", "application/javascript", "text/css")):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp

@app.get("/health")
def health():
    return {"ok": True, "ts": int(time.time())}

# ========= CATALOG HELPERS =========
def _get_catalog() -> Tuple[dict, str]:
    path = os.getenv("CATALOG_FILE", "catalog.json")
    if os.path.exists(path):
        data = _safe_read_json(path)
        if isinstance(data, dict) and "assortments" in data:
            return data.get("assortments") or {}, (data.get("currency") or "₸")
        if isinstance(data, dict):
            return data, (data.get("currency") or "₸")
    assortments = (
        getattr(tgbot, "ASSORTMENTS", None)
        or getattr(tgbot, "CATALOG", None)
        or getattr(tgbot, "CATALOGUE", None)
        or {}
    )
    currency = getattr(tgbot, "KZT", "₸")
    return (assortments if isinstance(assortments, dict) else {}), currency

def _iter_all_items(assortments: dict):
    for cat_name, cat in (assortments or {}).items():
        for brand_name, brand_block in (cat or {}).items():
            if isinstance(brand_block, list):
                for it in (brand_block or []):
                    yield cat_name, brand_name, None, it
            else:
                for sub_name, items in (brand_block or {}).items():
                    for it in (items or []):
                        yield cat_name, brand_name, sub_name, it

def _sort_items_inplace(assortments: dict, order: Optional[str]):
    if order not in ("asc", "desc"):
        return assortments
    rev = (order == "desc")
    for cat_name, cat in (assortments or {}).items():
        for brand_name, brand_block in (cat or {}).items():
            if isinstance(brand_block, list):
                cat[brand_name] = sorted(brand_block, key=lambda z: int(z.get("price", 0)), reverse=rev)
            elif isinstance(brand_block, dict):
                for sub, items in (brand_block or {}).items():
                    cat[brand_name][sub] = sorted(items or [], key=lambda z: int(z.get("price", 0)), reverse=rev)
    return assortments

EXPRESS_CANON = getattr(tgbot, "EXPRESS_CANON", {"алматы", "астана", "шымкент"})
EXPRESS_ALIASES = getattr(tgbot, "EXPRESS_ALIASES", {
    "нур султан": "астана", "нурсултан": "астана", "нур-султан": "астана"
})

def _item_category_by_name(name: str) -> Optional[str]:
    assortments, _ = _get_catalog()
    for cat_name, _, _, it in _iter_all_items(assortments):
        if str(it.get("name")) == str(name):
            return cat_name
    return None

def _is_disposable_item(name: str) -> bool:
    c = (_item_category_by_name(name) or "").lower()
    return "однораз" in c

def _is_snus_item(name: str) -> bool:
    c = (_item_category_by_name(name) or "").lower()
    return "снюс" in c

def _count_by_type(cart: Dict[str, int]):
    snus_qty = disp_qty = 0
    for name, q in (cart or {}).items():
        q = int(q)
        if q <= 0: continue
        if _is_snus_item(name): snus_qty += q
        if _is_disposable_item(name): disp_qty += q
    return snus_qty, disp_qty

def _snus_rule_ok(cart: Dict[str, int]):
    snus_qty, disp_qty = _count_by_type(cart)
    if snus_qty == 0: return True, ""
    if snus_qty >= 2: return True, ""
    if snus_qty == 1 and disp_qty >= 1: return True, ""
    return False, "❗ Снюс продаётся от 2 шт, либо 1 шт вместе с одноразкой."

def _norm_city(s: Optional[str]) -> str:
    if not s: return ""
    c = s.strip().lower().replace("ё", "е")
    c = " ".join(c.replace("-", " ").split())
    return c

def _is_express_city(city: Optional[str]) -> bool:
    c = _norm_city(city)
    if c in EXPRESS_ALIASES: c = EXPRESS_ALIASES[c]
    return c in EXPRESS_CANON

def _city_min_rule_ok(cart: Dict[str, int], city: Optional[str]):
    if not city or _is_express_city(city): return True, ""
    snus_qty, disp_qty = _count_by_type(cart)
    total = sum(int(v) for v in (cart or {}).values() if int(v) > 0)
    if total == 1 and disp_qty == 1 and snus_qty == 0:
        return False, ("🚚 Для доставки за пределы Алматы/Астаны/Шымкента: "
                       "одноразовые вейпы — от 2 шт или 1 одноразка вместе со снюсом.")
    return True, ""

def _cart_total_sum(cart: Dict[str, int]) -> int:
    assortments, _ = _get_catalog()
    price_by_name: Dict[str, int] = {}
    for _, _, _, it in _iter_all_items(assortments):
        nm = str(it.get("name", ""))
        if nm not in price_by_name:
            price_by_name[nm] = int(it.get("price", 0))
    total = 0
    for name, q in (cart or {}).items():
        q = int(q)
        if q > 0:
            total += price_by_name.get(str(name), 0) * q
    return total

# ========= SSE (multi-subscriber) =========
class SSEClient:
    def __init__(self) -> None:
        import queue as _q
        self.q: "_q.Queue[str]" = _q.Queue(maxsize=256)
        self.alive = True
    def push(self, data: dict):
        try:
            self.q.put_nowait(f"data: {json.dumps(data, ensure_ascii=False)}\n\n")
        except Exception:
            pass
    def stream(self):
        yield ":ok\n\n"
        import queue as _q
        while self.alive:
            try:
                chunk = self.q.get(timeout=15)
                yield chunk
            except _q.Empty:
                yield "data: {}\n\n"

# sid -> [SSEClient,...]
clients: Dict[str, List[SSEClient]] = {}

def push_to_sid(sid: str, payload: dict):
    lst = clients.get(sid) or []
    dead: List[SSEClient] = []
    for cli in lst:
        try:
            cli.push(payload)
        except Exception:
            dead.append(cli)
    if dead:
        clients[sid] = [c for c in lst if c not in dead]
        if not clients[sid]:
            try: del clients[sid]
            except: pass

# ========= FRONT ROOTS =========
@app.get("/")
def root():
    return send_from_directory("static", "index.html")

@app.get("/uploads/<path:subpath>")
def uploads(subpath: str):
    base = os.path.abspath("uploads")
    return send_from_directory(base, subpath)

@app.get("/diag")
def diag():
    sid = request.cookies.get("sid")
    return {
        "ok": True,
        "sid": sid,
        "uid": session.get("tg_user_id"),
        "is_tg_web_hint": bool(session.get("_is_tg_web_hint")),
        "ua": request.headers.get("User-Agent", ""),
        "ref": request.headers.get("Referer", ""),
        "clients": len(clients.get(sid, []))
    }

# ========= SESSION =========
@app.get("/api/session")
def api_session():
    sid_cookie = request.cookies.get("sid")
    sid = sid_cookie or f"SID-{int(time.time())}-{secrets.token_hex(3)}"

    # Расширенный автобинд: query + headers + Telegram Web hint
    _autobind_from_request(sid)

    xfp = (request.headers.get("X-Forwarded-Proto") or "").lower()
    is_secure_req = (xfp == "https") or request.is_secure
    use_secure = True if (FORCE_SECURE and is_secure_req) else False
    same_site = "None" if use_secure else "Lax"

    resp = jsonify({
        "ok": True,
        "data": {
            "sid": sid,
            "tg_user_id": session.get("tg_user_id"),
            # даже без uid фронт поймёт, что это Telegram Web и покажет нужную ветку UI
            "is_telegram_web": True if session.get("tg_user_id") else _is_likely_telegram_web() or bool(session.get("_is_tg_web_hint"))
        }
    })

    if sid_cookie != sid:
        resp.set_cookie(
            "sid", sid,
            httponly=True,
            samesite=same_site,
            secure=bool(use_secure),
            max_age=60*60*24*180,
            path="/"
        )
    return resp

@app.post("/api/session/bind")
def api_session_bind():
    data = request.get_json(silent=True) or {}
    uid = data.get("tg_user_id") or data.get("uid")
    sid = request.cookies.get("sid") or data.get("sid")
    try:
        uid = int(uid)
    except Exception:
        return jsonify({"ok": False, "error": "bad_uid"}), 400
    if not sid:
        return jsonify({"ok": False, "error": "no_sid"}), 400
    _bind_uid_to_session(uid, sid)
    return jsonify({"ok": True, "data": {"sid": sid, "tg_user_id": uid}})

# ========= CATALOG (сортировка + бренды без линеек) =========
@app.get("/api/catalog")
def api_catalog():
    sort = (request.args.get("sort") or "").strip().lower()  # asc|desc|"" 
    path = os.getenv("CATALOG_FILE", "catalog.json")
    if os.path.exists(path):
        data = _safe_read_json(path)
        if isinstance(data, dict) and "assortments" in data:
            ass = data.get("assortments") or {}
            _sort_items_inplace(ass, sort if sort in ("asc", "desc") else None)
            return jsonify({"ok": True, "data": {"assortments": ass, "currency": data.get("currency") or KZT}})
    assortments, currency = _get_catalog()
    _sort_items_inplace(assortments, sort if sort in ("asc", "desc") else None)
    return jsonify({"ok": True, "data": {"assortments": assortments, "currency": currency}})

# ========= RULES =========
@app.post("/api/rules")
def api_rules():
    js = request.get_json(silent=True) or {}
    cart = js.get("cart") or {}
    city = js.get("city")
    ok_snus, warn_snus = _snus_rule_ok(cart)
    ok_city, warn_city = _city_min_rule_ok(cart, city)
    return jsonify({"ok": True, "data": {
        "ok_snus": ok_snus, "ok_city": ok_city,
        "warn_snus": warn_snus, "warn_city": warn_city
    }})

# ========= CHECKOUT =========
def _load_orders() -> Dict[str, Any]:
    with _orders_lock:
        return O.load_db()

def _save_orders(db: Dict[str, Any]) -> None:
    with _orders_lock:
        O.save_db(db)

@app.post("/api/checkout")
def api_checkout():
    # на случай, если пришли с Telegram Web и заголовки/параметры есть — подхватим
    sid = request.cookies.get("sid") or f"SID-{int(time.time())}-{secrets.token_hex(3)}"
    _autobind_from_request(sid)

    js = request.get_json(silent=True) or {}
    cart    = js.get("cart") or {}
    city    = (js.get("city") or "").strip()
    address = (js.get("address") or "").strip()
    phone   = (js.get("phone") or "").strip()
    tg_uid  = js.get("tg_user_id")

    missing = [k for k,v in (("city",city),("phone",phone),("address",address)) if not v]
    if missing:
        return jsonify({"ok": False, "error": "missing_fields", "missing": missing})
    if not cart or not any(int(v) > 0 for v in cart.values()):
        return jsonify({"ok": False, "error": "empty_cart"})

    ok_snus, warn_snus = _snus_rule_ok(cart)
    ok_city, warn_city = _city_min_rule_ok(cart, city)
    if not (ok_snus and ok_city):
        return jsonify({"ok": False, "error": "rule_violation", "warn": (warn_snus or warn_city)})

    gen = getattr(tgbot, "gen_order_id", None) or getattr(tgbot, "generate_order_id", None)
    if not callable(gen):
        def gen():
            return f"ORD-{datetime.now().strftime('%y%m%d-%H%M%S')}-{random.randint(10,99)}"
    order_id = gen()

    total_sum = _cart_total_sum(cart)
    now_iso = datetime.now().isoformat(timespec="seconds")

    db = _load_orders()
    db[order_id] = {
        "order_id": order_id,
        "created_at": now_iso,
        "user_id": int(tg_uid) if tg_uid else session.get("tg_user_id"),
        "sid": sid,
        "city": city,
        "address": address,
        "phone": phone,
        "items": {k: int(v) for k, v in cart.items() if int(v) > 0},
        "total_qty": sum(int(v) for v in cart.values() if int(v) > 0),
        "total_sum": total_sum,
        "status": "awaiting_payment",
        "status_history": [{"at": now_iso, "status": "awaiting_payment"}],
        "archived_for": [],
        "archived_for_sids": [],
    }
    _save_orders(db)

    if TG_BOT and ADMIN_IDS and ASYNC_LOOP:
        kb = getattr(tgbot, "kb_admin_status", lambda x: None)(order_id)
        lines = [
            "🆕 Новый заказ (веб)",
            f"Номер: {order_id}",
            f"Телефон: {phone}",
            f"Город: {city}",
            f"Адрес: {address}",
        ] + [f"• {n} × {q}" for n,q in db[order_id]["items"].items()]
        lines.append(f"Итого: {total_sum}{KZT}\nСтатус: awaiting_payment")
        async def _notify():
            for cid in ADMIN_IDS:
                try: await TG_BOT.send_message(cid, "\n".join(lines), reply_markup=kb)
                except Exception: pass
        asyncio.run_coroutine_threadsafe(_notify(), ASYNC_LOOP)

    card_number_plain = os.getenv("CARD_NUMBER", "4400430304442251")
    note = "Сегодня" if _is_express_city(city) else "в течение недели"
    pay_text = (
        f"Оплата заказа {order_id}. Сумма: {total_sum}{KZT}.\n"
        f"Карта: {card_number_plain}\nКод для платежа: {order_id}\n"
        f"Отправьте сюда квитанцию. Доставка: {note}."
    )

    return jsonify({"ok": True, "data": {
        "order_id": order_id,
        "pay_text": pay_text,
        "card_number": card_number_plain,
        "card": card_number_plain,
        "code": order_id
    }})

# ========= RECEIPT =========
@app.post("/api/receipt")
def api_receipt():
    sid = _get_sid_from_request()
    _autobind_from_request(sid)

    order_id = (request.form.get("order_id") or "").strip()
    f = request.files.get("file")
    if not order_id or not f:
        return jsonify({"ok": False, "error": "no_order_or_file"}), 400

    ext = (f.filename.rsplit(".", 1)[-1] or "").lower()
    if ext and ext not in ALLOWED_EXT:
        return jsonify({"ok": False, "error": "bad_extension"}), 400

    folder = os.path.join("uploads", order_id)
    os.makedirs(folder, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rnd = secrets.token_hex(3)
    base = secure_filename(f.filename) or f"receipt.{ext or 'jpg'}"
    fname = f"{ts}-{rnd}-{base}"
    path = os.path.join(folder, fname)
    f.save(path)

    db = _load_orders() or {}
    sid_for_push = None
    if order_id in db:
        now_iso = datetime.now().isoformat(timespec="seconds")
        db[order_id]["status"] = "paid"
        db[order_id].setdefault("status_history", []).append({"at": now_iso, "status": "paid"})
        sid_for_push = db[order_id].get("sid")
        _save_orders(db)

    if TG_BOT and ADMIN_IDS and ASYNC_LOOP:
        kb = getattr(tgbot, "kb_admin_status", lambda x: None)(order_id)
        head = f"🧾 Квитанция об оплате (веб)\nЗаказ: {order_id}"

        async def _notify():
            for cid in ADMIN_IDS:
                try:
                    await TG_BOT.send_message(cid, head, reply_markup=kb)
                    from aiogram.types import FSInputFile
                    await TG_BOT.send_document(cid, document=FSInputFile(path))
                except Exception:
                    pass

        asyncio.run_coroutine_threadsafe(_notify(), ASYNC_LOOP)

    if sid_for_push:
        push_to_sid(sid_for_push, {"type": "order", "order_id": order_id, "status": "paid"})

    return jsonify({"ok": True})

# ========= ORDERS =========
@app.get("/api/orders")
def api_orders():
    sid = _get_sid_from_request()
    _autobind_from_request(sid)

    uid = session.get("tg_user_id")
    if not sid and not uid:
        return jsonify({"ok": False, "error": "no_identity"}), 400

    db = _load_orders() or {}
    out = []
    for o in db.values():
        if not isinstance(o, dict):
            continue

        # персональная «архивация» записей
        if sid and sid in set(o.get("archived_for_sids", [])):
            continue
        if uid and o.get("user_id") == uid and uid in set(o.get("archived_for", [])):
            continue

        match_by_sid = (sid and o.get("sid") == sid)
        match_by_uid = (uid and o.get("user_id") == uid)
        if not (match_by_sid or match_by_uid):
            continue

        out.append({
            "order_id": o.get("order_id", "—"),
            "status": o.get("status", "—"),
            "city": o.get("city", ""),
            "address": o.get("address", ""),
            "phone": o.get("phone", ""),
            "cart": o.get("items", {}) or {},
            "total_sum": int(o.get("total_sum") or 0),
            "currency": KZT,
            "created_at": o.get("created_at", ""),
        })

    out.sort(key=lambda z: f"{z.get('created_at') or ''} {z.get('order_id') or ''}", reverse=True)
    return jsonify({"ok": True, "data": out[:20]})

@app.get("/api/status")
def api_status():
    order_id = (request.args.get("order_id") or "").strip()
    if not order_id:
        return jsonify({"ok": False, "error": "no order_id"})
    o = _load_orders().get(order_id)
    if not o: return jsonify({"ok": False, "error": "not_found"})
    return jsonify({"ok": True, "data": {
        "order_id": o["order_id"],
        "status": o.get("status","—"),
        "total_sum": o.get("total_sum",0),
        "currency": KZT,
        "city": o.get("city",""),
        "address": o.get("address",""),
    }})

@app.post("/api/orders/clear")
def api_orders_clear():
    sid = _get_sid_from_request()
    _autobind_from_request(sid)

    uid = session.get("tg_user_id")
    if not sid and not uid:
        return jsonify({"ok": False, "error": "no_identity"}), 400

    changed = 0
    if uid:
        try:
            changed += int(O.archive_user_orders(int(uid)) or 0)
        except Exception:
            pass
    if sid:
        try:
            changed += int(O.archive_sid_orders(str(sid)) or 0)
        except Exception:
            pass

    db = _load_orders() or {}
    touched = False
    for o in db.values():
        if not isinstance(o, dict):
            continue

        match_by_sid = sid and o.get("sid") == sid
        match_by_uid = uid and o.get("user_id") == uid
        if not (match_by_sid or match_by_uid):
            continue

        if sid:
            sset = set(o.get("archived_for_sids", []))
            if sid not in sset:
                sset.add(sid)
                o["archived_for_sids"] = list(sset)
                touched = True

        if uid and o.get("user_id") == uid:
            uset = set(o.get("archived_for", []))
            if uid not in uset:
                uset.add(uid)
                o["archived_for"] = list(uset)
                touched = True

    if touched:
        _save_orders(db)

    # Сообщим боту (если у него есть хэндлер) — необязательно
    try:
        if uid and hasattr(tgbot, "archive_user_orders"):
            tgbot.archive_user_orders(uid)
    except Exception:
        pass

    return jsonify({"ok": True, "changed": changed + (1 if touched else 0)})

# ========= SUPPORT =========
def _merge_support_lists(a: List[dict], b: List[dict]) -> List[dict]:
    seen = set()
    out = []
    def key(m: dict) -> str:
        return "|".join([
            str(m.get("at","")).strip(),
            str(m.get("from","")).strip(),
            str(m.get("text","")).strip(),
            str(m.get("image_url","")).strip(),
        ])
    for m in (a or []):
        k = key(m)
        if k in seen: continue
        seen.add(k); out.append(m)
    for m in (b or []):
        k = key(m)
        if k in seen: continue
        seen.add(k); out.append(m)
    out.sort(key=lambda m: str(m.get("at") or ""))
    return out[-300:]

def _now_iso():
    return datetime.now().isoformat(timespec="seconds")

def _append_support(sid: str, frm: str, text: str = "", image_url: Optional[str] = None):
    db = _safe_read_json(SUPPORT_FILE) or {}
    lst_sid = db.setdefault(sid, [])
    now_iso = _now_iso()
    rec = {"at": now_iso, "from": frm, "text": text or ""}
    if image_url: rec["image_url"] = image_url
    lst_sid.append(rec)
    uid = session.get("tg_user_id")
    if uid:
        lst_uid = db.setdefault(f"UID#{uid}", [])
        lst_uid.append(rec.copy())
    with open(SUPPORT_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    return rec

def _append_admin_for_sid_and_uids(sid: str, text: str):
    db = _safe_read_json(SUPPORT_FILE) or {}
    rec = {"at": _now_iso(), "from": "admin", "text": text}
    db.setdefault(sid, []).append(rec)
    for uid in SID_TO_UIDS.get(sid, []):
        db.setdefault(f"UID#{uid}", []).append(rec.copy())
    with open(SUPPORT_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    return rec

@app.get("/api/support/stream")
def api_support_stream():
    sid = _get_sid_from_request()
    _autobind_from_request(sid)
    if not sid:
        return Response("data: {}\n\n", mimetype="text/event-stream")

    cli = SSEClient()
    clients.setdefault(sid, []).append(cli)

    def gen():
        try:
            yield ":ok\n\n"
            for chunk in cli.stream():
                yield chunk
        finally:
            try:
                arr = clients.get(sid, [])
                if cli in arr:
                    arr.remove(cli)
                if not arr:
                    del clients[sid]
            except Exception:
                pass

    resp = Response(gen(), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    return resp

@app.post("/api/support/send")
def api_support_send():
    js = request.get_json(silent=True) or {}

    sid = _get_sid_from_request()
    _autobind_from_request(sid)
    if not sid:
        return jsonify({"ok": False, "error": "no_sid"}), 400

    text = (js.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "empty"}), 400

    rec = _append_support(sid, "user", text=text)

    if TG_BOT and ADMIN_IDS and ASYNC_LOOP:
        uid = session.get("tg_user_id")
        user_line = f'<a href="tg://user?id={uid}">{uid}</a>' if uid else "неизвестен"
        cmd = f"/reply WEB#{sid} ваш_ответ"
        body = (
            "🆘 <b>Новый запрос в поддержку (веб)</b>\n"
            f"WEB#{sid}\n"
            f"👤 Пользователь: {user_line}\n"
            f"💬 Сообщение:\n{text}\n\n"
            "Ответ админа (скопируйте команду ниже):\n"
            f"<code>{cmd}</code>"
        )
        async def _notify():
            for cid in ADMIN_IDS:
                try:
                    await TG_BOT.send_message(cid, body, parse_mode="HTML")
                except Exception:
                    pass
        asyncio.run_coroutine_threadsafe(_notify(), ASYNC_LOOP)

    return jsonify({"ok": True, "data": rec})

@app.post("/api/support/upload")
def api_support_upload():
    sid = _get_sid_from_request()
    _autobind_from_request(sid)
    if not sid:
        return jsonify({"ok": False, "error": "no_sid"}), 400

    f = request.files.get("file")
    caption = (request.form.get("caption") or "").strip()
    if not f:
        return jsonify({"ok": False, "error": "no_file"}), 400

    ext = (f.filename.rsplit(".", 1)[-1] or "").lower()
    allowed = {"jpg","jpeg","png","webp","pdf","heic","heif"}
    if ext and ext not in allowed:
        mt = (getattr(f, "mimetype", "") or "").lower()
        if not (mt.startswith("image/") or mt == "application/pdf"):
            return jsonify({"ok": False, "error": "bad_extension"}), 400

    folder = os.path.join("uploads", "support", sid)
    os.makedirs(folder, exist_ok=True)
    ts  = datetime.now().strftime("%Y%m%d-%H%M%S")
    rnd = secrets.token_hex(3)
    base = secure_filename(f.filename) or f"file.{ext or 'jpg'}"
    fname = f"{ts}-{rnd}-{base}"
    path  = os.path.join(folder, fname)
    f.save(path)

    public_url = "/" + path.replace("\\", "/")
    rec = _append_support(sid, "user", text=caption, image_url=public_url)

    if TG_BOT and ADMIN_IDS and ASYNC_LOOP:
        uid = session.get("tg_user_id")
        user_href = f'<a href="tg://user?id={uid}">{uid}</a>' if uid else "неизвестен"
        cmd = f"/reply WEB#{sid} ваш_ответ"
        caption_html = (
            "🆘 <b>Новый запрос в поддержку (веб)</b>\n"
            f"WEB#{sid}\n"
            f"👤 Пользователь: {user_href}\n"
            "💬 Сообщение с вложением:\n"
            f"{(caption or '(без текста)')}\n\n"
            "Ответ админа (скопируйте команду ниже):\n"
            f"<code>{cmd}</code>"
        )
        async def _notify():
            for cid in ADMIN_IDS:
                try:
                    from aiogram.types import FSInputFile
                    file_obj = FSInputFile(path)
                    if (ext or "").lower() in {"jpg","jpeg","png","webp","heic","heif"}:
                        await TG_BOT.send_photo(cid, photo=file_obj, caption=caption_html, parse_mode="HTML")
                    else:
                        await TG_BOT.send_document(cid, document=file_obj, caption=caption_html, parse_mode="HTML")
                except Exception:
                    pass
        asyncio.run_coroutine_threadsafe(_notify(), ASYNC_LOOP)

    return jsonify({"ok": True, "data": rec})

@app.post("/api/support/admin_reply")
def api_support_admin_reply():
    if ADMIN_API_KEY:
        key = request.headers.get("X-Admin-Key") or request.args.get("key")
        if key != ADMIN_API_KEY:
            return abort(403)

    js = request.get_json(silent=True) or {}
    sid  = (js.get("sid") or "").strip()
    text = (js.get("text") or "").strip()
    if not sid or not text:
        return jsonify({"ok": False, "error": "bad_args"}), 400

    rec = _append_admin_for_sid_and_uids(sid, text)
    for cli in clients.get(sid, []):
        try:
            cli.push({"type": "msg", **rec})
        except Exception:
            pass
    return jsonify({"ok": True})

@app.get("/api/support/history")
def api_support_history():
    sid = _get_sid_from_request()
    _autobind_from_request(sid)

    uid = session.get("tg_user_id")
    if not sid and not uid:
        return jsonify({"ok": True, "data": []})

    db = _safe_read_json(SUPPORT_FILE) or {}
    a = db.get(sid, []) if sid else []
    b = db.get(f"UID#{uid}", []) if uid else []
    merged = _merge_support_lists(a, b)
    return jsonify({"ok": True, "data": merged})

# ========= HOOKS FROM BOT =========
def notify_support_to_web(sid: str, text: str):
    rec = _append_admin_for_sid_and_uids(sid, text)
    for cli in clients.get(sid, []):
        try:
            cli.push({"type": "msg", **rec})
        except Exception:
            pass

def _push_order_status(order_id: str, status: str):
    db = _load_orders()
    o = db.get(order_id)
    if o:
        sid = o.get("sid")
        if sid:
            push_to_sid(sid, {"type": "order", "order_id": order_id, "status": status})

def notify_order_update_from_bot(*args, **kwargs):
    """
    Варианты вызова из бота:
      A) notify_order_update_from_bot(user_id: int, order_id: str, status: str)
      B) notify_order_update_from_bot(order_id: str, new_status: str, extra: dict | None)
    Все изменения статуса/поля сохраняются в orders_store (единый источник).
    """
    try:
        # Вариант A
        if len(args) >= 3 and isinstance(args[0], int):
            user_id, order_id, status = args[0], str(args[1]), str(args[2])
            try:
                O.update_order_status(order_id, status)
            except Exception:
                pass
            for s in list(USER_SIDS.get(int(user_id), set())):
                push_to_sid(s, {"type": "order", "order_id": order_id, "status": status})
            _push_order_status(order_id, status)
            return True

        # Вариант B
        if len(args) >= 2 and isinstance(args[0], str):
            order_id, new_status = str(args[0]), str(args[1])
            db = _load_orders()
            if order_id in db:
                now_iso = datetime.now().isoformat(timespec="seconds")
                db[order_id]["status"] = new_status
                db[order_id].setdefault("status_history", []).append({"at": now_iso, "status": new_status})
                extra = kwargs.get("extra") or (args[2] if len(args) >= 3 and isinstance(args[2], dict) else None)
                if isinstance(extra, dict):
                    db[order_id].update(extra)
                _save_orders(db)
            _push_order_status(order_id, new_status)
            return True

    except Exception:
        pass
    return False

def notify_order_status_to_web(order_id: str, status: str):
    _push_order_status(order_id, status)

def set_bot(bot, loop, admins: list[int]):
    """
    Вызывается из bot.py: передаём контекст (bot, loop, admins),
    чтобы webapp мог отправлять сообщения и пушить SSE.
    """
    global TG_BOT, ASYNC_LOOP, ADMIN_IDS
    TG_BOT = bot
    ASYNC_LOOP = loop
    ADMIN_IDS = admins or []

if __name__ == "__main__":
    app.run("0.0.0.0", port=int(os.getenv("PORT", 8080)))
