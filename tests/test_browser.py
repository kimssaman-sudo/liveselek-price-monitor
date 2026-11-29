"""core/browser.py — 실제 크롬(CDP) 우선 실행, 자동화 플래그 제거, 폴백, 워밍업 확인.

진짜 크롬을 띄우지 않고, playwright.sync_api.sync_playwright 와 subprocess.Popen 만 가짜로 바꿔
'어떤 옵션으로 열었는지'를 본다.
"""

import subprocess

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
    def __init__(self, html=None, status=200, statuses=None):
        self.mouse = FakeMouse()
        self.scripts = []
        self.timeouts = []
        self.goto_urls = []
        self._html = html if html is not None else "<html><body>" + ("상품 " * 400) + "</body></html>"
        self._status = status
        self._statuses = list(statuses or [])
        self.default_timeout = None

    def set_default_timeout(self, ms):
        self.default_timeout = ms

    def goto(self, url, wait_until=None, timeout=None):
        self.goto_urls.append(url)
        status = self._statuses.pop(0) if self._statuses else self._status
        return FakeResponse(status)

    def wait_for_selector(self, selector, timeout=None):
        return None

    def wait_for_timeout(self, ms):
        self.timeouts.append(ms)

    def content(self):
        return self._html

    def evaluate(self, js):
        self.scripts.append(js)


class FakeCDPSession:
    def __init__(self, browser=None):
        self.browser = browser
        self.sent = []

    def send(self, method, params=None):
        self.sent.append((method, params))
        if self.browser is not None:
            self.browser.cdp_messages.append((method, params))
            if method == "Browser.close" and self.browser.proc is not None:
                self.browser.proc.returncode = 0  # 크롬이 스스로 꺼진 것처럼
        return {}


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

    def new_cdp_session(self, page=None):
        return FakeCDPSession(self.browser)

    def close(self):
        self.closed = True


class FakeCDPBrowser:
    """connect_over_cdp 로 붙은 실제 크롬(가짜)."""

    def __init__(self, context=None, proc=None):
        self.contexts = [context or FakeContext()]
        self.proc = proc
        self.cdp_messages = []
        self.closed = False
        self.waited = None

    def new_browser_cdp_session(self):
        return FakeCDPSession(self)

    def new_context(self):
        context = FakeContext()
        self.contexts.append(context)
        return context

    def close(self):
        self.closed = True

    def wait_for_event(self, event, timeout=None):
        self.waited = (event, timeout)


class FakeChromium:
    """launch_persistent_context / connect_over_cdp 호출을 기록하고, 정해 둔 순서대로 실패시킬 수 있다."""

    def __init__(self, errors=None, page=None, cdp_browser=None, connect_error=None):
        self.calls = []
        self.connect_calls = []
        self.errors = list(errors or [])
        self._page = page
        self.cdp_browser = cdp_browser
        self.connect_error = connect_error

    def launch_persistent_context(self, user_data_dir, **kwargs):
        self.calls.append((user_data_dir, kwargs))
        if self.errors:
            raise Exception(self.errors.pop(0))
        return FakeContext(self._page)

    def connect_over_cdp(self, endpoint):
        self.connect_calls.append(endpoint)
        if self.connect_error:
            raise Exception(self.connect_error)
        return self.cdp_browser or FakeCDPBrowser()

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


class FakeProc:
    """크롬 프로세스 대신 쓰는 가짜. returncode 가 None 이면 살아 있다는 뜻."""

    def __init__(self, returncode=None, stderr_text=""):
        self.returncode = returncode
        self.stderr = FakeStream(stderr_text)
        self.terminated = False
        self.killed = False
        self.waits = []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        if self.returncode is None:
            self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.returncode is None:
            raise subprocess.TimeoutExpired("chrome", timeout)
        return self.returncode


class FakeStream:
    def __init__(self, text=""):
        self.text = text

    def read(self):
        return self.text.encode("utf-8")


