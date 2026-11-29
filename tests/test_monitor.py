from datetime import datetime, timedelta

import pytest

from core import monitor, notifier, scheduler, storage


def make_product(**overrides):
    product = {
        "id": "p1",
        "name": "무선 핸디 청소기",
        "keyword": "무선 청소기",
        "our_price": 39900,
        "exclude_keywords": "리필,사은품",
        "min_price_enabled": True,
        "min_price_ratio": 40,
        "interval_minutes": 60,
        "enabled": True,
        "memo": "",
        "created_at": storage.iso(),
    }
    product.update(overrides)
    return product


def naver_items():
    return [
        {"source": "naver", "mall": "11번가", "title": "샤오미 미지아 무선 청소기", "price": 32800, "link": "https://a"},
        {"source": "naver", "mall": "G마켓", "title": "무선 청소기 리필 필터 3개", "price": 8900, "link": "https://b"},
        {"source": "naver", "mall": "스마트스토어", "title": "무선 청소기 거치대", "price": 15800, "link": "https://c"},
        {"source": "naver", "mall": "옥션", "title": "프리미엄 무선 청소기", "price": 55000, "link": "https://d"},
    ]


def coupang_items():
    return [
        {"source": "coupang", "mall": "쿠팡", "title": "홈플러스 미니 무선 청소기", "price": 35900, "link": "https://e"},
    ]


@pytest.fixture
def armed_settings():
    settings = storage.load_settings()
    settings["alerts"]["telegram"]["enabled"] = True
    settings["alerts"]["telegram"]["bot_token"] = "123:ABC"
    settings["alerts"]["telegram"]["chat_id"] = "777"
    settings["alerts"]["cooldown_hours"] = 12
    settings["naver"]["mode"] = "page"      # 네트워크를 타지 않도록 수집기는 아래에서 대체
    storage.save_settings(settings)
    return settings


@pytest.fixture
def fake_sources(monkeypatch):
    calls = {"telegram": 0}

    def fake_naver(product, settings, ctx):
        return naver_items(), {"status": "ok", "method": "페이지", "count": 4, "message": ""}

    def fake_coupang(product, settings, ctx):
        return coupang_items(), {"status": "ok", "method": "브라우저", "count": 1, "message": ""}

    def fake_telegram(cfg, text, session=None, timeout=20):
        calls["telegram"] += 1
        calls["last_text"] = text
        return {"channel": "텔레그램", "ok": True, "detail": "발송 완료"}

    monkeypatch.setattr(monitor, "_collect_naver", fake_naver)
    monkeypatch.setattr(monitor, "_collect_coupang", fake_coupang)
    monkeypatch.setattr(notifier, "send_telegram", fake_telegram)
    return calls


def test_shipping_fee_pushes_total_over_group_price(armed_settings, fake_sources, monkeypatch):
    items = [
        {"source": "naver", "mall": "11번가", "title": "무선 청소기 A", "price": 38800, "shipping_fee": 3000, "link": "https://a"},
        {"source": "coupang", "mall": "쿠팡", "title": "무선 청소기 B", "price": 36000, "shipping_fee": 3000, "link": "https://b"},
    ]
    monkeypatch.setattr(
        monitor, "_collect_naver",
        lambda p, s, c: (items, {"status": "ok", "method": "페이지", "count": 2, "message": ""}),
    )
    monkeypatch.setattr(
        monitor, "_collect_coupang",
        lambda p, s, c: ([], {"status": "ok", "method": "브라우저", "count": 0, "message": ""}),
    )
    storage.save_products([make_product()])
    product = storage.load_products()[0]
    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    # 38,800+3,000=41,800 > 39,900 → 제외, 36,000+3,000=39,000 → 포함
    assert [hit["title"] for hit in result["hits"]] == ["무선 청소기 B"]
    assert result["hits"][0]["total_price"] == 39000
    assert result["hits"][0]["shipping_fee"] == 3000
    assert result["hits"][0]["shipping_type"] == "유료배송"
    assert result["lowest_price"] == 39000          # 최저 실구매가
    assert result["lowest_product_price"] == 36000
    assert result["lowest_shipping_fee"] == 3000
    assert result["items"][0]["below"] is True
    assert result["items"][1]["below"] is False
    assert "실구매 39,000원" in fake_sources["last_text"]
    assert "상품 36,000원 + 배송비 3,000원" in fake_sources["last_text"]


