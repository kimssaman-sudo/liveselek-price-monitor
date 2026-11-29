import json

import pytest

from core import naver_shopping


def test_parse_next_data_page(fixture_html):
    items = naver_shopping.parse_search_html(fixture_html("naver_next_data.html"))
    prices = [item["price"] for item in items]
    assert prices == [15800, 32800, 41500]          # 가격 0 인 상품은 빠지고 오름차순
    by_price = {item["price"]: item for item in items}
    assert by_price[32800]["title"].startswith("샤오미 미지아")
    assert by_price[32800]["mall"] == "네이버(여러 판매처)"
    assert by_price[41500]["mall"] == "11번가"
    assert by_price[41500]["link"] == "https://www.11st.co.kr/products/1234567890"


def test_parse_next_data_reads_shipping_fee_and_rocket(fixture_html):
    items = naver_shopping.parse_search_html(fixture_html("naver_delivery_next_data.html"))
    by_price = {item["price"]: item for item in items}

    assert by_price[29800]["shipping_fee"] == 0          # '무료배송' 문구
    assert by_price[31000]["shipping_fee"] == 3000       # deliveryFee
    assert by_price[32000]["rocket"] is True             # '로켓배송' 문구
    assert by_price[32000]["shipping_fee"] == 0
    assert by_price[33000]["shipping_fee"] is None       # 미표기
    assert by_price[34000]["shipping_fee"] == 2500       # 중첩 deliveryInfo.text


def test_parse_dom_reads_free_shipping_text():
    html = """
    <html><body>
      <div class="card">
        <a href="/catalog/777">LG전자 무선 청소기 A9 리퍼브 아님</a>
        <span class="price">32,800원</span>
        <span class="mall">11번가</span>
        <span class="delivery">무료배송</span>
      </div>
      <div class="card">
        <a href="/catalog/778">삼성 무선 청소기 배송비 상품</a>
        <span class="price">29,900원</span>
        <span class="delivery">배송비 3,000원</span>
      </div>
    </body></html>
    """
    items = naver_shopping.parse_search_html(html)
    by_price = {item["price"]: item for item in items}
    assert by_price[32800]["shipping_fee"] == 0
    assert by_price[29900]["shipping_fee"] == 3000


def test_parse_rsc_reads_rocket_and_fee():
    payload = json.dumps(
        {
            "item": {
                "id": "81234567890",
                "productTitle": "쿠팡 로켓배송 무선 청소기",
                "lowPrice": 32800,
                "mallName": "쿠팡",
                "isRocket": True,
                "crUrl": "https://search.shopping.naver.com/catalog/81234567890",
            }
        },
        ensure_ascii=False,
    )
    escaped = payload.replace("\\", "\\\\").replace('"', '\\"')
    html = f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'

    items = naver_shopping.parse_search_html(html)
    assert items[0]["rocket"] is True
    assert items[0]["shipping_fee"] == 0


def test_parse_rsc_stream_chunks():
    payload = json.dumps(
        {
            "item": {
                "id": "81234567890",
                "productTitle": "샤오미 미지아 무선 핸디 청소기",
                "lowPrice": 32800,
                "mallName": "스마트스토어",
                "crUrl": "https://search.shopping.naver.com/catalog/81234567890",
            }
        },
        ensure_ascii=False,
    )
    escaped = payload.replace("\\", "\\\\").replace('"', '\\"')
    html = f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'

    items = naver_shopping.parse_search_html(html)
    assert len(items) == 1
    assert items[0]["price"] == 32800
    assert items[0]["mall"] == "스마트스토어"
    assert items[0]["title"] == "샤오미 미지아 무선 핸디 청소기"


def test_parse_dom_fallback():
    html = """
    <html><body>
      <div class="card">
        <a href="/catalog/999">LG전자 무선 청소기 A9 공식 리퍼브 아님</a>
        <span class="price">32,800원</span>
        <span class="mall">11번가</span>
      </div>
    </body></html>
    """
    items = naver_shopping.parse_search_html(html)
    assert len(items) == 1
    assert items[0]["price"] == 32800
    assert items[0]["mall"] == "11번가"
    assert items[0]["link"] == "https://search.shopping.naver.com/catalog/999"


def test_blocked_page_raises(fixture_html):
    with pytest.raises(naver_shopping.NaverShoppingBlocked):
        naver_shopping.parse_search_html(fixture_html("naver_blocked.html"))


