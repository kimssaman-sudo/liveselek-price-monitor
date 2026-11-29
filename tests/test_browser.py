"""core/browser.py — 영구 프로필(launch_persistent_context) 방식과 대기·스크롤 동작 확인.

진짜 크롬을 띄우지 않고, playwright.sync_api.sync_playwright 만 가짜로 바꿔
'어떤 옵션으로 열었는지'를 본다.
"""

import pytest

from core import browser, paths


# ---------------------------------------------------------------- 가짜 playwright
class FakeResponse:
    def __init__(self, status=200):
        self.status = status


class FakeMouse:
    def __init__(self):
        self.wheels = []

    def wheel(self, dx, dy):
        self.wheels.append((dx, dy))


class FakePage:
    def __init__(self, html=None, status=200):
        self.mouse = FakeMouse()
        self.scripts = []
        self.timeouts = []
        self.goto_urls = []
        self._html = html if html is not None else "<html><body>" + ("상품 " * 400) + "</body></html>"
        self._status = status
        self.default_timeout = None

    def set_default_timeout(self, ms):
        self.default_timeout = ms

    def goto(self, url, wait_until=None, timeout=None):
        self.goto_urls.append(url)
        return FakeResponse(self._status)

    def wait_for_selector(self, selector, timeout=None):
        return None

    def wait_for_timeout(self, ms):
        self.timeouts.append(ms)

    def content(self):
        return self._html

    def evaluate(self, js):
        self.scripts.append(js)


class FakeContext:
    def __init__(self, page=None):
        self.pages = [page or FakePage()]
        self.init_scripts = []
        self.closed = False
        self.browser = None

    def add_init_script(self, script):
        self.init_scripts.append(script)

    def new_page(self):
        page = FakePage()
        self.pages.append(page)
        return page

    def close(self):
        self.closed = True


class FakeChromium:
    """launch_persistent_context 호출을 기록하고, 정해 둔 순서대로 실패시킬 수 있다."""

    def __init__(self, errors=None, page=None):
        self.calls = []
        self.errors = list(errors or [])
        self._page = page

    def launch_persistent_context(self, user_data_dir, **kwargs):
        self.calls.append((user_data_dir, kwargs))
        if self.errors:
            raise Exception(self.errors.pop(0))
        return FakeContext(self._page)

    def launch(self, **kwargs):  # 영구 프로필을 써야 하므로 이 경로로 오면 실패시킨다
        raise AssertionError("영구 프로필(launch_persistent_context)을 쓰지 않았습니다")


class FakePlaywright:
    def __init__(self, chromium):
        self.chromium = chromium
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeSyncPlaywright:
    def __init__(self, fake):
        self.fake = fake

    def start(self):
        return self.fake


@pytest.fixture
def fake_playwright(monkeypatch):
    def _install(errors=None, page=None):
        chromium = FakeChromium(errors=errors, page=page)
        fake = FakePlaywright(chromium)
        import playwright.sync_api as sync_api

        monkeypatch.setattr(sync_api, "sync_playwright", lambda: FakeSyncPlaywright(fake))
        return fake

    return _install


# ---------------------------------------------------------------- 영구 프로필
def test_start_uses_persistent_profile_in_data_dir(fake_playwright):
    fake = fake_playwright()
    fetcher = browser.PageFetcher(headless=True)
    fetcher.start()

    assert len(fake.chromium.calls) == 1
    user_data_dir, kwargs = fake.chromium.calls[0]
    assert user_data_dir == str(paths.browser_profile_dir())
    assert user_data_dir == str(paths.data_dir() / "browser_profile")
    assert paths.browser_profile_dir().is_dir()          # 실제로 만들어 두었는지
    assert kwargs["headless"] is True
    assert kwargs["locale"] == "ko-KR"
    assert kwargs["timezone_id"] == "Asia/Seoul"
    fetcher.close()


def test_start_does_not_fake_headers_or_user_agent(fake_playwright):
    fake = fake_playwright()
    with browser.PageFetcher() as fetcher:
        _, kwargs = fake.chromium.calls[0]
        assert "extra_http_headers" not in kwargs      # 인위적 헤더 덮어쓰기 없음
        assert "user_agent" not in kwargs              # 크롬 기본 User-Agent 그대로
        assert fetcher._page is not None


