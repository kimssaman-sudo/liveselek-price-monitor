"""화면(app.py)이 오류 없이 뜨는지 확인하는 점검용 테스트."""

from pathlib import Path

import pytest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


@pytest.fixture
def app_test(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVESELEK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIVESELEK_DISABLE_SCHEDULER", "1")
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(str(APP_PATH), default_timeout=90)


def test_app_renders_empty_state(app_test):
    app_test.run()
    assert not app_test.exception
    titles = [block.value for block in app_test.markdown]
    assert any("리브셀렉 공구 최저가 감시" in str(text) for text in titles)


def test_app_sidebar_has_update_button(app_test):
    app_test.run()
    assert not app_test.exception
    labels = [str(button.label) for button in app_test.button]
    assert any("업데이트 받기" in label for label in labels)


def test_app_renders_with_product(app_test):
    from core import storage

    storage.save_products(
        [
            {
                "id": "p1",
                "name": "무선 핸디 청소기",
                "keyword": "무선 청소기",
                "our_price": 39900,
                "exclude_keywords": "리필",
                "min_price_enabled": True,
                "min_price_ratio": 40,
                "compare_mode": "lt",
                "shipping_filter": "free",
                "interval_minutes": 60,
                "enabled": True,
                "memo": "테스트",
                "created_at": storage.iso(),
            }
        ]
    )
    storage.set_latest(
        "p1",
        {
            "product_id": "p1",
            "product_name": "무선 핸디 청소기",
            "our_price": 39900,
            "checked_at": storage.iso(),
            "status": "정상",
            "sources": {
                "naver": {"status": "ok", "method": "페이지", "count": 3, "message": ""},
                "coupang": {"status": "ok", "method": "브라우저", "count": 1, "message": ""},
            },
            "stats": {"total": 4, "kept": 3, "excluded": 1, "cheap": 0},
            "items": [
                {"source": "naver", "mall": "11번가", "title": "무선 청소기", "price": 32800, "shipping_fee": 0,
                 "total_price": 32800, "shipping_type": "무료배송", "rocket": False, "link": "https://a", "below": True},
                {"source": "coupang", "mall": "쿠팡", "title": "무선 청소기", "price": 43000, "shipping_fee": 3000,
                 "total_price": 46000, "shipping_type": "유료배송", "rocket": False, "link": "https://b", "below": False},
            ],
            "hits": [{"source": "naver", "mall": "11번가", "title": "무선 청소기", "price": 32800,
                      "shipping_fee": 0, "total_price": 32800, "shipping_type": "무료배송", "link": "https://a"}],
            "lowest_price": 32800,
            "lowest_product_price": 32800,
            "lowest_shipping_fee": 0,
            "lowest_shipping_type": "무료배송",
            "lowest_mall": "11번가",
            "alert": {"sent": True, "fresh": 1, "skipped": 0, "channels": [], "message": "알림 발송 완료"},
        },
    )

    app_test.run()
    assert not app_test.exception
    assert any("무선 핸디 청소기" in str(item.value) for item in app_test.markdown)
    labels = [str(widget.label) for widget in app_test.selectbox]
    assert "비교 기준" in labels
    assert "배송 조건 필터" in labels


def _click_update(app_test, monkeypatch, outcome):
    from core import updater

    calls = {}

    def fake_update_now(base_dir=None, remote_sha=None):
        calls["called"] = True
        return outcome

    monkeypatch.setattr(updater, "update_now", fake_update_now)
    app_test.run()
    app_test.button(key="run_update").click().run()
    assert calls.get("called") is True
    return [str(item.value) for item in app_test.success] + [str(item.value) for item in app_test.error]


def test_update_button_reports_completion(app_test, monkeypatch):
    messages = _click_update(
        app_test,
        monkeypatch,
        {"ok": True, "up_to_date": False, "applied": ["app.py", "core/updater.py"], "remote": "1" * 40},
    )
    assert any("업데이트 완료" in text for text in messages)
    assert any("2_프로그램실행.bat" in text for text in messages)


def test_update_button_reports_already_latest(app_test, monkeypatch):
    messages = _click_update(
        app_test,
        monkeypatch,
        {"ok": True, "up_to_date": True, "remote": "1" * 40},
    )
    assert any("이미 최신 버전" in text for text in messages)


def test_update_button_shows_friendly_error(app_test, monkeypatch):
    from core import updater

    def fake_update_now(base_dir=None, remote_sha=None):
        raise updater.UpdaterError("인터넷에 연결하지 못했습니다.")

    monkeypatch.setattr(updater, "update_now", fake_update_now)
    app_test.run()
    app_test.button(key="run_update").click().run()

    errors = [str(item.value) for item in app_test.error]
    assert any("업데이트하지 못했습니다" in text and "인터넷" in text for text in errors)
    assert not app_test.exception


def test_app_sidebar_has_login_window_button(app_test):
    app_test.run()
    assert not app_test.exception
    labels = [str(button.label) for button in app_test.button]
    assert any("네이버·쿠팡 로그인 창 열기" in label for label in labels)


def test_login_window_button_shows_guide(app_test, monkeypatch):
    from core import login_window

    called = {}

    def fake_open(**kwargs):
        called["yes"] = True
        return {"ok": True, "pid": 4321, "log": "data/browser_login.log"}

    monkeypatch.setattr(login_window, "open_login_window", fake_open)
    app_test.run()
    app_test.button(key="open_login_window").click().run()

    assert called.get("yes") is True
    assert not app_test.exception
    messages = [str(item.value) for item in app_test.success]
    assert any("한 번만 로그인" in text and "창을 닫아" in text for text in messages)


def test_login_window_button_reports_failure(app_test, monkeypatch):
    from core import login_window

    monkeypatch.setattr(
        login_window,
        "open_login_window",
        lambda **kwargs: {"ok": False, "message": "이미 같은 프로필을 쓰는 크롬 창이 열려 있습니다."},
    )
    app_test.run()
    app_test.button(key="open_login_window").click().run()

    assert not app_test.exception
    errors = [str(item.value) for item in app_test.error]
    assert any("이미 같은 프로필" in text for text in errors)


# ---------------------------------------------------------------- 새 화면 구조
def _seed_products(*products):
    from core import storage

    base = {
        "keyword": "",
        "exclude_keywords": "",
        "min_price_enabled": True,
        "min_price_ratio": 40,
        "compare_mode": "le",
        "shipping_filter": "all",
        "interval_minutes": 60,
        "enabled": True,
        "memo": "",
    }
    rows = []
    for row in products:
        merged = dict(base)
        merged.update(row)
        merged.setdefault("id", row["name"])
        merged.setdefault("created_at", storage.iso())
        rows.append(merged)
    storage.save_products(rows)
    return rows


def test_top_area_has_kpi_and_check_button(app_test):
    app_test.run()
    assert not app_test.exception
    markdown = " ".join(str(item.value) for item in app_test.markdown)
    for label in ("등록 상품", "최저가 포착", "마지막 점검", "자동 감시"):
        assert label in markdown
    assert app_test.button(key="check_all").label == "🔍 지금 바로 전체 점검"
    assert any("새 공구 상품 등록" in str(exp.label) for exp in app_test.expander)


def test_sidebar_keeps_only_core_controls(app_test):
    app_test.run()
    assert not app_test.exception
    sidebar = app_test.sidebar
    assert len(sidebar.text_input) == 0
    assert len(sidebar.checkbox) == 0
    assert len(sidebar.radio) == 0
    assert len(sidebar.selectbox) == 0
    assert len(sidebar.slider) == 0
    labels = [str(button.label) for button in sidebar.button]
    assert any("로그인 창 열기" in label for label in labels)
    assert any("업데이트 받기" in label for label in labels)


def test_sidebar_shows_auto_status(app_test):
    app_test.run()
    assert not app_test.exception
    text = " ".join(str(item.value) for item in app_test.sidebar.markdown)
    assert "자동 감시" in text
    assert "ON" in text


def test_settings_tab_holds_detailed_options(app_test):
    app_test.run()
    assert not app_test.exception
    assert app_test.radio(key="naver_mode") is not None
    assert app_test.toggle(key="tg_enabled") is not None
    assert app_test.toggle(key="em_enabled") is not None
    assert app_test.toggle(key="auto_on") is not None
    assert app_test.selectbox(key="pr_interval") is not None
    assert app_test.button(key="save_settings") is not None
    assert app_test.button(key="test_alert") is not None
    # 네이버 CAPTCHA 방지를 위해 창 보이기가 기본으로 켜져 있고, 문구도 그 용도를 알려 준다
    visible = app_test.checkbox(key="br_headless")
    assert "네이버 차단 방지 권장" in visible.label
    assert visible.value is True


def test_settings_save_persists_values(app_test):
    from core import storage

    app_test.run()
    app_test.toggle(key="tg_enabled").set_value(True).run()
    app_test.text_input(key="tg_token").set_value("123456:ABC-DEF").run()
    app_test.text_input(key="tg_chat").set_value("98765").run()
    app_test.selectbox(key="pr_interval").set_value("30분마다").run()
    app_test.button(key="save_settings").click().run()

    assert not app_test.exception
    saved = storage.load_settings()
    assert saved["alerts"]["telegram"]["enabled"] is True
    assert saved["alerts"]["telegram"]["bot_token"] == "123456:ABC-DEF"
    assert saved["alerts"]["telegram"]["chat_id"] == "98765"
    assert saved["products"]["default_interval_minutes"] == 30
    assert any("설정을 저장했습니다" in str(item.value) for item in app_test.success)


def test_quick_add_registers_product(app_test):
    from core import storage

    app_test.run()
    # 폼 안의 값은 [등록]을 누를 때 함께 넘어가므로 중간에 run() 하지 않는다.
    app_test.text_input(key="q_name").set_value("테스트 공구 상품")
    app_test.number_input(key="q_price").set_value(19900)
    app_test.selectbox(key="q_compare").set_value("lt")
    app_test.selectbox(key="q_shipping").set_value("free")
    submits = [button for button in app_test.button if str(button.label) == "등록"]
    assert submits, "빠른 등록 단추를 찾지 못했습니다."
    submits[0].click().run()

    assert not app_test.exception
    products = storage.load_products()
    assert len(products) == 1
    assert products[0]["name"] == "테스트 공구 상품"
    assert products[0]["our_price"] == 19900
    assert products[0]["compare_mode"] == "lt"
    assert products[0]["shipping_filter"] == "free"
    assert products[0]["enabled"] is True
    assert any("등록했습니다" in str(item.value) for item in app_test.success)


def test_quick_add_requires_name(app_test):
    from core import storage

    app_test.run()
    submits = [button for button in app_test.button if str(button.label) == "등록"]
    submits[0].click().run()
    assert not app_test.exception
    errors = [str(item.value) for item in app_test.error]
    assert any("상품 이름" in text for text in errors)
    assert storage.load_products() == []


def test_check_all_runs_monitor_and_reports(app_test, monkeypatch):
    from core import monitor

    _seed_products({"name": "무선 청소기", "our_price": 39900})
    calls = {}

    def fake_run_check(product_ids=None, settings=None, fetcher=None, sleeper=None):
        calls["product_ids"] = product_ids
        return {
            "busy": False,
            "results": [{"product_name": "무선 청소기", "alert": {"message": "알림 발송 완료"}}],
            "message": "1개 상품 점검 완료",
        }

    monkeypatch.setattr(monitor, "run_check", fake_run_check)
    app_test.run()
    app_test.button(key="check_all").click().run()

    assert not app_test.exception
    assert calls["product_ids"] is None
    messages = [str(item.value) for item in app_test.success]
    assert any("1개 상품 점검 완료" in text for text in messages)


def test_results_tab_filter_and_cards(app_test):
    from core import storage

    _seed_products(
        {"name": "무선 청소기", "our_price": 39900},
        {"name": "한우 세트", "our_price": 45000},
    )
    storage.set_latest(
        "무선 청소기",
        {
            "product_name": "무선 청소기",
            "our_price": 39900,
            "checked_at": storage.iso(),
            "status": "정상",
            "sources": {},
            "stats": {"total": 2, "kept": 1},
            "items": [],
            "hits": [{"mall": "11번가", "title": "무선 청소기", "price": 32800, "shipping_fee": 0,
                      "total_price": 32800, "shipping_type": "무료배송", "link": "https://a"}],
            "lowest_price": 32800,
            "lowest_mall": "11번가",
            "alert": {"message": "알림 발송 완료"},
        },
    )
    app_test.run()

    assert not app_test.exception
    assert app_test.radio(key="res_filter") is not None
    markdown = " ".join(str(item.value) for item in app_test.markdown)
    assert "특가 포착" in markdown
    assert "아직 점검 전" in markdown  # 결과가 없는 상품은 미점검으로 표시

    app_test.radio(key="res_filter").set_value("⚠️ 오류만").run()
    assert not app_test.exception
    infos = [str(item.value) for item in app_test.info]
    assert any("오류로 끝난 점검이 없습니다" in text for text in infos)

    app_test.radio(key="res_filter").set_value("🚨 특가만").run()
    assert not app_test.exception
    infos = [str(item.value) for item in app_test.info]
    assert not any("오류로 끝난 점검이 없습니다" in text for text in infos)


def test_products_tab_toggle_and_single_check(app_test, monkeypatch):
    from core import monitor, storage

    _seed_products({"id": "p1", "name": "무선 청소기", "our_price": 39900})
    app_test.run()
    toggle = app_test.toggle(key="en_p1_1")
    toggle.set_value(False).run()

    assert not app_test.exception
    assert storage.find_product("p1")["enabled"] is False
    assert any("감시를 껐습니다" in str(item.value) for item in app_test.success)

    calls = {}
    monkeypatch.setattr(
        monitor,
        "run_check",
        lambda product_ids=None, settings=None, fetcher=None, sleeper=None: calls.update(pid=product_ids)
        or {"busy": False, "results": [], "message": "1개 상품 점검 완료"},
    )
    storage.upsert_product({**storage.find_product("p1"), "enabled": True})
    app_test.run()
    app_test.button(key="check_p1").click().run()
    assert calls.get("pid") == ["p1"]


def test_products_tab_search_keyword_match_checkbox(app_test):
    """상품 등록·수정 화면에서 '검색어 일치' 체크박스를 끄고 저장하면 상품에 반영된다."""
    from core import storage

    _seed_products({"id": "p1", "name": "카이스 시티트럭 4종 세트", "keyword": "카이스 시티트럭", "our_price": 19800})
    app_test.run()
    assert not app_test.exception

    label = "상품명에 검색 키워드가 그대로 들어간 것만 보기"
    box = app_test.checkbox(key="edit_p1_match")
    assert str(box.label) == label
    assert box.value is True                      # 기본값은 켜짐(기존 상품도 켜짐)

    box.set_value(False)
    submits = [button for button in app_test.button if str(button.label) == "수정 저장"]
    assert submits, "수정 저장 단추를 찾지 못했습니다."
    submits[0].click().run()

    assert not app_test.exception
    assert storage.find_product("p1")["match_keyword"] is False


def test_quick_add_turns_keyword_match_on(app_test):
    from core import storage

    app_test.run()
    app_test.text_input(key="q_name").set_value("카이스 시티트럭 4종 세트")
    app_test.number_input(key="q_price").set_value(19800)
    submits = [button for button in app_test.button if str(button.label) == "등록"]
    submits[0].click().run()

    assert not app_test.exception
    product = storage.load_products()[0]
    assert product["match_keyword"] is True
    assert product["keyword"] == "카이스 시티트럭 4종 세트"


def test_history_tab_has_filters_and_csv(app_test):
    from core import storage

    storage.append_history(
        [
            {"time": storage.iso(), "product": "무선 청소기", "status": "정상", "naver": "12건",
             "coupang": "8건", "lowest_price": 32800, "lowest_product_price": 32800,
             "lowest_shipping_fee": 0, "lowest_shipping_type": "무료배송", "lowest_mall": "11번가",
             "hits": 2, "alert": "알림 발송 완료", "note": ""}
        ]
    )
    app_test.run()

    assert not app_test.exception
    assert app_test.selectbox(key="hist_period") is not None
    assert app_test.selectbox(key="hist_product") is not None
    assert app_test.selectbox(key="hist_status") is not None
    assert len(app_test.dataframe) >= 1


def test_sidebar_expand_button_is_never_hidden(app_test):
    """사이드바를 접었을 때 나오는 [>] 펼치기 버튼을 숨기는 규칙이 없고, 늘 보이게 못박았는가.

    Streamlit 1.67 은 그 버튼을 상단 도구줄(stToolbar) 안에 넣는다. 도구줄을 통째로 숨기면
    다시 펼 방법이 사라지므로(2026-11-29 지적), 도구줄을 숨기지 않는지 함께 본다.
    """
    app_test.run()
    assert not app_test.exception
    css = "\n".join(str(block.value) for block in app_test.markdown)
    for selector in ('[data-testid="stExpandSidebarButton"]', '[data-testid="collapsedControl"]'):
        assert selector in css
    assert "display:flex !important" in css
    assert "visibility:visible !important" in css
    assert "z-index:99999 !important" in css
    # 도구줄을 display:none 하는 규칙이 남아 있으면 안 된다.
    for line in css.splitlines():
        if "display:none" in line and "stToolbar\"" in line and "Actions" not in line:
            raise AssertionError(f"도구줄을 숨기는 규칙: {line.strip()}")


def test_settings_tab_has_login_and_update_buttons(app_test):
    """설정 탭 맨 위에서도 로그인 창·업데이트를 누를 수 있는가(사이드바를 접어 둔 상태 대비)."""
    app_test.run()
    assert not app_test.exception
    labels = [str(button.label) for button in app_test.button]
    assert labels.count("🌐 네이버·쿠팡 로그인 창 열기") >= 2
    assert labels.count("🔄 업데이트 받기") >= 2
    for key in ("settings_open_login_window", "settings_run_update"):
        assert app_test.button(key=key) is not None


def test_settings_login_button_opens_window(app_test, monkeypatch):
    from core import login_window

    called = {}

    def fake_open(**kwargs):
        called["yes"] = True
        return {"ok": True, "pid": 4321, "log": "data/browser_login.log"}

    monkeypatch.setattr(login_window, "open_login_window", fake_open)
    app_test.run()
    app_test.button(key="settings_open_login_window").click().run()

    assert called.get("yes") is True
    assert not app_test.exception
    messages = [str(item.value) for item in app_test.success]
    assert any("한 번만 로그인" in text and "창을 닫아" in text for text in messages)


def test_settings_update_button_reports_completion(app_test, monkeypatch):
    from core import updater

    monkeypatch.setattr(
        updater,
        "update_now",
        lambda base_dir=None, remote_sha=None: {
            "ok": True, "up_to_date": False, "applied": ["app.py"], "remote": "2" * 40,
        },
    )
    app_test.run()
    app_test.button(key="settings_run_update").click().run()

    assert not app_test.exception
    messages = [str(item.value) for item in app_test.success]
    assert any("업데이트 완료" in text for text in messages)


def test_main_block_is_centered_when_sidebar_toggles(app_test):
    """사이드바를 열든 닫든 본문이 화면 가운데 같은 폭으로 놓이도록 하는 CSS가 들어 있는가."""
    app_test.run()
    assert not app_test.exception
    css = "\n".join(str(block.value) for block in app_test.markdown)
    assert "stMainBlockContainer" in css
    assert "max-width:1120px" in css
    assert "margin-left:auto !important" in css
    assert "margin-right:auto !important" in css
