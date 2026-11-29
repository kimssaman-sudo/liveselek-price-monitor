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
