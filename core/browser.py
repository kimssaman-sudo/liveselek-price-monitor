"""설치된 실제 크롬을 조종해 페이지 HTML 을 가져오는 도구.

쿠팡·네이버 쇼핑은 프로그램이 그냥 접속하면 막는 경우가 많고, 요즘은 **로그인을 요구**하기도 한다.
그래서
- 이 PC에 설치된 **진짜 크롬**을 `--remote-debugging-port` 만 주고 직접 띄운 뒤(자동화 플래그 없이)
  **Playwright 없이** `core/raw_cdp.py` 의 순수 CDP 클라이언트로만 붙는다 → `--no-sandbox` 경고 배너가
  없고, Playwright 가 넣는 `Runtime.enable`·`addScriptToEvaluateOnNewDocument` 흔적도 없다
  (쿠팡 Akamai·네이버 쇼핑 봇 탐지 회피).
- 설치된 크롬/엣지를 못 찾았을 때만 Playwright 내장 크로미움을 쓴다. 이때도 기본 인자에서
  `--enable-automation`, `--no-sandbox` 를 빼 내고 `add_init_script` 는 넣지 않는다.
- 실제 크롬과 같은 **영구 프로필**(data/browser_profile)을 쓴다 → 한 번 로그인하면 쿠키·세션이 남아 다음 점검 때도 유지된다
- 헤더·User-Agent 를 인위적으로 바꾸지 않고 크롬 기본 값을 그대로 쓴다 → 봇 탐지를 줄인다
- 검색은 홈 → 검색창에 입력 → Enter → 스크롤 순서(사람과 같은 동작). 검색창을 못 찾았을 때만
  검색 주소로 들어간다
- 한 번 띄운 브라우저를 점검 한 회차 동안 재사용한다

주의: 프로필 하나를 두 프로그램이 동시에 쓸 수는 없다.
'네이버·쿠팡 로그인 창 열기'로 띄운 창이 열려 있는 동안에는 점검이 프로필을 잠글 수 없으므로,
그때는 안내 문구와 함께 BrowserUnavailable 을 올린다(창을 닫으면 다시 된다).

차단(403/418/429)·차단 페이지·시간 초과는 예외로 알려 주고, 부르는 쪽에서 기록만 하고 넘어간다.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from . import paths, raw_cdp

BLOCK_STATUS = {403, 418, 429, 430, 999}

#: 기본 대기 시간. 네이버 쇼핑·쿠팡은 화면을 자바스크립트로 그리므로(CSR) 조금 넉넉히 기다린다.
DEFAULT_SETTLE_MS = 2500

#: 사이트 홈 주소 — 검색 페이지로 바로 들어가지 않고 한 번 거쳐 쿠키를 받는다(차단 완화).
WARMUP_URLS = (
    ("search.shopping.naver.com", "https://www.naver.com"),
    ("search.naver.com", "https://www.naver.com"),
    ("coupang.com", "https://www.coupang.com"),
)

#: 자동화 표시로 읽히는 플래그. 실제 크롬을 띄울 때는 절대 넘기지 않는다.
AUTOMATION_FLAGS = ("--no-sandbox", "--enable-automation")

#: 프로필이 이미 다른 창에 잠겨 있을 때 크롬이 남기는 문구들.
_PROFILE_LOCK_HINTS = (
    "processsingleton",
    "singletonlock",
    "singleton",
    "already in use",
    "user data directory",
    "user_data_dir",
    "profile appears to be",
    "profile is already",
    "다른 프로세스",
)


class BrowserError(Exception):
    """브라우저로 페이지를 가져오지 못했을 때. 한국어 메시지를 담는다."""


class BrowserBlocked(BrowserError):
    """사이트가 자동 접속을 막았을 때."""


class BrowserUnavailable(BrowserError):
    """브라우저 자체를 띄우지 못했을 때(설치 문제 등)."""


class ChromeStartError(BrowserError):
    """설치된 크롬을 띄우거나 CDP 로 붙이지 못했을 때(Playwright 폴백 신호)."""

    def __init__(self, message: str, locked: bool = False):
        super().__init__(message)
        self.locked = bool(locked)


def describe_playwright_error(exc: Exception) -> str:
    """Playwright 를 띄우다 난 오류 → 사용자에게 보여 줄 문구.

    Streamlit 은 화면 스크립트를 asyncio 루프 안에서 돌리는데, 그 안에서 Playwright Sync API 를 부르면
    'It looks like you are using Playwright Sync API inside the asyncio loop.' 로 죽는다.
    순수 CDP 경로는 Playwright 를 아예 쓰지 않으므로 이 문제가 없다 — 폴백에서만 만날 수 있다.
    """
    detail = str(exc).strip() or type(exc).__name__
    if "asyncio" in detail.lower():
        return (
            "화면 프로그램 안에서는 Playwright 브라우저를 쓸 수 없습니다. "
            "크롬(또는 엣지)이 설치되어 있는지 확인한 뒤 1_처음설치.bat 을 다시 실행해 주세요."
        )
    return detail


def profile_locked(message: str) -> bool:
    """오류 문구가 '프로필이 이미 쓰이고 있음'을 뜻하는지."""
    lowered = str(message or "").lower()
    return any(hint in lowered for hint in _PROFILE_LOCK_HINTS)


PROFILE_LOCK_MESSAGE = (
    "이미 같은 프로필로 열린 크롬 창이 있습니다. "
    "왼쪽 사이드바의 '🌐 네이버·쿠팡 로그인 창 열기'로 연 창을 닫은 뒤 다시 시도해 주세요."
)


# ---------------------------------------------------------------- 크롬 실행 파일 찾기
def chrome_candidates() -> list[Path]:
    """이 PC에서 찾아볼 크롬·엣지 실행 파일 경로 후보(순서대로).

    `LIVESELEK_CHROME_PATH` 환경변수를 넣어 두면 그 경로를 가장 먼저 본다.
    """
    candidates: list[Path] = []
    override = os.environ.get("LIVESELEK_CHROME_PATH", "").strip().strip('"')
    if override:
        candidates.append(Path(override))

    if sys.platform.startswith("win"):
        for base in (
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMW6432"),
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("LOCALAPPDATA"),
        ):
            if not base:
                continue
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
            candidates.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    elif sys.platform == "darwin":
        candidates += [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ]
    else:
        for name in (
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
            "microsoft-edge-stable",
        ):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
        candidates += [
            Path("/usr/bin/google-chrome"),
            Path("/usr/bin/google-chrome-stable"),
            Path("/opt/google/chrome/chrome"),
            Path("/snap/bin/chromium"),
        ]
    return candidates


def find_chrome_executable() -> str | None:
    """설치된 크롬(없으면 엣지) 실행 파일 경로. 없으면 None."""
    for path in chrome_candidates():
        try:
            if path.is_file():
                return str(path)
        except OSError:  # 권한·깨진 경로는 건너린다
            continue
    return None


# ---------------------------------------------------------------- 순수 크롬 띄우기
def find_free_port() -> int:
    """로컬에서 비어 있는 TCP 포트 하나(크롬 원격 디버깅용)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


