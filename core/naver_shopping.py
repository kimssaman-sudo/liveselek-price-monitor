"""네이버 쇼핑 검색 페이지에서 상품·가격·판매처를 읽어 오는 모듈.

네이버 공식 쇼핑 검색 API 가 2026-07-31 종료되어, 키 없이도 돌아가도록
검색 결과 페이지에 들어 있는 데이터(JSON)를 먼저 읽고, 안 되면 화면(HTML) 구조를 읽는다.

읽는 경로(막히면 다음 경로로 자동 재시도)
1. 쇼핑 검색  https://search.shopping.naver.com/search/all?query=검색어&sort=asc
2. 통합검색   https://search.naver.com/search.naver?where=nexearch&query=검색어  (검색 결과의 쇼핑 영역)
3. 모바일 쇼핑 https://msearch.shopping.naver.com/search/all?query=검색어&sort=price_asc

1번이 '자동 접속 확인(CAPTCHA)'·로그인 요구·접근 제한으로 막히면 2번 → 3번 순서로 다시 시도한다.
2번 통합검색은 상품 카드 8개 정도를 주지만 상품명·가격·판매처·링크·배송비가 모두 들어 있어
최저가 확인에는 충분하다.

상품 링크로는 네이버 경유 주소(``cr3.shopping.naver.com/v2/bridge/…``)를 쓰지 않는다.
네이버 검색을 거치지 않고 메일·새 탭에서 열면 '요청하신 주소가 올바른 요청이 아닙니다' 화면이
나오기 때문에, 판매처 실제 주소 → 카탈로그(``catalogMatchingId``) → 통합검색(상품명) 순서로
바로 열리는 주소를 고른다.
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from . import shipping

log = logging.getLogger(__name__)

BASE_URL = "https://search.shopping.naver.com"
SEARCH_URL = BASE_URL + "/search/all?query={query}&sort=asc"
#: 대안 2 — 네이버 통합검색(검색 결과 안의 쇼핑 영역).
NEXEARCH_URL = "https://search.naver.com/search.naver?where=nexearch&query={query}"
#: 대안 3 — 모바일 쇼핑.
MOBILE_SEARCH_URL = "https://msearch.shopping.naver.com/search/all?query={query}&sort=price_asc"
#: 각 경로를 읽었을 때 점검 기록에 남길 한 줄.
ROUTE_NOTE_NEXEARCH = "네이버 쇼핑이 막혀 통합검색(검색 결과의 쇼핑 영역)에서 읽었습니다."
ROUTE_NOTE_MOBILE = "네이버 쇼핑·통합검색이 막혀 모바일 쇼핑에서 읽었습니다."
#: 네이버가 상품 카드에 붙이는 경유(추적) 주소의 표시. 메일·새 탭처럼 네이버 검색을 거치지
#: 않고 열면 '요청하신 주소가 올바른 요청이 아닙니다' 화면이 나오므로 상품 링크로 쓰지 않는다.
BRIDGE_URL_MARKERS = ("cr3.shopping.naver.com", "/bridge/", "searchgate")

KNOWN_MALLS = [
    "11번가", "G마켓", "지마켓", "옥션", "쿠팡", "스마트스토어", "네이버", "SSG", "롯데온",
    "CJ온스타일", "위메프", "티몬", "인터파크", "홈플러스", "이마트", "마켓컬리", "컬리",
    "오늘의집", "무신사", "브랜드마켓", "신세계", "현대H몰", "GS샵", "공식스토어",
]


class NaverShoppingBlocked(Exception):
    """네이버가 접속을 막았거나 결과를 주지 않았을 때."""


class NaverShoppingParseError(Exception):
    """페이지는 받았지만 상품을 하나도 읽지 못했을 때."""


#: 네이버가 로그인 화면으로 넘겼을 때 사이드바 버튼을 정확히 알려 준다.
LOGIN_REQUIRED_MESSAGE = (
    "네이버 쇼핑이 로그인을 요구했습니다. 왼쪽 사이드바의 '네이버·쿠팡 로그인 창 열기'를 눌러 "
    "한 번만 로그인해 주세요."
)
#: 로그인 화면에만 있는 nid 주소(참고용). 쇼핑 페이지 머리말에도 늘 있으므로 이것만으로 판정하지 않는다.
LOGIN_MARKERS = ("nid.naver.com", "nidlogin")
#: 로그인 화면의 <title> 표시.
LOGIN_TITLE_MARKERS = ("로그인", "sign in")
#: 실제 로그인 **폼** 표시(``id``/``name``). 머리말의 '로그인(nid.naver.com/nidlogin.login)' 링크와는 다르다.
LOGIN_FORM_MARKERS = (
    'id="frmnidlogin"',
    "id='frmnidlogin'",
    'name="frmnidlogin"',
    "name='frmnidlogin'",
)
#: 로그인 화면으로 넘기는 폼·리다이렉트(주소 링크가 아니라 실제로 submit·이동하는 것).
LOGIN_REDIRECT_PATTERNS = (
    r"<form[^>]*nidlogin\.login",
    r"<meta[^>]+nidlogin\.login",
    r"location(?:\.href)?\s*=\s*['\"]?https?://nid\.naver\.com/nidlogin",
    r"location\.replace\(\s*['\"]?https?://nid\.naver\.com/nidlogin",
)
#: 상품 데이터 표시 — 이것이 있으면 로그인 안내가 섞여 있어도 결과를 쓴다.
PRODUCT_MARKERS = ('"productTitle"', '"productName"', "/catalog/")


def page_title(html: str, limit: int = 40) -> str:
    """페이지의 <title> 을 한 줄로 정리해 돌려준다. limit 글자를 넘으면 줄이고 '…' 를 붙인다.

    점검할 때 '지금 어떤 화면에 머물렀는지'(쇼핑 홈인지, 검색 결과인지)를 오류 메시지에 보여 주는 데 쓴다.
    """
    match = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    if not match:
        return ""
    title = re.sub(r"\s+", " ", match.group(1)).strip()
    if not title:
        return ""
    if limit and len(title) > int(limit):
        title = title[: max(1, int(limit) - 1)].rstrip() + "…"
    return title


def looks_like_login_page(html: str) -> bool:
    """로그인 화면으로 리다이렉트된 페이지인가.

    네이버 쇼핑 페이지에는 머리말에 '로그인(nid.naver.com)' 링크가 **늘** 들어 있고, 상품 목록이
    아직 그려지지 않은 홈·개편된 검색 결과에도 그 링크가 보인다. 그래서 nid 주소 문자열만으로
    로그인 화면이라 단정하지 않고,

    ① 실제 로그인 폼·리다이렉트(``frmNIDLogin``·``nidlogin.login``)가 있거나
    ② 제목이 로그인 화면(``… 로그인``·``Sign in``)일 때만

    로그인 화면으로 본다(상품 데이터가 이미 있으면 로그인 안내가 섞여 있어도 결과를 쓴다).
    예전에는 'nid 주소 + 상품 데이터 없음' 만으로 판정해서, 로그인을 마친 뒤에도 홈이나 새 화면
    구조의 검색 결과를 로그인 화면으로 오판해 '로그인을 요구했습니다' 오류가 계속 났다.
    """
    text = html or ""
    if any(marker in text for marker in PRODUCT_MARKERS):
        return False
    title = page_title(text, limit=0).lower()
    if any(marker in title for marker in LOGIN_TITLE_MARKERS):
        return True
    if not any(marker in text for marker in LOGIN_MARKERS):
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in LOGIN_FORM_MARKERS):
        return True
    return any(re.search(pattern, text, re.I) for pattern in LOGIN_REDIRECT_PATTERNS)


def search_url(keyword: str) -> str:
    return SEARCH_URL.format(query=quote(str(keyword).strip()))


def nexearch_url(keyword: str) -> str:
    """대안 2 — 네이버 통합검색 주소."""
    return NEXEARCH_URL.format(query=quote(str(keyword).strip()))


def mobile_search_url(keyword: str) -> str:
    """대안 3 — 모바일 쇼핑 검색 주소."""
    return MOBILE_SEARCH_URL.format(query=quote(str(keyword).strip()))


def _to_int(value) -> int:
    try:
        text = str(value).replace(",", "").replace("원", "").strip()
        if not text:
            return 0
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _js_unescape(text: str) -> str:
    """자바스크립트 문자열 안의 이스케이프를 풀어 준다(한글은 건드리지 않는다)."""
    text = text.replace("\\\\", "\x00")
    text = text.replace('\\"', '"').replace("\\n", "\n").replace("\\t", "\t").replace("\\/", "/")
    return text.replace("\x00", "\\")


def detect_block(html: str) -> str | None:
    head = html or ""
    lowered = head[:5000].lower()
    if looks_like_login_page(head):
        return LOGIN_REQUIRED_MESSAGE
    if "접근이 제한" in head or "비정상적인 접근" in head:
        return "네이버 쇼핑이 접속을 제한했습니다(접근 제한 안내). 잠시 뒤 다시 시도해 주세요."
    if "captcha" in lowered or "자동입력 방지" in head or "자동 접속 확인" in head[:5000]:
        return (
            "네이버 쇼핑이 자동 접속 확인(CAPTCHA)을 요구했습니다. 열린 크롬 창에서 확인을 한 번 풀어 주세요"
            "(설정의 '브라우저 창 보이기'가 꺼져 있으면 먼저 켜 주세요)."
        )
    return None


# ---------------------------------------------------------------- JSON 경로
def extract_next_data(html: str) -> dict | None:
    """<script id="__NEXT_DATA__"> 안의 JSON."""
    match = re.search(
        r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', html or "", re.S
    )
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def _walk_product_nodes(node, out: list, depth: int = 0) -> None:
    """JSON 안에서 상품처럼 생긴 덩어리를 모은다."""
    if depth > 40:
        return
    if isinstance(node, dict):
        has_title = "productTitle" in node or "productName" in node
        has_price = any(key in node for key in ("lowPrice", "price", "salePrice", "discountedSalePrice"))
        if has_title and has_price:
            out.append(node)
            return  # 이 덩어리 안의 하위 항목은 따로 세지 않는다
        for value in node.values():
            _walk_product_nodes(value, out, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _walk_product_nodes(value, out, depth + 1)


def _shipping_from_node(node: dict) -> int | None:
    """상품 JSON 덩어리에서 배송비를 읽는다. 못 읽으면 None.

    네이버 페이지 구조가 자주 바뀌므로 흔한 이름을 모두 살핀다.
    """
    if not isinstance(node, dict):
        return None
    for key in ("shippingFee", "deliveryFee", "shippingPrice", "deliveryPrice", "deliveryCharge", "shippingCost"):
        if key in node:
            fee = shipping.to_fee(node.get(key))
            if fee is not None:
                return fee
    for key in ("freeShipping", "isFreeShipping", "freeDelivery", "isFreeDelivery"):
        if node.get(key) is True:
            return 0
    for key in ("deliveryInfo", "deliveryInfoText", "delivery", "shippingInfo", "deliveryType", "shippingType"):
        value = node.get(key)
        if isinstance(value, str):
            fee = shipping.parse_shipping_text(value)
            if fee is not None:
                return fee
        elif isinstance(value, dict):
            for sub_key in ("shippingFee", "deliveryFee", "shippingPrice", "deliveryCharge", "fee", "price"):
                if sub_key in value:
                    fee = shipping.to_fee(value.get(sub_key))
                    if fee is not None:
                        return fee
            for sub_key in ("text", "description", "name", "type"):
                if isinstance(value.get(sub_key), str):
                    fee = shipping.parse_shipping_text(value[sub_key])
                    if fee is not None:
                        return fee
    return None


def _is_rocket_node(node: dict) -> bool:
    """상품 JSON 덩어리가 로켓배송 상품인가."""
    if not isinstance(node, dict):
        return False
    if node.get("rocket") is True or node.get("isRocket") is True:
        return True
    for key in ("deliveryType", "shippingType", "deliveryInfo", "deliveryInfoText", "badge", "badges", "tags"):
        value = node.get(key)
        if isinstance(value, str) and "로켓" in value:
            return True
        if isinstance(value, (list, tuple)) and any("로켓" in str(part) for part in value):
            return True
    return False


def _is_paid_node(node: dict) -> bool:
    """금액 없이 '유료배송'이라고만 적힌 상품인가."""
    if not isinstance(node, dict):
        return False
    for key in ("deliveryInfo", "deliveryInfoText", "delivery", "shippingInfo", "deliveryType", "shippingType"):
        value = node.get(key)
        if isinstance(value, str) and "유료" in value:
            return True
        if isinstance(value, dict):
            for sub_key in ("text", "description", "name", "type"):
                if isinstance(value.get(sub_key), str) and "유료" in value[sub_key]:
                    return True
    return False


def is_bridge_url(url) -> bool:
    """네이버 경유(cr3·bridge) 주소인가. 이런 주소는 외부에서 열면 오류 화면이 나온다."""
    text = str(url or "").strip().lower()
    if not text:
        return False
    return any(marker in text for marker in BRIDGE_URL_MARKERS)


def _usable_link(url) -> str:
    """http(s) 주소 가운데 외부에서도 그대로 열리는 것만 돌려준다(경유 주소는 빈 값)."""
    text = _ESCAPED_SLASH_RE.sub("/", str(url or "")).strip()
    if not re.match(r"(?i)^https?://", text):
        return ""
    if is_bridge_url(text):
        return ""
    return text


def _catalog_url(identifier) -> str:
    """네이버 가격비교 카탈로그 주소(카탈로그 번호일 때만). 일반 브라우저에서 바로 열린다."""
    text = str(identifier or "").strip()
    if text.isdigit() and int(text) > 0:
        return f"{BASE_URL}/catalog/{text}"
    return ""


def _search_result_url(title) -> str:
    """상품명으로 여는 네이버 통합검색 주소. 어떤 브라우저에서 열어도 오류가 나지 않는다."""
    word = _plain(title)
    if not word:
        return ""
    return NEXEARCH_URL.format(query=quote(word))


def _link_from_node(node: dict, title: str, product_id: str = "") -> str:
    """상품 덩어리(JSON)에서 외부에서 바로 열리는 상품 주소를 고른다.

    판매처 실제 주소 → 네이버 카탈로그(``catalogMatchingId``) → 통합검색(상품명) 순서이고,
    ``productClickUrl`` 처럼 네이버를 거치는 경유 주소는 쓰지 않는다. ``nvMid`` 는 카탈로그
    번호가 아닐 때가 있어(카탈로그 주소로 열면 '상품이 없습니다') 카탈로그 주소로 쓰지 않는다.
    """
    for key in ("productUrl", "mallProductUrl", "link", "crUrl", "productClickUrl"):
        value = node.get(key)
        if isinstance(value, dict):
            for sub in ("pcUrl", "mobileUrl", "url"):
                link = _usable_link(value.get(sub))
                if link:
                    return link
        else:
            link = _usable_link(value)
            if link:
                return link
    link = _catalog_url(node.get("catalogMatchingId"))
    if link:
        return link
    link = _search_result_url(title)
    if link:
        return link
    return _catalog_url(product_id)


def _item_from_node(node: dict) -> dict | None:
    title = _clean(node.get("productTitle") or node.get("productName") or node.get("name"))
    if not title:
        return None
    price = 0
    for key in ("lowPrice", "discountedSalePrice", "salePrice", "price", "mobilePrice"):
        price = _to_int(node.get(key))
        if price > 0:
            break
    if price <= 0:
        return None
    product_id = str(node.get("id") or node.get("productId") or "")
    mall = _clean(node.get("mallName"))
    if not mall:
        mall = "네이버(여러 판매처)" if _to_int(node.get("mallCount")) > 0 else "네이버"
    link = _link_from_node(node, title, product_id)
    rocket = _is_rocket_node(node)
    shipping_fee = _shipping_from_node(node)
    if rocket and shipping_fee is None:
        shipping_fee = 0
    return {
        "source": "naver",
        "mall": mall,
        "title": title,
        "price": price,
        "link": str(link),
        "product_id": product_id,
        "shipping_fee": shipping_fee,
        "rocket": rocket,
        "paid_shipping": _is_paid_node(node),
    }


def _items_from_json(html: str, limit: int) -> list[dict]:
    data = extract_next_data(html)
    if not data:
        return []
    nodes: list = []
    _walk_product_nodes(data, nodes)
    items = [item for item in (_item_from_node(node) for node in nodes) if item]
    return _dedupe(items)[:limit]


# ------------------------------------------------- RSC(스트리밍) 데이터 경로
def _rsc_text(html: str) -> str:
    """Next.js 가 조각조각 밀어 넣는 데이터(self.__next_f.push)를 이어 붙인다."""
    chunks = re.findall(r'self\.__next_f\.push\(\[\s*1\s*,\s*"(.*?)"\s*\]\)', html or "", re.S)
    if not chunks:
        return ""
    return _js_unescape("".join(chunks))


def _nearest(text: str, pattern: str, pos: int, span: int = 3000) -> re.Match | None:
    """pos 주변에서 가장 가까운 패턴 일치를 찾는다."""
    best = None
    best_dist = None
    for match in re.finditer(pattern, text):
        dist = abs(match.start() - pos)
        if dist > span:
            continue
        if best_dist is None or dist < best_dist:
            best, best_dist = match, dist
    return best


def _shipping_from_rsc(text: str, pos: int) -> tuple[int | None, bool]:
    """RSC 스트림에서 상품 위치(pos) 근처의 배송비·로켓배송 여부를 읽는다."""
    window = text[max(0, pos - 1500): pos + 1500]
    rocket = "로켓배송" in window or bool(_nearest(text, r'"isRocket"\s*:\s*true', pos, span=1500))
    fee_match = _nearest(
        text,
        r'"(?:shippingFee|deliveryFee|shippingPrice|deliveryCharge)"\s*:\s*"?([0-9]+)',
        pos,
        span=2000,
    )
    shipping_fee = shipping.to_fee(fee_match.group(1)) if fee_match else None
    if shipping_fee is None:
        info_match = _nearest(
            text,
            r'"(?:deliveryInfo|deliveryInfoText)"\s*:\s*"((?:[^"\\]|\\.)*)"',
            pos,
            span=2000,
        )
        if info_match:
            shipping_fee = shipping.parse_shipping_text(_js_unescape(info_match.group(1)))
    if shipping_fee is None and not rocket:
        shipping_fee = shipping.parse_shipping_text(window)
    if rocket and shipping_fee is None:
        shipping_fee = 0
    return shipping_fee, rocket


#: RSC 스트림에서 상품 주소를 찾는 모양(가까운 것부터 본다).
_RSC_LINK_PATTERNS = (
    r'"productUrl"\s*:\s*\{[^{}]*?"pcUrl"\s*:\s*"((?:[^"\\]|\\.)*)"',
    r'"productUrl"\s*:\s*"((?:[^"\\]|\\.)*)"',
    r'"(?:mallProductUrl|crUrl|link)"\s*:\s*"((?:[^"\\]|\\.)*)"',
)


def _rsc_link(text: str, pos: int, title: str, product_id: str) -> str:
    """RSC 스트림의 상품 위치(pos) 근처에서 외부에서 열리는 상품 주소를 고른다.

    경유(cr3·bridge) 주소는 건너뛰고, 없으면 상품명 통합검색 주소를 쓴다.
    """
    for pattern in _RSC_LINK_PATTERNS:
        match = _nearest(text, pattern, pos, span=2500)
        if not match:
            continue
        link = _usable_link(_js_unescape(match.group(1)))
        if link:
            return link
    return _search_result_url(title) or _catalog_url(product_id)


def _items_from_rsc(text: str, limit: int) -> list[dict]:
    if '"productTitle"' not in text:
        return []
    items: list[dict] = []
    for match in re.finditer(r'"productTitle"\s*:\s*"((?:[^"\\]|\\.)*)"', text):
        title = _clean(_js_unescape(match.group(1)))
        if not title:
            continue
        pos = match.start()
        price_match = _nearest(text, r'"(?:lowPrice|discountedSalePrice|salePrice)"\s*:\s*"?(\d+)', pos)
        price = _to_int(price_match.group(1)) if price_match else 0
        if price <= 0:
            continue
        mall_match = _nearest(text, r'"mallName"\s*:\s*"((?:[^"\\]|\\.)*)"', pos, span=2000)
        mall = _clean(_js_unescape(mall_match.group(1))) if mall_match else "네이버"
        id_match = _nearest(text, r'"id"\s*:\s*"?(\d{5,})', pos, span=1500)
        product_id = id_match.group(1) if id_match else ""
        link = _rsc_link(text, pos, title, product_id)
        shipping_fee, rocket = _shipping_from_rsc(text, pos)
        items.append(
            {
                "source": "naver",
                "mall": mall or "네이버",
                "title": title,
                "price": price,
                "link": link,
                "product_id": product_id,
                "shipping_fee": shipping_fee,
                "rocket": rocket,
                "paid_shipping": "유료배송" in text[max(0, pos - 1500): pos + 1500],
            }
        )
        if len(items) >= limit * 2:
            break
    return _dedupe(items)[:limit]


# ---------------------------------------------------------------- 화면 경로
def _items_from_dom(html: str, limit: int) -> list[dict]:
    soup = BeautifulSoup(html or "", "html.parser")
    items: list[dict] = []
    price_pattern = re.compile(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,9})\s*원")

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        if not re.search(r"/catalog/\d+|smartstore\.naver\.com|brand\.naver\.com|search\.shopping\.naver\.com/catalog", href):
            continue
        title = _clean(anchor.get_text(" ", strip=True))
        if len(title) < 6:
            continue

        node = anchor
        price = 0
        price_text = ""
        for _ in range(6):
            node = node.parent
            if node is None:
                break
            text = node.get_text(" ", strip=True)
            match = price_pattern.search(text)
            if match:
                price = _to_int(match.group(1))
                price_text = text
                break
        if price <= 0:
            continue

        mall = "네이버"
        for known in KNOWN_MALLS:
            if known in price_text:
                mall = known
                break

        shipping_fee = shipping.parse_shipping_text(price_text)
        rocket = "로켓배송" in price_text or "로켓 배송" in price_text
        if rocket and shipping_fee is None:
            shipping_fee = 0

        link = _usable_link(href if href.startswith("http") else BASE_URL + href)
        if not link:
            # 경유 주소(구조가 바뀌어 여기로 잡힌 경우)는 외부에서 열리지 않는다 → 상품명 검색 주소로 바꾼다.
            link = _search_result_url(title)
        items.append(
            {
                "source": "naver",
                "mall": mall,
                "title": title,
                "price": price,
                "link": link,
                "product_id": "",
                "shipping_fee": shipping_fee,
                "rocket": rocket,
                "paid_shipping": "유료배송" in price_text,
            }
        )
        if len(items) >= limit:
            break

    return _dedupe(items)


def _dedupe(items: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for item in items:
        key = (
            re.sub(r"\s+", "", item["title"]).lower(),
            int(item["price"]),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    result.sort(key=lambda it: it["price"])
    return result


# ---------------------------------------------------- 통합검색(대안 2) 경로
#: 통합검색 페이지에는 쇼핑 영역이 ``_INITIAL_STATE`` JSON 으로 통째로 들어 있다.
_INITIAL_STATE_RE = re.compile(r"_INITIAL_STATE\s*=\s*")
_TAG_RE = re.compile(r"<[^>]+>")
_ESCAPED_SLASH_RE = re.compile(r"\\u002[fF]|\\/")


def _plain(text) -> str:
    """'<mark>카이스 시티트럭</mark> 4종' → '카이스 시티트럭 4종' (태그·엔티티·이스케이프 제거)."""
    raw = str(text or "")
    raw = _ESCAPED_SLASH_RE.sub("/", raw)
    raw = _TAG_RE.sub("", raw)
    return _clean(html_lib.unescape(raw))


def _json_object_at(text: str, start: int) -> str | None:
    """text[start] 가 '{' 일 때 짝이 맞는 객체 문자열을 잘라 준다."""
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start: index + 1]
    return None


def extract_search_state(html: str) -> dict | None:
    """통합검색 페이지에 심어진 쇼핑 영역 JSON(``_INITIAL_STATE``)을 꺼낸다."""
    text = html or ""
    for match in _INITIAL_STATE_RE.finditer(text):
        head = text[max(0, match.start() - 240): match.start()]
        if "shopping" not in head:
            continue
        start = match.end()
        while start < len(text) and text[start] in " \t\r\n":
            start += 1
        if start >= len(text) or text[start] != "{":
            continue
        raw = _json_object_at(text, start)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _walk_search_cards(node, out: list, depth: int = 0) -> None:
    """통합검색 JSON 안에서 쇼핑 상품 카드(상품명 + 가격)를 모은다."""
    if depth > 40:
        return
    if isinstance(node, dict):
        has_price = any(key in node for key in ("discountedSalePrice", "salePrice", "lowPrice", "price"))
        if node.get("productName") and has_price:
            out.append(node)
            return
        for value in node.values():
            _walk_search_cards(value, out, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _walk_search_cards(value, out, depth + 1)


def _card_link(node: dict) -> str:
    """카드의 상품 주소 — 판매처 실제 주소 → 네이버 카탈로그 → 통합검색(상품명).

    ``productClickUrl``(cr3.shopping.naver.com/v2/bridge/…) 은 네이버를 거치는 경유 주소라
    메일·새 탭에서 열면 '요청하신 주소가 올바른 요청이 아닙니다'가 뜬다. 그래서 쓰지 않는다.
    """
    title = _plain(node.get("productName"))
    return _link_from_node(node, title, str(node.get("nvMid") or node.get("id") or ""))


def _card_price(node: dict) -> int:
    for key in ("discountedSalePrice", "salePrice", "lowPrice", "price", "mobilePrice"):
        price = _to_int(node.get(key))
        if price > 0:
            return price
    extra = node.get("shoppingExtraInfo")
    if isinstance(extra, dict):
        price = _to_int(extra.get("discountedKRWSalePrice"))
        if price > 0:
            return price
    return 0


def _card_shipping(node: dict) -> int | None:
    """카드의 배송비(0 = 무료, 읽지 못하면 None)."""
    info = node.get("productDeliveryInfo")
    if isinstance(info, dict) and "deliveryFee" in info:
        return shipping.to_fee(info.get("deliveryFee"))
    return None


def _item_from_search_card(node: dict) -> dict | None:
    title = _plain(node.get("productName"))
    if not title:
        return None
    price = _card_price(node)
    if price <= 0:
        return None
    mall = _clean(node.get("mallName"))
    if not mall:
        extra = node.get("shoppingExtraInfo")
        count = _to_int(extra.get("mallCount")) if isinstance(extra, dict) else _to_int(node.get("mallCount"))
        mall = "네이버(여러 판매처)" if count > 0 else "네이버"
    shipping_fee = _card_shipping(node)
    rocket = "로켓배송" in json.dumps(node, ensure_ascii=False)
    if rocket and shipping_fee is None:
        shipping_fee = 0
    product_id = str(node.get("nvMid") or node.get("catalogMatchingId") or node.get("id") or "")
    return {
        "source": "naver",
        "mall": mall,
        "title": title,
        "price": price,
        "link": _card_link(node),
        "product_id": product_id,
        "shipping_fee": shipping_fee,
        "rocket": rocket,
        "paid_shipping": bool(shipping_fee and shipping_fee > 0),
    }


def _items_from_search_state(html: str, limit: int) -> list[dict]:
    state = extract_search_state(html)
    if not state:
        return []
    nodes: list[dict] = []
    _walk_search_cards(state, nodes)
    items = [item for item in (_item_from_search_card(node) for node in nodes) if item]
    return _dedupe(items)[:limit]


#: 통합검색 쇼핑 카드의 상품 링크에 들어가는 표시.
_CARD_LINK_MARKERS = ("cr3.shopping.naver.com", "nv_mid=", "/catalog/")
_MALL_CLASS = "iMhVFYLc"


def _items_from_search_dom(html: str, limit: int) -> list[dict]:
    """JSON 이 없을 때(개편·지연 렌더링) 통합검색 쇼핑 카드의 HTML 을 읽는다."""
    soup = BeautifulSoup(html or "", "html.parser")
    items: list[dict] = []
    for node in soup.find_all("li"):
        link = ""
        for anchor in node.find_all("a", href=True):
            href = str(anchor["href"])
            if any(marker in href for marker in _CARD_LINK_MARKERS):
                link = href
                break
        if not link:
            continue

        title = ""
        mark = node.find("mark")
        if mark is not None and mark.parent is not None:
            title = _plain(mark.parent.get_text(" ", strip=True))
        if not title:
            image = node.find("img", alt=True)
            if image is not None:
                title = _plain(image.get("alt"))
        if len(title) < 2:
            continue

        text = _clean(node.get_text(" ", strip=True))
        # 배송비 앞부분에서 **마지막** 금액이 실제 판매가다(그 앞에 '할인 전 판매가'·정가가 온다).
        price_text = text.split("배송비")[0]
        prices = re.findall(r"([0-9][0-9,]{2,})\s*원", price_text)
        price = _to_int(prices[-1]) if prices else 0
        if price <= 0:
            continue

        mall = "네이버"
        mall_node = node.find(class_=lambda value: value and _MALL_CLASS in value)
        mall_text = _clean(mall_node.get_text(" ", strip=True)) if mall_node is not None else ""
        if mall_text:
            mall = "네이버(여러 판매처)" if mall_text.startswith("판매처") else mall_text

        shipping_fee = None
        fee_match = re.search(r"배송비\s*(무료|[0-9][0-9,]*)", text)
        if fee_match:
            found = fee_match.group(1)
            shipping_fee = 0 if found == "무료" else _to_int(found)

        rocket = "로켓배송" in text
        if rocket and shipping_fee is None:
            shipping_fee = 0
        link = _usable_link(link)
        if not link:
            # 통합검색 쇼핑 카드의 링크는 cr3.shopping.naver.com 경유 주소다.
            # 메일·새 탭에서 열면 '요청하신 주소가 올바른 요청이 아닙니다'가 뜨므로 상품명 검색 주소로 바꿔 준다.
            link = _search_result_url(title)
        items.append(
            {
                "source": "naver",
                "mall": mall,
                "title": title,
                "price": price,
                "link": link,
                "product_id": "",
                "shipping_fee": shipping_fee,
                "rocket": rocket,
                "paid_shipping": bool(shipping_fee and shipping_fee > 0),
            }
        )
        if len(items) >= limit:
            break
    return _dedupe(items)


def parse_nexearch_html(html: str, limit: int = 30) -> list[dict]:
    """네이버 통합검색 결과 HTML → 쇼핑 영역의 상품 목록(가격 오름차순)."""
    block = detect_block(html)
    if block:
        raise NaverShoppingBlocked(block)

    items = _items_from_search_state(html, limit)
    if not items:
        items = _items_from_search_dom(html, limit)
    if not items:
        title = page_title(html)
        found = f" (지금 페이지 제목: '{title}')" if title else ""
        raise NaverShoppingParseError(
            "네이버 통합검색에서 쇼핑 상품을 읽지 못했습니다" + found + ". "
            "검색 결과에 쇼핑 영역이 없거나, 통합검색 화면 구조가 바뀌었거나, 결과가 없을 수 있습니다."
        )
    return items


def parse_mobile_html(html: str, limit: int = 30) -> list[dict]:
    """네이버 모바일 쇼핑(msearch) 검색 결과 HTML → 상품 목록(가격 오름차순).

    모바일 쇼핑도 데스크톱과 같은 React 데이터(``__NEXT_DATA__``·스트리밍 JSON)를 쓰므로
    쇼핑 검색과 같은 읽기 순서(JSON → 스트리밍 JSON → 화면)를 그대로 쓴다.
    """
    block = detect_block(html)
    if block:
        raise NaverShoppingBlocked(block)

    items = _items_from_json(html, limit)
    if not items:
        items = _items_from_rsc(_rsc_text(html), limit)
    if not items:
        items = _items_from_dom(html, limit)
    if not items:
        title = page_title(html)
        found = f" (지금 페이지 제목: '{title}')" if title else ""
        raise NaverShoppingParseError(
            "네이버 모바일 쇼핑 페이지에서 상품을 읽지 못했습니다" + found + ". "
            "로그인 화면으로 넘어갔거나, 화면 구조가 바뀌었거나, 결과가 없을 수 있습니다."
        )
    return items


# ---------------------------------------------------------------- 공개 함수
def parse_search_html(html: str, limit: int = 30) -> list[dict]:
    """검색 결과 페이지 HTML → 상품 목록(가격 오름차순)."""
    block = detect_block(html)
    if block:
        raise NaverShoppingBlocked(block)

    items = _items_from_json(html, limit)
    if not items:
        items = _items_from_rsc(_rsc_text(html), limit)
    if not items:
        items = _items_from_dom(html, limit)
    if not items:
        # 지금 어떤 화면에 머물렀는지(쇼핑 홈·검색 결과·다른 구조) 바로 알 수 있게 제목을 함께 보여 준다.
        title = page_title(html)
        found = f" (지금 페이지 제목: '{title}')" if title else ""
        raise NaverShoppingParseError(
            "네이버 쇼핑 페이지에서 상품을 읽지 못했습니다" + found + ". "
            "검색 결과로 넘어가지 않고 쇼핑 홈에 머물렀거나, 결과 화면 구조가 바뀌었거나, 결과가 없을 수 있습니다."
        )
    return items


def _fetch_search(fetcher, site: str, keyword: str, url: str) -> str:
    """검색창 흐름(사람과 같은 동작)으로 HTML 을 가져온다."""
    searcher = getattr(fetcher, "search_html", None)
    if callable(searcher):
        return searcher(site, keyword, fallback_url=url)
    return fetcher.html(url)


def _fetch_direct(fetcher, url: str) -> str:
    """주소로 바로 들어가 HTML 을 가져온다(검색창이 로그인으로 튀는 모바일 쇼핑용)."""
    direct = getattr(fetcher, "fetch_direct", None)
    if callable(direct):
        return direct(url)
    return fetcher.html(url)


def _failure_message(failures: list[tuple[str, str]]) -> str:
    head = "네이버 쇼핑·통합검색·모바일 쇼핑 어느 경로에서도 상품을 읽지 못했습니다. "
    messages = []
    for _name, message in failures:
        if message not in messages:
            messages.append(message)
    if len(messages) == 1:  # 브라우저 자체를 못 열었을 때처럼 세 경로가 같은 이유로 막힌 경우
        return head + messages[0]
    return head + " / ".join(f"{name}: {message}" for name, message in failures)


def search(keyword: str, fetcher, limit: int = 30, notes: list | None = None) -> list[dict]:
    """검색어로 네이버 상품을 받아 파싱한다.

    fetcher 는 browser.PageFetcher 처럼 .search_html(site, keyword, ...) 또는 .html(url) 을 가진 객체.
    search_html 이 있으면 검색창에 직접 입력해 검색하고(사람과 같은 동작), 없으면 검색 주소로 바로 들어간다.

    쇼핑 검색이 막히면(CAPTCHA·로그인 요구·접근 제한·화면 구조 변경) 포기하지 않고
    통합검색 → 모바일 쇼핑 순서로 자동 재시도한다. 어느 경로로 읽었는지는
    ``notes`` 목록에 한 줄씩 덧붙인다(점검 기록용).
    """
    word = str(keyword or "").strip()
    if not word:
        return []

    routes = (
        ("네이버 쇼핑", lambda: _fetch_search(fetcher, "naver", word, search_url(word)), parse_search_html, ""),
        (
            "네이버 통합검색",
            lambda: _fetch_search(fetcher, "naver_search", word, nexearch_url(word)),
            parse_nexearch_html,
            ROUTE_NOTE_NEXEARCH,
        ),
        (
            "네이버 모바일 쇼핑",
            lambda: _fetch_direct(fetcher, mobile_search_url(word)),
            parse_mobile_html,
            ROUTE_NOTE_MOBILE,
        ),
    )

    failures: list[tuple[str, str]] = []
    for name, fetch, parse, note in routes:
        try:
            items = parse(fetch(), limit=limit)
        except Exception as exc:  # 막힘·구조 변경·브라우저 오류 모두 다음 경로로 넘어간다
            message = str(exc) or type(exc).__name__
            log.warning("네이버 %s 경로 실패: %s", name, message)
            failures.append((name, message))
            continue
        if not items:
            failures.append((name, "상품이 없습니다."))
            continue
        if note and notes is not None:
            notes.append(note)
        return items

    raise NaverShoppingBlocked(_failure_message(failures))