@pytest.fixture
def fake_playwright(monkeypatch):
    def _install(errors=None, page=None, cdp_browser=None, connect_error=None):
        chromium = FakeChromium(errors=errors, page=page, cdp_browser=cdp_browser, connect_error=connect_error)
        fake = FakePlaywright(chromium)
        import playwright.sync_api as sync_api

        monkeypatch.setattr(sync_api, "sync_playwright", lambda: FakeSyncPlaywright(fake))
        return fake

    return _install


@pytest.fixture
def no_real_chrome(monkeypatch):
    """이 PC에 설치된 크롬이 없는 상황 — Playwright 폴백 경로만 본다."""
    monkeypatch.setattr(browser, "find_chrome_executable", lambda: None)


@pytest.fixture
def fake_cdp_launch(monkeypatch):
    """설치된 크롬을 정해 둔 프로세스로 띄우고, 디버깅 포트가 열렸다고 답한다."""

    def _install(proc=None, endpoint_ready=True, cdp_browser=None, connect_error=None, executable="/opt/chrome/chrome.exe"):
        proc = proc or FakeProc()
        calls: dict = {}
        monkeypatch.setattr(browser, "find_chrome_executable", lambda: executable)
        monkeypatch.setattr(browser, "find_free_port", lambda: 9515)
        monkeypatch.setattr(
            browser,
            "wait_for_debug_endpoint",
            lambda port, proc=None, timeout=20.0, interval=0.25: endpoint_ready,
        )

        def fake_popen(args, **kwargs):
            calls["args"] = args
            calls["kwargs"] = kwargs
            return proc

        monkeypatch.setattr(browser.subprocess, "Popen", fake_popen)
        calls["proc"] = proc
        return calls

    return _install


# ---------------------------------------------------------------- 순수 크롬 명령줄
def test_cdp_launch_args_use_debug_port_and_profile_without_automation_flags(tmp_path):
    args = browser.cdp_launch_args("/opt/chrome/chrome.exe", 9515, tmp_path / "프로필", headless=True)

    assert args[0] == "/opt/chrome/chrome.exe"
    assert "--remote-debugging-port=9515" in args
    assert f"--user-data-dir={tmp_path / '프로필'}" in args
    assert "--no-first-run" in args
    assert "--no-default-browser-check" in args
    assert "--headless=new" in args
    # 자동화 표시 플래그는 절대 넣지 않는다(경고 배너·봇 지문)
    assert "--no-sandbox" not in args
    assert "--enable-automation" not in args
    assert not any(arg.startswith("--remote-allow-origins") for arg in args)


def test_cdp_launch_args_visible_window_has_no_headless_flag(tmp_path):
    args = browser.cdp_launch_args("/opt/chrome/chrome.exe", 9515, tmp_path, headless=False, extra=("--start-maximized",))
    assert "--headless=new" not in args
    assert args[-1] == "--start-maximized"
    assert "--no-sandbox" not in args


def test_automation_flags_constant_covers_both_flags():
    assert "--no-sandbox" in browser.AUTOMATION_FLAGS
    assert "--enable-automation" in browser.AUTOMATION_FLAGS


def test_find_chrome_executable_prefers_env_override(tmp_path, monkeypatch):
    fake = tmp_path / "chrome.exe"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("LIVESELEK_CHROME_PATH", str(fake))
    assert browser.find_chrome_executable() == str(fake)


def test_find_chrome_executable_returns_none_when_no_candidate_exists(monkeypatch, tmp_path):
    monkeypatch.delenv("LIVESELEK_CHROME_PATH", raising=False)
    monkeypatch.setattr(browser, "chrome_candidates", lambda: [tmp_path / "없는크롬.exe"])
    assert browser.find_chrome_executable() is None


def test_warmup_url_for_naver_and_coupang():
    assert browser.warmup_url_for("https://search.shopping.naver.com/search/all?query=청소기") == "https://www.naver.com"
    assert browser.warmup_url_for("https://www.coupang.com/np/search?q=청소기") == "https://www.coupang.com"
    assert browser.warmup_url_for("https://m.coupang.com/nm/search") == "https://www.coupang.com"
    assert browser.warmup_url_for("https://example.com") is None