#: 창을 보이게(headless=False) 띄울 때 자동으로 넣는 인자.
#: 예전 headless 실행이 프로필에 남긴 0x0·화면 밖 좌표로 열려 창이 안 보이는 일을 막는다.
VISIBLE_WINDOW_FLAGS = (
    "--new-window",
    "--window-position=80,60",
    "--window-size=1280,900",
    "--disable-session-crashed-bubble",  # 비정상 종료한 프로필의 '복원' 풍선이 창을 가리지 않게
)


def _flag_present(extra: list[str], wanted: str) -> bool:
    """`extra` 에 같은 인자가 이미 있는지. `--window-size=...` 처럼 값을 붙이는 인자는 이름으로 비교한다."""
    if "=" in wanted:
        name = wanted.split("=", 1)[0] + "="
        return any(part.startswith(name) for part in extra)
    return wanted in extra


def visible_window_args(extra: tuple[str, ...] | list[str] = ()) -> list[str]:
    """창을 보이게 띄울 때 필요한 인자 중 `extra` 에 아직 없는 것만 돌려준다."""
    given = [str(part) for part in extra]
    return [flag for flag in VISIBLE_WINDOW_FLAGS if not _flag_present(given, flag)]


def cdp_launch_args(
    executable: str | Path,
    port: int,
    profile_dir: str | Path,
    headless: bool = True,
    extra: tuple[str, ...] | list[str] = (),
) -> list[str]:
    """순수 크롬을 띄우는 명령줄. 자동화 플래그(--no-sandbox·--enable-automation)는 넣지 않는다.

    창을 보이게 할 때(headless=False)는 창 위치·크기를 함께 넘긴다 — 프로필에 남은
    0x0·화면 밖 좌표로 열리면 사용자 눈에 창이 보이지 않기 때문이다.
    `extra` 에 같은 인자가 이미 있으면 그 값을 그대로 두고 덧붙이지 않는다.
    """
    args = [
        str(executable),
        f"--remote-debugging-port={int(port)}",
        f"--user-data-dir={Path(profile_dir)}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if headless:
        args.append("--headless=new")
    else:
        args.extend(visible_window_args(extra))
    args.extend(str(part) for part in extra)
    return args


def wait_for_debug_endpoint(port: int, proc=None, timeout: float = 20.0, interval: float = 0.25) -> bool:
    """크롬의 원격 디버깅 포트가 열릴 때까지 기다린다. 크롬이 먼저 죽으면 False."""
    deadline = time.time() + max(0.5, float(timeout))
    url = f"http://127.0.0.1:{int(port)}/json/version"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                response.read(200)
            return True
        except Exception:
            pass
        if proc is not None:
            try:
                if proc.poll() is not None:  # 크롬이 바로 꺼졌다(프로필 잠김 등)
                    return False
            except Exception:
                pass
        time.sleep(interval)
    return False


def _stop_process(proc, timeout: float = 5.0) -> str:
    """프로세스를 종료하고 남은 오류 출력을 돌려준다."""
    if proc is None:
        return ""
    try:
        if proc.poll() is None:
            proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=timeout)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
    stream = getattr(proc, "stderr", None)
    if stream is None:
        return ""
    try:
        data = stream.read() or b""
    except Exception:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", "replace")
    return str(data)