def test_lt_mode_does_not_alert_on_equal_total(armed_settings, fake_sources, monkeypatch):
    items = [
        {"source": "naver", "mall": "11번가", "title": "무선 청소기 같은 가격", "price": 39900, "shipping_fee": 0, "link": ""},
        {"source": "coupang", "mall": "쿠팡", "title": "무선 청소기 더 싼 것", "price": 39899, "shipping_fee": 0, "link": ""},
    ]
    monkeypatch.setattr(
        monitor, "_collect_naver",
        lambda p, s, c: (items, {"status": "ok", "method": "페이지", "count": 2, "message": ""}),
    )
    monkeypatch.setattr(
        monitor, "_collect_coupang",
        lambda p, s, c: ([], {"status": "skipped", "method": "브라우저", "count": 0, "message": "꺼짐"}),
    )
    storage.save_products([make_product(compare_mode="lt")])
    product = storage.load_products()[0]
    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    assert [hit["price"] for hit in result["hits"]] == [39899]
    assert result["compare_mode"] == "lt"
    assert "공구가 미만" in fake_sources["last_text"]


def test_lt_mode_no_hit_message(armed_settings, fake_sources, monkeypatch):
    monkeypatch.setattr(
        monitor, "_collect_naver",
        lambda p, s, c: ([{"source": "naver", "mall": "11번가", "title": "무선 청소기 같은 가격", "price": 39900, "shipping_fee": 0}],
                         {"status": "ok", "method": "페이지", "count": 1, "message": ""}),
    )
    monkeypatch.setattr(
        monitor, "_collect_coupang",
        lambda p, s, c: ([], {"status": "skipped", "method": "브라우저", "count": 0, "message": "꺼짐"}),
    )
    storage.save_products([make_product(compare_mode="lt")])
    result = monitor.check_one(storage.load_products()[0], armed_settings, monitor.RunContext(armed_settings, fetcher=object()))
    assert result["hits"] == []
    assert result["alert"]["message"] == "공구가 미만 상품 없음"


def test_check_one_counts_keyword_mismatch(armed_settings, fake_sources, monkeypatch):
    """검색어 '카이스 시티트럭'에 안 맞는 주변 상품은 '제외(검색어 불일치)'로 집계된다."""
    items = [
        {"source": "coupang", "mall": "쿠팡", "title": "하하컴퍼니 카이스 시티트럭 중장비 4종 세트", "price": 19800, "shipping_fee": 0},
        {"source": "coupang", "mall": "쿠팡", "title": "꼬마버스 타요", "price": 17900, "shipping_fee": 0},
        {"source": "coupang", "mall": "쿠팡", "title": "아이윌컴퍼니 프리미엄 시티 컨테이너 트럭", "price": 18900, "shipping_fee": 0},
        {"source": "naver", "mall": "11번가", "title": "시티트럭 시리즈 키즈캔디", "price": 9900, "shipping_fee": 0},
    ]
    monkeypatch.setattr(
        monitor,
        "_collect_naver",
        lambda p, s, c: ([it for it in items if it["source"] == "naver"], {"status": "ok", "method": "페이지", "count": 1, "message": ""}),
    )
    monkeypatch.setattr(
        monitor,
        "_collect_coupang",
        lambda p, s, c: ([it for it in items if it["source"] == "coupang"], {"status": "ok", "method": "브라우저", "count": 3, "message": ""}),
    )
    storage.save_products(
        [make_product(name="카이스 시티트럭 4종 세트", keyword="카이스 시티트럭", our_price=19800)]
    )
    product = storage.load_products()[0]
    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    assert result["match_keyword"] is True
    assert result["keyword_phrase"] == "카이스 시티트럭"
    assert [item["title"] for item in result["items"]] == ["하하컴퍼니 카이스 시티트럭 중장비 4종 세트"]
    assert result["stats"]["keyword_mismatch"] == 3
    assert result["stats"]["total"] == 4
    assert result["stats"]["kept"] == 1