def test_unreadable_page_raises_parse_error():
    with pytest.raises(naver_shopping.NaverShoppingParseError):
        naver_shopping.parse_search_html("<html><body><p>그냥 빈 페이지</p></body></html>")


def test_search_url_encodes_keyword():
    url = naver_shopping.search_url("무선 청소기")
    assert url.startswith("https://search.shopping.naver.com/search/all?query=")
    assert "sort=asc" in url


# ---------------------------------------------------------------- 로그인 화면 감지
LOGIN_PAGE = """
<!DOCTYPE html>
<html lang="ko">
<head><title>네이버 : 로그인</title></head>
<body>
  <div id="container">
    <h1>네이버 로그인</h1>
    <form id="log.login" action="https://nid.naver.com/nidlogin.login?svctype=262144" method="post">
      <input id="id" name="id"><input id="pw" name="pw" type="password">
      <button type="submit">로그인</button>
      <a href="https://nid.naver.com/nidlogin.login?mode=form">로그인 상태 유지</a>
    </form>
  </div>
</body>
</html>
"""


def test_detect_block_reports_naver_login_page():
    message = naver_shopping.detect_block(LOGIN_PAGE)
    assert message == naver_shopping.LOGIN_REQUIRED_MESSAGE
    assert "로그인을 요구했습니다" in message
    assert "'네이버·쿠팡 로그인 창 열기'" in message
    assert "한 번만 로그인" in message


def test_login_page_raises_with_actionable_message():
    with pytest.raises(naver_shopping.NaverShoppingBlocked) as caught:
        naver_shopping.parse_search_html(LOGIN_PAGE)
    assert "로그인 창 열기" in str(caught.value)


def test_login_page_detected_without_title():
    html = '<html><body><form action="/nidlogin.login"></form><a href="https://nid.naver.com/x">링크</a></body></html>'
    assert naver_shopping.detect_block(html) == naver_shopping.LOGIN_REQUIRED_MESSAGE


def test_normal_results_page_with_login_link_is_not_mistaken(fixture_html):
    """검색 결과 페이지 머리말에도 '로그인' 링크가 늘 있으므로, 상품이 있으면 로그인 화면이 아니다."""
    html = fixture_html("naver_next_data.html").replace(
        '<head><meta charset="utf-8">',
        '<head><meta charset="utf-8"><link rel="stylesheet" href="https://nid.naver.com/font.css">'
        '<a class="login" href="https://nid.naver.com/nidlogin.login?url=search">로그인</a>',
    )
    assert 'nid.naver.com' in html
    assert naver_shopping.detect_block(html) is None
    items = naver_shopping.parse_search_html(html)
    assert len(items) == 3


def test_login_page_with_products_is_parsed_normally(fixture_html):
    """쿠키가 살아 있어 로그인 안내와 결과가 함께 왔으면 결과를 쓴다."""
    html = fixture_html("naver_next_data.html").replace(
        "<body>", "<body><a href=\"https://nid.naver.com/nidlogin.login\">로그인</a>"
    )
    assert naver_shopping.looks_like_login_page(html) is False


def test_real_naver_login_redirect_page(fixture_html):
    """2026-11-29 실제로 받은 페이지: 쿠키 없이 접속하면 title 'NAVER 로그인' 으로 넘어간다."""
    html = fixture_html("naver_login_redirect.html")
    assert "NAVER 로그인" in html
    assert naver_shopping.looks_like_login_page(html) is True
    assert naver_shopping.detect_block(html) == naver_shopping.LOGIN_REQUIRED_MESSAGE
    with pytest.raises(naver_shopping.NaverShoppingBlocked) as caught:
        naver_shopping.parse_search_html(html)
    assert "'네이버·쿠팡 로그인 창 열기'" in str(caught.value)


def test_english_login_title_is_detected_without_nid_marker():
    html = "<html><head><title>NAVER 로그인</title></head><body><div>로그인</div></body></html>"
    assert naver_shopping.looks_like_login_page(html) is True


