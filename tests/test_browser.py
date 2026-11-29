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


class FakeRawPage:
    """순수 CDP 로 붙은 페이지(가짜). 검색창 입력 흐름을 기록한다."""

    def __init__(self, html=None, on_close_browser=None):
        self.html = html if html is not None else "<html><body>" + ("상품 " * 400) + "</body></html>"
        self.search_calls = []
        self.fetch_calls = []
        self.navigated = []
        self.closed = False
        self.close_browser_called = False
        self.on_close_browser = on_close_browser

    def search(self, site, keyword, settle_ms=3000, submit_wait_ms=3500, scroll=True, scroll_wait_ms=1000, fallback_url=None):
        self.search_calls.append((site, keyword, settle_ms, scroll))
        return self.html

    def fetch(self, url, settle_ms=3000, scroll=True, scroll_wait_ms=1000):
        self.fetch_calls.append((url, settle_ms, scroll))
        return self.html

    def navigate(self, url):
        self.navigated.append(url)

    def close_browser(self):
        self.close_browser_called = True
        if self.on_close_browser is not None:
            self.on_close_browser()
        return True

    def close(self):
        self.closed = True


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
def fake_raw_page(monkeypatch):
    """설치된 크롬에 순수 CDP 로 붙은 상황 — Playwright connect_over_cdp 는 쓰지 않는다."""

    def _install(page=None, connect_error=None):
        page = page if page is not None else FakeRawPage()
        calls: dict = {"ports": [], "kwargs": []}

        def fake_connect(port, timeout=60.0, **kwargs):
            calls["ports"].append(port)
            calls["kwargs"].append(kwargs)
            if connect_error:
                raise connect_error
            return page

        monkeypatch.setattr(browser, "connect_raw_page", fake_connect)
        calls["page"] = page
        return calls

    return _install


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


def test_cdp_launch_args_visible_window_gets_position_and_size(tmp_path):
    """창을 보이게 띄울 때는 창 위치·크기를 넘긴다 — 프로필에 남은 0x0·화면 밖 좌표로 열리지 않게."""
    args = browser.cdp_launch_args("/opt/chrome/chrome.exe", 9515, tmp_path, headless=False)

    assert "--new-window" in args
    assert "--window-position=80,60" in args
    assert "--window-size=1280,900" in args
    assert "--disable-session-crashed-bubble" in args
    assert "--headless=new" not in args
    # 자동화 표시 플래그는 창을 보이게 해도 절대 넣지 않는다
    assert "--no-sandbox" not in args
    assert "--enable-automation" not in args


def test_cdp_launch_args_headless_has_no_window_flags(tmp_path):
    args = browser.cdp_launch_args("/opt/chrome/chrome.exe", 9515, tmp_path, headless=True)

    assert "--headless=new" in args
    assert "--new-window" not in args
    assert not any(arg.startswith("--window-position") for arg in args)
    assert not any(arg.startswith("--window-size") for arg in args)
    assert "--disable-session-crashed-bubble" not in args


def test_cdp_launch_args_visible_window_keeps_explicit_extra_values(tmp_path):
    """extra 에 이미 준 창 인자는 덧붙이지 않고 그 값을 그대로 둔다."""
    extra = ("--window-position=0,0", "--window-size=800,600", "--new-window")
    args = browser.cdp_launch_args("/opt/chrome/chrome.exe", 9515, tmp_path, headless=False, extra=extra)

    assert args.count("--new-window") == 1
    assert "--window-position=0,0" in args
    assert "--window-position=80,60" not in args
    assert "--window-size=800,600" in args
    assert "--window-size=1280,900" not in args
    assert "--disable-session-crashed-bubble" in args      # extra 에 없으면 기본값으로 넣는다
    assert "--no-sandbox" not in args
    assert "--enable-automation" not in args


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


