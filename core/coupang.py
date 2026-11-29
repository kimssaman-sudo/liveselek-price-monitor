"""쿠팡 검색 결과를 브라우저로 천천히 읽어 오는 모듈.

쿠팡은 프로그램 접속을 자주 막는다. 그래서
- 한 번에 한 검색어만, 요청 사이에 3~6초 쉬고
- 차단/시간 초과/구조 변경은 예외나 빈 목록으로 알려 주고 프로그램은 계속 돈다.

검색 주소: https://www.coupang.com/np/search?q=검색어

가격 읽기 규칙 (2026-11-29 수리):
- 쿠팡 카드는 정가를 취소선(<del>)으로 먼저 보여 주고 그 아래에 할인가를 적는다.
  (예: 36,000원 취소선 → 45% 19,800원)
  카드 텍스트의 첫 금액을 그대로 쓰면 정가(36,000원)를 판매가로 잘못 읽어
  공구가(19,800원) 이하 특가에서 빠진다.
- 그래서 <del>/<s> 취소선, base-price·original 같은 정가 표기, 할인율(45%),
  개당 단가·적립금·배송비 표기를 걷어낸 뒤 남은 첫 금액을 실제 판매가로 삼는다.
- 쿠팡이 클래스 이름을 바꿔도(2026-11 개편: li.ProductUnit_productUnit__*)
  링크 기준 폴백(_parse_by_links)이 같은 규칙으로 읽는다.
"""

from __future__ import annotations

import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup, Tag

from . import shipping

BASE_URL = "https://www.coupang.com"
SEARCH_URL = BASE_URL + "/np/search?q={query}&channel=user&listSize=36&page=1"

# 상품 카드: 옛 화면(li.search-product)과 2026-11 개편 화면(li.ProductUnit_productUnit__*) 모두.
CARD_SELECTORS = ", ".join(
    (
        "li.search-product",
        "div.search-product",
        "li[class*='ProductUnit_productUnit']",
        "li[class*='productUnit']",
    )
)

# 실제 판매가가 들어 있는 노드(있으면 가장 믿을 만하다).
SALE_PRICE_SELECTORS = (
    "strong.price-value",
    "[class*='price-value']",
    "[class*='priceValue']",
    "[class*='Price_priceValue']",
    "[class*='salePrice']",
    "[class*='finalPrice']",
    "[class*='sellingPrice']",
    "em[class*='sale']",
)

# 가격 묶음 영역(개편 화면 PriceArea_priceArea__*, 옛 화면 div.price-area).
PRICE_AREA_SELECTORS = (
    "[class*='PriceArea_priceArea']",
    "[class*='priceArea']",
    "div.price-area",
)

TITLE_SELECTORS = (
    "[class*='productName']",
    "div.name",
    "[class*='product-name']",
)

_STRIKE_TAGS = ("del", "s", "strike")
_STRIKE_CLASS = re.compile(
    r"base-?price|before-?price|list-?price|original|origin-?price|정가|line-?through",
    re.IGNORECASE,
)
_NOISE_CLASS = re.compile(r"unit-?price|unitPrice|개당|cash-?back|적립", re.IGNORECASE)
_PRICE_WITH_WON = re.compile(r"([0-9][0-9,]{0,12})\s*원")
_NUMBER = re.compile(r"([0-9][0-9,]{0,12})")
# 할인율 바로 뒤에 붙는 판매가('45% 19,800원') — 쿠팡 할인 상품의 실제 판매가.
_RATE_PRICE = re.compile(r"%\s*([0-9][0-9,]{0,12})\s*원")
# 금액 바로 앞에 붙으면 가격이 아닌 것들(배송비·적립금·개당 단가 등).
_NOISE_BEFORE = re.compile(
    r"(?:배송비(?:용)?|적립|개당|쿠폰|원가|정가|최대|포인트|마일리지)[\s:：]*$"
)
# 금액 바로 뒤에 붙으면 가격이 아닌 것들('198원 적립', '30,000원 이상 무료배송').
_NOISE_AFTER = re.compile(r"^\s*(?:적립|이상|쿠폰)")
_AD_HREF_MARKERS = ("srp_product_ads", "sourceType=ads")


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


# ---------------------------------------------------------------------------
# 가격 읽기
# ---------------------------------------------------------------------------


def _is_noisy(text: str, start: int, end: int) -> bool:
    """이 금액이 가격이 아니라 배송비·적립금·단가 표기인가."""
    before = text[max(0, start - 12):start]
    after = text[end:end + 4]
    return bool(_NOISE_BEFORE.search(before) or _NOISE_AFTER.search(after))


