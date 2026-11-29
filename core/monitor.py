"""점검 실행: 상품 하나/여러 개를 조회하고, 공구가 이하를 골라 알림까지 보낸다.

- 네이버: 공식 API(키가 있으면) → 실패하거나 키가 없으면 검색 페이지 수집
- 쿠팡: 브라우저로 천천히 수집(설정에서 끌 수 있음)
- 어느 한 곳이 막히거나 느려도 프로그램은 죽지 않고 그 사실만 기록하고 다음 상품으로 넘어간다.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, timedelta

from . import filters, naver_api, naver_shopping, coupang, notifier, storage

log = logging.getLogger(__name__)

RUN_LOCK = threading.Lock()


class RunContext:
    """점검 한 회차 동안 브라우저를 하나만 열어 재사용한다."""

    def __init__(self, settings: dict, fetcher=None, sleeper=time.sleep):
        self.settings = settings
        self.fetcher = fetcher
        self.sleeper = sleeper
        self._owns_fetcher = fetcher is None
        self._closed = False
        self._browser_error = ""

    def browser(self):
        if self._browser_error:
            # 한 번 브라우저를 못 띄우면 이번 회차의 나머지 상품은 바로 건너린다
            from . import browser as browser_module

            raise browser_module.BrowserUnavailable(self._browser_error)
        if self.fetcher is None:
            from . import browser as browser_module

            cfg = self.settings.get("browser", {})
            fetcher = browser_module.PageFetcher(
                # 기본은 '창 보이기'(False) — 숨긴 창(--headless=new)은 네이버 쇼핑이 거의 항상 CAPTCHA 로 막는다.
                headless=bool(cfg.get("headless", False)),
                timeout_ms=int(float(cfg.get("timeout_seconds", 45)) * 1000),
                real_chrome=bool(cfg.get("real_chrome", True)),
                warmup=bool(cfg.get("warmup", True)),
            )
            try:
                fetcher.start()
            except Exception as exc:
                self._browser_error = str(exc) or type(exc).__name__
                raise
            self.fetcher = fetcher
        return self.fetcher

    def delay(self) -> float:
        """요청 사이 3~6초 무작위 대기(사이트에 부담을 주지 않기 위해)."""
        cfg = self.settings.get("browser", {})
        try:
            low = float(cfg.get("delay_min", 3.0))
            high = float(cfg.get("delay_max", 6.0))
        except (TypeError, ValueError):
            low, high = 3.0, 6.0
        if high < low:
            low, high = high, low
        seconds = random.uniform(low, high)
        try:
            self.sleeper(seconds)
        except Exception:
            pass
        return seconds

    def close(self) -> None:
        if self._owns_fetcher and self.fetcher is not None and not self._closed:
            try:
                self.fetcher.close()
            except Exception:
                pass
        self._closed = True
        if self._owns_fetcher:
            self.fetcher = None


# ---------------------------------------------------------------- 수집
def _collect_naver(product: dict, settings: dict, ctx: RunContext) -> tuple[list[dict], dict]:
    nv = settings.get("naver", {})
    mode = str(nv.get("mode") or "auto")
    keyword = product.get("keyword") or product.get("name") or ""
    has_key = bool(str(nv.get("client_id") or "").strip() and str(nv.get("client_secret") or "").strip())

    api_error = ""
    if mode in ("auto", "api") and has_key:
        try:
            items = naver_api.search(
                keyword,
                nv.get("client_id", ""),
                nv.get("client_secret", ""),
                display=int(nv.get("display") or 30),
            )
            return items, {"status": "ok", "method": "공식 API", "count": len(items), "message": ""}
        except Exception as exc:
            api_error = str(exc) or type(exc).__name__
            log.warning("네이버 API 실패: %s", api_error)
            if mode == "api":
                return [], {"status": "error", "method": "공식 API", "count": 0, "message": api_error}

    if mode == "api" and not has_key:
        return [], {
            "status": "error",
            "method": "공식 API",
            "count": 0,
            "message": "네이버 API 키가 없습니다. 설정에서 키를 넣거나 방식을 '자동'으로 바꿔 주세요.",
        }

    try:
        ctx.delay()
        fetcher = ctx.browser()
        notes: list[str] = []
        items = naver_shopping.search(keyword, fetcher, limit=30, notes=notes)
        message = f"공식 API 대신 페이지에서 읽었습니다. ({api_error})" if api_error else ""
        if notes:
            message = f"{message} {' '.join(notes)}".strip()
        captcha_note = str(getattr(fetcher, "captcha_note", "") or "")
        if captcha_note:
            message = f"{message} {captcha_note}".strip()
        return items, {"status": "ok", "method": "페이지", "count": len(items), "message": message}
    except Exception as exc:
        detail = str(exc) or type(exc).__name__
        message = f"API 오류: {api_error} / 페이지 오류: {detail}" if api_error else detail
        log.warning("네이버 페이지 수집 실패: %s", detail)
        return [], {"status": "error", "method": "페이지", "count": 0, "message": message}


def _collect_coupang(product: dict, settings: dict, ctx: RunContext) -> tuple[list[dict], dict]:
    cfg = settings.get("coupang", {})
    if not cfg.get("enabled", True):
        return [], {"status": "skipped", "method": "브라우저", "count": 0, "message": "설정에서 꺼져 있음"}
    keyword = product.get("keyword") or product.get("name") or ""
    try:
        ctx.delay()
        items = coupang.search(keyword, ctx.browser(), max_items=int(cfg.get("max_items") or 20))
        return items, {"status": "ok", "method": "브라우저", "count": len(items), "message": ""}
    except Exception as exc:
        detail = str(exc) or type(exc).__name__
        log.warning("쿠팡 수집 실패: %s", detail)
        return [], {"status": "error", "method": "브라우저", "count": 0, "message": detail}


# ---------------------------------------------------------------- 알림 판단
def _fresh_hits(product: dict, hits: list[dict], settings: dict, now: datetime) -> tuple[list[tuple[str, dict]], int]:
    """쿨다운 중인 알림을 걸러 낸다. (새로 알릴 것들, 쿨다운으로 건너뛴 수)"""
    try:
        cooldown_hours = float(settings.get("alerts", {}).get("cooldown_hours") or 0)
    except (TypeError, ValueError):
        cooldown_hours = 0
    state = storage.load_alert_state()
    cutoff = now - timedelta(hours=cooldown_hours)
    fresh: list[tuple[str, dict]] = []
    skipped = 0
    for item in hits:
        amount = int(item.get("total_price") if item.get("total_price") is not None else item.get("price") or 0)
        key = filters.alert_key(product["id"], item.get("mall", ""), amount)
        sent_at = storage.parse_iso(state.get("sent", {}).get(key))
        if sent_at and cooldown_hours > 0 and sent_at > cutoff:
            skipped += 1
            continue
        fresh.append((key, item))
    return fresh, skipped


def _mark_alerted(keys: list[str], when: datetime) -> None:
    state = storage.load_alert_state()
    stamp = storage.iso(when)
    for key in keys:
        state["sent"][key] = stamp
    storage.save_alert_state(state)


# ---------------------------------------------------------------- 점검
def check_one(product: dict, settings: dict, ctx: RunContext, now: datetime | None = None) -> dict:
    now = now or storage.now_kst()
    checked_at = storage.iso(now)

    naver_items, naver_status = _collect_naver(product, settings, ctx)
    coupang_items, coupang_status = _collect_coupang(product, settings, ctx)

    items = list(naver_items) + list(coupang_items)
    kept, stats = filters.apply(items, product)
    our_price = int(product.get("our_price") or 0)
    mode = filters.compare_mode(product)
    hits, others = filters.split_hits(kept, our_price, mode)

    hits_short = [
        {
            "source": it.get("source", ""),
            "mall": it.get("mall", ""),
            "title": it.get("title", ""),
            "price": int(it.get("price") or 0),
            "shipping_fee": it.get("shipping_fee"),
            "total_price": int(it.get("total_price") or 0),
            "shipping_type": it.get("shipping_type", ""),
            "rocket": bool(it.get("rocket")),
            "link": it.get("link", ""),
        }
        for it in hits
    ]

    # 알림
    alert = {"sent": False, "fresh": 0, "skipped": 0, "channels": [], "message": ""}
    if hits:
        fresh, skipped = _fresh_hits(product, hits_short, settings, now)
        alert["fresh"], alert["skipped"] = len(fresh), skipped
        if not fresh:
            alert["message"] = "이미 알린 가격이라 다시 보내지 않았습니다."
        elif not notifier.enabled_channels(settings):
            alert["message"] = "알림 채널이 꺼져 있어 화면에만 표시했습니다."
            alert["no_channel"] = True
        else:
            results = notifier.dispatch(settings, product, [it for _, it in fresh], checked_at)
            alert["channels"] = results
            if any(r.get("ok") for r in results):
                _mark_alerted([key for key, _ in fresh], now)
                alert["sent"] = True
                alert["message"] = "알림 발송 완료"
            else:
                alert["message"] = "알림 발송 실패: " + " / ".join(
                    f"{r['channel']} - {r['detail']}" for r in results
                )
    else:
        alert["message"] = f"{filters.hit_label(product)} 상품 없음"

    status_list = [naver_status.get("status"), coupang_status.get("status")]
    if all(s == "error" for s in status_list if s != "skipped") and any(s == "error" for s in status_list):
        overall = "오류"
    elif "error" in status_list:
        overall = "일부 오류"
    elif all(s == "skipped" for s in status_list):
        overall = "조회 안 함"
    else:
        overall = "정상"

    lowest = kept[0] if kept else None
    result = {
        "product_id": product["id"],
        "product_name": product.get("name") or product.get("keyword") or "",
        "keyword": product.get("keyword", ""),
        "our_price": our_price,
        "compare_mode": mode,
        "shipping_filter": filters.shipping_filter(product),
        "match_keyword": filters.match_keyword_enabled(product),
        "keyword_phrase": filters.search_phrase(product),
        "checked_at": checked_at,
        "status": overall,
        "sources": {"naver": naver_status, "coupang": coupang_status},
        "stats": stats,
        "items": [
            {
                "source": it.get("source", ""),
                "mall": it.get("mall", ""),
                "title": it.get("title", ""),
                "price": int(it.get("price") or 0),
                "shipping_fee": it.get("shipping_fee"),
                "total_price": int(it.get("total_price") or 0),
                "shipping_type": it.get("shipping_type", ""),
                "rocket": bool(it.get("rocket")),
                "link": it.get("link", ""),
                "below": filters.is_hit(int(it.get("total_price") or 0), our_price, mode),
            }
            for it in kept[:60]
        ],
        "hits": hits_short,
        "lowest_price": int(lowest.get("total_price") or 0) if lowest else 0,
        "lowest_product_price": int(lowest.get("price") or 0) if lowest else 0,
        "lowest_shipping_fee": lowest.get("shipping_fee") if lowest else None,
        "lowest_shipping_type": lowest.get("shipping_type", "") if lowest else "",
        "lowest_mall": lowest.get("mall", "") if lowest else "",
        "alert": alert,
    }

    history_row = {
        "time": checked_at,
        "product": result["product_name"],
        "status": overall,
        "naver": _source_text(naver_status),
        "coupang": _source_text(coupang_status),
        "lowest_product_price": result["lowest_product_price"] or "",
        "lowest_shipping_fee": result["lowest_shipping_fee"] if result["lowest_shipping_fee"] is not None else "",
        "lowest_price": result["lowest_price"] or "",
        "lowest_shipping_type": result["lowest_shipping_type"],
        "lowest_mall": result["lowest_mall"],
        "hits": len(hits_short),
        "alert": _alert_text(alert),
        "note": _note_text(naver_status, coupang_status, alert),
    }
    storage.append_history([history_row])
    storage.set_latest(product["id"], result)
    storage.mark_checked(product["id"], checked_at)
    log.info(
        "점검: %s / %s / 남은 %d건 / %s %d건 / 알림 %s",
        result["product_name"], overall, stats["kept"], filters.hit_label(product), len(hits_short), _alert_text(alert),
    )
    return result


def _source_text(status: dict) -> str:
    state = status.get("status")
    if state == "ok":
        method = status.get("method", "")
        return f"{status.get('count', 0)}건" + (f" ({method})" if method else "")
    if state == "skipped":
        return "꺼짐"
    if state == "error":
        return "오류"
    return "-"


def _alert_text(alert: dict) -> str:
    if alert.get("sent"):
        return "보냄"
    if alert.get("no_channel"):
        return "채널 꺼짐"
    if alert.get("fresh"):
        return "실패"
    if alert.get("skipped"):
        return "이미 알림"
    return "없음"


def _note_text(naver_status: dict, coupang_status: dict, alert: dict) -> str:
    parts = []
    for label, status in (("네이버", naver_status), ("쿠팡", coupang_status)):
        if status.get("status") == "error" and status.get("message"):
            parts.append(f"{label}: {_short(status['message'])}")
        elif status.get("message") and status.get("status") == "ok":
            parts.append(f"{label}: {_short(status['message'])}")
    if alert.get("message") and not alert.get("sent"):
        parts.append(_short(alert["message"]))
    return " | ".join(parts)[:400]


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------- 여러 개
def run_check(product_ids: list[str] | None = None, settings: dict | None = None, fetcher=None, sleeper=time.sleep) -> dict:
    """상품들을 점검한다. 이미 점검 중이면 busy 로 알려 준다."""
    if not RUN_LOCK.acquire(blocking=False):
        return {"busy": True, "results": [], "message": "이미 점검 중입니다. 끝날 때까지 기다려 주세요."}
    try:
        settings = settings or storage.load_settings()
        products = storage.load_products()
        if product_ids is not None:
            wanted = set(product_ids)
            products = [p for p in products if p["id"] in wanted]
        products = [p for p in products if p.get("enabled", True)]
        if not products:
            return {"busy": False, "results": [], "message": "점검할 상품이 없습니다."}

        ctx = RunContext(settings, fetcher=fetcher, sleeper=sleeper)
        results = []
        try:
            for product in products:
                try:
                    results.append(check_one(product, settings, ctx))
                except Exception as exc:  # 한 상품 오류가 전체를 멈추지 않게
                    log.exception("상품 점검 중 오류: %s", product.get("name"))
                    storage.append_history(
                        [
                            {
                                "time": storage.iso(),
                                "product": product.get("name", ""),
                                "status": "오류",
                                "naver": "-",
                                "coupang": "-",
                                "lowest_product_price": "",
                                "lowest_shipping_fee": "",
                                "lowest_price": "",
                                "lowest_shipping_type": "",
                                "lowest_mall": "",
                                "hits": 0,
                                "alert": "없음",
                                "note": _short(f"예상치 못한 오류: {exc}"),
                            }
                        ]
                    )
                    results.append(
                        {
                            "product_id": product["id"],
                            "product_name": product.get("name", ""),
                            "checked_at": storage.iso(),
                            "status": "오류",
                            "sources": {},
                            "stats": {},
                            "items": [],
                            "hits": [],
                            "lowest_price": 0,
                            "lowest_mall": "",
                            "alert": {"sent": False, "fresh": 0, "skipped": 0, "channels": [], "message": str(exc)},
                        }
                    )
        finally:
            ctx.close()
        return {"busy": False, "results": results, "message": f"{len(results)}개 상품 점검 완료"}
    finally:
        RUN_LOCK.release()


# ---------------------------------------------------------------- 자동 점검 대상
def due_product_ids(settings: dict | None = None, now: datetime | None = None) -> list[str]:
    """감시 주기가 되어 점검할 상품 ID 목록."""
    now = now or storage.now_kst()
    due = []
    for product in storage.load_products():
        if not product.get("enabled", True):
            continue
        interval = int(product.get("interval_minutes") or 0)
        if interval <= 0:
            continue  # 수동 전용
        last = storage.last_checked(product["id"])
        if last is None or (now - last) >= timedelta(minutes=interval, seconds=-30):
            due.append(product["id"])
    return due


def next_check_time(product: dict, now: datetime | None = None) -> datetime | None:
    interval = int(product.get("interval_minutes") or 0)
    if interval <= 0:
        return None
    last = storage.last_checked(product["id"])
    if last is None:
        return now or storage.now_kst()
    return last + timedelta(minutes=interval)
