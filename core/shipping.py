"""배송비·배송유형 해석과 실구매가(상품가 + 배송비) 계산.

- 배송비를 읽을 수 있으면 숫자(0원 = 무료), 읽을 수 없으면 None(미확인)으로 둔다.
- 미확인을 0원으로 치지 않는 이유: 실제 결제 금액이 더 클 수 있어
  '공구가 이하' 판정이 느슨해지기 때문이다. 화면·알림에는 '배송비 별도확인'으로 적는다.
- 실구매가 = 상품가 + (배송비 or 0)
- 배송유형: 로켓배송 / 무료배송 / 유료배송 / 미확인
"""

from __future__ import annotations

import re

UNKNOWN_TEXT = "배송비 별도확인"
MAX_FEE = 100_000  # 이보다 큰 값은 잘못 읽은 것으로 본다

ROCKET = "로켓배송"
FREE = "무료배송"
PAID = "유료배송"
UNKNOWN_TYPE = "미확인"

_CONDITIONAL_FREE = re.compile(r"([0-9][0-9,]*)\s*원\s*이상[^.]{0,20}무료")
_FEE_PATTERNS = (
    re.compile(r"배송비\s*[:：]?\s*([0-9][0-9,]*)\s*원"),
    re.compile(r"배송\s*비용\s*[:：]?\s*([0-9][0-9,]*)\s*원"),
    re.compile(r"([0-9][0-9,]*)\s*원\s*배송비"),
)


def _bounded(value: int) -> int | None:
    return value if 0 <= value <= MAX_FEE else None


def to_fee(value) -> int | None:
    """숫자·문자열을 배송비(원)로 바꾼다. 못 읽으면 None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _bounded(int(value))
    text = str(value).strip()
    if not text:
        return None
    if "무료" in text:
        return 0
    match = re.search(r"([0-9][0-9,]*)", text)
    if not match:
        return None
    return _bounded(int(match.group(1).replace(",", "")))


def parse_shipping_text(text) -> int | None:
    """'무료배송' / '배송비 3,000원' / '3,000원 배송비' 같은 문구에서 배송비를 읽는다.

    - '배송비 3,000원 · 30,000원 이상 무료배송'처럼 조건이 붙어 있으면
      조건을 채우지 못한 경우를 대비해 표시된 배송비(3,000원)를 쓴다.
    - '30,000원 이상 무료배송'처럼 금액 없이 조건만 있으면 단정하지 않고 None.
    - '유료배송'처럼 종류만 있고 금액이 없으면 None(별도확인).
    """
    text = re.sub(r"\s+", " ", str(text or ""))
    if not text:
        return None
    for pattern in _FEE_PATTERNS:
        match = pattern.search(text)
        if match:
            return _bounded(int(match.group(1).replace(",", "")))
    if _CONDITIONAL_FREE.search(text):
        return None
    if "무료" in text and "배송" in text:
        return 0
    if "로켓배송" in text or "로켓 배송" in text:
        return 0
    return None


def fee(item) -> int | None:
    """상품 항목(dict)의 배송비. 키가 여러 이름으로 들어올 수 있어 모두 살핀다."""
    if not isinstance(item, dict):
        return None
    for key in ("shipping_fee", "delivery_fee", "shippingFee", "deliveryFee"):
        if key in item and item[key] is not None:
            return to_fee(item[key])
    if item.get("rocket"):
        return 0  # 로켓배송은 무료배송으로 본다
    return None


def total_price(item) -> int:
    """실구매가 = 상품가 + 배송비(미확인이면 상품가만)."""
    try:
        raw = (item or {}).get("price")
        price = max(0, int(str(raw).replace(",", "").strip() or 0))
    except (TypeError, ValueError):
        price = 0
    return price + (fee(item) or 0)


def shipping_type(item) -> str:
    if not isinstance(item, dict):
        return UNKNOWN_TYPE
    if item.get("rocket"):
        return ROCKET
    fee_value = fee(item)
    if fee_value == 0:
        return FREE
    if fee_value is not None and fee_value > 0:
        return PAID
    # 금액은 못 읽었지만 '유료배송'이라고만 적힌 경우
    if item.get("paid_shipping"):
        return PAID
    return UNKNOWN_TYPE


def is_free_or_rocket(item) -> bool:
    """무료배송·로켓배송으로 확인된 상품인가(배송비 미확인은 False)."""
    if not isinstance(item, dict):
        return False
    return bool(item.get("rocket")) or fee(item) == 0
def fee_text(fee_value, unknown: str = "별도확인") -> str:
    """표에 넣을 배송비 문구: '무료' / '3,000원' / '별도확인'."""
    if fee_value is None:
        return unknown
    try:
        amount = int(fee_value)
    except (TypeError, ValueError):
        return unknown
    return "무료" if amount == 0 else f"{amount:,}원"


def summary(item) -> str:
    """알림 한 줄에 넣을 '상품가 + 배송비 = 실구매가' 설명."""
    price = int((item or {}).get("price") or 0)
    fee_value = fee(item)
    total = total_price(item)
    kind = shipping_type(item)
    if fee_value is None:
        return f"실구매 {total:,}원~ (상품 {price:,}원 + 배송비 별도확인) · {kind}"
    return f"실구매 {total:,}원 (상품 {price:,}원 + 배송비 {fee_text(fee_value)}) · {kind}"
