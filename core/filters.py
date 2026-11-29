"""상품명 필터와 공구가 비교 규칙.

- 검색어 일치 필터: 등록한 검색 키워드가 상품명에 **띄어쓰기 그대로** 들어 있는 상품만 남긴다
  ('카이스 시티트럭' → '하하컴퍼니 카이스 시티트럭 중장비 4종 세트' 통과, '시티트럭 시리즈' 제외).
  검색 키워드를 비워 두고 상품명만 적었을 때는 상품명에서 핵심 단어를 뽑아 모두 들어 있는지 본다.
- 제외 키워드: 상품명에 들어 있으면 버린다(사은품·리필·케이스 등).
- 최소 정상가 필터: 공구가의 40% 같은 기준보다 싼 상품은 미끼·소모품으로 보고 버린다.
- 배송비: 실구매가(상품가 + 배송비)로 비교한다. 배송비를 못 읽으면 상품가만으로 비교하고
  화면·알림에는 '배송비 별도확인'으로 적는다.
- 공구가 판정: 상품별로 '공구가 이하(<=)' 또는 '공구가 미만(<)'을 고를 수 있다(기본 이하).
- 배송 조건: '전체' 또는 '무료배송·로켓배송만'을 고를 수 있다(기본 전체).
"""

from __future__ import annotations

import re
from typing import Iterable

from . import shipping

DEFAULT_MIN_RATIO = 40  # %

COMPARE_LE = "le"
COMPARE_LT = "lt"
COMPARE_OPTIONS = {COMPARE_LE: "공구가 이하 (<=)", COMPARE_LT: "공구가 미만 (<)"}
DEFAULT_COMPARE = COMPARE_LE

SHIPPING_ALL = "all"
SHIPPING_FREE = "free"
SHIPPING_OPTIONS = {
    SHIPPING_ALL: "전체 (배송비 포함 실구매가 비교)",
    SHIPPING_FREE: "무료배송·로켓배송만",
}
DEFAULT_SHIPPING_FILTER = SHIPPING_ALL

#: 상품명 검색어 일치 필터 기본값(켜짐). 상품마다 끌 수 있다.
MATCH_KEYWORD_DEFAULT = True

#: 상품명만 있을 때 핵심 단어에서 빼 두는 흔한 수량·수식어 — 이것만으로는 상품을 가려내지 못한다.
_NOISE_WORDS = {
    "세트", "단품", "개입", "박스", "묶음", "팩", "구성", "모음", "정품", "공식",
    "무료배송", "당일발송", "특가", "공구가", "공구", "공동구매", "판매", "상품",
}

#: '4종', '2개', '1박스' 처럼 숫자+단위뿐인 말.
_NUMBER_UNIT = re.compile(
    r"^\d+\s*(개|종|입|장|매|팩|박스|세트|봉|병|캔|ml|g|kg|l|cm|mm|m|인치|호|p|ea|개입)?$",
    re.IGNORECASE,
)

_LT_WORDS = ("lt", "less", "<", "미만", "공구가 미만")
_FREE_WORDS = ("free", "무료", "무료배송", "rocket", "로켓", "무료배송·로켓배송만")


def parse_keywords(raw) -> list[str]:
    """'사은품, 리필 ,케이스' → ['사은품', '리필', '케이스']"""
    if isinstance(raw, (list, tuple, set)):
        parts = [str(p) for p in raw]
    else:
        parts = re.split(r"[,，、\n]+", str(raw or ""))
    result: list[str] = []
    for part in parts:
        word = part.strip()
        if word and word not in result:
            result.append(word)
    return result


def _normalize(text: str) -> str:
    """띄어쓰기·대소문자 차이를 없앤 비교용 문자열."""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _phrase(text) -> str:
    """앞뒤 공백을 지우고 연속 공백만 1칸으로 정리한 소문자 문자열(검색어 그대로 비교용)."""
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def match_keyword_enabled(product: dict) -> bool:
    """상품의 '검색어 일치' 필터가 켜져 있는가(기본 켜짐, 상품마다 끌 수 있다)."""
    value = (product or {}).get("match_keyword", MATCH_KEYWORD_DEFAULT)
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def search_phrase(product: dict) -> str:
    """상품명에 그대로 들어 있어야 하는 검색어(비어 있으면 '')."""
    return _phrase((product or {}).get("keyword") or "")


def core_words(text: str) -> list[str]:
    """검색어를 비워 두었을 때 상품명에서 뽑는 핵심 단어.

    '카이스 시티트럭 4종 세트' → ['카이스', '시티트럭'] (수량·단위·흔한 수식어는 뺀다).
    """
    words: list[str] = []
    for word in re.split(r"[\s,·/\\+()\[\]{}'\"]+", _phrase(text)):
        if not word or word in _NOISE_WORDS or _NUMBER_UNIT.match(word):
            continue
        if word not in words:
            words.append(word)
    return words


