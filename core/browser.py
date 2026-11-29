"""Playwright 브라우저로 페이지 HTML 을 가져오는 도구.

쿠팡·네이버 쇼핑은 프로그램이 그냥 접속하면 막는 경우가 많고, 요즘은 **로그인을 요구**하기도 한다.
그래서
- 실제 크롬과 같은 **영구 프로필**(data/browser_profile)을 쓴다 → 한 번 로그인하면 쿠키·세션이 남아 다음 점검 때도 유지된다
- 헤더·User-Agent 를 인위적으로 바꾸지 않고 크롬 기본 값을 그대로 쓴다 → 봇 탐지를 줄인다
- 자동화 티가 나는 표시(navigator.webdriver)만 지운다
- 한 번 띄운 브라우저를 점검 한 회차 동안 재사용한다

주의: 프로필 하나를 두 프로그램이 동시에 쓸 수는 없다.
'네이버·쿠팡 로그인 창 열기'로 띄운 창이 열려 있는 동안에는 점검이 프로필을 잠글 수 없으므로,
그때는 안내 문구와 함께 BrowserUnavailable 을 올린다(창을 닫으면 다시 된다).

차단(403/418/429)이나 시간 초과는 예외로 알려 주고, 부르는 쪽에서 기록만 하고 넘어간다.
"""

from __future__ import annotations

import time
from pathlib import Path

from . import paths

BLOCK_STATUS = {403, 418, 429, 430, 999}

#: 기본 대기 시간. 네이버 쇼핑·쿠팡은 화면을 자바스크립트로 그리므로(CSR) 조금 넉넉히 기다린다.
DEFAULT_SETTLE_MS = 2500

#: 프로필이 이미 다른 창에 잠겨 있을 때 크롬이 남기는 문구들.
_PROFILE_LOCK_HINTS = (
    "processsingleton",
    "singletonlock",
    "singleton",
    "already in use",
    "user data directory",
    "user_data_dir",
    "profile is already",
    "다른 프로세스",
)


class BrowserError(Exception):
    """브라우저로 페이지를 가져오지 못했을 때. 한국어 메시지를 담는다."""


class BrowserBlocked(BrowserError):
    """사이트가 자동 접속을 막았을 때."""


class BrowserUnavailable(BrowserError):
    """브라우저 자체를 띄우지 못했을 때(설치 문제 등)."""


def profile_locked(message: str) -> bool:
    """오류 문구가 '프로필이 이미 쓰이고 있음'을 뜻하는지."""
    lowered = str(message or "").lower()
    return any(hint in lowered for hint in _PROFILE_LOCK_HINTS)


PROFILE_LOCK_MESSAGE = (
    "이미 같은 프로필로 열린 크롬 창이 있습니다. "
    "왼쪽 사이드바의 '🌐 네이버·쿠팡 로그인 창 열기'로 연 창을 닫은 뒤 다시 시도해 주세요."
)


class PageFetcher:
    """점검 한 회차 동안 브라우저 하나를 열어 두고 여러 페이지를 읽는다."""

    def __init__(
        self,
        headless: bool = True,
        timeout_ms: int = 45000,
        user_agent: str | None = None,
        profile_dir: str | Path | None = None,
    ):
        self.headless = bool(headless)
        self.timeout_ms = int(timeout_ms)
        #: None 이면 크롬이 스스로 알리는 실제 User-Agent 를 그대로 쓴다(버전 불일치로 들키지 않게).
        self.user_agent = user_agent or None
        #: None 이면 paths.browser_profile_dir() — 시작할 때 정한다(테스트·백업 위치 변경 반영).
        self.profile_dir = Path(profile_dir) if profile_dir else None
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self.launch_note = ""

    # ------------------------------------------------------------ 수명 관리
    def __enter__(self) -> "PageFetcher":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def profile_path(self) -> Path:
        return Path(self.profile_dir) if self.profile_dir else paths.browser_profile_dir()

    def start(self) -> None:
        if self._page is not None:
            return
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover - 설치 안 된 경우
            raise BrowserUnavailable(
                "브라우저 도구(playwright)가 설치되어 있지 않습니다. 1_처음설치.bat 을 먼저 실행해 주세요."
            ) from exc

        try:
            self._pw = sync_playwright().start()
        except Exception as exc:  # pragma: no cover
            raise BrowserUnavailable(f"브라우저를 준비하지 못했습니다: {exc}") from exc

        profile = self.profile_path()
        try:
            profile.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.close()
            raise BrowserUnavailable(f"브라우저 프로필 폴더를 만들지 못했습니다: {exc}") from exc

        errors: list[str] = []
        locked = False
        for options in ({"channel": "chrome"}, {"channel": "chromium"}, {}, {"channel": "msedge"}):
            kwargs = {
                "headless": self.headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                "locale": "ko-KR",
                "timezone_id": "Asia/Seoul",
                "viewport": {"width": 1366, "height": 900},
            }
            if self.user_agent:
                kwargs["user_agent"] = self.user_agent
            # extra_http_headers 는 일부러 넣지 않는다 — 크롬 기본 헤더가 더 자연스럽다.
            try:
                self._context = self._pw.chromium.launch_persistent_context(str(profile), **kwargs, **options)
                if options.get("channel"):
                    self.launch_note = f"{options['channel']} 브라우저 사용"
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

        try:
            self._context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
        except Exception:  # pragma: no cover - 아주 드문 경우
            pass

        pages = []
        try:
            pages = list(self._context.pages)
        except Exception:
            pages = []
        self._page = pages[0] if pages else self._context.new_page()
        self._page.set_default_timeout(self.timeout_ms)

    def close(self) -> None:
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
    def html(
        self,
        url: str,
        wait_selector: str | None = None,
        settle_ms: int = DEFAULT_SETTLE_MS,
        scroll: bool = True,
    ) -> str:
        """페이지 HTML 을 돌려준다. 차단·시간 초과는 BrowserError 로 알린다.

        settle_ms 만큼 기다린 뒤 한 번 스크롤해 화면 아래쪽 상품까지 그려지게 하고, 다시 조금 기다린다.
        """
        self.start()
        try:
            response = self._page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        except Exception as exc:
            raise BrowserError(f"페이지를 열지 못했습니다({type(exc).__name__}). 인터넷 연결을 확인해 주세요.") from exc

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

    def _wait(self, ms: int) -> None:
        try:
            self._page.wait_for_timeout(ms)
        except Exception:
            time.sleep(ms / 1000)