def _amounts(text: str) -> list[int]:
    """텍스트에서 가격 후보를 차례로 뽑는다.

    - 할인율(%) 바로 뒤에 붙은 금액을 가장 먼저 믿는다('45% 19,800원' → 19,800).
    - '원'이 붙은 금액을 차례로 보되, '%'가 붙은 숫자(할인율)는 뺀다.
    - 배송비·적립금·개당 단가처럼 가격이 아닌 금액도 뺀다.
    - '원' 표기가 하나도 없는 노드(예: <strong class="price-value">19,800</strong>)는
      숫자만으로 읽되, '%'가 따라오는 숫자는 뺀다.
    """
    text = str(text or "")

    rate = _RATE_PRICE.search(text)
    if rate is not None:
        value = _to_price(rate.group(1))
        if value > 0 and not _is_noisy(text, rate.start(1), rate.end(1)):
            return [value]

    found: list[int] = []
    for match in _PRICE_WITH_WON.finditer(text):
        if _is_noisy(text, match.start(1), match.end(1)):
            continue
        value = _to_price(match.group(1))
        if value > 0:
            found.append(value)
    if found:
        return found

    for match in _NUMBER.finditer(text):
        tail = text[match.end():match.end() + 2].lstrip()
        if tail.startswith("%"):
            continue
        if _is_noisy(text, match.start(1), match.end(1)):
            continue
        value = _to_price(match.group(1))
        if value > 0:
            found.append(value)
    return found


def _copy_of(node) -> BeautifulSoup | None:
    try:
        return BeautifulSoup(str(node), "html.parser")
    except Exception:  # pragma: no cover - 방어용
        return None


def _clean_text(node) -> str:
    """취소선 정가·할인율·단가·적립금·배송비·상품명을 걷어낸 카드 텍스트."""
    if node is None:
        return ""
    fresh = _copy_of(node)
    if fresh is None:
        return ""
    root = fresh.body or fresh

    targets = []
    for tag in root.find_all(True):
        if tag.name in _STRIKE_TAGS:
            targets.append(tag)
            continue
        classes = " ".join(tag.get("class") or [])
        if classes and (_STRIKE_CLASS.search(classes) or _NOISE_CLASS.search(classes)):
            targets.append(tag)
            continue
        if tag.get("data-badge-type") == "feePrice":  # '배송비 3,000원' 표기
            targets.append(tag)
    for tag in root.select(", ".join(TITLE_SELECTORS)):
        targets.append(tag)

    # 이미 지워질 상위 요소에 들어 있으면 함께 사라지므로 따로 지우지 않는다.
    target_ids = {id(tag) for tag in targets}
    removable = [
        tag for tag in targets
        if not any(id(parent) in target_ids for parent in tag.parents)
    ]
    for tag in removable:
        tag.decompose()

    return root.get_text(" ", strip=True)


def _is_struck(node) -> bool:
    """취소선(정가) 안이나 단가·적립금 표기 노드인가."""
    if not isinstance(node, Tag):
        return False
    if node.name in _STRIKE_TAGS or node.find_parent(list(_STRIKE_TAGS)) is not None:
        return True
    classes = " ".join(node.get("class") or [])
    if classes and (_STRIKE_CLASS.search(classes) or _NOISE_CLASS.search(classes)):
        return True
    return node.get("data-badge-type") == "feePrice"


def _node_price(node) -> int:
    for value in _amounts(_clean_text(node)):
        return value
    return 0


def extract_price(card) -> int:
    """상품 카드에서 실제 판매가(할인가)를 읽는다. 못 읽으면 0.

    순서: 판매가 전용 노드 → 가격 묶음 영역 → 카드 전체.
    취소선 정가(<del>)와 할인율(%), 단가·적립금은 어느 단계에서도 쓰지 않는다.
    """
    if card is None:
        return 0

    for selector in SALE_PRICE_SELECTORS:
        for node in card.select(selector):
            if _is_struck(node):
                continue
            price = _node_price(node)
            if price > 0:
                return price

    for selector in PRICE_AREA_SELECTORS:
        area = card.select_one(selector)
        if area is None or _is_struck(area):
            continue
        price = _node_price(area)
        if price > 0:
            return price

    return _node_price(card)


# ---------------------------------------------------------------------------
# 카드 읽기
# ---------------------------------------------------------------------------


def _href_is_ad(href: str) -> bool:
    href = str(href or "")
    return any(marker in href for marker in _AD_HREF_MARKERS)


def _is_ad(card) -> bool:
    """광고 상품 카드인가(광고 배지·광고 링크·'Ad information' 단추)."""
    if not isinstance(card, Tag):
        return False
    classes = " ".join(card.get("class") or [])
    if "ad-badge" in classes or "search-product__ad" in classes or "adBadge" in classes:
        return True
    for anchor in card.find_all("a", href=True):
        if _href_is_ad(anchor.get("href")):
            return True
    if card.find("button", string=re.compile(r"Ad\s*information", re.IGNORECASE)) is not None:
        return True
    for text_node in card.find_all(string=True):
        if text_node.strip() == "광고":  # 배지에 '광고'만 단독으로 적힌 경우
            return True
    return False