# ---------------------------------------------------------------- 거짓 로그인 오판 방지
SHOPPING_HOME = """
<!DOCTYPE html>
<html lang="ko">
<head><title>네이버 쇼핑</title></head>
<body>
  <header class="header">
    <a class="link_login" href="https://nid.naver.com/nidlogin.login?mode=form&url=https%3A%2F%2Fshopping.naver.com">로그인</a>
    <a class="link_cart" href="https://nid.naver.com/nidlogin.login?mode=form&url=%2Fcart">장바구니</a>
  </header>
  <main id="__next"><div class="home">오늘의 쇼핑</div></main>
</body>
</html>
"""

#: 2026년 개편된 검색 결과 화면(상품 링크에 /catalog/·productTitle 이 없는 구조).
NEW_DOM_RESULTS = """
<html lang="ko">
<head><title>무선 청소기 : 네이버쇼핑</title></head>
<body>
  <header><a href="https://nid.naver.com/nidlogin.login?mode=form">로그인</a></header>
  <ul class="product_list">
    <li class="item"><a href="/products/12345">LG전자 무선 청소기</a><span>32,800원</span></li>
    <li class="item"><a href="/products/12346">삼성 무선 청소기</a><span>41,500원</span></li>
  </ul>
</body>
</html>
"""


def test_shopping_home_with_header_login_link_is_not_login_page():
    """쇼핑 홈에는 늘 '로그인(nid.naver.com)' 링크가 있지만 홈은 로그인 화면이 아니다."""
    assert "nid.naver.com" in SHOPPING_HOME
    assert naver_shopping.looks_like_login_page(SHOPPING_HOME) is False
    assert naver_shopping.detect_block(SHOPPING_HOME) is None


def test_new_search_dom_with_login_link_is_not_login_page():
    """개편된 검색 결과 DOM(productTitle·/catalog/ 없음)도 로그인 화면으로 오판하지 않는다."""
    assert "productTitle" not in NEW_DOM_RESULTS
    assert "/catalog/" not in NEW_DOM_RESULTS
    assert naver_shopping.looks_like_login_page(NEW_DOM_RESULTS) is False
    assert naver_shopping.detect_block(NEW_DOM_RESULTS) is None


def test_unreadable_page_error_shows_page_title():
    """어느 화면에 머물렀는지 바로 알 수 있게 오류 메시지에 페이지 제목을 담는다."""
    with pytest.raises(naver_shopping.NaverShoppingParseError) as caught:
        naver_shopping.parse_search_html(SHOPPING_HOME)
    message = str(caught.value)
    assert "네이버 쇼핑" in message
    assert "지금 페이지 제목" in message


def test_unreadable_page_error_title_is_shortened():
    long_title = "무선 청소기 검색 결과 " * 8
    html = f"<html><head><title>{long_title}</title></head><body><p>{'결과 화면 ' * 120}</p></body></html>"

    title = naver_shopping.page_title(html)
    assert len(title) <= 40
    assert title.endswith("…")

    with pytest.raises(naver_shopping.NaverShoppingParseError) as caught:
        naver_shopping.parse_search_html(html)
    assert title in str(caught.value)


def test_error_without_title_has_no_empty_quotes():
    with pytest.raises(naver_shopping.NaverShoppingParseError) as caught:
        naver_shopping.parse_search_html("<html><body><p>그냥 빈 페이지</p></body></html>")
    assert "지금 페이지 제목" not in str(caught.value)


def test_login_page_detected_by_nid_login_form():
    html = (
        '<html><head><title>네이버</title></head><body>'
        '<form id="frmNIDLogin" action="https://nid.naver.com/nidlogin.login"></form>'
        "</body></html>"
    )
    assert naver_shopping.looks_like_login_page(html) is True
    assert naver_shopping.detect_block(html) == naver_shopping.LOGIN_REQUIRED_MESSAGE


def test_login_title_without_naver_word_is_detected():
    assert naver_shopping.looks_like_login_page("<html><head><title>로그인</title></head><body></body></html>") is True
    assert naver_shopping.looks_like_login_page("<html><head><title>Sign in - NAVER</title></head><body></body></html>") is True


def test_page_with_products_is_not_login_even_if_title_mentions_login(fixture_html):
    """상품 데이터가 있으면 제목에 '로그인' 글자가 섞여도 결과를 쓴다(로그인 안내가 섞인 경우)."""
    html = fixture_html("naver_next_data.html").replace(
        "무선 청소기 : 네이버 쇼핑", "로그인 후 무선 청소기 : 네이버 쇼핑"
    )
    assert "로그인" in naver_shopping.page_title(html)
    assert naver_shopping.looks_like_login_page(html) is False


