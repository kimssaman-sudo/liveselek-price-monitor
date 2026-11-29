"""네이버 쇼핑 검색 "공식 API" 조회.

    GET https://openapi.naver.com/v1/search/shop.json?query=...&display=30&sort=asc

주의: 네이버는 쇼핑 검색 API 를 2026-07-31 자로 종료한다고 공지했다(대체 API 없음).
그래서 이 모듈은 "키가 살아 있으면 쓰는 첫 번째 경로"로만 두고, 실패하면
naver_shopping.py(페이지 수집)로 자동 전환한다.
"""

from __future__ import annotations

import html
import re
from typing import Iterable

import requests

ENDPOINT = "https://openapi.naver.com/v1/search/shop.json"
DEFAULT_TIMEOUT = 15


class NaverApiError(Exception):
    """API 호출 실패. message 는 화면에 그대로 보여 줄 수 있는 한국어 문장."""


def clean_title(text: str) -> str:
    """'<b>아이패드</b> &amp; 케이스' → '아이패드 & 케이스'"""
    no_tags = re.sub(r"<[^>]+>", "", str(text or ""))
    return html.unescape(no_tags).strip()


def _to_price(value) -> int:
    try:
        return int(str(value).replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0


def parse_items(payload: dict) -> list[dict]:
    """API 응답(JSON)에서 상품 목록을 뽑는다."""
    items = []
    for raw in (payload or {}).get("items", []) or []:
        title = clean_title(raw.get("title"))
        price = _to_price(raw.get("lprice"))
        if not title or price <= 0:
            continue
        items.append(
            {
                "source": "naver",
                "mall": str(raw.get("mallName") or "네이버").strip() or "네이버",
                "title": title,
                "price": price,
                "link": str(raw.get("link") or ""),
                "product_id": str(raw.get("productId") or ""),
                "image": str(raw.get("image") or ""),
                # 공식 API 응답에는 배송비가 없어 미확인(None)으로 둔다
                "shipping_fee": None,
                "rocket": False,
            }
        )
    return items


def _error_message(status: int, body: str) -> str:
    body = (body or "")[:200]
    if status in (401, 403):
        return (
            "네이버 API 인증에 실패했습니다(401/403). 키가 틀렸거나 '검색' API 사용 권한이 꺼져 있습니다. "
            "설정에서 키를 다시 확인하거나, 키를 비워 두면 페이지 수집 방식으로 자동 전환됩니다."
        )
    if status == 429:
        return "네이버 API 하루 호출 한도를 넘었습니다(429). 내일 다시 되거나, 키를 비워 두면 페이지 수집 방식을 씁니다."
    if status == 404:
        return (
            "네이버 쇼핑 검색 API 주소를 찾을 수 없습니다(404). 공식 API 가 2026-07-31 종료되어 "
            "현재는 페이지 수집 방식만 동작할 수 있습니다."
        )
    return f"네이버 API 오류(HTTP {status}): {body}"


def search(
    query: str,
    client_id: str,
    client_secret: str,
    display: int = 30,
    sorts: Iterable[str] = ("asc", "sim"),
    session: requests.Session | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[dict]:
    """최저가순·정확도순 두 번을 조회해 합친다(중복 제거)."""
    if not query.strip():
        raise NaverApiError("검색어가 비어 있습니다.")
    if not client_id or not client_secret:
        raise NaverApiError("네이버 API 키(Client ID/Secret)가 없습니다.")

    own_session = session is None
    session = session or requests.Session()
    headers = {
        "X-Naver-Client-Id": client_id.strip(),
        "X-Naver-Client-Secret": client_secret.strip(),
        "User-Agent": "LiveselekPriceMonitor/1.0",
    }
    collected: list[dict] = []
    try:
        for sort in sorts:
            params = {"query": query, "display": max(1, min(100, int(display))), "sort": sort}
            try:
                resp = session.get(ENDPOINT, params=params, headers=headers, timeout=timeout)
            except requests.RequestException as exc:
                raise NaverApiError(f"네이버 API 에 연결하지 못했습니다: {exc}") from exc
            if resp.status_code != 200:
                raise NaverApiError(_error_message(resp.status_code, resp.text))
            try:
                payload = resp.json()
            except ValueError as exc:
                raise NaverApiError("네이버 API 응답을 읽지 못했습니다(JSON 형식 아님).") from exc
            collected.extend(parse_items(payload))
    finally:
        if own_session:
            session.close()

    # 링크 또는 (판매처+상품명+가격) 기준으로 중복 제거
    seen = set()
    merged = []
    for item in collected:
        key = item.get("link") or (item["mall"], item["title"], item["price"])
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    merged.sort(key=lambda it: it["price"])
    return merged
