import pytest

from core import coupang


def test_parse_search_html_skips_ads_and_priceless(fixture_html):
    items = coupang.parse_search_html(fixture_html("coupang_search.html"))
    assert len(items) == 2
    first = items[0]
    assert first["title"] == "샤오미 미지아 무선 핸디 청소기 2세대 미니 진공청소기"
    assert first["price"] == 32800
    assert first["mall"] == "쿠팡"
    assert first["link"].startswith("https://www.coupang.com/vp/products/222222")
    assert first["rocket"] is True
    second = items[1]
    assert second["price"] == 41500
    assert second["link"] == "https://www.coupang.com/vp/products/333333?itemId=33"


def test_parse_search_html_respects_limit(fixture_html):
    items = coupang.parse_search_html(fixture_html("coupang_search.html"), limit=1)
    assert len(items) == 1


def test_blocked_page_raises(fixture_html):
    with pytest.raises(coupang.CoupangBlocked) as excinfo:
        coupang.parse_search_html(fixture_html("coupang_blocked.html"))
    assert "막았습니다" in str(excinfo.value)


def test_link_fallback_when_list_markup_changes():
    html = """
    <html><body>
      <div class="new-card">
        <a href="/vp/products/999?itemId=1">완전히 새로 바뀐 무선 청소기 카드</a>
        <div class="price">29,900원</div>
      </div>
    </body></html>
    """
    items = coupang.parse_search_html(html)
    assert len(items) == 1
    assert items[0]["price"] == 29900
    assert items[0]["link"].startswith("https://www.coupang.com/vp/products/999")


def test_parse_search_html_reads_shipping_info(fixture_html):
    items = coupang.parse_search_html(fixture_html("coupang_search.html"))
    rocket_item = items[0]
    assert rocket_item["rocket"] is True
    assert rocket_item["shipping_fee"] == 0        # 로켓배송은 무료로 본다
    assert items[1]["rocket"] is False
    assert items[1]["shipping_fee"] is None        # 배송비 표기가 없으면 미확인


def test_parse_search_html_reads_free_and_paid_shipping_text():
    html = """
    <html><body>
      <ul id="productList">
        <li class="search-product" data-product-id="1">
          <a class="search-product-link" href="/vp/products/1">
            <div class="name">무료배송 무선 청소기</div>
            <strong class="price-value">29,800</strong>
            <span class="badge">무료배송</span>
          </a>
        </li>
        <li class="search-product" data-product-id="2">
          <a class="search-product-link" href="/vp/products/2">
            <div class="name">배송비 붙는 무선 청소기</div>
            <strong class="price-value">27,900</strong>
            <span class="delivery">배송비 3,000원</span>
          </a>
        </li>
        <li class="search-product" data-product-id="3">
          <a class="search-product-link" href="/vp/products/3">
            <div class="name">유료배송만 적힌 무선 청소기</div>
            <strong class="price-value">26,900</strong>
            <span class="delivery">유료배송</span>
          </a>
        </li>
      </ul>
    </body></html>
    """
    items = coupang.parse_search_html(html)
    assert len(items) == 3
    assert items[0]["shipping_fee"] == 0
    assert items[0]["rocket"] is False
    assert items[1]["shipping_fee"] == 3000
    assert items[2]["shipping_fee"] is None      # 금액 미표기
    assert items[2]["paid_shipping"] is True


def test_shipping_type_of_parsed_items(fixture_html):
    from core import shipping

    items = coupang.parse_search_html(fixture_html("coupang_search.html"))
    assert shipping.shipping_type(items[0]) == "로켓배송"
    assert shipping.shipping_type(items[1]) == "미확인"


def test_search_url_encodes_keyword():
    url = coupang.search_url("무선 청소기")
    assert url.startswith("https://www.coupang.com/np/search?q=")
    assert "%20" in url or "+" in url


def test_search_uses_fetcher_and_propagates_errors(fixture_html):
    class FakeFetcher:
        def __init__(self, content):
            self.content = content
            self.seen = []

        def html(self, url, wait_selector=None):  # noqa: A003 - fetcher interface
            self.seen.append(url)
            return self.content

    fetcher = FakeFetcher(fixture_html("coupang_search.html"))
    items = coupang.search("무선 청소기", fetcher, max_items=5)
    assert len(items) == 2
    assert "q=%EB%AC%B4%EC%84%A0" in fetcher.seen[0]

    class BoomFetcher:
        def html(self, url, wait_selector=None):
            raise coupang.CoupangBlocked("차단됨")

    with pytest.raises(coupang.CoupangBlocked):
        coupang.search("무선 청소기", BoomFetcher())