class ChromeSession:
    """설치된 크롬을 자동화 플래그 없이 띄워 CDP 로 붙은 결과(프로세스·연결·문맥)."""

    def __init__(self, proc, browser, context, port: int, executable: str):
        self.proc = proc
        self.browser = browser
        self.context = context
        self.port = int(port)
        self.executable = str(executable)

    def quit(self) -> None:
        """크롬을 정상 종료한다(쿠키 저장). 안 되면 프로세스를 종료한다."""
        try:
            session = self.browser.new_browser_cdp_session()
            session.send("Browser.close")
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            _stop_process(self.proc)
        try:
            self.browser.close()  # 연결만 끊는다(이미 꺼졌으면 예외는 무시)
        except Exception:
            pass


def launch_chrome_process(
    executable: str | Path,
    profile_dir: str | Path,
    headless: bool = True,
    start_timeout: float = 20.0,
    extra_args: tuple[str, ...] | list[str] = (),
) -> tuple:
    """설치된 크롬을 자동화 플래그 없이 띄우고 디버깅 포트가 열릴 때까지 기다린다 → (프로세스, 포트).

    실패하면 ChromeStartError(프로필 잠김이면 exc.locked=True).
    """
    profile = Path(profile_dir)
    try:
        profile.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ChromeStartError(f"브라우저 프로필 폴더를 만들지 못했습니다: {exc}") from exc

    port = find_free_port()
    args = cdp_launch_args(executable, port, profile, headless=headless, extra=extra_args)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # 윈도우에서 검은 콘솔 창이 함께 뜨지 않게
    try:
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=flags,
        )
    except OSError as exc:
        raise ChromeStartError(f"크롬을 실행하지 못했습니다: {exc}") from exc

    if not wait_for_debug_endpoint(port, proc, start_timeout):
        detail = _stop_process(proc)
        first = ""
        for line in reversed(detail.strip().splitlines()):
            if line.strip():
                first = line.strip()[:200]
                break
        raise ChromeStartError(first or "크롬이 원격 디버깅 포트를 열지 못했습니다.", locked=profile_locked(detail))
    return proc, port