def test_shopping_page_title_with_search_word_is_not_login():
    html = (
        '<html><head><title>무선 청소기 : 네이버 쇼핑</title></head><body>'
        '<a href="https://nid.naver.com/nidlogin.login">로그인</a></body></html>'
    )
    assert naver_shopping.looks_like_login_page(html) is False



# ---------------------------------------------------------------- 대안 2: 통합검색
CAPTCHA_PAGE = """
<html><head><title>네이버</title></head>
<body><h1>자동 접속 확인</h1><p>보안 확인을 위해 아래 확인 절차를 진행해 주세요.</p></body></html>
"""


class FakeFetcher:
    """경로별로 다른 HTML 을 돌려주는 가짜 브라우저(막힘은 예외로)."""

    def __init__(self, shopping=None, nexearch=None, mobile=None):
        self.shopping = shopping
        self.nexearch = nexearch
        self.mobile = mobile
        self.search_calls = []
        self.direct_urls = []

    def search_html(self, site, keyword, fallback_url=None, **kwargs):
        self.search_calls.append(site)
        page = {"naver": self.shopping, "naver_search": self.nexearch}.get(site)
        if isinstance(page, Exception):
            raise page
        if isinstance(page, str):
            return page
        raise AssertionError(f"부르면 안 되는 경로입니다: {site}")

    def fetch_direct(self, url):
        self.direct_urls.append(url)
        if isinstance(self.mobile, Exception):
            raise self.mobile
        if isinstance(self.mobile, str):
            return self.mobile
        raise AssertionError("부르면 안 되는 경로입니다: 모바일 쇼핑")


def test_nexearch_url_encodes_keyword():
    url = naver_shopping.nexearch_url("무선 청소기")
    assert url.startswith("https://search.naver.com/search.naver?where=nexearch&query=")
    assert "%EB%AC%B4%EC%84%A0%20%EC%B2%AD%EC%86%8C%EA%B8%B0" in url


def test_parse_nexearch_reads_cards_from_embedded_state(fixture_html):
    items = naver_shopping.parse_nexearch_html(fixture_html("naver_nexearch.html"))
    assert [item["price"] for item in items] == [19800, 19800, 24740, 31960]

    catalog = items[0]
    assert catalog["title"] == "카이스 시티트럭 4종 세트"       # <mark> 태그·이스케이프가 남지 않는다
    assert catalog["mall"] == "네이버(여러 판매처)"              # 판매처 25곳
    assert catalog["shipping_fee"] == 0
    assert catalog["product_id"] == "62445931003"
    # 묶음 카드의 productClickUrl(cr3 경유)은 쓰지 않고, 바로 열리는 카탈로그 주소를 쓴다.
    assert catalog["link"] == "https://search.shopping.naver.com/catalog/62445931003"

    coupang = items[1]
    assert coupang["mall"] == "쿠팡"
    assert coupang["link"].startswith("https://link-web.coupang.com/")   # 판매처 실제 주소를 쓴다

    paid = items[3]
    assert paid["shipping_fee"] == 3000                         # deliveryFee
    assert paid["paid_shipping"] is True


def test_parse_nexearch_dom_variant_uses_discounted_price(fixture_html):
    items = naver_shopping.parse_nexearch_html(fixture_html("naver_nexearch_dom.html"))
    by_price = {item["price"]: item for item in items}
    assert set(by_price) == {19800, 31960, 33510}              # '할인 전 판매가'가 아니라 판매가
    assert by_price[33510]["mall"] == "롯데ON"
    assert by_price[33510]["shipping_fee"] == 3500
    assert by_price[33510]["title"] == "[하하컴퍼니] 카이스 시티트럭 4종 세트"
    assert by_price[19800]["mall"] == "네이버(여러 판매처)"


def test_parse_nexearch_without_shopping_section_raises_parse_error():
    html = "<html><head><title>없는상품 : 네이버 검색</title></head><body><p>결과가 없습니다</p></body></html>"
    with pytest.raises(naver_shopping.NaverShoppingParseError) as caught:
        naver_shopping.parse_nexearch_html(html)
    assert "통합검색" in str(caught.value)
    assert "네이버 검색" in str(caught.value)