def test_keyword_match_can_be_turned_off(armed_settings, fake_sources, monkeypatch):
    items = [
        {"source": "coupang", "mall": "쿠팡", "title": "하하컴퍼니 카이스 시티트럭 4종", "price": 19800, "shipping_fee": 0},
        {"source": "coupang", "mall": "쿠팡", "title": "꼬마버스 타요", "price": 17900, "shipping_fee": 0},
    ]
    monkeypatch.setattr(
        monitor,
        "_collect_naver",
        lambda p, s, c: ([], {"status": "ok", "method": "페이지", "count": 0, "message": ""}),
    )
    monkeypatch.setattr(
        monitor,
        "_collect_coupang",
        lambda p, s, c: (items, {"status": "ok", "method": "브라우저", "count": 2, "message": ""}),
    )
    storage.save_products(
        [
            make_product(
                name="카이스 시티트럭 4종 세트",
                keyword="카이스 시티트럭",
                our_price=19800,
                match_keyword=False,
            )
        ]
    )
    result = monitor.check_one(
        storage.load_products()[0], armed_settings, monitor.RunContext(armed_settings, fetcher=object())
    )
    assert result["match_keyword"] is False
    assert result["stats"]["keyword_mismatch"] == 0
    assert len(result["items"]) == 2


def test_shipping_filter_free_only_keeps_rocket_and_free(armed_settings, fake_sources, monkeypatch):
    items = [
        {"source": "naver", "mall": "11번가", "title": "무료배송 무선 청소기", "price": 33000, "shipping_fee": 0, "link": ""},
        {"source": "naver", "mall": "G마켓", "title": "배송비 무선 청소기", "price": 30000, "shipping_fee": 3000, "link": ""},
        {"source": "coupang", "mall": "쿠팡", "title": "로켓 무선 청소기", "price": 35000, "shipping_fee": 0, "rocket": True, "link": ""},
    ]
    monkeypatch.setattr(
        monitor, "_collect_naver",
        lambda p, s, c: (items, {"status": "ok", "method": "페이지", "count": 3, "message": ""}),
    )
    monkeypatch.setattr(
        monitor, "_collect_coupang",
        lambda p, s, c: ([], {"status": "skipped", "method": "브라우저", "count": 0, "message": "꺼짐"}),
    )
    storage.save_products([make_product(shipping_filter="free")])
    result = monitor.check_one(storage.load_products()[0], armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    titles = [item["title"] for item in result["items"]]
    assert titles == ["무료배송 무선 청소기", "로켓 무선 청소기"]
    assert result["stats"]["shipping"] == 1
    assert result["shipping_filter"] == "free"


def test_history_row_and_csv_carry_shipping_breakdown(armed_settings, fake_sources, monkeypatch):
    items = [
        {"source": "naver", "mall": "11번가", "title": "무선 청소기", "price": 36000, "shipping_fee": 3000, "link": ""},
    ]
    monkeypatch.setattr(
        monitor, "_collect_naver",
        lambda p, s, c: (items, {"status": "ok", "method": "페이지", "count": 1, "message": ""}),
    )
    monkeypatch.setattr(
        monitor, "_collect_coupang",
        lambda p, s, c: ([], {"status": "skipped", "method": "브라우저", "count": 0, "message": "꺼짐"}),
    )
    storage.save_products([make_product()])
    monitor.check_one(storage.load_products()[0], armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    row = storage.load_history()[-1]
    assert row["lowest_product_price"] == 36000
    assert row["lowest_shipping_fee"] == 3000
    assert row["lowest_price"] == 39000
    assert row["lowest_shipping_type"] == "유료배송"

    csv_text = storage.history_csv_text()
    assert "최저 상품가" in csv_text
    assert "배송유형" in csv_text
    assert "36,000" in csv_text
    assert "3,000" in csv_text
    assert "39,000" in csv_text


def test_check_one_finds_hits_and_sends_alert(armed_settings, fake_sources):
    storage.save_products([make_product()])
    product = storage.load_products()[0]

    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    # 리필(제외 키워드), 15,800원(최소 정상가 15,960원 미만)은 걸러진다
    prices = [item["price"] for item in result["items"]]
    assert prices == [32800, 35900, 55000]
    assert [hit["price"] for hit in result["hits"]] == [32800, 35900]
    assert result["lowest_price"] == 32800
    assert result["status"] == "정상"
    assert result["alert"]["sent"] is True
    assert fake_sources["telegram"] == 1
    assert "무선 핸디 청소기" in fake_sources["last_text"]
    assert "32,800원" in fake_sources["last_text"]

    history = storage.load_history()
    assert len(history) == 1
    assert history[0]["hits"] == 2
    assert history[0]["alert"] == "보냄"

    latest = storage.load_latest()["p1"]
    assert latest["lowest_mall"] == "11번가"
    assert storage.last_checked("p1") is not None


def test_second_check_within_cooldown_does_not_repeat(armed_settings, fake_sources):
    storage.save_products([make_product()])
    product = storage.load_products()[0]
    ctx = monitor.RunContext(armed_settings, fetcher=object())

    first = monitor.check_one(product, armed_settings, ctx)
    second = monitor.check_one(product, armed_settings, ctx)

    assert first["alert"]["sent"] is True
    assert second["alert"]["sent"] is False
    assert second["alert"]["skipped"] == 2
    assert "이미 알린" in second["alert"]["message"]
    assert fake_sources["telegram"] == 1
    assert storage.load_history()[-1]["alert"] == "이미 알림"


def test_alert_returns_after_cooldown(armed_settings, fake_sources):
    storage.save_products([make_product()])
    product = storage.load_products()[0]
    ctx = monitor.RunContext(armed_settings, fetcher=object())
    monitor.check_one(product, armed_settings, ctx)

    # 알림 기록을 13시간 전으로 돌린다
    state = storage.load_alert_state()
    old = storage.iso(storage.now_kst() - timedelta(hours=13))
    for key in state["sent"]:
        state["sent"][key] = old
    storage.save_alert_state(state)

    again = monitor.check_one(product, armed_settings, ctx)
    assert again["alert"]["sent"] is True
    assert fake_sources["telegram"] == 2


def test_no_alert_when_prices_above_group_price(armed_settings, fake_sources, monkeypatch):
    monkeypatch.setattr(
        monitor,
        "_collect_naver",
        lambda p, s, c: ([{"source": "naver", "mall": "11번가", "title": "무선 청소기", "price": 55000, "link": ""}],
                         {"status": "ok", "method": "API", "count": 1, "message": ""}),
    )
    monkeypatch.setattr(
        monitor,
        "_collect_coupang",
        lambda p, s, c: ([], {"status": "ok", "method": "브라우저", "count": 0, "message": ""}),
    )
    storage.save_products([make_product()])
    product = storage.load_products()[0]
    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))
    assert result["hits"] == []
    assert result["alert"]["sent"] is False
    assert result["alert"]["message"] == "공구가 이하 상품 없음"
    assert fake_sources["telegram"] == 0


