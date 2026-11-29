import json

from core import storage


def test_settings_defaults_and_merge():
    settings = storage.load_settings()
    assert settings["naver"]["mode"] == "auto"
    assert settings["alerts"]["cooldown_hours"] == 12
    assert settings["coupang"]["enabled"] is True

    partial = {"alerts": {"cooldown_hours": 3, "telegram": {"enabled": True, "bot_token": "x"}}}
    storage.save_settings(partial)
    merged = storage.load_settings()
    assert merged["alerts"]["cooldown_hours"] == 3
    assert merged["alerts"]["telegram"]["enabled"] is True
    assert merged["alerts"]["telegram"]["chat_id"] == ""   # 기본값 유지
    assert merged["naver"]["mode"] == "auto"


def test_browser_window_is_visible_by_default():
    """네이버 쇼핑이 --headless=new 를 CAPTCHA 로 막으므로 기본값은 '창 보이기'(headless False)다."""
    settings = storage.load_settings()
    assert settings["browser"]["headless"] is False
    assert settings["settings_version"] == storage.SETTINGS_VERSION


def test_old_settings_with_headless_true_are_migrated_to_visible():
    """예전에 저장된 '창 숨기기(headless: true)'는 한 번만 '창 보이기'로 바뀌고 파일에도 남는다."""
    path = storage.paths.settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"browser": {"headless": True, "timeout_seconds": 60}}), encoding="utf-8")

    settings = storage.load_settings()

    assert settings["browser"]["headless"] is False
    assert settings["browser"]["headless_migrated"] is True
    assert settings["browser"]["timeout_seconds"] == 60          # 다른 값은 그대로
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["browser"]["headless"] is False
    assert saved["settings_version"] == storage.SETTINGS_VERSION


def test_user_choice_after_migration_is_kept():
    """새 설정 번호가 저장된 뒤에는 사용자가 고른 '창 숨기기'를 다시 바꾸지 않는다."""
    path = storage.paths.settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"settings_version": storage.SETTINGS_VERSION, "browser": {"headless": True}}),
        encoding="utf-8",
    )

    assert storage.load_settings()["browser"]["headless"] is True


def test_product_roundtrip_and_normalize():
    storage.save_products(
        [{"id": "p1", "name": "무선 청소기", "keyword": "무선청소기", "our_price": "39900",
          "exclude_keywords": "리필", "min_price_ratio": "40", "interval_minutes": "60"}]
    )
    products = storage.load_products()
    assert len(products) == 1
    product = products[0]
    assert product["our_price"] == 39900
    assert product["min_price_ratio"] == 40
    assert product["min_price_enabled"] is True
    assert product["enabled"] is True

    product["name"] = "무선 청소기 2"
    storage.upsert_product(product)
    assert storage.find_product("p1")["name"] == "무선 청소기 2"

    storage.delete_product("p1")
    assert storage.load_products() == []


def test_product_compare_and_shipping_fields_default_and_roundtrip():
    storage.save_products([{"id": "p1", "name": "무선 청소기", "our_price": 39900}])
    product = storage.load_products()[0]
    assert product["compare_mode"] == "le"
    assert product["shipping_filter"] == "all"

    storage.save_products(
        [{"id": "p2", "name": "무선 청소기", "our_price": 39900, "compare_mode": "lt", "shipping_filter": "free"}]
    )
    product = storage.load_products()[0]
    assert product["compare_mode"] == "lt"
    assert product["shipping_filter"] == "free"

    # 알 수 없는 값은 안전한 기본값으로 되돌린다
    storage.save_products(
        [{"id": "p3", "name": "무선 청소기", "our_price": 39900, "compare_mode": "이상", "shipping_filter": "이상"}]
    )
    product = storage.load_products()[0]
    assert product["compare_mode"] == "le"
    assert product["shipping_filter"] == "all"


def test_product_match_keyword_default_and_roundtrip():
    # 기존 파일에 match_keyword 가 없어도 켜진 것으로 본다
    storage.save_products([{"id": "p1", "name": "카이스 시티트럭 4종 세트", "keyword": "카이스 시티트럭", "our_price": 19800}])
    assert storage.load_products()[0]["match_keyword"] is True

    storage.save_products(
        [{"id": "p2", "name": "카이스 시티트럭 4종 세트", "keyword": "카이스 시티트럭", "our_price": 19800, "match_keyword": False}]
    )
    assert storage.load_products()[0]["match_keyword"] is False

    # 글자로 저장된 값도 맘대로 해석한다
    storage.save_products([{"id": "p3", "name": "x", "match_keyword": "false"}])
    assert storage.load_products()[0]["match_keyword"] is False


def test_history_csv_has_bom_and_korean_headers():
    storage.append_history(
        [
            {"time": "2026-11-29T10:00:00+09:00", "product": "무선 청소기", "status": "정상",
             "naver": "12건", "coupang": "8건", "lowest_price": 32800, "lowest_mall": "쿠팡",
             "hits": 1, "alert": "보냄", "note": ""}
        ]
    )
    csv_text = storage.history_csv_text()
    assert csv_text.startswith("\ufeff")
    assert "점검 시각" in csv_text
    assert "32,800" in csv_text
    assert "무선 청소기" in csv_text


def test_history_csv_includes_shipping_columns():
    storage.append_history(
        [
            {"time": "2026-11-29T10:00:00+09:00", "product": "무선 청소기", "status": "정상",
             "naver": "12건", "coupang": "8건",
             "lowest_product_price": 36000, "lowest_shipping_fee": 3000,
             "lowest_price": 39000, "lowest_shipping_type": "유료배송",
             "lowest_mall": "11번가", "hits": 1, "alert": "보냄", "note": ""}
        ]
    )
    csv_text = storage.history_csv_text()
    assert "최저 상품가" in csv_text
    assert "배송비" in csv_text
    assert "최저 실구매가" in csv_text
    assert "배송유형" in csv_text
    assert "36,000" in csv_text
    assert "3,000" in csv_text
    assert "39,000" in csv_text
    assert "유료배송" in csv_text


def test_history_csv_shows_zero_shipping_as_free():
    storage.append_history(
        [{"time": storage.iso(), "product": "무선 청소기", "lowest_shipping_fee": 0, "lowest_price": 32800}]
    )
    csv_text = storage.history_csv_text()
    assert "무료" in csv_text


def test_history_is_capped(monkeypatch):
    monkeypatch.setattr(storage, "MAX_HISTORY", 5)
    for index in range(8):
        storage.append_history([{"time": storage.iso(), "product": f"상품{index}"}])
    history = storage.load_history()
    assert len(history) == 5
    assert history[-1]["product"] == "상품7"


def test_corrupted_json_falls_back_and_is_preserved(tmp_path, monkeypatch):
    path = storage.paths.products_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{이건 JSON 이 아님", encoding="utf-8")
    assert storage.load_products() == []
    assert (path.parent / (path.name + ".broken")).exists()


def test_alert_state_prune():
    state = {"sent": {"old|mall|1000": "2026-01-01T00:00:00+09:00", "new|mall|2000": storage.iso()}}
    storage.save_alert_state(state)
    storage.prune_alert_state(days=14)
    sent = storage.load_alert_state()["sent"]
    assert "new|mall|2000" in sent
    assert "old|mall|1000" not in sent


def test_mark_checked_and_last_checked():
    storage.mark_checked("p1")
    assert storage.last_checked("p1") is not None
    assert storage.last_checked("없는상품") is None