def trim_noise_edges(phrase: str) -> str:
    """검색어 양 끝의 수량·단위·흔한 수식어만 덜어 낸 구절.

    '카이스 시티트럭 4종 세트' → '카이스 시티트럭'
    (상품명이 '카이스 시티트럭 4종'이나 '카이스 시티트럭'만 적혀 있어도 같은 상품으로 보기 위해).
    가운데 단어는 건드리지 않으므로 단어를 따로따로 맞추는 것과는 다르다.
    """
    words = str(phrase or "").split()
    while words and (words[0] in _NOISE_WORDS or _NUMBER_UNIT.match(words[0])):
        words.pop(0)
    while words and (words[-1] in _NOISE_WORDS or _NUMBER_UNIT.match(words[-1])):
        words.pop()
    return " ".join(words)


def phrase_candidates(product: dict) -> list[str]:
    """상품명에 통째로 들어 있어야 하는 구절 후보(검색어, 끝의 수량·수식어를 덜어 낸 검색어)."""
    phrase = search_phrase(product)
    if not phrase:
        return []
    trimmed = trim_noise_edges(phrase)
    return [phrase] if not trimmed or trimmed == phrase else [phrase, trimmed]


def title_matches_keyword(title: str, product: dict) -> bool:
    """상품명에 검색 키워드가 그대로 들어 있는가(대소문자·앞뒤/연속 공백만 무시).

    - 검색 키워드가 있으면 **그 문구가 통째로** 상품명에 들어 있어야 한다.
      '카이스 시티트럭' → '하하컴퍼니 카이스 시티트럭 중장비 4종 세트' 통과,
      '시티트럭 시리즈'·'아이윌컴퍼니'·'카이스 중장비'는 제외.
      띄어쓰기만 다르게 적은 '카이스시티트럭'도 같은 상품으로 본다.
    - 등록한 검색어 끝에 '4종 세트' 같은 수량·수식어가 붙어 있으면 그것만 덜어 낸 구절도 본다
      ('카이스 시티트럭 4종 세트' → '카이스 시티트럭 4종'·'카이스 시티트럭' 제목도 통과).
      가운데 단어를 따로따로 맞추지는 않으므로 '카이스 중장비'는 여전히 빠진다.
    - 검색 키워드를 비워 두었으면 상품명에서 뽑은 핵심 단어가 모두 들어 있는지 본다.
    - 가릴 단어가 하나도 없으면 막지 않는다.
    """
    title_text = _phrase(title)
    title_flat = _normalize(title_text)
    for phrase in phrase_candidates(product):
        if phrase in title_text or _normalize(phrase) in title_flat:
            return True
    if search_phrase(product):
        return False

    words = core_words((product or {}).get("name") or "")
    if not words:
        return True
    return all(_normalize(word) in title_flat for word in words)


def title_matches(title: str, word: str) -> bool:
    if not word:
        return False
    return _normalize(word) in _normalize(title)


def is_excluded(title: str, keywords: Iterable[str]) -> bool:
    """제외 키워드가 상품명에 하나라도 있으면 True."""
    return any(title_matches(title, word) for word in keywords if str(word).strip())


def min_price_ratio(product: dict) -> int:
    ratio = int(product.get("min_price_ratio") or DEFAULT_MIN_RATIO)
    return max(0, min(100, ratio))


def min_price_floor(product: dict) -> int:
    """최소 정상가(원). 최소가 필터를 끄면 0."""
    if not product.get("min_price_enabled", True):
        return 0
    our_price = int(product.get("our_price") or 0)
    if our_price <= 0:
        return 0
    return int(our_price * min_price_ratio(product) / 100)


def passes_min_price(price: int, floor: int) -> bool:
    """가격이 최소 정상가 이상이면 True. 가격이 0(미상)이면 False."""
    if not price or price <= 0:
        return False
    return price >= floor


def is_hit(price: int, our_price: int, mode: str = COMPARE_LE) -> bool:
    """조회 가격(실구매가)이 우리 공구가 조건을 채우는가.

    mode='le' → 가격 <= 공구가, mode='lt' → 가격 < 공구가.
    """
    if not price or price <= 0:
        return False
    if not our_price or our_price <= 0:
        return False
    if str(mode or "").strip().lower() in _LT_WORDS:
        return price < our_price
    return price <= our_price


def compare_mode(product: dict) -> str:
    """상품의 비교 기준('le' 이하 / 'lt' 미만). 모르는 값이면 이하."""
    raw = str((product or {}).get("compare_mode") or "").strip().lower()
    return COMPARE_LT if raw in _LT_WORDS else COMPARE_LE