def test_source_error_is_recorded_and_other_source_continues(armed_settings, fake_sources, monkeypatch):
    monkeypatch.setattr(
        monitor,
        "_collect_naver",
        lambda p, s, c: ([], {"status": "error", "method": "페이지", "count": 0, "message": "사이트가 자동 접속을 막았습니다"}),
    )
    storage.save_products([make_product()])
    product = storage.load_products()[0]
    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))

    assert result["status"] == "일부 오류"
    assert result["hits"][0]["mall"] == "쿠팡"
    history = storage.load_history()[-1]
    assert history["status"] == "일부 오류"
    assert "네이버" in history["note"]


def test_both_sources_failing_marks_error(armed_settings, fake_sources, monkeypatch):
    monkeypatch.setattr(
        monitor, "_collect_naver",
        lambda p, s, c: ([], {"status": "error", "method": "페이지", "count": 0, "message": "차단"}),
    )
    monkeypatch.setattr(
        monitor, "_collect_coupang",
        lambda p, s, c: ([], {"status": "error", "method": "브라우저", "count": 0, "message": "차단"}),
    )
    storage.save_products([make_product()])
    product = storage.load_products()[0]
    result = monitor.check_one(product, armed_settings, monitor.RunContext(armed_settings, fetcher=object()))
    assert result["status"] == "오류"
    assert result["items"] == []