def _card_title(card) -> str:
    for selector in TITLE_SELECTORS:
        node = card.select_one(selector)
        if node is not None:
            text = node.get_text(" ", strip=True)
            if text:
                return text
    img = card.select_one("img[alt]")
    if img is not None and str(img.get("alt") or "").strip():
        return str(img["alt"]).strip()
    # 상품명 표기가 없는 낯선 구조: 카드 텍스트에서 첫 금액 앞까지만 상품명으로 쓴다.
    text = card.get_text(" ", strip=True)
    match = _PRICE_WITH_WON.search(text)
    if match is not None and match.start() > 0:
        head = text[:match.start()].strip()
        if head:
            return head
    return text


def _card_link(card) -> str:
    for selector in ("a.search-product-link", "a[href*='/vp/products/']", "a[href]"):
        node = card.select_one(selector)
        if node is not None and node.get("href"):
            return urljoin(BASE_URL + "/", node["href"])
    return ""


def _has_rocket(card, card_text: str) -> bool:
    if card.select_one("[data-badge-id='ROCKET']") or card.select_one("img[alt*='로켓']"):
        return True
    if card.select_one("span.badge.rocket"):
        return True
    return "로켓배송" in card_text or "로켓 직구" in card_text


def _item_from_card(card) -> dict | None:
    if _is_ad(card):
        return None  # 광고 상품 제외
    title = _card_title(card)
    price = extract_price(card)
    if not title or price <= 0:
        return None
    card_text = card.get_text(" ", strip=True)
    rocket = _has_rocket(card, card_text)
    shipping_fee = shipping.parse_shipping_text(card_text)
    if rocket and shipping_fee is None:
        shipping_fee = 0  # 로켓배송은 무료배송으로 본다
    return {
        "source": "coupang",
        "mall": "쿠팡",
        "title": title,
        "price": price,
        "link": _card_link(card),
        "product_id": str(card.get("data-product-id") or card.get("data-id") or ""),
        "rocket": rocket,
        "shipping_fee": shipping_fee,
        "paid_shipping": "유료배송" in card_text,
    }


def parse_search_html(html: str, limit: int = 20) -> list[dict]:
    """쿠팡 검색 결과 HTML → 상품 목록."""
    block = detect_block(html)
    if block:
        raise CoupangBlocked(block)

    soup = BeautifulSoup(html or "", "html.parser")
    cards = soup.select(CARD_SELECTORS)
    items: list[dict] = []

    for card in cards:
        item = _item_from_card(card)
        if item is None:
            continue
        items.append(item)
        if len(items) >= limit:
            break

    if not items:
        # 구조가 바뀌었을 때를 대비한 마지막 시도: 상품 링크 기준으로 훑는다
        items = _parse_by_links(soup, limit)

    return items


def _product_links(node) -> list:
    return [
        anchor for anchor in node.find_all("a", href=True)
        if "/vp/products/" in str(anchor.get("href") or "")
    ]


def _card_container(anchor):
    """상품 링크 하나만 들어 있는 가장 가까운 상자(카드)를 찾는다."""
    node = anchor
    for _ in range(7):
        parent = node.parent
        if parent is None or parent.name in ("[document]", "html", "body", "ul", "ol", "table"):
            break
        if len(_product_links(parent)) > 1:
            break  # 여러 상품이 섞인 상자 — 더 올라가면 다른 상품 가격을 읽는다
        node = parent
        if extract_price(node) > 0:
            return node
    return node


def _parse_by_links(soup: BeautifulSoup, limit: int) -> list[dict]:
    """li.search-product 가 사라진 경우, 상품 링크(/vp/products/) 기준으로 최대한 읽는다.

    취소선 정가는 extract_price 가 걷어내므로, 정가가 먼저 보이는 카드에서도 할인가를 읽는다.
    """
    items: list[dict] = []
    seen = set()
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href") or "")
        if "/vp/products/" not in href:
            continue
        if _href_is_ad(href):
            continue
        container = _card_container(anchor)
        title = _card_title(container) if isinstance(container, Tag) else ""
        if len(title) < 8:
            continue
        price = extract_price(container if isinstance(container, Tag) else anchor)
        if price <= 0:
            continue
        link = urljoin(BASE_URL + "/", href)
        if link in seen:
            continue
        seen.add(link)
        card_text = container.get_text(" ", strip=True) if isinstance(container, Tag) else title
        rocket = _has_rocket(container, card_text) if isinstance(container, Tag) else "로켓배송" in card_text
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
                "product_id": str((container.get("data-id") or container.get("data-product-id") or "") if isinstance(container, Tag) else ""),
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
    # 결과 카드가 뜰 때까지 기다린다(옛 화면 li.search-product, 개편 화면 li.ProductUnit_productUnit__*).
    wait_selector = "li.search-product, li[class*='ProductUnit_productUnit']"
    searcher = getattr(fetcher, "search_html", None)
    if callable(searcher):
        html = searcher("coupang", keyword, fallback_url=url, wait_selector=wait_selector)
    else:
        html = fetcher.html(url, wait_selector=wait_selector)
    return parse_search_html(html, limit=max_items)
