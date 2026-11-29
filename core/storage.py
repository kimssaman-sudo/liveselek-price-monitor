"""JSON 파일 저장소.

상품 목록, 설정, 점검 이력, 최근 결과, 알림 발송 기록을 로컬 JSON 파일로 다룬다.
- 파일을 쓸 때는 임시 파일에 쓴 뒤 교체해서, 쓰는 도중 꺼져도 파일이 깨지지 않게 한다.
- 프로그램 안의 스레드(화면/자동 점검)가 동시에 접근하므로 자물쇠(RLock)를 쓴다.
"""

from __future__ import annotations

import csv
import copy
import io
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from . import paths

try:  # 윈도우에서 tzdata 패키지가 있으면 정확한 서울 시간대를 쓴다.
    from zoneinfo import ZoneInfo

    KST = ZoneInfo("Asia/Seoul")
except Exception:  # pragma: no cover - tzdata 가 없을 때의 안전장치
    KST = timezone(timedelta(hours=9))

LOCK = threading.RLock()

MAX_HISTORY = 3000

#: 설정 파일 구조가 바뀔 때 올리는 번호. 예전에 저장된 파일은 :func:`_migrate_settings` 가 손본다.
SETTINGS_VERSION = 2

DEFAULT_SETTINGS: dict[str, Any] = {
    "settings_version": SETTINGS_VERSION,
    "naver": {
        "mode": "auto",  # auto | api | page
        "client_id": "",
        "client_secret": "",
        "display": 30,
    },
    "browser": {
        #: False = 창 보이기(기본값). 네이버 쇼핑은 --headless=new 창을 거의 항상
        #: '자동 접속 확인(CAPTCHA)'으로 막으므로, 설치된 실제 크롬을 보이는 창으로 띄운다.
        "headless": False,
        "timeout_seconds": 45,
        "delay_min": 3.0,
        "delay_max": 6.0,
        #: 설치된 실제 크롬을 자동화 플래그 없이 띄워 붙는다(쿠팡·네이버 차단 완화).
        "real_chrome": True,
        #: 검색 전에 사이트 홈을 한 번 거쳐 쿠키를 받는다.
        "warmup": True,
    },
    "coupang": {"enabled": True, "max_items": 20},
    "alerts": {
        "cooldown_hours": 12,
        "telegram": {"enabled": False, "bot_token": "", "chat_id": ""},
        "email": {
            "enabled": False,
            "preset": "naver",
            "smtp_host": "smtp.naver.com",
            "smtp_port": 587,
            "use_ssl": False,
            "username": "",
            "password": "",
            "to": "",
        },
    },
    "schedule": {"auto_enabled": True},
    #: 새 상품을 등록할 때 미리 채워 두는 기본값(상품마다 [감시 상품] 탭에서 바꿀 수 있음).
    "products": {
        "default_interval_minutes": 60,
        "default_min_price_enabled": True,
        "default_min_price_ratio": 40,
    },
    "ui": {"refresh_seconds": 20},
}


# ---------------------------------------------------------------- 기본 도구
def now_kst() -> datetime:
    return datetime.now(KST)


def iso(dt: datetime | None = None) -> str:
    """'2026-11-29T14:21:25+09:00' 형태의 문자열."""
    dt = dt or now_kst()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.isoformat(timespec="seconds")


def parse_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


def read_json(path, default):
    """파일을 읽는다. 없거나 깨져 있으면 default 를 돌려준다."""
    try:
        with open(path, "r", encoding="utf-8") as fp:
            return json.load(fp)
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError):
        # 깨진 파일은 옆에 남겨 두고 기본값으로 시작한다.
        try:
            broken = str(path) + ".broken"
            os.replace(path, broken)
        except OSError:
            pass
        return default


