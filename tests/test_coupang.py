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


# ---------------------------------------------------------------------------
# 2026-11 쿠팡 화면 개편: 정가(취소선) + 할인율 + 할인가 구조
# ---------------------------------------------------------------------------


def test_new_dom_reads_sale_price_not_struck_price(fixture_html):
    """카드 맨 앞의 취소선 정가(36,000원)가 아니라 할인가(19,800원)를 읽는다."""
    items = coupang.parse_search_html(fixture_html("coupang_search_new_dom.html"))
    assert [item["price"] for item in items] == [19800, 35960, 13680]
    first = items[0]
    assert first["title"] == "하하컴퍼니 카이스 시티트럭 중장비 4종 세트, 혼합색상, 1세트"
    assert first["link"].startswith("https://www.coupang.com/vp/products/9737077651")
    assert first["product_id"] == "96064605505"


def test_new_dom_keeps_top_product_and_drops_ads(fixture_html):
    """'광고' 배지(Ad information) 상품은 빼되 1등 상품은 남긴다."""
    items = coupang.parse_search_html(fixture_html("coupang_search_new_dom.html"))
    titles = [item["title"] for item in items]
    assert any(title.startswith("하하컴퍼니") for title in titles)
    assert all("자동차 트랙 장난감" not in title for title in titles)


def test_new_dom_reads_rocket_and_shipping_fee(fixture_html):
    items = coupang.parse_search_html(fixture_html("coupang_search_new_dom.html"))
    rocket_item, paid_item = items[0], items[1]
    assert rocket_item["rocket"] is True          # data-badge-id="ROCKET"
    assert rocket_item["shipping_fee"] == 0        # 로켓배송·무료배송
    assert paid_item["shipping_fee"] == 3000       # '배송비 3,000원'


def test_link_fallback_reads_sale_price_when_classes_change(fixture_html):
    """쿠팡이 클래스 이름을 또 바꿔도 링크 기준 폴백이 할인가를 읽는다."""
    import re

    html = re.sub(r'class="[^"]*"', 'class="unknown"', fixture_html("coupang_search_new_dom.html"))
    items = coupang.parse_search_html(html)
    assert [item["price"] for item in items] == [19800, 35960, 13680]
    assert items[0]["title"] == "하하컴퍼니 카이스 시티트럭 중장비 4종 세트, 혼합색상, 1세트"


def test_link_fallback_skips_ad_product():
    html = """
    <html><body>
      <div class="unknown-card">
        <a href="/vp/products/1?itemId=1&amp;sourceType=srp_product_ads" class="view-logged">
          <div>광고로 나온 다른 트럭 장난감 세트</div>
          <div><del>23,800원</del><div>42%</div><div>13,800원</div></div>
          <div><span>광고</span><button type="button">Ad information</button></div>
        </a>
      </div>
      <div class="unknown-card">
        <a href="/vp/products/2?itemId=2">
          <div>하하컴퍼니 카이스 시티트럭 중장비 4종 세트</div>
          <div><del>36,000원</del><div>45%</div><div>19,800원</div></div>
        </a>
      </div>
    </body></html>
    """
    items = coupang.parse_search_html(html)
    assert [item["title"] for item in items] == ["하하컴퍼니 카이스 시티트럭 중장비 4종 세트"]
    assert items[0]["price"] == 19800


def test_sale_price_node_with_rate_prefix_reads_won_price():
    """한 노드에 '45% 19,800원'이 같이 있어도 할인율(45)을 가격으로 읽지 않는다."""
    html = """
    <ul><li class="search-product" data-product-id="1">
      <a class="search-product-link" href="/vp/products/1">
        <div class="name">하하컴퍼니 카이스 시티트럭 4종 세트</div>
        <em class="sale">45% 19,800원</em>
      </a>
    </li></ul>
    """
    items = coupang.parse_search_html(html)
    assert len(items) == 1
    assert items[0]["price"] == 19800


def test_sale_price_is_counted_as_group_buy_hit(fixture_html):
    """할인가를 읽으므로 19,800원 공구가 이하 특가로 잡힌다."""
    from core import filters

    items = coupang.parse_search_html(fixture_html("coupang_search_new_dom.html"))
    kept, _stats = filters.apply(items, {"our_price": 19800})
    hits, others = filters.split_hits(kept, 19800)
    hit_titles = [item["title"] for item in hits]
    assert any(title.startswith("하하컴퍼니") for title in hit_titles)
    assert all(not title.startswith("하하컴퍼니") for title in [item["title"] for item in others])


def test_coupon_badge_beside_struck_price_is_not_confused():
    """'쿠폰할인 45,000원' 배지가 붙은 카드도 할인가(28,900원)를 읽는다(실제 화면에서 확인)."""
    html = """
    <ul><li class="ProductUnit_productUnit__Qd6sv" data-id="1">
      <a href="/vp/products/1?itemId=1">
        <div class="ProductUnit_productNameV2__cV9cw"><div>플레이타운 출동 컨테이너 트레일러, 혼합색상, 1개</div></div>
        <div class="PriceArea_priceArea__NntJz">
          <div class="custom-oos"><span class="fw-text-red-700">쿠폰할인</span><del class="fw-line-through">45,000원</del></div>
          <div class="custom-oos">
            <div class="custom-oos"><div class="fw-font-bold">35%</div><div class="fw-font-bold"><span>28,900원</span></div></div>
          </div>
        </div>
      </a>
    </li></ul>
    """
    items = coupang.parse_search_html(html)
    assert len(items) == 1
    assert items[0]["price"] == 28900


def test_unit_price_and_cashback_are_not_the_price(fixture_html):
    """'(1개당 …원)'·'최대 …원 적립'·'배송비 …원'을 판매가로 읽지 않는다."""
    items = coupang.parse_search_html(fixture_html("coupang_search_new_dom.html"))
    prices = [item["price"] for item in items]
    assert 19800 in prices
    assert 36000 not in prices   # 취소선 정가
    assert 198 not in prices     # 최대 198원 적립
    assert 3000 not in prices    # 배송비 3,000원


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
