# orders_store.py
from __future__ import annotations
import os, json, threading
from typing import Dict, Any, Optional, List
from datetime import datetime

ORDERS_FILE = os.getenv("ORDERS_FILE", "orders.json")
_lock = threading.Lock()

def _ensure_dir(path: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.exists(d):
        os.makedirs(d, exist_ok=True)

def _safe_read_json(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def _safe_write_json(path: str, data: Dict[str, Any]) -> None:
    _ensure_dir(path)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def load_db() -> Dict[str, Any]:
    with _lock:
        return _safe_read_json(ORDERS_FILE)

def save_db(db: Dict[str, Any]) -> None:
    with _lock:
        _safe_write_json(ORDERS_FILE, db)

def get_order(order_id: str) -> Optional[dict]:
    return load_db().get(str(order_id))

def save_order(order: dict) -> None:
    """Создаёт/обновляет заказ полностью (по ключу order_id)."""
    if not isinstance(order, dict):
        return
    oid = str(order.get("order_id") or "").strip()
    if not oid:
        return
    db = load_db()
    db[oid] = order
    save_db(db)

def update_order_fields(order_id: str, patch: Dict[str, Any]) -> bool:
    """Патчит произвольные поля заказа (не меняет историю статусов)."""
    if not isinstance(patch, dict):
        return False
    oid = str(order_id or "").strip()
    if not oid:
        return False
    db = load_db()
    if oid not in db:
        return False
    db[oid].update(patch)
    save_db(db)
    return True

def _append_status(o: dict, new_status: str) -> None:
    """Добавляет статус в историю без дублей подряд."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    o["status"] = new_status
    hist = o.setdefault("status_history", [])
    last = hist[-1]["status"] if (hist and isinstance(hist[-1], dict)) else None
    if last != new_status:
        hist.append({"at": now, "status": new_status})

def update_order_status(order_id: str, new_status: str) -> bool:
    db = load_db()
    oid = str(order_id or "").strip()
    if not oid or oid not in db:
        return False
    _append_status(db[oid], str(new_status))
    save_db(db)
    return True

def get_user_orders(user_id: int) -> List[dict]:
    db = load_db(); out: List[dict] = []
    for o in db.values():
        if not isinstance(o, dict): 
            continue
        if o.get("user_id") == user_id and user_id not in set(o.get("archived_for", [])):
            out.append(o)
    out.sort(key=lambda z: (z.get("created_at") or "", z.get("order_id") or ""), reverse=True)
    return out

def get_orders_by_sid(sid: str) -> List[dict]:
    db = load_db(); sid = str(sid or ""); out: List[dict] = []
    for o in db.values():
        if not isinstance(o, dict):
            continue
        if o.get("sid") == sid and sid not in set(o.get("archived_for_sids", [])):
            out.append(o)
    out.sort(key=lambda z: (z.get("created_at") or "", z.get("order_id") or ""), reverse=True)
    return out

def archive_user_orders(user_id: int) -> int:
    db = load_db(); changed = 0
    for o in db.values():
        if not isinstance(o, dict):
            continue
        if o.get("user_id") == user_id:
            s = set(o.get("archived_for", []))
            if user_id not in s:
                s.add(user_id)
                o["archived_for"] = list(s)
                changed += 1
    if changed:
        save_db(db)
    return changed

def archive_sid_orders(sid: str) -> int:
    db = load_db(); sid = str(sid or ""); changed = 0
    for o in db.values():
        if not isinstance(o, dict):
            continue
        if o.get("sid") == sid:
            s = set(o.get("archived_for_sids", []))
            if sid not in s:
                s.add(sid)
                o["archived_for_sids"] = list(s)
                changed += 1
    if changed:
        save_db(db)
    return changed

# ==== Алиасы для совместимости со старыми вызовами ====
def _load_orders() -> Dict[str, Any]: 
    return load_db()

def _save_orders(db: Dict[str, Any]) -> None: 
    save_db(db)

def update_status(order_id: str, new_status: str) -> bool: 
    return update_order_status(order_id, new_status)
