"""쿠팡 검색 결과를 브라우저로 천천히 읽어 오는 모듈.

쿠팡은 프로그램 접속을 자주 막는다. 그래서
- 한 번에 한 검색어만, 요청 사이에 3~6초 쉬고
- 차단/시간 초과/구조 변경은 예외나 빈 목록으로 알려 주고 프로그램은 계속 돈다.

검색 주소: https://www.coupang.com/np/search?q=검색어
"""

from __future__ import annotations

import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from . import shipping

BASE_URL = "https://www.coupang.com"
SEARCH_URL = BASE_URL + "/np/search?q={query}&channel=user&listSize=36&page=1"


class CoupangBlocked(Exception):
    """쿠팡이 접속을 막았을 때(또는 차단 페이지가 왔을 때)."""


def search_url(keyword: str) -> str:
    return SEARCH_URL.format(query=quote(str(keyword).strip()))


def _to_price(text: str) -> int:
    digits = re.sub(r"[^0-9]", "", str(text or ""))
    return int(digits) if digits else 0


def detect_block(html: str) -> str | None:
    """차단 페이지인지 살펴본다. 차단이면 안내 문장, 아니면 None."""
    head = (html or "")[:4000]
    lowered = head.lower()
    markers = [
        "access denied",
        "you don't have permission",
        "자동화된 접근",
        "비정상적인 접근",
        "잠시 후 다시",
        "captcha",
        "로봇이 아닙니다",
    ]
    for marker in markers:
        if marker in lowered or marker in head:
            return "쿠팡이 자동 접속을 막았습니다(차단 페이지). 잠시 뒤 다시 시도해 주세요."
    return None


def parse_search_html(html: str, limit: int = 20) -> list[dict]:
    """쿠팡 검색 결과 HTML → 상품 목록."""
    block = detect_block(html)
    if block:
        raise CoupangBlocked(block)

    soup = BeautifulSoup(html or "", "html.parser")
    cards = soup.select("li.search-product, div.search-product")
    items: list[dict] = []

    for card in cards:
        classes = " ".join(card.get("class") or [])
        if "ad-badge" in classes or "search-product__ad" in classes:
            continue  # 광고 상품 제외
        name_node = card.select_one("div.name")
        price_node = card.select_one("strong.price-value")
        link_node = card.select_one("a.search-product-link") or card.select_one("a[href]")
        if not name_node or not price_node:
            continue
        title = name_node.get_text(" ", strip=True)
        price = _to_price(price_node.get_text(" ", strip=True))
        if not title or price <= 0:
            continue
        href = link_node.get("href") if link_node else ""
        link = urljoin(BASE_URL + "/", href) if href else ""
        card_text = card.get_text(" ", strip=True)
        rocket = bool(
            card.select_one("img[alt*='로켓']")
            or card.select_one("span.badge.rocket")
            or "로켓배송" in card_text
            or "로켓 직구" in card_text
        )
        shipping_fee = shipping.parse_shipping_text(card_text)
        if rocket and shipping_fee is None:
            shipping_fee = 0  # 로켓배송은 무료배송으로 본다
        items.append(
            {
                "source": "coupang",
                "mall": "쿠팡",
                "title": title,
                "price": price,
                "link": link,
                "product_id": str(card.get("data-product-id") or ""),
                "rocket": rocket,
                "shipping_fee": shipping_fee,
                "paid_shipping": "유료배송" in card_text,
            }
        )
        if len(items) >= limit:
            break

    if not items:
        # 구조가 바뀌었을 때를 대비한 마지막 시도: 상품 링크 기준으로 훑는다
        items = _parse_by_links(soup, limit)

    return items


def _parse_by_links(soup: BeautifulSoup, limit: int) -> list[dict]:
    """li.search-product 가 사라진 경우, 상품 링크(/vp/products/) 기준으로 최대한 읽는다."""
    items: list[dict] = []
    seen = set()
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        if "/vp/products/" not in href:
            continue
        title = anchor.get_text(" ", strip=True)
        if len(title) < 8:
            continue
        node = anchor
        price = 0
        for _ in range(5):
            node = node.parent
            if node is None:
                break
            match = re.search(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,9})\s*원", node.get_text(" ", strip=True))
            if match:
                price = _to_price(match.group(1))
                break
        if price <= 0:
            continue
        link = urljoin(BASE_URL + "/", href)
        if link in seen:
            continue
        seen.add(link)
        card_text = node.get_text(" ", strip=True) if node is not None else title
        rocket = "로켓배송" in card_text
        shipping_fee = shipping.parse_shipping_text(card_text)
        if rocket and shipping_fee is None:
            shipping_fee = 0
        items.append(
            {
                "source": "coupang",
                "mall": "쿠팡",
                "title": title,
                "price": price,
                "link": link,
                "product_id": "",
                "rocket": rocket,
                "shipping_fee": shipping_fee,
                "paid_shipping": "유료배송" in card_text,
            }
        )
        if len(items) >= limit:
            break
    return items


def search(keyword: str, fetcher, max_items: int = 20) -> list[dict]:
    """검색어로 쿠팡 검색 결과를 받아 파싱한다.

    fetcher 는 browser.PageFetcher 처럼 .search_html(site, keyword, ...) 또는 .html(url) 을 가진 객체.
    search_html 이 있으면 검색창에 직접 입력해 검색하고(사람과 같은 동작), 없으면 검색 주소로 바로 들어간다.
    """
    if not str(keyword or "").strip():
        return []
    url = search_url(keyword)
    searcher = getattr(fetcher, "search_html", None)
    if callable(searcher):
        html = searcher("coupang", keyword, fallback_url=url, wait_selector="li.search-product")
    else:
        html = fetcher.html(url, wait_selector="li.search-product")
    return parse_search_html(html, limit=max_items)