# ---------------------------------------------------------------- 실제 크롬(CDP) 경로
def test_start_prefers_real_chrome_over_playwright(fake_playwright, fake_cdp_launch):
    context = FakeContext()
    cdp_browser = FakeCDPBrowser(context)
    fake = fake_playwright(cdp_browser=cdp_browser)
    calls = fake_cdp_launch(cdp_browser=cdp_browser)

    fetcher = browser.PageFetcher(headless=True)
    fetcher.start()

    args = calls["args"]
    assert "--remote-debugging-port=9515" in args
    assert "--no-sandbox" not in args
    assert "--enable-automation" not in args
    assert "--headless=new" in args
    assert fake.chromium.connect_calls == ["http://127.0.0.1:9515"]
    assert fake.chromium.calls == []                       # launch_persistent_context 는 쓰지 않는다
    assert fetcher.launch_note.startswith("설치된 크롬(CDP)")
    assert fetcher._page is context.pages[0]
    fetcher.close()


def test_start_real_chrome_visible_mode_has_no_headless_flag(fake_playwright, fake_cdp_launch):
    context = FakeContext()
    cdp_browser = FakeCDPBrowser(context)
    fake_playwright(cdp_browser=cdp_browser)
    calls = fake_cdp_launch(cdp_browser=cdp_browser)

    fetcher = browser.PageFetcher(headless=False)
    fetcher.start()
    assert "--headless=new" not in calls["args"]
    fetcher.close()


def test_close_quits_real_chrome_process(fake_playwright, fake_cdp_launch):
    context = FakeContext()
    proc = FakeProc()
    cdp_browser = FakeCDPBrowser(context, proc=proc)
    fake_playwright(cdp_browser=cdp_browser)
    fake_cdp_launch(proc=proc, cdp_browser=cdp_browser)

    fetcher = browser.PageFetcher()
    fetcher.start()
    fetcher.close()

    # 크롬이 스스로 꺼지도록 Browser.close 를 보낸다(쿠키 저장) → 프로세스는 강제 종료하지 않는다
    assert ("Browser.close", None) in cdp_browser.cdp_messages
    assert proc.terminated is False
    assert proc.returncode == 0
    assert cdp_browser.closed is True
    assert context.closed is True
    assert fetcher._page is None


def test_close_terminates_chrome_when_it_does_not_quit(fake_playwright, fake_cdp_launch):
    context = FakeContext()
    proc = FakeProc()  # Browser.close 를 보내도 계속 살아 있는 상황
    cdp_browser = FakeCDPBrowser(context, proc=None)  # 프로세스를 모르는 세션 → 종료 요청 안 감
    fake_playwright(cdp_browser=cdp_browser)
    fake_cdp_launch(proc=proc, cdp_browser=cdp_browser)

    fetcher = browser.PageFetcher()
    fetcher.start()
    fetcher.close()

    assert proc.terminated is True


def test_profile_lock_from_real_chrome_is_reported_without_fallback(fake_playwright, fake_cdp_launch):
    fake = fake_playwright()
    proc = FakeProc(returncode=0, stderr_text="ProcessSingleton: User Data Directory is already in use")
    fake_cdp_launch(proc=proc, endpoint_ready=False)

    with pytest.raises(browser.BrowserUnavailable) as caught:
        browser.PageFetcher().start()

    assert "이미 같은 프로필" in str(caught.value)
    assert fake.chromium.calls == []                       # 폴백도 하지 않는다


def test_falls_back_to_playwright_when_real_chrome_cannot_start(fake_playwright, fake_cdp_launch):
    fake = fake_playwright()
    proc = FakeProc(returncode=0, stderr_text="chrome: unknown error")
    fake_cdp_launch(proc=proc, endpoint_ready=False)

    fetcher = browser.PageFetcher()
    fetcher.start()

    assert len(fake.chromium.calls) == 1
    assert fetcher.launch_note.endswith("자동화 플래그 제거)")
    fetcher.close()


