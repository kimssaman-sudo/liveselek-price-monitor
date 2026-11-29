"""core/login_window.py — '네이버·쿠팡 로그인 창 열기' 확인.

진짜 크롬 창은 띄우지 않는다. 별도 프로세스를 띄우는 부분만 가짜로 바꿔
'무엇을 실행하는지'와 '실패했을 때 무슨 안내를 하는지'를 본다.
"""

import runpy
import subprocess

import pytest

from core import browser as browser_module
from core import login_window, paths


class FakeProc:
    """Popen 대신 쓰는 가짜 프로세스. returncode 가 None 이면 계속 살아 있다는 뜻."""

    def __init__(self, returncode=None, pid=4321):
        self.returncode = returncode
        self.pid = pid
        self.killed = False
        self.terminated = False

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
        if self.returncode is None:
            raise subprocess.TimeoutExpired("chrome", timeout)
        return self.returncode


def test_build_command_points_to_this_script_and_profile():
    command = login_window.build_command()
    assert command[1] == str(login_window.SCRIPT_PATH)
    assert command[1].endswith("core/login_window.py")
    assert command[2] == str(paths.browser_profile_dir())
    assert command[0]  # 파이썬 실행 파일


def test_build_command_accepts_custom_profile(tmp_path):
    command = login_window.build_command(tmp_path / "내프로필", python="python.exe")
    assert command == ["python.exe", str(login_window.SCRIPT_PATH), str(tmp_path / "내프로필")]


def test_login_targets_are_naver_and_coupang():
    urls = [url for url, _ in login_window.LOGIN_URLS]
    assert any("nid.naver.com/nidlogin.login" in url for url in urls)
    assert any("coupang.com" in url for url in urls)


def test_open_login_window_starts_subprocess(monkeypatch):
    calls = {}

    def fake_popen(command, **kwargs):
        calls["command"] = command
        calls["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    outcome = login_window.open_login_window(wait_seconds=0.3)

    assert outcome["ok"] is True
    assert outcome["pid"] == 4321
    assert calls["command"][1] == str(login_window.SCRIPT_PATH)
    assert calls["command"][2] == str(paths.browser_profile_dir())
    assert calls["kwargs"]["cwd"] == str(paths.BASE_DIR)
    assert calls["kwargs"]["stderr"] == subprocess.STDOUT
    assert outcome["log"].endswith("browser_login.log")


def test_open_login_window_explains_profile_lock(monkeypatch):
    def fake_popen(command, **kwargs):
        kwargs["stdout"].write(
            "로그인 창을 열지 못했습니다.\nProcessSingleton: User Data Directory is already in use\n"
        )
        return FakeProc(returncode=1)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    outcome = login_window.open_login_window(wait_seconds=0)

    assert outcome["ok"] is False
    assert "이미 같은 프로필" in outcome["message"]
    assert "로그인 창" in outcome["message"]


def test_open_login_window_explains_missing_browser(monkeypatch):
    def fake_popen(command, **kwargs):
        kwargs["stdout"].write("Executable doesn't exist. Please run playwright install\n")
        return FakeProc(returncode=2)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    outcome = login_window.open_login_window(wait_seconds=0)
    assert outcome["ok"] is False
    assert "1_처음설치.bat" in outcome["message"]


def test_open_login_window_reports_popen_error(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("파이썬을 찾을 수 없습니다")

    monkeypatch.setattr(subprocess, "Popen", boom)
    outcome = login_window.open_login_window(wait_seconds=0)
    assert outcome["ok"] is False
    assert "열지 못했습니다" in outcome["message"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("ProcessSingleton error", "이미 같은 프로필"),
        ("User Data Directory is already in use", "이미 같은 프로필"),
        ("playwright install 해 주세요", "1_처음설치.bat"),
        (
            "It looks like you are using Playwright Sync API inside the asyncio loop.",
            "프로그램을 다시 실행한 뒤 한 번만 다시 눌러 주세요",
        ),
        ("", "로그인 창을 열지 못했습니다"),
    ],
)
def test_explain_failure(text, expected):
    assert expected in login_window.explain_failure(text)


def test_guide_mentions_login_once_and_close():
    guide = login_window.LOGIN_GUIDE
    assert "한 번만 로그인" in guide
    assert "창을 닫아" in guide
    assert "유지" in guide


def test_script_imports_as_standalone_file():
    """`python core/login_window.py` 로 실행해도 core 모듈을 찾을 수 있어야 한다.

    run_path 는 __name__ 을 '__main__' 이 아니게 두므로 창을 띄우지 않고 import 부분만 확인한다.
    """
    namespace = runpy.run_path(str(paths.BASE_DIR / "core" / "login_window.py"), run_name="login_window_standalone")
    assert namespace["LOGIN_GUIDE"] == login_window.LOGIN_GUIDE
    assert callable(namespace["run"])


# ---------------------------------------------------------------- 별도 프로세스 본체(run)
class FakePage:
    def __init__(self):
        self.goto_urls = []

    def goto(self, url, wait_until=None, timeout=None):
        self.goto_urls.append(url)


class FakeContext:
    def __init__(self):
        self.pages = [FakePage()]
        self.waited = None
        self.closed = False

    def new_page(self):
        page = FakePage()
        self.pages.append(page)
        return page

    def wait_for_event(self, event, timeout=None):
        self.waited = (event, timeout)

    def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, context=None, errors=None):
        self.context = context or FakeContext()
        self.errors = list(errors or [])
        self.calls = []

    def launch_persistent_context(self, user_data_dir, **kwargs):
        self.calls.append((user_data_dir, kwargs))
        if self.errors:
            raise Exception(self.errors.pop(0))
        return self.context