# ---------------------------------------------------------------- 실제 크롬(순수 CDP) 경로
def test_start_prefers_real_chrome_over_playwright(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake = fake_playwright()
    page = fake_raw_page()["page"]
    calls = fake_cdp_launch()

    fetcher = browser.PageFetcher(headless=True)
    fetcher.start()

    args = calls["args"]
    assert "--remote-debugging-port=9515" in args
    assert "--no-sandbox" not in args
    assert "--enable-automation" not in args
    assert "--headless=new" in args
    assert fake.chromium.connect_calls == []               # Playwright connect_over_cdp 는 쓰지 않는다
    assert fake.chromium.calls == []                       # launch_persistent_context 도 쓰지 않는다
    assert fetcher.launch_note.startswith("설치된 크롬(순수 CDP)")
    assert fetcher._raw is not None
    assert fetcher._raw.page is page
    assert fetcher._page is None                            # Playwright 페이지가 없다
    fetcher.close()


def test_start_raw_chrome_tells_page_whether_window_is_visible(fake_raw_page, fake_cdp_launch):
    """확인 창(CAPTCHA)을 풀 수 있는지는 창이 보이는지에 달렸으므로 페이지에 그대로 넘긴다."""
    calls = fake_raw_page()
    cdp = fake_cdp_launch()

    fetcher = browser.PageFetcher(headless=False)
    fetcher.start()

    assert calls["kwargs"][0]["headless"] is False
    assert "--headless=new" not in cdp["args"]          # 실제 창으로 뜬다
    fetcher.close()

    calls = fake_raw_page()
    cdp = fake_cdp_launch()
    fetcher = browser.PageFetcher(headless=True)
    fetcher.start()

    assert calls["kwargs"][0]["headless"] is True
    assert "--headless=new" in cdp["args"]
    fetcher.close()


def test_search_html_reports_captcha_pass_in_note(fake_raw_page, fake_cdp_launch):
    """확인 창을 직접 통과한 경우 점검 기록에 남길 한 줄을 채운다."""
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()
    fetcher = browser.PageFetcher(headless=False)
    fetcher.start()

    page.captcha_passed = True
    fetcher.search_html("naver", "청소기", settle_ms=0, scroll=False)
    assert "자동 접속 확인" in fetcher.captcha_note

    page.captcha_passed = False
    fetcher.search_html("naver", "청소기", settle_ms=0, scroll=False)
    assert fetcher.captcha_note == ""
    fetcher.close()


def test_start_raw_cdp_does_not_call_sync_playwright(fake_raw_page, fake_cdp_launch, monkeypatch):
    """순수 CDP 로 붙을 때는 sync_playwright() 를 아예 부르지 않는다.

    Streamlit 은 화면 스크립트를 asyncio 루프 안에서 돌리므로, 그 안에서 Playwright Sync API 를
    부르면 'It looks like you are using Playwright Sync API inside the asyncio loop.' 로 죽는다.
    순수 CDP 경로는 Playwright 를 쓰지 않으므로 이 오류가 날 수 없다.
    """
    import playwright.sync_api as sync_api

    calls = []

    def must_not_start():
        calls.append("sync_playwright")
        raise AssertionError("순수 CDP 경로에서 sync_playwright() 를 불렀습니다")

    monkeypatch.setattr(sync_api, "sync_playwright", must_not_start)
    page = fake_raw_page()["page"]
    fake_cdp_launch()

    fetcher = browser.PageFetcher()
    fetcher.start()
    fetcher.search_html("naver", "청소기")
    fetcher.close()

    assert calls == []
    assert page.search_calls != []


def test_start_succeeds_inside_running_asyncio_loop(fake_raw_page, fake_cdp_launch, monkeypatch):
    """asyncio 루프가 도는 중(Streamlit 화면 스크립트)에도 순수 CDP 시작은 그대로 된다."""
    import asyncio

    import playwright.sync_api as sync_api

    def raise_inside_loop():
        raise RuntimeError("It looks like you are using Playwright Sync API inside the asyncio loop.")

    monkeypatch.setattr(sync_api, "sync_playwright", raise_inside_loop)
    fake_raw_page()
    fake_cdp_launch()

    async def run_once():
        fetcher = browser.PageFetcher()
        fetcher.start()
        assert fetcher._raw is not None
        fetcher.close()

    asyncio.run(run_once())  # 예외 없이 끝나야 한다


def test_start_twice_reuses_the_same_raw_chrome(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    fake_raw_page()
    fake_cdp_launch()

    fetcher = browser.PageFetcher()
    fetcher.start()
    first = fetcher._raw
    fetcher.start()

    assert fetcher._raw is first                     # 크롬을 또 띄우지 않는다
    fetcher.close()


def test_fallback_playwright_asyncio_error_is_explained_in_korean(no_real_chrome, monkeypatch):
    """폴백에서 asyncio 루프 오류를 만나면 영어 원문 대신 한국어 안내를 보여 준다."""
    import playwright.sync_api as sync_api

    class Manager:
        def start(self):
            raise RuntimeError("It looks like you are using Playwright Sync API inside the asyncio loop.")

    monkeypatch.setattr(sync_api, "sync_playwright", lambda: Manager())

    with pytest.raises(browser.BrowserUnavailable) as caught:
        browser.PageFetcher().start()

    message = str(caught.value)
    assert "화면 프로그램 안에서는 Playwright 브라우저를 쓸 수 없습니다" in message
    assert "asyncio loop" not in message


def test_start_real_chrome_visible_mode_has_no_headless_flag(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    fake_raw_page()
    calls = fake_cdp_launch()

    fetcher = browser.PageFetcher(headless=False)
    fetcher.start()
    assert "--headless=new" not in calls["args"]
    fetcher.close()


def test_close_quits_real_chrome_process(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    proc = FakeProc()
    # Browser.close 를 받은 크롬은 스스로 종료한다(가짜 프로세스에 반영)
    page = FakeRawPage(on_close_browser=lambda: setattr(proc, "returncode", 0))
    fake_raw_page(page=page)
    fake_cdp_launch(proc=proc)

    fetcher = browser.PageFetcher()
    fetcher.start()
    fetcher.close()

    # Browser.close 로 크롬이 스스로 꺼진다(쿠키 저장) → 프로세스는 강제 종료하지 않는다
    assert page.close_browser_called is True
    assert proc.terminated is False
    assert page.closed is True
    assert fetcher._raw is None


def test_close_terminates_chrome_when_it_does_not_quit(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    proc = FakeProc()  # Browser.close 를 보내도 계속 살아 있는 상황
    fake_raw_page()
    fake_cdp_launch(proc=proc)

    fetcher = browser.PageFetcher()
    fetcher.start()
    fetcher.close()

    assert proc.terminated is True


def test_profile_lock_from_real_chrome_is_reported_without_fallback(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake = fake_playwright()
    fake_raw_page()
    proc = FakeProc(returncode=0, stderr_text="ProcessSingleton: User Data Directory is already in use")
    fake_cdp_launch(proc=proc, endpoint_ready=False)

    with pytest.raises(browser.BrowserUnavailable) as caught:
        browser.PageFetcher().start()

    assert "이미 같은 프로필" in str(caught.value)
    assert fake.chromium.calls == []                       # 폴백도 하지 않는다


def test_falls_back_to_playwright_when_real_chrome_cannot_start(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake = fake_playwright()
    fake_raw_page()
    proc = FakeProc(returncode=0, stderr_text="chrome: unknown error")
    fake_cdp_launch(proc=proc, endpoint_ready=False)

    fetcher = browser.PageFetcher()
    fetcher.start()

    assert len(fake.chromium.calls) == 1
    assert fetcher.launch_note.endswith("자동화 플래그 제거)")
    fetcher.close()


def test_falls_back_when_cdp_connection_fails(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake = fake_playwright()
    fake_raw_page(connect_error=browser.raw_cdp.RawCDPError("connect ECONNREFUSED 127.0.0.1:9515"))
    proc = FakeProc()
    fake_cdp_launch(proc=proc)

    fetcher = browser.PageFetcher()
    fetcher.start()

    assert len(fake.chromium.calls) == 1          # 폴백으로 이어서 뜬다
    assert proc.terminated is True                # 붙지 못한 크롬은 정리한다
    fetcher.close()


def test_start_does_not_call_add_init_script(fake_playwright, no_real_chrome):
    """Playwright 폴백에서도 add_init_script(봇 탐지 흔적)를 넣지 않는다."""
    fake_playwright()
    with browser.PageFetcher() as fetcher:
        assert fetcher._context.init_scripts == []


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


# ---------------------------------------------------------------- 검색창 직접 입력
@pytest.mark.parametrize("site", ["coupang", "쿠팡", "naver", "naver_shopping", "네이버 쇼핑"])
def test_search_html_uses_raw_search_box_flow(fake_playwright, fake_raw_page, fake_cdp_launch, site):
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        html = fetcher.search_html(site, "무선 청소기")

    assert "상품" in html
    assert len(page.search_calls) == 1
    used_site, keyword, settle_ms, scroll = page.search_calls[0]
    assert used_site in ("coupang", "naver")
    assert keyword == "무선 청소기"
    assert settle_ms >= browser.raw_cdp.HOME_SETTLE_MS     # 홈에서 3초 이상 기다린다
    assert scroll is True
    assert page.fetch_calls == []                            # 주소로 바로 들어가지 않는다


def test_search_html_needs_keyword(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    fake_raw_page()
    fake_cdp_launch()
    with browser.PageFetcher() as fetcher:
        with pytest.raises(browser.BrowserError):
            fetcher.search_html("coupang", "  ")


def test_html_with_search_url_types_into_search_box(fake_playwright, fake_raw_page, fake_cdp_launch):
    """기존 html(url) 호출도 검색 주소면 검색창 입력 흐름을 쓴다(호환)."""
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        fetcher.html("https://www.coupang.com/np/search?q=청소기")

    assert page.search_calls[0][0] == "coupang"
    assert page.search_calls[0][1] == "청소기"
    assert page.fetch_calls == []


def test_html_without_keyword_uses_plain_navigation(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        fetcher.html("https://example.com")

    assert page.search_calls == []
    assert [call[0] for call in page.fetch_calls] == ["https://example.com"]


def test_html_raw_visits_site_home_once_for_plain_pages(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        fetcher.html("https://search.shopping.naver.com/search/all")

    assert page.navigated == ["https://www.naver.com"]      # 워밍업은 한 번만


def test_search_html_in_playwright_mode_uses_search_url(fake_playwright, no_real_chrome):
    page = FakePage()
    fake_playwright(page=page)
    with browser.PageFetcher() as fetcher:
        fetcher.search_html("coupang", "청소기")

    assert page.goto_urls[-1] == browser.raw_cdp.SITES["coupang"].search_url("청소기")


def test_raw_block_page_is_reported(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    page = FakeRawPage(html="<html><body><h1>Access Denied</h1>" + ("x" * 600) + "</body></html>")
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        with pytest.raises(browser.BrowserBlocked) as caught:
            fetcher.search_html("coupang", "청소기")
    assert "Access Denied" in str(caught.value)


def test_raw_search_flow_visits_home_and_returns_html(fake_raw_page):
    """RawCDPPage.search 는 홈 → 검색창 입력 → Enter → 스크롤 → HTML 순서로 움직인다."""
    page = FakeRawPage(html="<html><body>search-product " + ("상품 " * 300) + "</body></html>")
    raw_page = browser.raw_cdp.RawCDPPage(connection=None)
    events = []
    raw_page.navigate = lambda url: events.append(("navigate", url))
    raw_page.find_nodes = lambda selectors: [42]
    raw_page.focus = lambda node_id: events.append(("focus", node_id))
    raw_page.insert_text = lambda text: events.append(("type", text))
    raw_page.press_enter = lambda: events.append(("enter",))
    raw_page.scroll = lambda: events.append(("scroll",))
    raw_page.outer_html = lambda: page.html

    html = raw_page.search("coupang", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert html == page.html
    assert events[0] == ("navigate", "https://www.coupang.com")
    assert ("type", "청소기") in events
    assert ("enter",) in events
    assert ("scroll",) in events
    assert raw_page.used_search_url_fallback is False


def test_raw_search_falls_back_to_search_url_when_box_missing():
    raw_page = browser.raw_cdp.RawCDPPage(connection=None)
    events = []
    raw_page.navigate = lambda url: events.append(url)
    raw_page.find_nodes = lambda selectors: []
    raw_page.scroll = lambda: None
    raw_page.outer_html = lambda: "<html>" + ("결과 " * 300) + "</html>"

    raw_page.search("naver", "청소기", settle_ms=0, scroll_wait_ms=0)

    assert events == ["https://shopping.naver.com", "https://search.shopping.naver.com/search/all?query=%EC%B2%AD%EC%86%8C%EA%B8%B0&sort=asc"]
    assert raw_page.used_search_url_fallback is True


# ---------------------------------------------------------------- 대안 경로(검색 주소로 바로)
def test_search_html_direct_skips_search_box(fake_playwright, fake_raw_page, fake_cdp_launch):
    """모바일 쇼핑처럼 검색창 입력이 로그인으로 튀는 곳은 검색 주소로 바로 들어간다."""
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        html = fetcher.search_html("naver_mobile", "카이스 시티트럭", direct=True)

    assert "상품" in html
    assert page.search_calls == []
    url = page.fetch_calls[0][0]
    assert url.startswith("https://msearch.shopping.naver.com/search/all?query=")
    assert "sort=price_asc" in url


def test_fetch_direct_reads_url_without_search_box(fake_playwright, fake_raw_page, fake_cdp_launch):
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        fetcher.fetch_direct("https://search.naver.com/search.naver?where=nexearch&query=%EC%B9%B4%EC%9D%B4%EC%8A%A4")

    assert page.search_calls == []
    assert page.fetch_calls[0][0].startswith("https://search.naver.com/search.naver")
    assert "https://www.naver.com" in page.navigated        # 첫 방문이면 홈을 한 번 거친다


def test_html_with_nexearch_url_types_into_naver_search_box(fake_playwright, fake_raw_page, fake_cdp_launch):
    """통합검색 주소는 네이버 첫 화면 검색창에 입력하는 흐름을 쓴다(사람과 같은 동작)."""
    fake_playwright()
    page = FakeRawPage()
    fake_raw_page(page=page)
    fake_cdp_launch()

    with browser.PageFetcher() as fetcher:
        fetcher.html("https://search.naver.com/search.naver?where=nexearch&query=%EC%B9%B4%EC%9D%B4%EC%8A%A4")

    assert page.search_calls[0][0] == "naver_search"
    assert page.search_calls[0][1] == "카이스"
    assert page.fetch_calls == []
