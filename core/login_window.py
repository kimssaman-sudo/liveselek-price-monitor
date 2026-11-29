"""'네이버·쿠팡 로그인 창 열기' — 보이는 크롬 창에서 한 번만 로그인해 두는 도구.

왜 필요한가
- 네이버 쇼핑은 로그인하지 않은 브라우저를 nid.naver.com 로그인 화면으로 보내고,
  쿠팡도 빈 프로필에는 403 을 돌려주는 일이 있다.
- 프로그램이 쓰는 크롬 프로필(data/browser_profile)을 그대로 띄워, 그 창에서 로그인하면
  쿠키·세션이 그 폴더에 남아 다음 점검부터는 로그인 상태로 읽힌다.

어떻게 도나
- app.py 사이드바 버튼이 이 파일(core/login_window.py)을 **별도 프로세스**로 띄운다.
  프로그램 본체(점검 스레드)는 멈추지 않고, 사용자는 창을 닫을 때까지 마음대로 로그인한다.
- 창을 닫으면 프로필 잠금이 풀려 다음 점검부터 이 프로필을 쓸 수 있다.
  (창이 열려 있는 동안 점검은 '이미 같은 프로필로 열린 창이 있습니다' 로 한 회차를 건너뛴다.)

비밀번호는 프로그램 코드·설정 파일 어디에도 저장하지 않는다. 크롬 프로필 폴더의 쿠키만 남는다.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

try:
    from . import paths
    from . import browser as browser_module
except ImportError:  # `python core/login_window.py` 처럼 단독 스크립트로 실행될 때
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from core import paths
    from core import browser as browser_module

#: 로그인 창에서 차례로 열 탭.
LOGIN_URLS = (
    ("https://nid.naver.com/nidlogin.login", "네이버"),
    ("https://www.coupang.com", "쿠팡"),
)

#: 사용자에게 보여 줄 한 줄 안내.
LOGIN_GUIDE = (
    "열린 크롬 창에서 네이버·쿠팡에 한 번만 로그인한 뒤 창을 닫아 주세요. "
    "이후부터는 로그인 상태가 유지됩니다."
)

SCRIPT_PATH = Path(__file__).resolve()


# ------------------------------------------------------------------ 명령 만들기
def build_command(profile_dir: str | Path | None = None, python: str | None = None) -> list[str]:
    """로그인 창을 띄우는 별도 프로세스의 명령줄.

    본체와 같은 가상환경의 파이썬을 쓰고, 프로필 폴더 경로를 인자로 넘긴다.
    (이 파일이 단독 스크립트로 실행되므로 경로 하나만 있으면 동작한다.)
    """
    profile = Path(profile_dir) if profile_dir else paths.browser_profile_dir()
    return [python or sys.executable or "python", str(SCRIPT_PATH), str(profile)]


def explain_failure(text: str) -> str:
    """로그인 창 프로세스가 남긴 기록 → 사용자에게 보여 줄 한국어 안내."""
    raw = str(text or "")
    lowered = raw.lower()
    if any(hint in lowered for hint in ("processsingleton", "singletonlock", "singleton", "already in use", "user data directory")):
        return (
            "이미 같은 프로필을 쓰는 크롬 창이 열려 있습니다. "
            "점검 중인 크롬 창이나 이전에 연 로그인 창을 닫고 다시 눌러 주세요."
        )
    if "playwright" in lowered and ("not found" in lowered or "executable" in lowered or "install" in lowered):
        return "브라우저 도구가 설치되어 있지 않습니다. 1_처음설치.bat 을 다시 실행해 주세요."
    if "asyncio loop" in lowered:
        return (
            "로그인 창을 여는 중 브라우저 도구가 프로그램 화면과 충돌했습니다. "
            "프로그램을 다시 실행한 뒤 한 번만 다시 눌러 주세요."
        )
    detail = ""
    for line in reversed(raw.strip().splitlines()):
        line = line.strip()
        if line:
            detail = line[:160]
            break
    return "로그인 창을 열지 못했습니다." + (f" ({detail})" if detail else " 1_처음설치.bat 을 다시 실행해 보세요.")


def _read_log(path: Path, limit: int = 4000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def open_login_window(
    profile_dir: str | Path | None = None,
    wait_seconds: float = 2.5,
    popen=None,
) -> dict:
    """로그인 창을 별도 프로세스로 띄운다.

    돌려주는 값: {"ok": True, "pid": …, "log": 경로} 또는 {"ok": False, "message": 한국어 안내, "log": 경로}
    크롬이 바로 죽는 경우(프로필 잠김·브라우저 미설치)는 조금 기다렸다가 알아채고 안내 문구로 돌려준다.
    """
    log_path = paths.login_log_file()
    popen = popen or subprocess.Popen
    try:
        handle = open(log_path, "w", encoding="utf-8")
    except OSError:
        handle = None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # 윈도우에서 검은 콘솔 창이 함께 뜨지 않게
    try:
        proc = popen(
            build_command(profile_dir),
            stdout=handle if handle is not None else subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
            cwd=str(paths.BASE_DIR),
        )
    except Exception as exc:
        if handle is not None:
            handle.close()
        return {"ok": False, "message": f"로그인 창을 열지 못했습니다: {exc}", "log": str(log_path)}
    if handle is not None:
        handle.close()

    deadline = time.time() + max(0.0, float(wait_seconds))
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        time.sleep(0.2)

    if proc.poll() not in (None, 0):
        return {"ok": False, "message": explain_failure(_read_log(log_path)), "log": str(log_path)}
    if proc.poll() == 0:
        # 창을 열자마자 정상 종료한 경우(사용자가 바로 닫음) — 그래도 안내는 그대로 보여 준다
        return {"ok": True, "pid": proc.pid, "log": str(log_path), "closed_early": True}
    return {"ok": True, "pid": proc.pid, "log": str(log_path)}


# ------------------------------------------------------------------ 별도 프로세스 본체
def run(profile_dir: str) -> int:
    """보이는 크롬 창을 띄우고, 사용자가 닫을 때까지 기다린다(별도 프로세스에서 실행).

    점검용 브라우저(PageFetcher)와 같은 방식 — 설치된 실제 크롬을 자동화 플래그 없이 띄워 CDP 로 붙는다.
    설치된 크롬이 없을 때만 Playwright 내장 크로미움으로 폴백한다(이때도 자동화 플래그는 빼 낸다).

    여기서 Playwright Sync API 를 써도 되는 이유: 이 함수는 app.py 가 `subprocess.Popen` 으로 띄우는
    **별도 프로세스**에서만 돈다(Streamlit 화면 스크립트의 asyncio 루프 밖). 그래서
    'Playwright Sync API inside the asyncio loop' 오류가 나지 않는다. 본체 쪽은 core/browser.py 의
    PageFetcher 가 순수 CDP 를 먼저 쓰도록 고쳐 두었다.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwright 가 설치되어 있지 않습니다. 1_처음설치.bat 을 실행해 주세요.", flush=True)
        return 2

    errors: list[str] = []
    with sync_playwright() as pw:
        session = None
        context = None
        try:
            session = browser_module.start_real_chrome(
                pw, profile_dir, headless=False, extra_args=("--start-maximized",)
            )
        except browser_module.ChromeStartError as exc:
            if exc.locked:
                print(browser_module.PROFILE_LOCK_MESSAGE, flush=True)
                return 1
            errors.append(f"설치된 크롬(CDP): {exc}")
        if session is not None:
            context = session.context

        if context is None:
            for options in ({"channel": "chrome"}, {"channel": "chromium"}, {}, {"channel": "msedge"}):
                try:
                    context = pw.chromium.launch_persistent_context(
                        profile_dir,
                        headless=False,
                        no_viewport=True,
                        args=[
                            "--start-maximized",
                            "--disable-blink-features=AutomationControlled",
                            "--no-first-run",
                            "--no-default-browser-check",
                        ],
                        ignore_default_args=list(browser_module.AUTOMATION_FLAGS),
                        **options,
                    )
                    break
                except Exception as exc:  # 프로필 잠김·브라우저 미설치 등
                    detail = str(exc).strip()
                    errors.append(f"{options.get('channel') or '기본'}: {(detail.splitlines() or [''])[0][:200]}")
                    context = None
                    if browser_module.profile_locked(detail):
                        print(browser_module.PROFILE_LOCK_MESSAGE, flush=True)
                        return 1  # 프로필 문제는 다른 브라우저로 바꿔도 같다

        if context is None:
            print("로그인 창을 열지 못했습니다.", flush=True)
            for line in errors:
                print(line, flush=True)
            return 1

        pages = list(context.pages)
        for index, (url, label) in enumerate(LOGIN_URLS):
            try:
                page = pages[index] if index < len(pages) else context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception as exc:  # 한 탭이 느려도 나머지 탭은 연다
                print(f"{label} 탭을 여는 중 문제: {exc}", flush=True)

        print("로그인 창이 열렸습니다. 로그인을 마친 뒤 창을 닫아 주세요.", flush=True)
        try:
            if session is not None:
                # 창을 닫으면 크롬 프로세스가 끝나고 연결이 끊긴다
                session.browser.wait_for_event("disconnected", timeout=0)
            else:
                context.wait_for_event("close", timeout=0)  # 사용자가 창을 닫을 때까지
        except Exception:
            pass
        finally:
            if session is not None:
                try:
                    session.quit()
                except Exception:
                    pass
            try:
                context.close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else str(paths.browser_profile_dir())
    raise SystemExit(run(target))