# ---------------------------------------------------------------- 링크: 네이버 경유(cr3) 제외
#: 메일·새 탭에서 그대로 열면 '요청하신 주소가 올바른 요청이 아닙니다'가 뜨는 경유 주소.
CR3_LINK = "https://cr3.shopping.naver.com/v2/bridge/searchGate?nv_mid=62445931003&cat_id=50004212"


def _assert_no_bridge_links(items):
    for item in items:
        assert item["link"], f"{item['title']}: 링크가 비었습니다"
        assert "cr3.shopping.naver.com" not in item["link"], item["link"]
        assert "/bridge/" not in item["link"], item["link"]
        assert "searchGate" not in item["link"], item["link"]


def test_bridge_url_detection():
    assert naver_shopping.is_bridge_url(CR3_LINK) is True
    assert naver_shopping.is_bridge_url("https://cr3.shopping.naver.com/v2/bridge/searchGate?nv_mid=1") is True
    assert naver_shopping.is_bridge_url("https://search.shopping.naver.com/catalog/62445931003") is False
    assert naver_shopping.is_bridge_url("https://link-web.coupang.com/re3/PCSNAVERPCSDP?pageKey=1") is False
    assert naver_shopping.is_bridge_url("https://link.gmarket.co.kr/gate/pcs?item-no=1") is False
    assert naver_shopping.is_bridge_url("") is False


def test_nexearch_cards_never_link_through_cr3(fixture_html):
    """묶음 카드·판매처 카드 모두 메일에서 눌러도 열리는 주소를 쓴다."""
    items = naver_shopping.parse_nexearch_html(fixture_html("naver_nexearch.html"))
    _assert_no_bridge_links(items)
    by_id = {item["product_id"]: item for item in items}
    assert by_id["62445931003"]["link"] == "https://search.shopping.naver.com/catalog/62445931003"


def test_nexearch_dom_cards_replace_cr3_with_search_page(fixture_html):
    """JSON 이 없어 화면(HTML)에서 읽은 카드도 경유 주소 대신 통합검색 주소를 쓴다."""
    items = naver_shopping.parse_nexearch_html(fixture_html("naver_nexearch_dom.html"))
    _assert_no_bridge_links(items)
    by_price = {item["price"]: item for item in items}
    assert by_price[19800]["link"] == naver_shopping.nexearch_url("카이스 시티트럭 4종 세트")
    assert by_price[33510]["link"] == naver_shopping.nexearch_url("[하하컴퍼니] 카이스 시티트럭 4종 세트")


def test_card_link_uses_catalog_for_bundle_card():
    node = {"nvMid": 62445931003, "catalogMatchingId": 62445931003,
            "productName": "<mark>카이스 시티트럭</mark> 4종 세트",
            "productUrl": {"pcUrl": "", "mobileUrl": ""},
            "productClickUrl": {"pcUrl": CR3_LINK}}
    assert naver_shopping._card_link(node) == "https://search.shopping.naver.com/catalog/62445931003"


def test_card_link_with_only_nv_mid_uses_search_page():
    """nv_mid 는 카탈로그 번호가 아닐 때가 있다(catalog/{nv_mid} 는 '상품이 없습니다').

    그런 카드는 상품명으로 여는 통합검색 주소를 쓴다.
    """
    node = {"nvMid": 91399529153, "productName": "<mark>카이스 시티트럭</mark> 4종 세트 트럭세트",
            "productClickUrl": {"pcUrl": CR3_LINK}}
    assert naver_shopping._card_link(node) == naver_shopping.nexearch_url("카이스 시티트럭 4종 세트 트럭세트")


def test_card_link_prefers_mall_product_url():
    node = {"nvMid": 62580285825, "productName": "하하컴퍼니 카이스 시티트럭 중장비 4종 세트",
            "productUrl": {"pcUrl": "https://link-web.coupang.com/re3/PCSNAVERPCSDP?pageKey=7797360175"},
            "productClickUrl": {"pcUrl": CR3_LINK}}
    assert naver_shopping._card_link(node).startswith("https://link-web.coupang.com/")