def start_real_chrome(
    pw,
    profile_dir: str | Path,
    headless: bool = True,
    chrome_path: str | None = None,
    start_timeout: float = 20.0,
    extra_args: tuple[str, ...] | list[str] = (),
) -> ChromeSession:
    """설치된 크롬을 직접 띄우고 Playwright 로 CDP 에 붙는다(진단·폴백용).

    로그인 창(core/login_window.py)은 이제 이 경로를 쓰지 않는다 — Playwright 의 connect_over_cdp 는
    Runtime.enable·유틸리티 스크립트를 넣어 봇 지문을 남기므로, 로그인 창은 launch_chrome_process()
    로 순수 크롬만 띄우고 페이지에는 CDP 로 붙지 않는다.
    점검용 수집(PageFetcher)도 이 경로를 쓰지 않는다 — Playwright 가 Runtime.enable 을 켜기 때문이다.
    실패하면 ChromeStartError. 크롬 실행 파일이 없거나, 프로필이 잠겼거나, 포트가 열리지 않았을 때다.
    (프로필 잠김은 exc.locked 로 구분해 부르는 쪽이 '창을 닫아 주세요' 안내를 할 수 있게 한다.)
    """
    executable = chrome_path or find_chrome_executable()
    if not executable:
        raise ChromeStartError("이 PC에서 크롬(또는 엣지) 실행 파일을 찾지 못했습니다.")

    proc, port = launch_chrome_process(
        executable, profile_dir, headless=headless, start_timeout=start_timeout, extra_args=extra_args
    )

    try:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    except Exception as exc:
        _stop_process(proc)
        raise ChromeStartError(f"크롬에 연결하지 못했습니다: {exc}") from exc

    try:
        contexts = list(browser.contexts)
    except Exception:
        contexts = []
    context = contexts[0] if contexts else browser.new_context()
    return ChromeSession(proc, browser, context, port, str(executable))


class RawChromeSession:
    """설치된 크롬을 띄워 **순수 CDP**(raw_cdp)로 붙은 결과(프로세스·페이지).

    Playwright 를 아예 쓰지 않으므로 Runtime.enable·addScriptToEvaluateOnNewDocument 가
    크롬 안으로 들어가지 않는다 → 쿠팡 Akamai·네이버 봇 탐지에 걸리지 않는다.
    """

    def __init__(self, proc, page, port: int, executable: str):
        self.proc = proc
        self.page = page
        self.port = int(port)
        self.executable = str(executable)

    def quit(self) -> None:
        """크롬을 정상 종료한다(Browser.close → 쿠키 저장). 안 되면 프로세스를 종료한다."""
        try:
            self.page.close_browser()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            _stop_process(self.proc)
        try:
            self.page.close()
        except Exception:
            pass


def connect_raw_page(port: int, timeout: float = 60.0, headless: bool = True, on_captcha=None):
    """순수 CDP 로 페이지 탭에 붙는다(테스트에서 바꿔 끼우는 지점).

    ``headless`` 는 창을 숨겼는지다. 숨긴 창에서는 네이버 확인 창을 풀 수 없으므로
    ``False``(창 보이기)일 때만 사람이 풀기를 기다린다.
    """
    return raw_cdp.RawCDPPage.open_port(port, timeout=timeout, headless=headless, on_captcha=on_captcha)


def start_raw_chrome(
    profile_dir: str | Path,
    headless: bool = True,
    chrome_path: str | None = None,
    start_timeout: float = 20.0,
    extra_args: tuple[str, ...] | list[str] = (),
    on_captcha=None,
) -> RawChromeSession:
    """설치된 크롬을 띄우고 Playwright 없이 순수 CDP 로만 붙는다.

    Playwright 의 connect_over_cdp 는 붙는 순간 Runtime.enable 과 유틸리티 스크립트를 넣어
    봇 탐지에 걸리므로, 실제 크롬을 찾았을 때는 이 경로를 먼저 쓴다.
    """
    executable = chrome_path or find_chrome_executable()
    if not executable:
        raise ChromeStartError("이 PC에서 크롬(또는 엣지) 실행 파일을 찾지 못했습니다.")

    proc, port = launch_chrome_process(
        executable, profile_dir, headless=headless, start_timeout=start_timeout, extra_args=extra_args
    )
    try:
        page = connect_raw_page(port, headless=headless, on_captcha=on_captcha)
    except Exception as exc:
        _stop_process(proc)
        raise ChromeStartError(f"크롬에 연결하지 못했습니다: {exc}") from exc
    return RawChromeSession(proc, page, port, str(executable))