def test_coupang_disabled_is_skipped(armed_settings, monkeypatch):
    settings = storage.load_settings()
    settings["coupang"]["enabled"] = False
    product = make_product()
    items, status = monitor._collect_coupang(
        product, settings, monitor.RunContext(settings, fetcher=object(), sleeper=lambda s: None)
    )
    assert items == []
    assert status["status"] == "skipped"
    assert status["message"] == "설정에서 꺼져 있음"


def test_run_check_skips_disabled_products(armed_settings, fake_sources):
    storage.save_products([make_product(), make_product(id="p2", name="꺼진 상품", enabled=False)])
    outcome = monitor.run_check(settings=armed_settings, fetcher=object())
    assert outcome["busy"] is False
    assert len(outcome["results"]) == 1
    assert outcome["results"][0]["product_id"] == "p1"


def test_run_check_returns_busy_when_locked(armed_settings, fake_sources):
    storage.save_products([make_product()])
    assert monitor.RUN_LOCK.acquire(blocking=False) is True
    try:
        outcome = monitor.run_check(settings=armed_settings, fetcher=object())
    finally:
        monitor.RUN_LOCK.release()
    assert outcome["busy"] is True


def test_due_product_ids_respects_interval(armed_settings):
    storage.save_products(
        [
            make_product(id="due", interval_minutes=30),
            make_product(id="manual", interval_minutes=0),
            make_product(id="recent", interval_minutes=60),
            make_product(id="disabled", interval_minutes=30, enabled=False),
        ]
    )
    storage.mark_checked("recent")
    due = monitor.due_product_ids(now=storage.now_kst())
    assert due == ["due"]


def test_next_check_time():
    storage.save_products([make_product(id="p1", interval_minutes=60)])
    product = storage.load_products()[0]
    assert monitor.next_check_time(product) is not None
    storage.mark_checked("p1")
    expected = storage.last_checked("p1") + timedelta(minutes=60)
    assert monitor.next_check_time(product) == expected
    assert monitor.next_check_time(make_product(interval_minutes=0)) is None


def test_collect_naver_falls_back_to_page(monkeypatch, armed_settings):
    def boom(*args, **kwargs):
        raise RuntimeError("API 종료(404)")

    monkeypatch.setattr(monitor.naver_api, "search", boom)
    monkeypatch.setattr(
        monitor.naver_shopping, "search",
        lambda keyword, fetcher, limit=30, notes=None: [{"source": "naver", "mall": "11번가", "title": "청소기", "price": 30000, "link": ""}],
    )
    settings = storage.load_settings()
    settings["naver"].update({"mode": "auto", "client_id": "id", "client_secret": "sec"})
    items, status = monitor._collect_naver(make_product(), settings, monitor.RunContext(settings, fetcher=object(), sleeper=lambda s: None))
    assert len(items) == 1
    assert status["status"] == "ok"
    assert status["method"] == "페이지"
    assert "API" in status["message"]


