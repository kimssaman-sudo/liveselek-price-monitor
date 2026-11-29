from core import filters


def test_parse_keywords_splits_commas_and_spaces():
    assert filters.parse_keywords("사은품, 리필 ,케이스") == ["사은품", "리필", "케이스"]
    assert filters.parse_keywords("사은품,리필,사은품") == ["사은품", "리필"]
    assert filters.parse_keywords("") == []
    assert filters.parse_keywords(["필터", " 거치대 "]) == ["필터", "거치대"]


def test_is_excluded_ignores_spacing_and_case():
    assert filters.is_excluded("샤오미 무선청소기 리필 필터 2개", ["리필"])
    assert filters.is_excluded("무선 청소기 케이스 포함", ["케이스"])
    assert filters.is_excluded("ABC CASE for cleaner", ["case"])
    assert not filters.is_excluded("샤오미 무선 핸디 청소기", ["리필", "케이스"])


def test_min_price_floor_and_filter():
    product = {"our_price": 39900, "min_price_enabled": True, "min_price_ratio": 40}
    assert filters.min_price_floor(product) == 15960
    assert not filters.passes_min_price(9900, 15960)   # 미끼 상품
    assert filters.passes_min_price(15960, 15960)
    assert filters.passes_min_price(29900, 15960)

    off = {"our_price": 39900, "min_price_enabled": False, "min_price_ratio": 40}
    assert filters.min_price_floor(off) == 0
    assert filters.passes_min_price(100, 0)


def test_is_hit_boundaries():
    assert filters.is_hit(39900, 39900) is True
    assert filters.is_hit(39901, 39900) is False
    assert filters.is_hit(0, 39900) is False
    assert filters.is_hit(1000, 0) is False


def test_compare_lt_excludes_equal_price():
    # '공구가 미만'은 같을 때 알리지 않는다
    assert filters.is_hit(39900, 39900, filters.COMPARE_LE) is True
    assert filters.is_hit(39900, 39900, filters.COMPARE_LT) is False
    assert filters.is_hit(39899, 39900, filters.COMPARE_LT) is True
    assert filters.is_hit(40000, 39900, filters.COMPARE_LT) is False


def test_compare_mode_defaults_to_le():
    assert filters.compare_mode({}) == filters.COMPARE_LE
    assert filters.compare_mode({"compare_mode": "lt"}) == filters.COMPARE_LT
    assert filters.compare_mode({"compare_mode": "미만"}) == filters.COMPARE_LT
    assert filters.compare_mode({"compare_mode": "이상한 값"}) == filters.COMPARE_LE
    assert filters.compare_label({"compare_mode": "lt"}) == "공구가 미만 (<)"
    assert filters.hit_label({"compare_mode": "lt"}) == "공구가 미만"


def test_shipping_pushes_total_above_group_price():
    # 상품가만 보면 공구가 이하지만 배송비를 더하면 넘는 경우
    item = filters.describe({"price": 38800, "shipping_fee": 3000})
    assert item["total_price"] == 41800
    assert filters.is_hit(item["total_price"], 39900) is False

    # 배송비가 없으면 그대로 공구가 이하
    free = filters.describe({"price": 38800, "shipping_fee": 0})
    assert free["total_price"] == 38800
    assert filters.is_hit(free["total_price"], 39900) is True


def test_describe_fills_shipping_fields():
    paid = filters.describe({"price": 31800, "shipping_fee": 3000})
    assert paid["shipping_fee"] == 3000
    assert paid["total_price"] == 34800
    assert paid["shipping_type"] == "유료배송"
    assert paid["shipping_text"] == "3,000원"

    unknown = filters.describe({"price": 32800})
    assert unknown["shipping_fee"] is None
    assert unknown["total_price"] == 32800
    assert unknown["shipping_type"] == "미확인"
    assert unknown["shipping_text"] == "별도확인"


def test_apply_filters_excludes_keywords_and_cheap_items():
    product = {
        "our_price": 39900,
        "exclude_keywords": "사은품,리필",
        "min_price_enabled": True,
        "min_price_ratio": 40,
    }
    items = [
        {"market": "a", "mall": "11번가", "title": "무선 청소기 본품", "price": 32800},
        {"mall": "쿠팡", "title": "무선 청소기 리필 필터", "price": 9900},
        {"mall": "G마켓", "title": "무선 청소기 사은품 증정", "price": 35900},
        {"mall": "쿠팡", "title": "무선 청소기 미끼 초저가", "price": 4900},
        {"mall": "11번가", "title": "무선 청소기 본품", "price": 32800},  # 앞 상품과 중복
        {"mall": "스마트스토어", "title": "가격없음", "price": 0},
    ]
    kept, stats = filters.apply(items, product)
    assert [item["price"] for item in kept] == [32800]
    assert stats["excluded"] == 2   # 리필, 사은품
    assert stats["cheap"] == 1
    assert stats["no_price"] == 1
    assert stats["total"] == 6