def test_start_uses_given_profile_dir(fake_playwright, tmp_path):
    fake = fake_playwright()
    custom = tmp_path / "남는프로필"
    fetcher = browser.PageFetcher(profile_dir=custom)
    fetcher.start()
    assert fake.chromium.calls[0][0] == str(custom)
    fetcher.close()


def test_start_falls_back_to_next_browser_channel(fake_playwright):
    """설치된 크롬이 없으면 playwright 크로미움 → 기본 크로미움 → 엣지 순으로 시도한다."""
    fake = fake_playwright(errors=["chrome 실행 파일을 찾을 수 없습니다"])
    fetcher = browser.PageFetcher()
    fetcher.start()
    channels = [kwargs.get("channel") for _, kwargs in fake.chromium.calls]
    assert channels == ["chrome", "chromium"]
    fetcher.close()


def test_start_falls_back_to_all_candidates(fake_playwright):
    fake = fake_playwright(errors=["no chrome", "no chromium", "no default", "no edge"])
    with pytest.raises(browser.BrowserUnavailable):
        browser.PageFetcher().start()
    channels = [kwargs.get("channel") for _, kwargs in fake.chromium.calls]
    assert channels == ["chrome", "chromium", None, "msedge"]


def test_start_reports_profile_lock_without_trying_other_channels(fake_playwright):
    fake = fake_playwright(errors=["ProcessSingleton: failed to create ... User Data Directory is already in use"])
    fetcher = browser.PageFetcher()
    with pytest.raises(browser.BrowserUnavailable) as caught:
        fetcher.start()
    message = str(caught.value)
    assert "이미 같은 프로필" in message
    assert "로그인 창" in message
    assert len(fake.chromium.calls) == 1               # 프로필 문제는 다른 브라우저로 바꿔도 같다


def test_start_reports_missing_browser(fake_playwright):
    fake_playwright(errors=["no chrome"] * 4)
    with pytest.raises(browser.BrowserUnavailable) as caught:
        browser.PageFetcher().start()
    assert "크롬 계열 브라우저를 열지 못했습니다" in str(caught.value)


# ---------------------------------------------------------------- 읽기
def test_html_waits_longer_and_scrolls_once(fake_playwright):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher()
    html = fetcher.html("https://search.shopping.naver.com/search/all?query=청소기")

    assert "상품" in html
    assert page.timeouts and page.timeouts[0] == browser.DEFAULT_SETTLE_MS == 2500
    assert page.mouse.wheels == [(0, 1500)]            # 한 번 내려 아래 상품까지 그린다
    assert any("scrollTo(0, 0)" in script for script in page.scripts)   # 다시 맨 위로
    assert len(page.timeouts) >= 2                     # 스크롤 뒤에도 조금 기다린다
    fetcher.close()


def test_html_can_turn_off_scroll(fake_playwright):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher()
    fetcher.html("https://example.com", scroll=False)
    assert page.mouse.wheels == []
    fetcher.close()


def test_html_reports_block_status(fake_playwright):
    fake_playwright(page=FakePage(status=403))
    fetcher = browser.PageFetcher()
    with pytest.raises(browser.BrowserBlocked) as caught:
        fetcher.html("https://www.coupang.com/np/search?q=청소기")
    assert "403" in str(caught.value)
    assert "로그인 창" in str(caught.value)
    fetcher.close()


def test_html_reports_empty_page(fake_playwright):
    fake_playwright(page=FakePage(html="<html></html>"))
    fetcher = browser.PageFetcher()
    with pytest.raises(browser.BrowserBlocked):
        fetcher.html("https://example.com")
    fetcher.close()


def test_close_closes_context_and_stops_playwright(fake_playwright):
    fake = fake_playwright()
    fetcher = browser.PageFetcher()
    fetcher.start()
    context = fetcher._context
    fetcher.close()
    assert context.closed is True
    assert fake.stopped is True
    assert fetcher._page is None


def test_profile_locked_helper():
    assert browser.profile_locked("ProcessSingleton 창")
    assert browser.profile_locked("User Data Directory is already in use")
    assert not browser.profile_locked("chrome 실행 파일을 찾을 수 없습니다")