def test_collect_naver_api_mode_returns_error_without_page(monkeypatch, armed_settings):
    monkeypatch.setattr(monitor.naver_api, "search", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("401")))
    settings = storage.load_settings()
    settings["naver"].update({"mode": "api", "client_id": "id", "client_secret": "sec"})
    items, status = monitor._collect_naver(make_product(), settings, monitor.RunContext(settings, fetcher=object()))
    assert items == []
    assert status["status"] == "error"


def test_scheduler_tick_respects_auto_switch(monkeypatch, armed_settings):
    storage.save_products([make_product()])
    settings = storage.load_settings()
    settings["schedule"]["auto_enabled"] = False
    storage.save_settings(settings)

    called = {"n": 0}

    def fake_run_check(**kwargs):
        called["n"] += 1
        return {"busy": False, "results": [], "message": "가짜 점검"}

    monkeypatch.setattr(monitor, "run_check", fake_run_check)
    runner = scheduler.Scheduler(tick_seconds=60)
    runner.tick()
    assert called["n"] == 0

    settings["schedule"]["auto_enabled"] = True
    storage.save_settings(settings)
    runner.tick()
    assert called["n"] == 1


# ---------------------------------------------------------------- 창 보이기·CAPTCHA 대기
def test_run_context_opens_visible_window_from_default_settings(monkeypatch):
    """설정 기본값이 '창 보이기'라 네이버 CAPTCHA 를 창에서 풀 수 있다."""
    from core import browser as browser_module

    created = {}

    class FakeFetcher:
        def __init__(self, **kwargs):
            created.update(kwargs)
            self.captcha_note = ""

        def start(self):
            created["started"] = True

        def close(self):
            created["closed"] = True

    monkeypatch.setattr(browser_module, "PageFetcher", FakeFetcher)
    settings = storage.load_settings()
    ctx = monitor.RunContext(settings)

    assert isinstance(ctx.browser(), FakeFetcher)
    assert created["headless"] is False
    assert created["started"] is True
    ctx.close()
    assert created["closed"] is True


def test_naver_check_message_mentions_captcha_pass(monkeypatch):
    """네이버 확인 창을 직접 통과했으면 점검 결과 메시지에도 그 사실이 남는다."""

    class FakeFetcher:
        captcha_note = ""

    fetcher = FakeFetcher()

    def fake_search(keyword, f, limit=30, notes=None):
        f.captcha_note = "네이버 '자동 접속 확인'을 창에서 직접 통과한 뒤 결과를 읽었습니다."
        return naver_items()

    monkeypatch.setattr(monitor.naver_shopping, "search", fake_search)
    settings = storage.load_settings()
    settings["naver"]["mode"] = "page"
    ctx = monitor.RunContext(settings, fetcher=fetcher)

    items, info = monitor._collect_naver(make_product(), settings, ctx)

    assert len(items) == len(naver_items())
    assert "자동 접속 확인" in info["message"]


def test_naver_check_message_mentions_alternate_route(monkeypatch):
    """쇼핑이 막혀 통합검색으로 읽었으면 점검 기록에도 그 사실이 남는다."""

    class FakeFetcher:
        captcha_note = ""

    def fake_search(keyword, f, limit=30, notes=None):
        if notes is not None:
            notes.append(monitor.naver_shopping.ROUTE_NOTE_NEXEARCH)
        return naver_items()

    monkeypatch.setattr(monitor.naver_shopping, "search", fake_search)
    settings = storage.load_settings()
    settings["naver"]["mode"] = "page"
    ctx = monitor.RunContext(settings, fetcher=FakeFetcher())

    items, info = monitor._collect_naver(make_product(), settings, ctx)

    assert len(items) == len(naver_items())
    assert "통합검색" in info["message"]
    assert info["status"] == "ok"