def test_search_cards_from_json_replace_cr3_link():
    state_html = (
        '<html><head><title>카이스 시티트럭 : 네이버 검색</title></head><body><script>'
        'naver.search.ext.newshopping["shopping"]._INITIAL_STATE={"initProps":{"pagedSlot":[{"slots":['
        '{"slotType":"CARD","data":{"nvMid":91399529153,"productName":"카이스 시티트럭 4종 세트 트럭세트",'
        '"productClickUrl":{"pcUrl":"' + CR3_LINK.replace("&", "&") + '"},"discountedSalePrice":31960}}'
        ']}]}}</script></body></html>'
    )
    items = naver_shopping.parse_nexearch_html(state_html)
    _assert_no_bridge_links(items)
    assert items[0]["link"] == naver_shopping.nexearch_url("카이스 시티트럭 4종 세트 트럭세트")


def test_next_data_item_skips_bridge_cr_url():
    """쇼핑 검색의 JSON 에 cr3 경유 주소가 들어와도 카탈로그 주소로 바꿔 준다."""
    payload = {
        "props": {"pageProps": {"list": [{"type": "catalog", "item": {
            "id": "81234567890", "productTitle": "샤오미 미지아 무선 핸디 청소기",
            "lowPrice": 32800, "mallCount": 7, "crUrl": CR3_LINK,
        }}]}}
    }
    html = '<html><body><script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        payload, ensure_ascii=False
    ) + "</script></body></html>"
    items = naver_shopping.parse_search_html(html)
    _assert_no_bridge_links(items)
    assert items[0]["link"] == naver_shopping.nexearch_url("샤오미 미지아 무선 핸디 청소기")


def test_rsc_item_skips_bridge_cr_url():
    payload = json.dumps(
        {
            "item": {
                "id": "91399529153",
                "productTitle": "샤오미 미지아 무선 핸디 청소기",
                "lowPrice": 32800,
                "mallName": "쿠팡",
                "crUrl": CR3_LINK,
            }
        },
        ensure_ascii=False,
    )
    escaped = payload.replace("\\", "\\\\").replace('"', '\\"')
    html = f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'

    items = naver_shopping.parse_search_html(html)
    _assert_no_bridge_links(items)
    assert items[0]["link"] == naver_shopping.nexearch_url("샤오미 미지아 무선 핸디 청소기")


def test_parse_nexearch_captcha_is_reported_as_blocked():
    with pytest.raises(naver_shopping.NaverShoppingBlocked) as caught:
        naver_shopping.parse_nexearch_html(CAPTCHA_PAGE)
    assert "자동 접속 확인" in str(caught.value)


# ---------------------------------------------------------------- 대안 3: 모바일 쇼핑
def test_mobile_search_url_asks_for_price_ascending():
    url = naver_shopping.mobile_search_url("카이스 시티트럭")
    assert url.startswith("https://msearch.shopping.naver.com/search/all?query=")
    assert "sort=price_asc" in url


def test_parse_mobile_reads_products(fixture_html):
    items = naver_shopping.parse_mobile_html(fixture_html("naver_mobile_next_data.html"))
    assert [item["price"] for item in items] == [19800, 24740]    # 가격 0 인 상품은 빠진다
    assert items[0]["mall"] == "네이버(여러 판매처)"
    assert items[1]["mall"] == "G마켓"


def test_parse_mobile_login_redirect_is_blocked(fixture_html):
    with pytest.raises(naver_shopping.NaverShoppingBlocked) as caught:
        naver_shopping.parse_mobile_html(fixture_html("naver_login_redirect.html"))
    assert "로그인 창 열기" in str(caught.value)


# ---------------------------------------------------------------- 1순위: 통합검색
def test_search_reads_nexearch_first_without_touching_shopping(fixture_html):
    """1순위는 통합검색 — 쇼핑 검색 화면(CAPTCHA 45초 대기)은 아예 열지 않는다."""
    fetcher = FakeFetcher(shopping=None, nexearch=fixture_html("naver_nexearch.html"))

    items = naver_shopping.search("카이스 시티트럭", fetcher)

    assert [item["price"] for item in items] == [19800, 19800, 24740, 31960]
    assert fetcher.search_calls == ["naver_search"]
    assert fetcher.direct_urls == []


def test_search_does_not_add_a_route_note(fixture_html):
    """'쇼핑이 막혀 통합검색에서 읽었습니다' 같은 경로 안내는 이제 남기지 않는다."""
    fetcher = FakeFetcher(nexearch=fixture_html("naver_nexearch.html"))

    items = naver_shopping.search("카이스 시티트럭", fetcher)

    assert items
    assert not hasattr(naver_shopping, "ROUTE_NOTE_NEXEARCH")
    assert not hasattr(naver_shopping, "ROUTE_NOTE_MOBILE")
    with pytest.raises(TypeError):
        naver_shopping.search("카이스 시티트럭", fetcher, notes=[])


