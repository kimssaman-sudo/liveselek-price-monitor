"""core/login_window.py — '네이버·쿠팡 로그인 창 열기' 확인.

진짜 크롬 창은 띄우지 않는다. 별도 프로세스를 띄우는 부분과 크롬 실행 부분만 가짜로 바꿔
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
        self.waited = False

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


class FakeChromeProc:
    """로그인 창용 가짜 크롬 프로세스 — wait() 는 사용자가 창을 닫았다고 보고 끝난다."""

    def __init__(self, returncode=0, pid=9911):
        self.returncode = returncode
        self.pid = pid
        self.waited = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waited = True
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
    assert login_window.LOGIN_TABS == tuple(urls)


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
        kwargs["stdout"].write("이 PC에서 크롬(또는 엣지)을 찾지 못했습니다. 1_처음설치.bat 을 실행해 주세요.\n")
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
        ("이 PC에서 크롬(또는 엣지)을 찾지 못했습니다", "1_처음설치.bat"),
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
def _fake_launcher(monkeypatch, proc=None, error=None):
    """find_chrome_executable·launch_chrome_process 를 가짜로 바꾸고 넘긴 인자를 기록한다."""
    calls = {}
    proc = proc or FakeChromeProc()

    def fake_launch(executable, profile_dir, headless=True, start_timeout=20.0, extra_args=()):
        calls.update(
            executable=executable,
            profile_dir=profile_dir,
            headless=headless,
            extra_args=tuple(extra_args),
        )
        if error is not None:
            raise error
        return proc, 9222

    monkeypatch.setattr(browser_module, "find_chrome_executable", lambda: "/opt/chrome/chrome")
    monkeypatch.setattr(browser_module, "launch_chrome_process", fake_launch)
    return calls, proc


def test_run_opens_login_tabs_in_pure_chrome(monkeypatch, capsys):
    calls, proc = _fake_launcher(monkeypatch)

    code = login_window.run("/tmp/프로필")

    assert code == 0
    assert calls["executable"] == "/opt/chrome/chrome"
    assert calls["profile_dir"] == "/tmp/프로필"
    assert calls["headless"] is False                       # 눈에 보이는 창
    assert "--start-maximized" in calls["extra_args"]
    assert "--new-window" in calls["extra_args"]
    for url in login_window.LOGIN_TABS:                      # 네이버 로그인·쿠팡 탭을 크롬에 넘긴다
        assert url in calls["extra_args"]
    # 자동화 지문이 되는 플래그는 넘기지 않는다
    for flag in browser_module.AUTOMATION_FLAGS:
        assert flag not in calls["extra_args"]
    assert proc.waited is True                               # 사용자가 창을 닫을 때까지 기다린다
    assert "로그인을 마친 뒤 창을 닫아" in capsys.readouterr().out


def test_run_never_touches_playwright(monkeypatch, capsys):
    """로그인 창은 Playwright 없이 순수 크롬이어야 한다(봇 지문 제거)."""
    _fake_launcher(monkeypatch)
    login_window.run("/tmp/프로필")

    source = login_window.SCRIPT_PATH.read_text(encoding="utf-8")
    assert "sync_playwright" not in source
    assert "connect_over_cdp" not in source
    assert "launch_persistent_context" not in source


def test_run_stops_when_profile_is_locked(monkeypatch, capsys):
    _fake_launcher(
        monkeypatch,
        error=browser_module.ChromeStartError("ProcessSingleton: in use", locked=True),
    )

    code = login_window.run("/tmp/프로필")

    assert code == 1
    assert "이미 같은 프로필" in capsys.readouterr().out


def test_run_reports_other_chrome_start_failure(monkeypatch, capsys):
    _fake_launcher(monkeypatch, error=browser_module.ChromeStartError("원격 디버깅 포트를 열지 못했습니다."))

    code = login_window.run("/tmp/프로필")

    assert code == 1
    out = capsys.readouterr().out
    assert "로그인 창을 열지 못했습니다" in out
    assert "원격 디버깅 포트" in out


def test_run_stops_when_chrome_is_missing(monkeypatch, capsys):
    def boom(*args, **kwargs):  # 크롬을 찾지 못했으므로 실행도 하지 않는다
        raise AssertionError("크롬이 없는데 launch_chrome_process 를 불렀습니다.")

    monkeypatch.setattr(browser_module, "find_chrome_executable", lambda: None)
    monkeypatch.setattr(browser_module, "launch_chrome_process", boom)

    code = login_window.run("/tmp/프로필")

    assert code == 2
    assert "1_처음설치.bat" in capsys.readouterr().out
