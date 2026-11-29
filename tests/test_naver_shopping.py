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