def test_search_falls_back_to_mobile_when_nexearch_is_blocked(fixture_html):
    fetcher = FakeFetcher(
        nexearch=CAPTCHA_PAGE,
        mobile=fixture_html("naver_mobile_next_data.html"),
    )

    items = naver_shopping.search("카이스 시티트럭", fetcher)

    assert [item["price"] for item in items] == [19800, 24740]
    assert fetcher.search_calls == ["naver_search"]
    assert len(fetcher.direct_urls) == 1
    assert "sort=price_asc" in fetcher.direct_urls[0]


def test_search_falls_back_when_nexearch_structure_is_unknown(fixture_html):
    """CAPTCHA 가 아니라 '읽지 못한 화면'이어도 모바일 쇼핑으로 한 번 더 시도한다."""
    fetcher = FakeFetcher(
        nexearch="<html><body><p>그냥 빈 페이지</p></body></html>",
        mobile=fixture_html("naver_mobile_next_data.html"),
    )

    items = naver_shopping.search("카이스 시티트럭", fetcher)

    assert items
    assert fetcher.search_calls == ["naver_search"]
    assert len(fetcher.direct_urls) == 1


def test_search_reports_every_route_when_both_are_blocked(fixture_html):
    empty_results = "<html><head><title>없는상품 : 네이버 검색</title></head><body><p>결과가 없습니다</p></body></html>"
    fetcher = FakeFetcher(
        nexearch=empty_results,
        mobile=fixture_html("naver_login_redirect.html"),
    )

    with pytest.raises(naver_shopping.NaverShoppingBlocked) as caught:
        naver_shopping.search("카이스 시티트럭", fetcher)

    message = str(caught.value)
    assert "통합검색" in message
    assert "모바일 쇼핑" in message
    assert "로그인 창 열기" in message


def test_search_does_not_repeat_one_reason_twice():
    """브라우저 자체를 못 열었을 때처럼 두 경로가 같은 이유로 막히면 그 이유는 한 번만 적는다."""
    locked = "이미 같은 프로필로 열린 크롬 창이 있습니다. 창을 닫은 뒤 다시 시도해 주세요."
    fetcher = FakeFetcher(nexearch=RuntimeError(locked), mobile=RuntimeError(locked))

    with pytest.raises(naver_shopping.NaverShoppingBlocked) as caught:
        naver_shopping.search("카이스 시티트럭", fetcher)

    message = str(caught.value)
    assert message.count(locked) == 1


def test_search_uses_url_only_fetcher_for_fallback(fixture_html):
    """search_html 이 없는 단순 수집기에서도 통합검색으로 읽고, 막히면 모바일 쇼핑으로 넘어간다."""
    nexearch = fixture_html("naver_nexearch.html")

    class UrlFetcher:
        def __init__(self):
            self.urls = []

        def html(self, url, **kwargs):
            self.urls.append(url)
            if "msearch.shopping.naver.com" in url:
                return CAPTCHA_PAGE
            return nexearch

    fetcher = UrlFetcher()
    items = naver_shopping.search("카이스 시티트럭", fetcher)

    assert items
    assert len(fetcher.urls) == 1
    assert "search.naver.com/search.naver" in fetcher.urls[0]


def test_search_uses_url_only_fetcher_when_nexearch_is_blocked(fixture_html):
    """통합검색이 막혔을 때만 모바일 쇼핑 주소를 한 번 더 읽는다."""
    mobile = fixture_html("naver_mobile_next_data.html")

    class UrlFetcher:
        def __init__(self):
            self.urls = []

        def html(self, url, **kwargs):
            self.urls.append(url)
            if "msearch.shopping.naver.com" in url:
                return mobile
            return CAPTCHA_PAGE

    fetcher = UrlFetcher()
    items = naver_shopping.search("카이스 시티트럭", fetcher)

    assert items
    assert len(fetcher.urls) == 2
    assert "search.naver.com/search.naver" in fetcher.urls[0]
    assert "msearch.shopping.naver.com" in fetcher.urls[1]