def test_falls_back_when_cdp_connection_fails(fake_playwright, fake_cdp_launch):
    fake = fake_playwright(connect_error="connect ECONNREFUSED 127.0.0.1:9515")
    proc = FakeProc()
    fake_cdp_launch(proc=proc)

    fetcher = browser.PageFetcher()
    fetcher.start()

    assert len(fake.chromium.calls) == 1          # 폴백으로 이어서 뜬다
    assert proc.terminated is True                # 붙지 못한 크롬은 정리한다
    fetcher.close()


# ---------------------------------------------------------------- 영구 프로필(폴백)
def test_start_uses_persistent_profile_in_data_dir(fake_playwright, no_real_chrome):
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


def test_fallback_removes_automation_flags(fake_playwright, no_real_chrome):
    fake = fake_playwright()
    with browser.PageFetcher() as fetcher:
        _, kwargs = fake.chromium.calls[0]
        # Playwright 기본 인자에서 자동화 표시를 빼 낸다
        assert kwargs["ignore_default_args"] == ["--no-sandbox", "--enable-automation"]
        assert "--no-sandbox" not in kwargs["args"]
        assert "--enable-automation" not in kwargs["args"]
        assert fetcher._page is not None


def test_start_does_not_fake_headers_or_user_agent(fake_playwright, no_real_chrome):
    fake = fake_playwright()
    with browser.PageFetcher() as fetcher:
        _, kwargs = fake.chromium.calls[0]
        assert "extra_http_headers" not in kwargs      # 인위적 헤더 덮어쓰기 없음
        assert "user_agent" not in kwargs              # 크롬 기본 User-Agent 그대로
        assert fetcher._page is not None


def test_start_uses_given_profile_dir(fake_playwright, no_real_chrome, tmp_path):
    fake = fake_playwright()
    custom = tmp_path / "남는프로필"
    fetcher = browser.PageFetcher(profile_dir=custom)
    fetcher.start()
    assert fake.chromium.calls[0][0] == str(custom)
    fetcher.close()


def test_start_falls_back_to_next_browser_channel(fake_playwright, no_real_chrome):
    """설치된 크롬이 없으면 playwright 크로미움 → 기본 크로미움 → 엣지 순으로 시도한다."""
    fake = fake_playwright(errors=["chrome 실행 파일을 찾을 수 없습니다"])
    fetcher = browser.PageFetcher()
    fetcher.start()
    channels = [kwargs.get("channel") for _, kwargs in fake.chromium.calls]
    assert channels == ["chrome", "chromium"]
    fetcher.close()


def test_start_falls_back_to_all_candidates(fake_playwright, no_real_chrome):
    fake = fake_playwright(errors=["no chrome", "no chromium", "no default", "no edge"])
    with pytest.raises(browser.BrowserUnavailable):
        browser.PageFetcher().start()
    channels = [kwargs.get("channel") for _, kwargs in fake.chromium.calls]
    assert channels == ["chrome", "chromium", None, "msedge"]


def test_start_reports_profile_lock_without_trying_other_channels(fake_playwright, no_real_chrome):
    fake = fake_playwright(errors=["ProcessSingleton: failed to create ... User Data Directory is already in use"])
    fetcher = browser.PageFetcher()
    with pytest.raises(browser.BrowserUnavailable) as caught:
        fetcher.start()
    message = str(caught.value)
    assert "이미 같은 프로필" in message
    assert "로그인 창" in message
    assert len(fake.chromium.calls) == 1               # 프로필 문제는 다른 브라우저로 바꿔도 같다


def test_start_reports_missing_browser(fake_playwright, no_real_chrome):
    fake_playwright(errors=["no chrome"] * 4)
    with pytest.raises(browser.BrowserUnavailable) as caught:
        browser.PageFetcher().start()
    assert "크롬 계열 브라우저를 열지 못했습니다" in str(caught.value)