def test_split_hits_sorted_by_price():
    items = [
        {"mall": "A", "title": "비싼 것", "price": 50000},
        {"mall": "B", "title": "싼 것", "price": 20000},
        {"mall": "C", "title": "같은 가격", "price": 39900},
    ]
    hits, others = filters.split_hits(items, 39900)
    assert [h["price"] for h in hits] == [20000, 39900]
    assert [o["price"] for o in others] == [50000]


def test_split_hits_sorted_by_total_price():
    items = [
        filters.describe({"mall": "A", "title": "배송비 포함 싼 것", "price": 30000, "shipping_fee": 3000}),
        filters.describe({"mall": "B", "title": "상품가만 싼 것", "price": 20000, "shipping_fee": 5000}),
        filters.describe({"mall": "C", "title": "같은 가격", "price": 39900, "shipping_fee": 0}),
        filters.describe({"mall": "D", "title": "비싼 것", "price": 50000, "shipping_fee": 0}),
    ]
    hits, others = filters.split_hits(items, 39900)
    # 실구매가 순서: 25,000 → 33,000 → 39,900
    assert [h["mall"] for h in hits] == ["B", "A", "C"]
    assert [o["mall"] for o in others] == ["D"]
    assert filters.split_hits(items, 39900, filters.COMPARE_LT)[0][-1]["mall"] == "A"


def test_shipping_filter_free_only():
    product = {"our_price": 39900, "shipping_filter": filters.SHIPPING_FREE}
    items = [
        {"mall": "쿠팡", "title": "로켓 상품", "price": 32000, "shipping_fee": 0, "rocket": True},
        {"mall": "G마켓", "title": "무료배송 상품", "price": 31000, "shipping_fee": 0},
        {"mall": "11번가", "title": "배송비 상품", "price": 30000, "shipping_fee": 3000},
        {"mall": "스마트스토어", "title": "배송비 미확인 상품", "price": 29000},
    ]
    kept, stats = filters.apply(items, product)
    assert [item["mall"] for item in kept] == ["G마켓", "쿠팡"]  # 실구매가 오름차순
    assert stats["shipping"] == 2
    assert stats["shipping_filter"] == filters.SHIPPING_FREE

    product_all = {"our_price": 39900}
    kept_all, stats_all = filters.apply(items, product_all)
    assert len(kept_all) == 4
    assert stats_all["shipping"] == 0


def test_apply_sorts_by_total_price_not_product_price():
    product = {"our_price": 39900, "min_price_enabled": False}
    items = [
        {"mall": "A", "title": "상품가 낮음·배송비 높음", "price": 29000, "shipping_fee": 5000},
        {"mall": "B", "title": "상품가 높음·무료", "price": 31000, "shipping_fee": 0},
    ]
    kept, _ = filters.apply(items, product)
    assert [item["mall"] for item in kept] == ["B", "A"]


def test_match_keyword_defaults_to_on():
    assert filters.match_keyword_enabled({}) is True
    assert filters.match_keyword_enabled({"match_keyword": True}) is True
    assert filters.match_keyword_enabled({"match_keyword": False}) is False
    assert filters.match_keyword_enabled({"match_keyword": "false"}) is False


def test_keyword_phrase_must_appear_whole_in_title():
    """실제 사례: 검색 키워드 '카이스 시티트럭'은 상품명에 통째로 들어 있어야 통과한다."""
    product = {"keyword": "카이스 시티트럭"}
    assert filters.title_matches_keyword("하하컴퍼니 카이스 시티트럭 중장비 4종 세트", product)
    assert filters.title_matches_keyword("카이스 시티트럭 4종 세트", product)
    assert filters.title_matches_keyword("하하컴퍼니 카이스  시티트럭", product)   # 연속 공백은 1칸으로 정리
    assert filters.title_matches_keyword("카이스시티트럭 4종", product)              # 띄어쓰기만 다르게 적은 경우
    assert filters.title_matches_keyword("  카이스 시티트럭", product)              # 앞뒤 공백 무시

    # 단어가 따로따로 들어 있는 것은 통과시키지 않는다
    assert not filters.title_matches_keyword("꼬마버스 타요", product)
    assert not filters.title_matches_keyword("아이윌컴퍼니 프리미엄 시티 컨테이너 트럭", product)
    assert not filters.title_matches_keyword("시티트럭 시리즈 키즈캔디", product)
    assert not filters.title_matches_keyword("카이스 중장비", product)