# ---------------------------------------------------------------- 워밍업
def warmup_url_for(url: str) -> str | None:
    """검색 주소에 대응하는 사이트 홈 주소. 홈이 필요 없는 주소면 None."""
    try:
        host = (urlparse(str(url)).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    for suffix, home in WARMUP_URLS:
        if host == suffix or host.endswith("." + suffix) or host.endswith(suffix):
            return home
    return None


class PageFetcher:
    """점검 한 회차 동안 브라우저 하나를 열어 두고 여러 페이지를 읽는다."""

    def __init__(
        self,
        headless: bool = True,
        timeout_ms: int = 45000,
        user_agent: str | None = None,
        profile_dir: str | Path | None = None,
        real_chrome: bool = True,
        warmup: bool = True,
        chrome_path: str | None = None,
        start_timeout: float = 20.0,
        on_captcha=None,
    ):
        self.headless = bool(headless)
        self.timeout_ms = int(timeout_ms)
        #: None 이면 크롬이 스스로 알리는 실제 User-Agent 를 그대로 쓴다(버전 불일치로 들키지 않게).
        self.user_agent = user_agent or None
        #: None 이면 paths.browser_profile_dir() — 시작할 때 정한다(테스트·백업 위치 변경 반영).
        self.profile_dir = Path(profile_dir) if profile_dir else None
        #: True 면 설치된 실제 크롬을 CDP 로 붙여 쓴다(자동화 플래그·지문 없음). 없으면 Playwright 크로미움.
        self.real_chrome = bool(real_chrome)
        #: True 면 네이버·쿠팡 검색 전에 사이트 홈을 한 번 거쳐 쿠키를 받는다.
        self.warmup = bool(warmup)
        self.chrome_path = str(chrome_path) if chrome_path else None
        self.start_timeout = float(start_timeout)
        #: 네이버 확인 창이 떴을 때 부를 안내 콜백(인자: 기다리는 초). 화면·로그용.
        self.on_captcha = on_captcha
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._session: ChromeSession | None = None
        #: 실제 크롬을 순수 CDP 로 붙였을 때의 세션(Playwright 없음).
        self._raw: RawChromeSession | None = None
        self._warmed: set[str] = set()
        self.launch_note = ""
        #: 네이버 '자동 접속 확인'을 창에서 직접 풀고 결과를 읽었을 때 한 줄 안내(점검 기록용).
        self.captcha_note = ""

    # ------------------------------------------------------------ 수명 관리
    def __enter__(self) -> "PageFetcher":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def profile_path(self) -> Path:
        return Path(self.profile_dir) if self.profile_dir else paths.browser_profile_dir()

    def start(self) -> None:
        """브라우저를 준비한다. 실제 크롬이 있으면 **Playwright 없이** 순수 CDP 로만 붙고 끝난다.

        Playwright(sync API)는 폴백이 실제로 필요할 때만 `_launch_with_playwright` 안에서 띄운다.
        Streamlit 처럼 asyncio 루프가 도는 곳에서 순수 CDP 경로가 Playwright 를 건드리면
        'It looks like you are using Playwright Sync API inside the asyncio loop.' 로 죽는다.
        """
        if self._page is not None or self._raw is not None:
            return

        profile = self.profile_path()
        try:
            profile.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.close()
            raise BrowserUnavailable(f"브라우저 프로필 폴더를 만들지 못했습니다: {exc}") from exc

        notes: list[str] = []
        if self.real_chrome:
            try:
                session = start_raw_chrome(
                    profile,
                    headless=self.headless,
                    chrome_path=self.chrome_path,
                    start_timeout=self.start_timeout,
                    on_captcha=self.on_captcha,
                )
            except ChromeStartError as exc:
                if exc.locked:  # 다른 창이 같은 프로필을 쓰는 중 — 브라우저를 바꿔도 같다
                    self.close()
                    raise BrowserUnavailable(PROFILE_LOCK_MESSAGE) from exc
                notes.append(str(exc))
            else:
                self._raw = session
                self.launch_note = f"설치된 크롬(순수 CDP): {Path(session.executable).name}"
                return  # 순수 CDP 로 끝 — 여기서 Playwright 는 절대 부르지 않는다

        if self._raw is None and self._context is None:
            self._launch_with_playwright(notes)
            self._prepare_page()

    def _launch_with_playwright(self, notes: list[str]) -> None:
        """실제 크롬을 못 쓸 때의 폴백 — 내장 크로미움(자동화 플래그 제거).

        Playwright Sync API 를 시작하는 곳은 여기 하나뿐이다(폴백이 정말 필요할 때만).
        """
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - 설치 안 된 경우
            self.close()
            raise BrowserUnavailable(
                "브라우저 도구(playwright)가 설치되어 있지 않습니다. 1_처음설치.bat 을 먼저 실행해 주세요."
            ) from exc

        if self._pw is None:
            try:
                self._pw = sync_playwright().start()
            except Exception as exc:  # asyncio 루프 안에서 부른 경우도 여기로 온다
                self.close()
                raise BrowserUnavailable(
                    f"브라우저를 준비하지 못했습니다: {describe_playwright_error(exc)}"
                ) from exc

        errors: list[str] = list(notes)
        locked = False
        for options in ({"channel": "chrome"}, {"channel": "chromium"}, {}, {"channel": "msedge"}):
            kwargs = {
                "headless": self.headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                # Playwright 기본 인자에 들어 있는 자동화 표시를 빼 낸다(경고 배너·봇 지문 방지).
                "ignore_default_args": list(AUTOMATION_FLAGS),
                "locale": "ko-KR",
                "timezone_id": "Asia/Seoul",
                "viewport": {"width": 1366, "height": 900},
            }
            if self.user_agent:
                kwargs["user_agent"] = self.user_agent
            # extra_http_headers 는 일부러 넣지 않는다 — 크롬 기본 헤더가 더 자연스럽다.
            try:
                self._context = self._pw.chromium.launch_persistent_context(str(self.profile_path()), **kwargs, **options)
                channel = options.get("channel")
                self.launch_note = f"{channel} 브라우저(자동화 플래그 제거)" if channel else "내장 크로미움(자동화 플래그 제거)"
                break
            except Exception as exc:  # 설치된 브라우저가 없거나 프로필이 잠겨 있으면
                detail = str(exc).strip()
                errors.append(f"{options.get('channel') or '기본'}: {(detail.splitlines() or [''])[0][:60]}")
                self._context = None
                if profile_locked(detail):
                    locked = True
                    break  # 프로필 문제는 다른 브라우저로 바꿔도 같다

        if self._context is None:
            self.close()
            if locked:
                raise BrowserUnavailable(PROFILE_LOCK_MESSAGE)
            raise BrowserUnavailable(
                "크롬 계열 브라우저를 열지 못했습니다. 1_처음설치.bat 을 다시 실행해 브라우저 설치 단계를 마쳐 주세요. "
                + " / ".join(errors[:2])
            )

        try:
            self._browser = self._context.browser
        except Exception:  # 영구 프로필 문맥은 browser 객체가 없을 수 있다
            self._browser = None

    def _prepare_page(self) -> None:
        # add_init_script 는 쓰지 않는다 — Page.addScriptToEvaluateOnNewDocument 와 같은 흔적을 남긴다.
        pages = []
        try:
            pages = list(self._context.pages)
        except Exception:
            pages = []
        self._page = pages[0] if pages else self._context.new_page()
        self._page.set_default_timeout(self.timeout_ms)
        self._hide_headless_user_agent()

    def _hide_headless_user_agent(self) -> None:
        """headless 크롬의 User-Agent 에 'HeadlessChrome' 이 남으면 실제 크롬 값으로 바꾼다."""
        if not self.headless:
            return
        try:
            ua = self._page.evaluate("navigator.userAgent")
        except Exception:
            return
        if not isinstance(ua, str) or "HeadlessChrome" not in ua:
            return
        try:
            session = self._context.new_cdp_session(self._page)
            session.send("Emulation.setUserAgentOverride", {"userAgent": ua.replace("HeadlessChrome", "Chrome")})
        except Exception:
            pass

    def close(self) -> None:
        raw = self._raw
        if raw is not None:
            try:
                raw.quit()  # Browser.close 로 정상 종료(쿠키 저장) → 안 되면 프로세스 종료
            except Exception:
                pass
            self._raw = None
        session = self._session
        if session is not None:
            try:
                session.quit()  # CDP 로 띄운 크롬 프로세스까지 정상 종료(쿠키 저장)
            except Exception:
                pass
            self._session = None
        if self._context is not None:
            try:
                self._context.close()  # 프로필 문맥을 닫으면 그 안의 브라우저도 함께 닫힌다
            except Exception:
                pass
        elif self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._context = self._browser = self._pw = self._page = None

    # ------------------------------------------------------------ 읽기
    def search_html(
        self,
        site: str,
        keyword: str,
        fallback_url: str | None = None,
        wait_selector: str | None = None,
        settle_ms: int = DEFAULT_SETTLE_MS,
        scroll: bool = True,
        direct: bool = False,
    ) -> str:
        """검색어를 **검색창에 직접 입력해 Enter** 로 검색한 뒤의 HTML 을 돌려준다.

        실제 크롬을 순수 CDP 로 붙였으면 홈 → 검색창 입력 → Enter → 스크롤 순서로,
        사람이 하는 것과 같은 동작을 한다. Playwright 폴백일 때만 검색 주소로 바로 들어간다.

        ``direct=True`` 면 검색창을 거치지 않고 **검색 주소로 바로** 들어간다. 모바일 쇼핑처럼
        검색창을 입력하면 로그인 화면으로 튀는 사이트에 쓴다.
        """
        self.start()
        word = str(keyword or "").strip()
        if not word:
            raise BrowserError("검색어가 비어 있습니다.")
        key = raw_cdp.normalize_site(site)

        if self._raw is not None and key and not direct:
            home_wait = max(int(settle_ms or 0), raw_cdp.HOME_SETTLE_MS)
            try:
                content = self._raw.page.search(
                    key,
                    word,
                    settle_ms=home_wait,
                    scroll=scroll,
                    # 검색창 후보가 모두 막혔을 때는 준비된 검색 주소로 그대로 들어간다.
                    fallback_url=fallback_url or raw_cdp.SITES[key].search_url(word),
                )
            except raw_cdp.RawCDPError as exc:
                raise BrowserError(f"페이지를 열지 못했습니다: {exc}") from exc
            self._warmed.add(raw_cdp.SITES[key].home)
            self._note_captcha()
            self._guard_raw_content(content)
            return content

        url = fallback_url or (raw_cdp.SITES[key].search_url(word) if key else "")
        if not url:
            raise BrowserError(f"검색 주소를 알 수 없습니다: {site}")
        return self.html(url, wait_selector=wait_selector, settle_ms=settle_ms, scroll=scroll, direct=direct)

    def fetch_direct(self, url: str, settle_ms: int = DEFAULT_SETTLE_MS, scroll: bool = True) -> str:
        """검색창을 거치지 않고 주소로 바로 들어가 HTML 을 읽는다(대안 검색 경로용)."""
        return self.html(url, settle_ms=settle_ms, scroll=scroll, direct=True)

    def html(
        self,
        url: str,
        wait_selector: str | None = None,
        settle_ms: int = DEFAULT_SETTLE_MS,
        scroll: bool = True,
        direct: bool = False,
    ) -> str:
        """페이지 HTML 을 돌려준다. 차단·시간 초과는 BrowserError 로 알린다.

        첫 방문이면 사이트 홈을 한 번 거쳐 쿠키를 받고(워밍업), 그래도 막히면 한 번 더 시도한다.
        settle_ms 만큼 기다린 뒤 한 번 스크롤해 화면 아래쪽 상품까지 그려지게 하고, 다시 조금 기다린다.
        주소에 검색어(q·query)가 있고 네이버 쇼핑·쿠팡이면 검색창 입력으로 검색한다.
        """
        self.start()

        if self._raw is not None:
            return self._html_raw(url, wait_selector=wait_selector, settle_ms=settle_ms, scroll=scroll, direct=direct)

        home = self._take_warmup(url)
        if home:
            self._open_quietly(home, settle_ms)

        response = self._navigate(url)
        status = getattr(response, "status", None) if response else None
        if status in BLOCK_STATUS and self.warmup:
            again = warmup_url_for(url)
            if again:  # 홈을 거쳐 쿠키를 받은 뒤 한 번만 다시 시도한다
                self._open_quietly(again, settle_ms)
                response = self._navigate(url)
                status = getattr(response, "status", None) if response else None

        if status in BLOCK_STATUS:
            raise BrowserBlocked(
                f"사이트가 자동 접속을 막았습니다(HTTP {status}). 잠시 뒤 다시 시도하거나 "
                "'🌐 네이버·쿠팡 로그인 창 열기'로 한 번 로그인해 두세요."
            )

        if wait_selector:
            try:
                self._page.wait_for_selector(wait_selector, timeout=min(self.timeout_ms, 15000))
            except Exception:
                pass  # 못 찾아도 아래에서 내용을 확인한다

        if settle_ms:
            self._wait(settle_ms)

        if scroll:
            # 화면 아래 상품까지 그려지도록 한 번 내렸다가(CSR 지연 렌더링 대비) 다시 올린다
            try:
                self._page.mouse.wheel(0, 1500)
            except Exception:
                try:
                    self._page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.6)")
                except Exception:
                    pass
            self._wait(max(600, int(settle_ms * 0.6)))
            try:
                self._page.evaluate("window.scrollTo(0, 0)")
            except Exception:
                pass

        try:
            content = self._page.content()
        except Exception as exc:
            raise BrowserError(f"페이지 내용을 읽지 못했습니다: {exc}") from exc

        if len(content) < 500:
            raise BrowserBlocked("페이지 내용이 거의 비어 있습니다(차단되었을 수 있습니다).")
        return content

    def _html_raw(
        self,
        url: str,
        wait_selector: str | None = None,
        settle_ms: int = DEFAULT_SETTLE_MS,
        scroll: bool = True,
        direct: bool = False,
    ) -> str:
        """순수 CDP 로 HTML 을 읽는다(검색 주소면 검색창 입력 흐름).

        ``direct=True`` 면 주소로 바로 이동한다(모바일 쇼핑처럼 검색창 입력이 로그인으로 튀는 곳).
        """
        raw = self._raw.page
        site = raw_cdp.site_for_url(url)
        keyword = raw_cdp.keyword_from_url(url)
        try:
            if site and keyword and not direct:
                home_wait = max(int(settle_ms or 0), raw_cdp.HOME_SETTLE_MS)
                content = raw.search(site, keyword, settle_ms=home_wait, scroll=scroll, fallback_url=url)
                self._warmed.add(raw_cdp.SITES[site].home)
            else:
                home = self._take_warmup(url)
                if home:
                    raw.navigate(home)
                    time.sleep(min(1.2, max(0.4, (settle_ms or 800) / 1000.0)))
                content = raw.fetch(url, settle_ms=max(int(settle_ms or 0), 1500), scroll=scroll)
        except raw_cdp.RawCDPError as exc:
            raise BrowserError(f"페이지를 열지 못했습니다: {exc}") from exc
        self._note_captcha()
        self._guard_raw_content(content)
        return content

    def _note_captcha(self) -> None:
        """방금 읽은 페이지에서 네이버 확인 창을 직접 통과했으면 안내 문구를 남긴다."""
        page = getattr(self._raw, "page", None)
        if page is not None and getattr(page, "captcha_passed", False):
            self.captcha_note = "네이버 '자동 접속 확인'을 창에서 직접 통과한 뒤 결과를 읽었습니다."
        else:
            self.captcha_note = ""

    @staticmethod
    def _guard_raw_content(content: str) -> None:
        """순수 CDP 로 받은 HTML 이 차단 페이지인지 살핀다(HTTP 상태는 볼 수 없다)."""
        text = content or ""
        if len(text) < 500:
            raise BrowserBlocked("페이지 내용이 거의 비어 있습니다(차단되었을 수 있습니다).")
        head = text[:5000].lower()
        if "access denied" in head or "you don't have permission" in head:
            raise BrowserBlocked(
                "사이트가 자동 접속을 막았습니다(Access Denied). 잠시 뒤 다시 시도하거나 "
                "'🌐 네이버·쿠팡 로그인 창 열기'로 한 번 로그인해 두세요."
            )

    def _navigate(self, url: str):
        try:
            return self._page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        except Exception as exc:
            raise BrowserError(f"페이지를 열지 못했습니다({type(exc).__name__}). 인터넷 연결을 확인해 주세요.") from exc

    def _take_warmup(self, url: str) -> str | None:
        """이번 회차에 아직 안 들른 사이트면 홈 주소를 돌려주고 '들렀음'으로 표시한다."""
        if not self.warmup:
            return None
        home = warmup_url_for(url)
        if not home or home in self._warmed:
            return None
        self._warmed.add(home)
        return home

    def _open_quietly(self, url: str, settle_ms: int = DEFAULT_SETTLE_MS) -> None:
        """워밍업용 방문 — 실패해도 원래 하려던 일을 막지 않는다."""
        try:
            self._page.goto(url, wait_until="domcontentloaded", timeout=min(self.timeout_ms, 20000))
        except Exception:
            return
        self._wait(min(1200, settle_ms or 800))

    def _wait(self, ms: int) -> None:
        try:
            self._page.wait_for_timeout(ms)
        except Exception:
            time.sleep(ms / 1000)