def write_json(path, data) -> None:
    """임시 파일에 쓴 뒤 교체한다(중간에 꺼져도 원본이 깨지지 않음)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=2)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp, path)


def _deep_merge(base: dict, extra: dict) -> dict:
    """기본 설정 깊은 사본에 저장된 값을 덮어쓴다(원본 기본값은 건드리지 않음)."""
    result = copy.deepcopy(base) if isinstance(base, dict) else {}
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
    return result


def merge_settings(base: dict, extra: dict) -> dict:
    """기본 설정에 저장된 값을 덮어쓴 사본을 만든다."""
    return _deep_merge(base, extra)


def _migrate_settings(stored: dict) -> tuple[dict, bool]:
    """예전 설정 파일을 지금 기본값에 맞게 손본다 → (손본 사본, 바뀌었는지).

    v2: 예전 기본값은 ``browser.headless = True``(창 숨김)였고, 그 값이 파일에 저장돼 있으면
    네이버 쇼핑이 계속 '자동 접속 확인(CAPTCHA)'으로 막힌다. 한 번만 창 보이기로 바꾸고
    ``browser.headless_migrated`` 에 남겨 설정 화면에서 안내할 수 있게 한다.
    (사용자가 설정 화면에서 직접 고른 값은 settings_version 이 올라가 있어 건드리지 않는다.)
    """
    data = copy.deepcopy(stored) if isinstance(stored, dict) else {}
    try:
        version = int(data.get("settings_version") or 1)
    except (TypeError, ValueError):
        version = 1
    changed = False
    if version < 2:
        raw_browser = data.get("browser")
        browser = copy.deepcopy(raw_browser) if isinstance(raw_browser, dict) else {}
        # 값이 굳이 저장돼 있지 않으면 새 기본값(창 보이기)을 그대로 따르면 된다.
        if browser.get("headless") is True:  # 예전 기본값(창 숨김)이 저장된 경우만 바꾼다
            browser["headless"] = False
            browser["headless_migrated"] = True
            changed = True
        data["browser"] = browser
    if version < SETTINGS_VERSION:
        data["settings_version"] = SETTINGS_VERSION
        changed = True
    return data, changed


# ---------------------------------------------------------------- 설정
def load_settings() -> dict:
    with LOCK:
        stored = read_json(paths.settings_file(), {})
        stored = stored if isinstance(stored, dict) else {}
        migrated, changed = _migrate_settings(stored)
        merged = _deep_merge(DEFAULT_SETTINGS, migrated)
        if changed and stored:
            # 바뀐 값을 파일에도 남겨, 다음 실행부터 같은 변환이 반복되지 않게 한다.
            try:
                write_json(paths.settings_file(), merged)
            except OSError:
                pass
    return merged


def save_settings(settings: dict) -> None:
    with LOCK:
        write_json(paths.settings_file(), settings)


# ---------------------------------------------------------------- 상품
def _as_flag(value, default: bool = True) -> bool:
    """JSON·옛 파일에서 온 켜기/끄기 값을 참·거짓으로 맞춘다(없으면 default)."""
    if value is None:
        return bool(default)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("0", "false", "no", "off", ""):
            return False
        if text in ("1", "true", "yes", "on"):
            return True
    return bool(value)


def normalize_product(raw: dict) -> dict:
    """상품 한 건을 화면/로직이 기대하는 형태로 맞춘다."""
    compare = str(raw.get("compare_mode") or "le").strip().lower()
    if compare not in ("le", "lt"):
        compare = "le"
    ship_filter = str(raw.get("shipping_filter") or "all").strip().lower()
    if ship_filter not in ("all", "free"):
        ship_filter = "all"
    return {
        "id": str(raw.get("id") or ""),
        "name": str(raw.get("name") or "").strip(),
        "keyword": str(raw.get("keyword") or "").strip(),
        "our_price": int(raw.get("our_price") or 0),
        "exclude_keywords": str(raw.get("exclude_keywords") or ""),
        "min_price_enabled": bool(raw.get("min_price_enabled", True)),
        "min_price_ratio": int(raw.get("min_price_ratio") or 40),
        "compare_mode": compare,  # le: 공구가 이하(<=) / lt: 공구가 미만(<)
        "shipping_filter": ship_filter,  # all: 전체 / free: 무료배송·로켓배송만
        "match_keyword": _as_flag(raw.get("match_keyword", True)),  # 상품명에 검색어가 그대로 든 것만
        "interval_minutes": int(raw.get("interval_minutes") or 0),
        "enabled": bool(raw.get("enabled", True)),
        "memo": str(raw.get("memo") or ""),
        "created_at": str(raw.get("created_at") or ""),
    }


def load_products() -> list[dict]:
    with LOCK:
        raw = read_json(paths.products_file(), [])
    if not isinstance(raw, list):
        return []
    return [normalize_product(item) for item in raw if isinstance(item, dict)]


def save_products(products: list[dict]) -> None:
    with LOCK:
        write_json(paths.products_file(), [normalize_product(p) for p in products])


def find_product(product_id: str) -> dict | None:
    for product in load_products():
        if product["id"] == product_id:
            return product
    return None


def upsert_product(product: dict) -> dict:
    product = normalize_product(product)
    with LOCK:
        products = load_products()
        for idx, existing in enumerate(products):
            if existing["id"] == product["id"]:
                products[idx] = product
                break
        else:
            products.append(product)
        save_products(products)
    return product


def delete_product(product_id: str) -> bool:
    with LOCK:
        products = load_products()
        kept = [p for p in products if p["id"] != product_id]
        if len(kept) == len(products):
            return False
        save_products(kept)
        latest = load_latest()
        latest.pop(product_id, None)
        save_latest(latest)
        state = load_state()
        state.get("last_checked", {}).pop(product_id, None)
        save_state(state)
    return True


# ---------------------------------------------------------------- 점검이력
def load_history() -> list[dict]:
    with LOCK:
        raw = read_json(paths.history_file(), [])
    return raw if isinstance(raw, list) else []


def append_history(records: list[dict]) -> None:
    if not records:
        return
    with LOCK:
        history = load_history()
        history.extend(records)
        if len(history) > MAX_HISTORY:
            history = history[-MAX_HISTORY:]
        write_json(paths.history_file(), history)


def clear_history() -> None:
    with LOCK:
        write_json(paths.history_file(), [])


HISTORY_COLUMNS = [
    ("time", "점검 시각"),
    ("product", "상품"),
    ("status", "상태"),
    ("naver", "네이버"),
    ("coupang", "쿠팡"),
    ("lowest_product_price", "최저 상품가"),
    ("lowest_shipping_fee", "배송비"),
    ("lowest_price", "최저 실구매가"),
    ("lowest_shipping_type", "배송유형"),
    ("lowest_mall", "최저가 판매처"),
    ("hits", "가격 조건 충족"),
    ("alert", "알림"),
    ("note", "비고"),
]


def _csv_cell(key: str, record: dict):
    value = record.get(key, "")
    if key in ("lowest_price", "lowest_product_price"):
        if isinstance(value, (int, float)) and value:
            return f"{int(value):,}"
        return value
    if key == "lowest_shipping_fee" and value not in ("", None):
        try:
            amount = int(value)
        except (TypeError, ValueError):
            return value
        return "무료" if amount == 0 else f"{amount:,}"
    return value


def history_csv_text(records: list[dict] | None = None) -> str:
    """엑셀에서 바로 열 수 있는 CSV 문자열(한글 깨짐 방지용 BOM 포함).

    records 를 주면 그 목록만(화면에서 거른 이력만) 내보낸다.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label in HISTORY_COLUMNS])
    for record in (load_history() if records is None else records):
        writer.writerow([_csv_cell(key, record) for key, _ in HISTORY_COLUMNS])
    return "\ufeff" + buffer.getvalue()