def test_keyword_phrase_ignores_case_and_repeated_spaces():
    product = {"keyword": "City Truck"}
    assert filters.title_matches_keyword("Haha CITY  truck 4종 세트", product)
    assert not filters.title_matches_keyword("City Bus", product)


def test_keyword_with_trailing_unit_still_matches_short_title():
    """검색어 끝에 붙은 '4종 세트'는 덜어 내고 '카이스 시티트럭' 구절로 본다(실제 메일 사례)."""
    product = {"keyword": "카이스 시티트럭 4종 세트"}
    assert filters.phrase_candidates(product) == ["카이스 시티트럭 4종 세트", "카이스 시티트럭"]
    assert filters.title_matches_keyword("하하컴퍼니 카이스 시티트럭 19,800원", product)
    assert filters.title_matches_keyword("하하컴퍼니 카이스 시티트럭 중장비 4종 세트", product)
    assert filters.title_matches_keyword("카이스 시티트럭 4종", product)
    # 그래도 단어를 따로따로 맞추지는 않는다
    assert not filters.title_matches_keyword("카이스 중장비", product)
    assert not filters.title_matches_keyword("시티트럭 시리즈 키즈캔디", product)


def test_phrase_candidates_keep_meaningful_middle_words():
    assert filters.trim_noise_edges("무선 청소기 2개") == "무선 청소기"
    assert filters.trim_noise_edges("4종 카이스 시티트럭 세트") == "카이스 시티트럭"
    assert filters.trim_noise_edges("카이스 시티트럭") == "카이스 시티트럭"
    assert filters.trim_noise_edges("세트") == ""
    # 가운데에 낀 수량·수식어는 그대로 둔다(구절이 통째로 들어가야 한다)
    assert filters.trim_noise_edges("카이스 4종 세트 트럭") == "카이스 4종 세트 트럭"


def test_name_words_are_used_when_keyword_is_empty():
    product = {"name": "카이스 시티트럭 4종 세트", "keyword": ""}
    assert filters.core_words("카이스 시티트럭 4종 세트") == ["카이스", "시티트럭"]
    assert filters.title_matches_keyword("하하컴퍼니 카이스 시티트럭 중장비 4종 세트", product)
    assert not filters.title_matches_keyword("시티트럭 시리즈 키즈캔디", product)
    assert not filters.title_matches_keyword("아이윌컴퍼니 프리미엄 시티 컨테이너 트럭", product)


def test_apply_drops_titles_without_the_search_phrase():
    product = {
        "name": "카이스 시티트럭 4종 세트",
        "keyword": "카이스 시티트럭",
        "our_price": 19800,
        "min_price_enabled": False,
    }
    items = [
        {"mall": "쿠팡", "title": "하하컴퍼니 카이스 시티트럭 중장비 4종 세트", "price": 19800},
        {"mall": "쿠팡", "title": "꼬마버스 타요", "price": 15800},
        {"mall": "쿠팡", "title": "아이윌컴퍼니 프리미엄 시티 컨테이너 트럭", "price": 18900},
        {"mall": "쿠팡", "title": "시티트럭 시리즈 키즈캔디", "price": 9900},
    ]
    kept, stats = filters.apply(items, product)
    assert [item["title"] for item in kept] == ["하하컴퍼니 카이스 시티트럭 중장비 4종 세트"]
    assert stats["keyword_mismatch"] == 3
    assert stats["match_keyword"] is True
    assert stats["kept"] == 1


def test_match_keyword_can_be_turned_off_per_product():
    product = {
        "keyword": "카이스 시티트럭",
        "our_price": 19800,
        "min_price_enabled": False,
        "match_keyword": False,
    }
    items = [
        {"mall": "쿠팡", "title": "하하컴퍼니 카이스 시티트럭 중장비 4종 세트", "price": 19800},
        {"mall": "쿠팡", "title": "꼬마버스 타요", "price": 15800},
    ]
    kept, stats = filters.apply(items, product)
    assert len(kept) == 2
    assert stats["keyword_mismatch"] == 0
    assert stats["match_keyword"] is False


def test_alert_key_normalizes_mall_and_price():
    key1 = filters.alert_key("abc", "쿠팡", 32800)
    key2 = filters.alert_key("abc", " 쿠팡 ", 32800)
    key3 = filters.alert_key("abc", "쿠팡", 32801)
    assert key1 == key2
    assert key1 != key3
