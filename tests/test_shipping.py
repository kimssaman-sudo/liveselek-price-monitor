"""배송비·실구매가 계산 단위 테스트."""

from core import shipping


def test_parse_free_shipping_text():
    assert shipping.parse_shipping_text("무료배송") == 0
    assert shipping.parse_shipping_text("무료 배송") == 0
    assert shipping.parse_shipping_text("로켓배송") == 0
    assert shipping.parse_shipping_text("로켓배송 · 내일 도착") == 0


def test_parse_paid_shipping_amount():
    assert shipping.parse_shipping_text("배송비 3,000원") == 3000
    assert shipping.parse_shipping_text("배송비: 2,500원") == 2500
    assert shipping.parse_shipping_text("3,000원 배송비") == 3000


def test_parse_shipping_with_conditional_free_uses_shown_fee():
    # 조건부 무료가 함께 적혀 있으면 조건을 못 채웠을 때를 대비해 표시된 배송비를 쓴다
    assert shipping.parse_shipping_text("배송비 3,000원 / 30,000원 이상 무료배송") == 3000


def test_parse_conditional_free_only_is_unknown():
    assert shipping.parse_shipping_text("30,000원 이상 구매 시 무료배송") is None


def test_parse_unknown_cases():
    assert shipping.parse_shipping_text("") is None
    assert shipping.parse_shipping_text("유료배송") is None
    assert shipping.parse_shipping_text("판매자배송") is None
    assert shipping.parse_shipping_text("내일 도착 보장") is None


def test_to_fee_accepts_numbers_and_strings():
    assert shipping.to_fee(0) == 0
    assert shipping.to_fee(3000) == 3000
    assert shipping.to_fee("3000") == 3000
    assert shipping.to_fee("3,000원") == 3000
    assert shipping.to_fee("무료배송") == 0
    assert shipping.to_fee("") is None
    assert shipping.to_fee(None) is None
    assert shipping.to_fee(True) is None
    assert shipping.to_fee(999999) is None  # 너무 큰 값은 잘못 읽은 것


def test_fee_prefers_item_shipping_fee_and_rocket():
    assert shipping.fee({"price": 10000, "shipping_fee": 3000}) == 3000
    assert shipping.fee({"price": 10000, "shipping_fee": None}) is None
    assert shipping.fee({"price": 10000, "shipping_fee": 0}) == 0
    assert shipping.fee({"price": 10000, "rocket": True}) == 0
    assert shipping.fee({}) is None


def test_total_price_adds_shipping():
    assert shipping.total_price({"price": 32800, "shipping_fee": 3000}) == 35800
    assert shipping.total_price({"price": 32800, "shipping_fee": 0}) == 32800
    assert shipping.total_price({"price": 32800}) == 32800  # 미확인은 상품가만
    assert shipping.total_price({"price": 0}) == 0


def test_shipping_type_labels():
    assert shipping.shipping_type({"price": 1000, "rocket": True, "shipping_fee": 0}) == "로켓배송"
    assert shipping.shipping_type({"price": 1000, "shipping_fee": 0}) == "무료배송"
    assert shipping.shipping_type({"price": 1000, "shipping_fee": 3000}) == "유료배송"
    assert shipping.shipping_type({"price": 1000}) == "미확인"


def test_paid_shipping_without_amount_is_paid_type_but_unknown_fee():
    item = {"price": 1000, "paid_shipping": True}
    assert shipping.shipping_type(item) == "유료배송"
    assert shipping.fee(item) is None          # 금액은 모른다
    assert shipping.total_price(item) == 1000  # 그래서 상품가만으로 비교


def test_is_free_or_rocket():
    assert shipping.is_free_or_rocket({"rocket": True})
    assert shipping.is_free_or_rocket({"shipping_fee": 0})
    assert not shipping.is_free_or_rocket({"shipping_fee": 3000})
    assert not shipping.is_free_or_rocket({"shipping_fee": None})
    assert not shipping.is_free_or_rocket({})


def test_fee_text_and_summary():
    assert shipping.fee_text(0) == "무료"
    assert shipping.fee_text(3000) == "3,000원"
    assert shipping.fee_text(None) == "별도확인"

    paid = shipping.summary({"price": 31800, "shipping_fee": 3000})
    assert "실구매 34,800원" in paid
    assert "상품 31,800원" in paid
    assert "배송비 3,000원" in paid
    assert "유료배송" in paid

    unknown = shipping.summary({"price": 32800})
    assert "실구매 32,800원~" in unknown
    assert "배송비 별도확인" in unknown

    rocket = shipping.summary({"price": 29900, "rocket": True})
    assert "배송비 무료" in rocket
    assert "로켓배송" in rocket