# ---------------------------------------------------------------- 최근 결과
def load_latest() -> dict:
    with LOCK:
        raw = read_json(paths.latest_file(), {})
    return raw if isinstance(raw, dict) else {}


def save_latest(data: dict) -> None:
    with LOCK:
        write_json(paths.latest_file(), data)


def set_latest(product_id: str, result: dict) -> None:
    with LOCK:
        latest = load_latest()
        latest[product_id] = result
        save_latest(latest)


# ---------------------------------------------------------------- 알림 기록
def load_alert_state() -> dict:
    with LOCK:
        raw = read_json(paths.alert_state_file(), {})
    if not isinstance(raw, dict):
        return {"sent": {}}
    raw.setdefault("sent", {})
    return raw


def save_alert_state(state: dict) -> None:
    with LOCK:
        write_json(paths.alert_state_file(), state)


def prune_alert_state(days: int = 14) -> None:
    """오래된 알림 기록은 지워 파일이 계속 커지지 않게 한다."""
    cutoff = now_kst() - timedelta(days=days)
    with LOCK:
        state = load_alert_state()
        fresh = {}
        for key, value in state.get("sent", {}).items():
            sent_at = parse_iso(value)
            if sent_at is None or sent_at >= cutoff:
                fresh[key] = value
        state["sent"] = fresh
        save_alert_state(state)


# ---------------------------------------------------------------- 실행 상태
def load_state() -> dict:
    with LOCK:
        raw = read_json(paths.state_file(), {})
    if not isinstance(raw, dict):
        return {}
    raw.setdefault("last_checked", {})
    return raw


def save_state(state: dict) -> None:
    with LOCK:
        write_json(paths.state_file(), state)


def mark_checked(product_id: str, when: str | None = None) -> None:
    with LOCK:
        state = load_state()
        state["last_checked"][product_id] = when or iso()
        save_state(state)


def last_checked(product_id: str) -> datetime | None:
    return parse_iso(load_state().get("last_checked", {}).get(product_id))


def record_scheduler_note(note: str) -> None:
    with LOCK:
        state = load_state()
        state["scheduler_note"] = note
        state["scheduler_note_at"] = iso()
        save_state(state)