# ---------------------------------------------------------------- 읽기·워밍업
def test_html_waits_longer_and_scrolls_once(fake_playwright, no_real_chrome):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher(warmup=False)
    html = fetcher.html("https://search.shopping.naver.com/search/all?query=청소기")

    assert "상품" in html
    assert page.goto_urls == ["https://search.shopping.naver.com/search/all?query=청소기"]
    assert page.timeouts and page.timeouts[0] == browser.DEFAULT_SETTLE_MS == 2500
    assert page.mouse.wheels == [(0, 1500)]            # 한 번 내려 아래 상품까지 그린다
    assert any("scrollTo(0, 0)" in script for script in page.scripts)   # 다시 맨 위로
    assert len(page.timeouts) >= 2                     # 스크롤 뒤에도 조금 기다린다
    fetcher.close()


def test_html_visits_site_home_once_before_search(fake_playwright, no_real_chrome):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher()
    fetcher.html("https://search.shopping.naver.com/search/all?query=청소기")
    fetcher.html("https://search.shopping.naver.com/search/all?query=선풍기")

    # 홈은 한 회차에 한 번만, 첫 검색 바로 앞에서
    assert page.goto_urls == [
        "https://www.naver.com",
        "https://search.shopping.naver.com/search/all?query=청소기",
        "https://search.shopping.naver.com/search/all?query=선풍기",
    ]
    fetcher.close()


def test_html_warmup_per_site(fake_playwright, no_real_chrome):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher()
    fetcher.html("https://search.shopping.naver.com/search/all?query=청소기")
    fetcher.html("https://www.coupang.com/np/search?q=청소기", wait_selector="li.search-product")

    assert page.goto_urls == [
        "https://www.naver.com",
        "https://search.shopping.naver.com/search/all?query=청소기",
        "https://www.coupang.com",
        "https://www.coupang.com/np/search?q=청소기",
    ]
    fetcher.close()


def test_html_retries_once_through_home_when_blocked(fake_playwright, no_real_chrome):
    # 홈 → 검색(403) → 홈 → 검색(200)
    page = FakePage(statuses=[200, 403, 200, 200])
    fake_playwright(page=page)
    fetcher = browser.PageFetcher()
    html = fetcher.html("https://www.coupang.com/np/search?q=청소기")

    assert "상품" in html
    assert page.goto_urls == [
        "https://www.coupang.com",
        "https://www.coupang.com/np/search?q=청소기",
        "https://www.coupang.com",
        "https://www.coupang.com/np/search?q=청소기",
    ]
    fetcher.close()


def test_html_can_turn_off_warmup(fake_playwright, no_real_chrome):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher(warmup=False)
    fetcher.html("https://search.shopping.naver.com/search/all?query=청소기")
    assert page.goto_urls == ["https://search.shopping.naver.com/search/all?query=청소기"]
    fetcher.close()


def test_html_can_turn_off_scroll(fake_playwright, no_real_chrome):
    page = FakePage()
    fake_playwright(page=page)
    fetcher = browser.PageFetcher(warmup=False)
    fetcher.html("https://example.com", scroll=False)
    assert page.mouse.wheels == []
    fetcher.close()


def test_html_reports_block_status(fake_playwright, no_real_chrome):
    fake_playwright(page=FakePage(status=403))
    fetcher = browser.PageFetcher(warmup=False)
    with pytest.raises(browser.BrowserBlocked) as caught:
        fetcher.html("https://www.coupang.com/np/search?q=청소기")
    assert "403" in str(caught.value)
    assert "로그인 창" in str(caught.value)
    fetcher.close()


def test_html_reports_empty_page(fake_playwright, no_real_chrome):
    fake_playwright(page=FakePage(html="<html></html>"))
    fetcher = browser.PageFetcher(warmup=False)
    with pytest.raises(browser.BrowserBlocked):
        fetcher.html("https://example.com")
    fetcher.close()


def test_close_closes_context_and_stops_playwright(fake_playwright, no_real_chrome):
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
    assert browser.profile_locked("The profile appears to be in use by another Chromium process")
    assert not browser.profile_locked("chrome 실행 파일을 찾을 수 없습니다")