class FakePlaywright:
    def __init__(self, chromium):
        self.chromium = chromium


class FakeManager:
    def __init__(self, playwright):
        self._playwright = playwright

    def __enter__(self):
        return self._playwright

    def __exit__(self, *exc_info):
        return False


def _install_fake_playwright(monkeypatch, chromium):
    import playwright.sync_api as sync_api

    monkeypatch.setattr(sync_api, "sync_playwright", lambda: FakeManager(FakePlaywright(chromium)))
    return chromium


class FakeCDPSession:
    def __init__(self, browser):
        self.browser = browser

    def send(self, method, params=None):
        self.browser.cdp_messages.append((method, params))
        if method == "Browser.close" and self.browser.proc is not None:
            self.browser.proc.returncode = 0
        return {}


class FakeCDPBrowser:
    """connect_over_cdp 로 붙은 실제 크롬(가짜)."""

    def __init__(self, context, proc=None):
        self.contexts = [context]
        self.proc = proc
        self.cdp_messages = []
        self.waited = None
        self.closed = False

    def new_browser_cdp_session(self):
        return FakeCDPSession(self)

    def wait_for_event(self, event, timeout=None):
        self.waited = (event, timeout)

    def close(self):
        self.closed = True


def test_run_opens_both_tabs_in_visible_window(monkeypatch, capsys):
    context = FakeContext()
    chromium = _install_fake_playwright(monkeypatch, FakeChromium(context=context))
    # 이 PC에 설치된 크롬이 없는 상황 → 폴백 경로
    monkeypatch.setattr(browser_module, "find_chrome_executable", lambda: None)

    code = login_window.run("/tmp/프로필")

    assert code == 0
    user_data_dir, kwargs = chromium.calls[0]
    assert user_data_dir == "/tmp/프로필"
    assert kwargs["headless"] is False                    # 눈에 보이는 창
    assert "--start-maximized" in kwargs["args"]
    assert kwargs["ignore_default_args"] == ["--no-sandbox", "--enable-automation"]
    opened = [url for page in context.pages for url in page.goto_urls]
    assert "https://nid.naver.com/nidlogin.login" in opened
    assert "https://www.coupang.com" in opened
    assert context.waited == ("close", 0)                 # 사용자가 닫을 때까지 기다린다(시간 제한 없음)
    assert context.closed is True
    assert "로그인을 마친 뒤 창을 닫아" in capsys.readouterr().out


def test_run_uses_real_chrome_cdp_without_automation_flags(monkeypatch, capsys):
    context = FakeContext()
    proc = FakeProc()
    cdp_browser = FakeCDPBrowser(context, proc=proc)
    session = browser_module.ChromeSession(proc, cdp_browser, context, 9222, "/opt/chrome/chrome.exe")
    calls = {}

    def fake_start(pw, profile_dir, headless=True, chrome_path=None, start_timeout=20.0, extra_args=()):
        calls.update(profile_dir=profile_dir, headless=headless, extra_args=tuple(extra_args))
        return session

    chromium = _install_fake_playwright(monkeypatch, FakeChromium(context=FakeContext()))
    monkeypatch.setattr(browser_module, "start_real_chrome", fake_start)

    code = login_window.run("/tmp/프로필")

    assert code == 0
    assert calls == {"profile_dir": "/tmp/프로필", "headless": False, "extra_args": ("--start-maximized",)}
    assert chromium.calls == []                            # Playwright 로 새로 띄우지 않는다
    opened = [url for page in context.pages for url in page.goto_urls]
    assert "https://nid.naver.com/nidlogin.login" in opened
    assert "https://www.coupang.com" in opened
    assert cdp_browser.waited == ("disconnected", 0)      # 창을 닫으면 크롬 프로세스가 끝난다
    assert ("Browser.close", None) in cdp_browser.cdp_messages
    assert proc.terminated is False
    assert "로그인을 마친 뒤 창을 닫아" in capsys.readouterr().out


def test_run_stops_when_real_chrome_profile_is_locked(monkeypatch, capsys):
    def fake_start(*args, **kwargs):
        raise browser_module.ChromeStartError("ProcessSingleton: in use", locked=True)

    monkeypatch.setattr(browser_module, "start_real_chrome", fake_start)
    chromium = _install_fake_playwright(monkeypatch, FakeChromium())

    code = login_window.run("/tmp/프로필")

    assert code == 1
    assert chromium.calls == []
    assert "이미 같은 프로필" in capsys.readouterr().out


def test_run_stops_trying_when_profile_is_locked(monkeypatch, capsys):
    chromium = _install_fake_playwright(
        monkeypatch,
        FakeChromium(errors=["ProcessSingleton: User Data Directory is already in use"] * 3),
    )
    monkeypatch.setattr(browser_module, "find_chrome_executable", lambda: None)

    code = login_window.run("/tmp/프로필")

    assert code == 1
    assert len(chromium.calls) == 1                       # 같은 프로필 문제로 세 번 시도하지 않는다
    out = capsys.readouterr().out
    assert "이미 같은 프로필" in out