def compare_label(product: dict) -> str:
    return COMPARE_OPTIONS[compare_mode(product)]


def hit_label(product: dict) -> str:
    """'공구가 이하' / '공구가 미만' — 화면·이력·알림에 쓰는 말."""
    return "공구가 이하" if compare_mode(product) == COMPARE_LE else "공구가 미만"


def shipping_filter(product: dict) -> str:
    """상품의 배송 조건 필터('all' 전체 / 'free' 무료배송·로켓배송만)."""
    raw = str((product or {}).get("shipping_filter") or "").strip().lower()
    return SHIPPING_FREE if raw in _FREE_WORDS else SHIPPING_ALL


def shipping_label(product: dict) -> str:
    return SHIPPING_OPTIONS[shipping_filter(product)]


def passes_shipping(item: dict, mode: str = SHIPPING_ALL) -> bool:
    """배송 조건 필터를 통과하는가(전체면 항상 True)."""
    if mode != SHIPPING_FREE:
        return True
    return shipping.is_free_or_rocket(item)


def describe(item: dict) -> dict:
    """화면·알림에 쓰도록 배송비·실구매가·배송유형을 칸 채운 사본."""
    out = dict(item or {})
    fee = shipping.fee(out)
    out["shipping_fee"] = fee
    out["total_price"] = shipping.total_price(out)
    out["shipping_type"] = shipping.shipping_type(out)
    out["shipping_text"] = shipping.fee_text(fee)
    out["rocket"] = bool(out.get("rocket"))
    return out


def dedupe(items: list[dict]) -> list[dict]:
    """같은 판매처의 같은 상품명·가격은 한 번만 남긴다."""
    seen = set()
    result = []
    for item in items:
        key = (
            str(item.get("mall") or ""),
            _normalize(item.get("title") or ""),
            int(item.get("price") or 0),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def apply(items: list[dict], product: dict) -> tuple[list[dict], dict]:
    """상품 하나에 대해 필터를 적용한다.

    돌려주는 값: (남은 상품 목록, 걸러낸 개수 통계)
    남은 상품은 배송비·실구매가·배송유형이 채워져 있고,
    실구매가(배송비 포함) 오름차순으로 정렬되어 있다.
    """
    keywords = parse_keywords(product.get("exclude_keywords"))
    floor = min_price_floor(product)
    ship_mode = shipping_filter(product)
    match_keyword = match_keyword_enabled(product)

    kept: list[dict] = []
    dropped_excluded = 0
    dropped_cheap = 0
    dropped_no_price = 0
    dropped_shipping = 0
    dropped_keyword = 0

    for item in items:
        title = str(item.get("title") or "")
        price = int(item.get("price") or 0)

        if not passes_min_price(price, 0):
            dropped_no_price += 1
            continue
        if is_excluded(title, keywords):
            dropped_excluded += 1
            continue
        if match_keyword and not title_matches_keyword(title, product):
            dropped_keyword += 1
            continue
        if floor and price < floor:
            dropped_cheap += 1
            continue
        if not passes_shipping(item, ship_mode):
            dropped_shipping += 1
            continue
        kept.append(describe(item))

    kept = dedupe(kept)
    kept.sort(
        key=lambda it: (
            int(it.get("total_price") or 0),
            int(it.get("price") or 0),
            str(it.get("mall") or ""),
        )
    )

    stats = {
        "total": len(items),
        "kept": len(kept),
        "excluded": dropped_excluded,
        "cheap": dropped_cheap,
        "no_price": dropped_no_price,
        "shipping": dropped_shipping,
        "keyword_mismatch": dropped_keyword,
        "match_keyword": match_keyword,
        "floor": floor,
        "shipping_filter": ship_mode,
    }
    return kept, stats


def split_hits(items: list[dict], our_price: int, mode: str = COMPARE_LE) -> tuple[list[dict], list[dict]]:
    """(가격 조건 충족, 그 밖)으로 나눈다. 기준은 배송비 포함 실구매가."""

    def amount(item: dict) -> int:
        try:
            return int(item.get("total_price") if item.get("total_price") is not None else item.get("price") or 0)
        except (TypeError, ValueError):
            return 0

    hits = [it for it in items if is_hit(amount(it), our_price, mode)]
    others = [it for it in items if not is_hit(amount(it), our_price, mode)]
    hits.sort(key=lambda it: (amount(it), int(it.get("price") or 0)))
    return hits, others


def alert_key(product_id: str, mall: str, price: int) -> str:
    """같은 상품·같은 판매처·같은 가격을 알아보는 열쇠."""
    return f"{product_id}|{_normalize(mall)}|{int(price)}"
