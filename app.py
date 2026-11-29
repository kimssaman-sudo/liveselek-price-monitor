"""리브셀렉 공구 최저가 감시 — 화면(Streamlit).

실행: 2_프로그램실행.bat (내부적으로 streamlit run app.py)

화면 구성
- 왼쪽(사이드바): 브랜드·현재 상태·로그인 창·업데이트만 아주 짧게
- 맨 위: 한 줄 요약(KPI) 카드 + [지금 바로 전체 점검] + [새 공구 상품 등록]
- 탭: 점검 결과 / 감시 상품 / 점검 이력 / 설정 / 도움말
  (로그인 창·업데이트는 사이드바를 접어 둔 때를 위해 [⚙️ 설정] 탭 맨 위에도 같이 둔다)
"""

from __future__ import annotations

import html
import os
import sys
import uuid
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import streamlit as st  # noqa: E402

from core import (  # noqa: E402
    filters,
    login_window,
    logs,
    monitor,
    notifier,
    paths,
    scheduler,
    shipping,
    storage,
    updater,
)

st.set_page_config(
    page_title="리브셀렉 공구 최저가 감시",
    page_icon="🛍️",
    layout="wide",
    initial_sidebar_state="expanded",
)
logs.setup_logging()

INTERVAL_OPTIONS = {
    "30분마다": 30,
    "1시간마다": 60,
    "2시간마다": 120,
    "수동 (버튼 누를 때만)": 0,
}
INTERVAL_LABELS = {v: k for k, v in INTERVAL_OPTIONS.items()}

RESULT_FILTERS = ["전체", "🚨 특가만", "⚠️ 오류만"]
PERIOD_FILTERS = ["전체 기간", "오늘", "최근 7일", "최근 30일"]

# 새 상품 빠른 등록 칸의 초기값(성공적으로 등록한 뒤 되돌릴 때도 쓴다).
QUICK_DEFAULTS = {
    "q_name": "",
    "q_price": 0,
    "q_compare": filters.COMPARE_LE,
    "q_shipping": filters.SHIPPING_ALL,
}

CSS = """
<style>
:root{
  --ls-ink:#1f2328; --ls-muted:#6b7280; --ls-line:#e6e8ec;
  --ls-soft:#f8fafc; --ls-red:#dc2626; --ls-amber:#b45309; --ls-green:#15803d;
}
/* 본문 폭·가운데 정렬: Streamlit 버전에 따라 본문 상자가 왼쪽에 붙어 보인다(사이드바를 닫으면 더 두드러진다).
   양쪽 여백을 auto 로 고정해 열든 닫든 화면 가운데에 같은 폭으로 둔다. */
.block-container,
[data-testid="stMainBlockContainer"]{
  max-width:1120px;
  margin-left:auto !important;
  margin-right:auto !important;
  padding:1.5rem 2rem 3rem 2rem;
}
header[data-testid="stHeader"]{background:transparent; height:auto;}
/* 상단 도구줄(stToolbar)은 통째로 숨기지 않는다. Streamlit 1.67 은 사이드바를 접었을 때만 나오는
   [>] 펼치기 버튼을 이 도구줄 안에 넣기 때문에, 도구줄을 숨기면 다시 펼 방법이 사라진다(2026-11-29 지적).
   숨길 것은 메뉴·배포 단추·상태 표시뿐이다. */
[data-testid="stDecoration"], [data-testid="stStatusWidget"], [data-testid="stAppDeployButton"],
[data-testid="stToolbarActions"], #MainMenu, footer{display:none !important;}
/* [>] 펼치기 버튼은 어떤 규칙에도 숨거나 가려지지 않도록 못박는다. (상단 머리말은 화면 위에 떠 있는 층이라
   여기서 보이게 두면 본문 위에 그대로 잡힌다.) */
[data-testid="stExpandSidebarButton"],
[data-testid="collapsedControl"],
[data-testid="stSidebarCollapsedControl"]{
  display:flex !important; visibility:visible !important; opacity:1 !important;
  z-index:99999 !important; pointer-events:auto !important;
}
[data-testid="stExpandSidebarButton"] button,
[data-testid="collapsedControl"] button,
[data-testid="stSidebarCollapsedControl"] button{
  display:flex !important; visibility:visible !important; opacity:1 !important; pointer-events:auto !important;
}
/* 펼친 상태에서 접는 [<] 버튼도 늘 보이게 둔다. */
[data-testid="stSidebarCollapseButton"]{display:flex !important; visibility:visible !important;}
.stApp{background:#f7f8fa;}
[data-testid="stSidebar"]{background:#fff; border-right:1px solid var(--ls-line);}
[data-testid="stSidebar"]{min-width:272px; max-width:272px;}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{gap:.5rem;}
[data-testid="stSidebar"] .stButton>button{width:100%;}
[data-testid="stVerticalBlock"]{gap:.7rem;}
/* Streamlit 이 markdown 컨테이너에 걸어 두는 -16px 음수 여백이 카드·박스를 다음 요소가 덮게 만든다. */
div[data-testid="stMarkdownContainer"]{margin-bottom:0 !important;}
div[data-testid="stMarkdownContainer"] p{margin-bottom:.35rem;}
div[data-testid="stMarkdownContainer"] p:last-child{margin-bottom:0;}
#MainMenu, footer{visibility:hidden;}
.ls-brand{font-size:1.06rem; font-weight:800; letter-spacing:-.01em; color:var(--ls-ink);}
.ls-brand-sub{font-size:.76rem; color:var(--ls-muted); line-height:1.5; margin-top:2px;}
.ls-side-status{border:1px solid var(--ls-line); border-radius:12px; padding:10px 12px;
  background:#fff; font-size:.82rem; line-height:1.55; color:var(--ls-ink);}
.ls-side-status b{font-weight:700;}
.ls-dot{display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:6px; vertical-align:1px;}
.ls-dot.on{background:#16a34a;} .ls-dot.off{background:#9ca3af;}
.ls-muted{color:var(--ls-muted); font-size:.76rem;}

.ls-page-title{font-size:1.52rem; font-weight:800; letter-spacing:-.02em; color:var(--ls-ink); line-height:1.25;}
.ls-page-sub{font-size:.84rem; color:var(--ls-muted); margin-top:2px;}
.ls-section-title{font-size:1.02rem; font-weight:700; color:var(--ls-ink); margin:2px 0 0;}
.ls-sub{font-size:.93rem; font-weight:750; color:var(--ls-ink); margin:4px 0 8px; letter-spacing:-.01em;}

.ls-kpi{background:#fff; border:1px solid var(--ls-line); border-radius:14px; padding:12px 14px;
  box-shadow:0 1px 2px rgba(16,24,40,.04); height:100%; margin-bottom:2px;}
.ls-kpi.alarm{border-color:#fecaca; background:linear-gradient(180deg,#fff,#fff7f7);}
.ls-kpi-label{font-size:.75rem; color:var(--ls-muted); font-weight:600; letter-spacing:.01em;}
.ls-kpi-value{font-size:1.42rem; font-weight:800; color:var(--ls-ink); line-height:1.3; margin-top:2px;}
.ls-kpi-value.small{font-size:1.12rem;}
.ls-kpi-value.hot{color:var(--ls-red);}
.ls-kpi-value.on{color:var(--ls-green);}
.ls-kpi-value.off{color:var(--ls-muted);}
.ls-kpi-sub{font-size:.73rem; color:var(--ls-muted); margin-top:1px;}

.ls-badge{display:inline-block; padding:2px 10px; border-radius:999px; font-size:.75rem;
  font-weight:700; border:1px solid transparent; white-space:nowrap; line-height:1.6;}
.ls-badge.red{background:#fef2f2; color:#b91c1c; border-color:#fecaca;}
.ls-badge.amber{background:#fffbeb; color:#b45309; border-color:#fde68a;}
.ls-badge.green{background:#f0fdf4; color:#15803d; border-color:#bbf7d0;}
.ls-badge.gray{background:#f3f4f6; color:#4b5563; border-color:#e5e7eb;}
.ls-badge.blue{background:#eff6ff; color:#1d4ed8; border-color:#bfdbfe;}

.ls-prod{border:1px solid var(--ls-line); border-left:4px solid #cbd5e1; border-radius:14px;
  padding:13px 16px; background:#fff; box-shadow:0 1px 2px rgba(16,24,40,.04); margin-bottom:4px;}
.ls-prod.hit{border-left-color:var(--ls-red); background:linear-gradient(180deg,#fff,#fff8f8);}
.ls-prod.warn{border-left-color:#f59e0b;}
.ls-prod.ok{border-left-color:#22c55e;}
.ls-prod.off{border-left-color:#d1d5db; background:#fbfbfc;}
.ls-prod-head{display:flex; justify-content:space-between; align-items:flex-start; gap:10px; flex-wrap:wrap;}
.ls-prod-name{font-size:1.0rem; font-weight:750; color:var(--ls-ink);}
.ls-prod-sub{font-size:.76rem; color:var(--ls-muted); margin-top:2px;}
.ls-metrics{display:flex; gap:22px; flex-wrap:wrap; margin-top:10px;}
.ls-metrics>div{font-size:.73rem; color:var(--ls-muted); line-height:1.45;}
.ls-metrics b{display:block; font-size:.98rem; font-weight:750; color:var(--ls-ink);}
.ls-metrics b.hot{color:var(--ls-red);}
.ls-foot{font-size:.73rem; color:var(--ls-muted); margin:6px 0 2px; line-height:1.55; display:block;}

.stTabs [data-baseweb="tab-list"]{gap:2px; border-bottom:1px solid var(--ls-line);}
.stTabs [data-baseweb="tab"]{padding:8px 14px; border-radius:10px 10px 0 0; font-weight:650;}
.stTabs [aria-selected="true"]{background:var(--ls-soft);}
[data-testid="stDataFrame"]{border:1px solid var(--ls-line); border-radius:12px; overflow:hidden;}
div[data-testid="stExpander"]{border:1px solid var(--ls-line); border-radius:12px; background:#fff;}
.stButton>button{border-radius:10px; font-weight:600;}
div[data-testid="stMetric"]{background:#fff; border:1px solid var(--ls-line); border-radius:12px; padding:8px 12px;}
</style>
"""

# 라이트 카드 스타일(짧은 사이드바·KPI 카드·배지·상품 카드)
st.markdown(CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------- 작은 도구
def won(value) -> str:
    try:
        return f"{int(value):,}원"
    except (TypeError, ValueError):
        return "-"


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def flash(message: str, kind: str = "success") -> None:
    st.session_state.setdefault("flash", []).append((kind, message))


def show_flash() -> None:
    for kind, message in st.session_state.get("flash", []):
        getattr(st, kind, st.info)(message)
    st.session_state["flash"] = []


def when_text(value, fallback: str = "-") -> str:
    """'2026-11-29T17:42:11+09:00' → '11-29 17:42'"""
    text = str(value or "").replace("T", " ")
    if len(text) >= 16:
        return text[5:16]
    return text or fallback


def badge(label: str, kind: str = "gray") -> str:
    return f'<span class="ls-badge {kind}">{esc(label)}</span>'


def kpi_card(label: str, value: str, sub: str = "", tone: str = "", small: bool = False) -> str:
    value_class = "ls-kpi-value" + (" small" if small else "") + (f" {tone}" if tone else "")
    sub_html = f'<div class="ls-kpi-sub">{esc(sub)}</div>' if sub else ""
    return (
        f'<div class="ls-kpi{" alarm" if tone == "hot" else ""}">'
        f'<div class="ls-kpi-label">{esc(label)}</div>'
        f'<div class="{value_class}">{esc(value)}</div>'
        f"{sub_html}</div>"
    )


def product_card(
    name: str,
    sub_html: str,
    badge_html: str,
    tone: str,
    metrics: list[tuple[str, str, bool]],
) -> str:
    metric_html = "".join(
        f'<div>{esc(label)}<b class="{"hot" if hot else ""}">{esc(value)}</b></div>'
        for label, value, hot in metrics
    )
    return (
        f'<div class="ls-prod {tone}">'
        f'<div class="ls-prod-head"><div><div class="ls-prod-name">{esc(name)}</div>'
        f'<div class="ls-prod-sub">{esc(sub_html)}</div></div>{badge_html}</div>'
        f'<div class="ls-metrics">{metric_html}</div></div>'
    )


def result_badge(product: dict, result: dict | None) -> tuple[str, str, str]:
    """(배지 HTML, 카드 색조, 상태 이름)"""
    if not result:
        return badge("아직 점검 전", "gray"), "off", "none"
    hits = len(result.get("hits") or [])
    status = str(result.get("status") or "")
    if hits:
        return badge(f"🚨 특가 포착 {hits}건", "red"), "hit", "hit"
    if status == "정상":
        return badge("✅ 정상", "green"), "ok", "ok"
    if status in ("오류", "일부 오류"):
        return badge("⚠️ 확인 필요", "amber"), "warn", "error"
    return badge(status or "—", "amber"), "warn", "error"


def next_check_summary(products: list[dict], auto_on: bool) -> str:
    if not auto_on:
        return "자동 감시 OFF"
    times = []
    for product in products:
        if not product.get("enabled", True):
            continue
        when = monitor.next_check_time(product)
        if when:
            times.append(when)
    if not times:
        return "자동 감시 대기 중 (주기 없음)"
    soonest = min(times)
    if soonest <= storage.now_kst():
        return "곧 점검합니다"
    return soonest.strftime("%m-%d %H:%M") + " 예정"


# ---------------------------------------------------------------- 자동 점검기
@st.cache_resource
def get_scheduler() -> scheduler.Scheduler:
    runner = scheduler.Scheduler(tick_seconds=20, first_delay_seconds=10)
    runner.start()
    return runner


if os.environ.get("LIVESELEK_DISABLE_SCHEDULER") == "1":
    runner = None
else:
    runner = get_scheduler()


# ---------------------------------------------------------------- 설정 초기값
def init_setting_state(settings: dict) -> None:
    naver = settings["naver"]
    alerts = settings["alerts"]
    telegram = alerts["telegram"]
    email = alerts["email"]
    browser = settings["browser"]
    products_cfg = settings.get("products") or {}
    host = str(email.get("smtp_host") or "")
    if "naver.com" in host:
        preset = "네이버 메일"
    elif "gmail.com" in host:
        preset = "Gmail"
    else:
        preset = "직접 입력" if host not in ("", "smtp.naver.com", "smtp.gmail.com") else "네이버 메일"
    defaults = {
        "em_preset": preset,
        "naver_mode": naver["mode"],
        "naver_id": naver["client_id"],
        "naver_secret": naver["client_secret"],
        "naver_display": int(naver.get("display") or 30),
        "cp_enabled": bool(settings["coupang"].get("enabled", True)),
        "cp_max": int(settings["coupang"].get("max_items") or 20),
        "br_headless": not bool(browser.get("headless", False)),
        "br_real_chrome": bool(browser.get("real_chrome", True)),
        "br_warmup": bool(browser.get("warmup", True)),
        "br_timeout": int(float(browser.get("timeout_seconds", 45))),
        "tg_enabled": bool(telegram.get("enabled")),
        "tg_token": telegram.get("bot_token", ""),
        "tg_chat": telegram.get("chat_id", ""),
        "em_enabled": bool(email.get("enabled")),
        "em_host": email.get("smtp_host", "smtp.naver.com"),
        "em_port": int(email.get("smtp_port") or 587),
        "em_ssl": bool(email.get("use_ssl")),
        "em_user": email.get("username", ""),
        "em_pass": email.get("password", ""),
        "em_to": email.get("to", ""),
        "cooldown": int(alerts.get("cooldown_hours") or 12),
        "auto_on": bool(settings["schedule"].get("auto_enabled", True)),
        "pr_interval": INTERVAL_LABELS.get(int(products_cfg.get("default_interval_minutes") or 60), "1시간마다"),
        "pr_min_on": bool(products_cfg.get("default_min_price_enabled", True)),
        "pr_min_ratio": int(products_cfg.get("default_min_price_ratio") or 40),
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def collect_settings_from_widgets(base: dict) -> dict:
    settings = storage.merge_settings(storage.DEFAULT_SETTINGS, base)
    settings["naver"].update(
        {
            "mode": st.session_state["naver_mode"],
            "client_id": st.session_state["naver_id"].strip(),
            "client_secret": st.session_state["naver_secret"].strip(),
            "display": int(st.session_state["naver_display"]),
        }
    )
    settings["coupang"].update(
        {"enabled": st.session_state["cp_enabled"], "max_items": int(st.session_state["cp_max"])}
    )
    settings["browser"].update(
        {
            "headless": not bool(st.session_state["br_headless"]),
            "real_chrome": bool(st.session_state["br_real_chrome"]),
            "warmup": bool(st.session_state["br_warmup"]),
            "timeout_seconds": int(st.session_state["br_timeout"]),
        }
    )
    settings["browser"].pop("headless_migrated", None)  # '창 보이기로 바꿨다' 안내는 한 번만
    settings["alerts"]["telegram"].update(
        {
            "enabled": bool(st.session_state["tg_enabled"]),
            "bot_token": st.session_state["tg_token"].strip(),
            "chat_id": st.session_state["tg_chat"].strip(),
        }
    )
    settings["alerts"]["email"].update(
        {
            "enabled": bool(st.session_state["em_enabled"]),
            "smtp_host": st.session_state["em_host"].strip(),
            "smtp_port": int(st.session_state["em_port"]),
            "use_ssl": bool(st.session_state["em_ssl"]),
            "username": st.session_state["em_user"].strip(),
            "password": st.session_state["em_pass"],
            "to": st.session_state["em_to"].strip(),
        }
    )
    settings["alerts"]["cooldown_hours"] = int(st.session_state["cooldown"])
    settings["schedule"]["auto_enabled"] = bool(st.session_state["auto_on"])
    settings["products"] = {
        "default_interval_minutes": INTERVAL_OPTIONS[st.session_state["pr_interval"]],
        "default_min_price_enabled": bool(st.session_state["pr_min_on"]),
        "default_min_price_ratio": int(st.session_state["pr_min_ratio"]),
    }
    return settings


def apply_email_preset() -> None:
    preset = st.session_state.get("em_preset")
    if preset == "네이버 메일":
        st.session_state["em_host"] = "smtp.naver.com"
        st.session_state["em_port"] = 587
        st.session_state["em_ssl"] = False
    elif preset == "Gmail":
        st.session_state["em_host"] = "smtp.gmail.com"
        st.session_state["em_port"] = 587
        st.session_state["em_ssl"] = False


settings = storage.load_settings()
init_setting_state(settings)

# 등록을 마친 뒤에 칸을 비우는 일은 위젯을 만들기 전에 해야 안전하다.
if st.session_state.pop("_quick_reset", False):
    for key, value in QUICK_DEFAULTS.items():
        st.session_state[key] = value
for key, value in QUICK_DEFAULTS.items():
    st.session_state.setdefault(key, value)


# ---------------------------------------------------------------- 공용 데이터
products = storage.load_products()
latest = storage.load_latest()
auto_enabled = bool(settings["schedule"].get("auto_enabled", True))
enabled_count = len([p for p in products if p["enabled"]])
hits_total = sum(len((result or {}).get("hits", [])) for result in latest.values())
products_with_hits = len([1 for result in latest.values() if (result or {}).get("hits")])
checked_stamps = [
    str(result.get("checked_at") or "") for result in latest.values() if result.get("checked_at")
]
last_checked_text = when_text(max(checked_stamps)) if checked_stamps else "—"


def on_product_toggle(product_id: str, key: str) -> None:
    product = storage.find_product(product_id)
    if not product:
        return
    product["enabled"] = bool(st.session_state.get(key, True))
    storage.upsert_product(product)
    flash(f"'{product['name']}' 감시를 {'켰습니다' if product['enabled'] else '껐습니다'}.")


# ---------------------------------------------------------------- 로그인 창·업데이트(공용 동작)
LOGIN_BUTTON_LABEL = "🌐 네이버·쿠팡 로그인 창 열기"
LOGIN_BUTTON_HELP = (
    "보이는 크롬 창이 열립니다. 네이버·쿠팡에 로그인한 뒤 창을 닫으면 다음 점검부터 로그인 상태로 읽습니다."
)
UPDATE_BUTTON_LABEL = "🔄 업데이트 받기"
UPDATE_BUTTON_HELP = (
    "새 버전이 있으면 프로그램 코드를 받아 바꿔 줍니다. 상품·설정·이력(data 폴더)은 그대로 남습니다."
)


def open_login_window_action() -> None:
    """네이버·쿠팡 로그인 창을 연다. 왼쪽 사이드바와 [⚙️ 설정] 탭이 같은 동작을 쓴다."""
    with st.spinner("로그인 창을 여는 중입니다…"):
        outcome = login_window.open_login_window()
    if outcome.get("ok"):
        flash(login_window.LOGIN_GUIDE)
    else:
        flash(outcome.get("message") or "로그인 창을 열지 못했습니다.", "error")
    st.rerun()


def run_update_action() -> None:
    """GitHub main 의 최신 코드를 받아 적용한다. 사이드바·설정 탭이 같은 동작을 쓴다."""
    outcome, problem = None, None
    with st.spinner("최신 버전을 확인하고 있습니다…"):
        try:
            outcome = updater.update_now()
        except updater.UpdaterError as exc:
            problem = str(exc)
        except Exception as exc:  # 뜻밖의 오류로 화면이 죽지 않게
            problem = f"예상하지 못한 문제가 생겼습니다({exc})."
    if problem:
        flash(f"업데이트하지 못했습니다: {problem}", "error")
    elif outcome.get("up_to_date"):
        flash(f"이미 최신 버전입니다({updater.short_sha(outcome.get('remote'))}).")
    else:
        changed = len(outcome.get("applied", []))
        flash(
            f"업데이트 완료! ({updater.short_sha(outcome.get('remote'))} · {changed}개 파일) "
            "창을 닫고 `2_프로그램실행.bat`을 다시 열어 주세요."
        )
    st.rerun()


# ---------------------------------------------------------------- 사이드바(짧게)
with st.sidebar:
    st.markdown('<div class="ls-brand">🛍️ 리브셀렉 최저가 감시</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="ls-brand-sub">내 공구가보다 싼 상품을 찾아<br>화면에 보여 주고 알려 드립니다.</div>',
        unsafe_allow_html=True,
    )

    dot = "on" if auto_enabled else "off"
    status_html = (
        f'<div class="ls-side-status"><span class="ls-dot {dot}"></span>자동 감시 '
        f'<b>{"ON" if auto_enabled else "OFF"}</b><br>'
        f'<span class="ls-muted">{esc(next_check_summary(products, auto_enabled))}</span><br>'
        f'<span class="ls-muted">감시 중 {enabled_count}개 · 최근 점검 {esc(last_checked_text)}</span></div>'
    )
    st.markdown(status_html, unsafe_allow_html=True)

    if st.button(
        LOGIN_BUTTON_LABEL,
        use_container_width=True,
        key="open_login_window",
        help=LOGIN_BUTTON_HELP,
    ):
        open_login_window_action()

    st.divider()
    version_info = updater.local_version() or {}
    st.caption(f"지금 버전: {updater.short_sha(version_info.get('sha')) if version_info else '아직 기록 없음'}")
    if st.button(
        UPDATE_BUTTON_LABEL,
        use_container_width=True,
        key="run_update",
        help=UPDATE_BUTTON_HELP,
    ):
        run_update_action()

    st.caption("사용설명서: 프로그램 폴더의 **사용설명서.txt**")


# ---------------------------------------------------------------- 머리말
show_flash()

st.markdown('<div class="ls-page-title">리브셀렉 공구 최저가 감시</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="ls-page-sub">공구가보다 싼 상품이 나오면 🚨 로 표시하고 텔레그램·메일로 알려 드립니다. '
    "가격은 배송비까지 더한 실구매가로 비교합니다.</div>",
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------- KPI 카드
k1, k2, k3, k4 = st.columns(4)
with k1:
    st.markdown(
        kpi_card("등록 상품", f"{len(products)}개", f"감시 켜짐 {enabled_count}개 · 꺼짐 {len(products) - enabled_count}개"),
        unsafe_allow_html=True,
    )
with k2:
    st.markdown(
        kpi_card(
            "최저가 포착",
            f"{hits_total}건",
            f"특가 상품 {products_with_hits}개" if hits_total else "아직 특가 없음",
            tone="hot" if hits_total else "",
        ),
        unsafe_allow_html=True,
    )
with k3:
    st.markdown(
        kpi_card(
            "마지막 점검",
            last_checked_text,
            f"{len(checked_stamps)}개 상품 기록" if checked_stamps else "아직 점검 전",
            small=True,
        ),
        unsafe_allow_html=True,
    )
with k4:
    st.markdown(
        kpi_card(
            "자동 감시",
            "ON" if auto_enabled else "OFF",
            next_check_summary(products, auto_enabled),
            tone="on" if auto_enabled else "off",
        ),
        unsafe_allow_html=True,
    )

# ---------------------------------------------------------------- 바로 쓰는 버튼
act_left, act_right = st.columns([1.05, 2])
with act_left:
    if st.button("🔍 지금 바로 전체 점검", type="primary", use_container_width=True, key="check_all"):
        if not [p for p in products if p["enabled"]]:
            flash("감시 중인 상품이 없습니다. 아래 [➕ 새 공구 상품 등록]에서 먼저 등록해 주세요.", "warning")
            st.rerun()
        else:
            outcome = None
            with st.status("점검 중입니다…", expanded=True) as status:
                st.write("네이버와 쿠팡에서 가격을 읽고 있습니다. 상품 수에 따라 1~3분 걸립니다.")
                try:
                    outcome = monitor.run_check(settings=storage.load_settings())
                except Exception as exc:  # 화면이 죽지 않게
                    status.update(label="점검 중 오류", state="error")
                    st.error(f"점검 중 문제가 생겼습니다: {exc}")
                    outcome = None
                if outcome is not None and outcome.get("busy"):
                    status.update(label="이미 점검 중", state="error")
                    st.warning(outcome.get("message", "이미 점검 중입니다."))
                elif outcome is not None:
                    status.update(label="점검 완료", state="complete")
                    for result in outcome.get("results", []):
                        note = result.get("alert", {}).get("message", "")
                        if note:
                            st.write(f"· {result.get('product_name', '')} — {note}")
                    flash(outcome.get("message", "점검을 마쳤습니다."))
            if outcome is not None and not outcome.get("busy"):
                st.rerun()
with act_right:
    st.caption(
        "자동 감시를 켜 두면 상품마다 정한 주기(기본값은 [⚙️ 설정] 탭)에 맞춰 알아서 점검합니다. "
        "상품을 더 넣으려면 아래 [➕ 새 공구 상품 등록]을 펼쳐 주세요."
    )

with st.expander("➕ 새 공구 상품 등록", expanded=not products):
    with st.form("quick_add_form"):
        q1, q2, q3, q4, q5 = st.columns([2.1, 1.15, 1.3, 1.75, 0.8])
        with q1:
            st.text_input("상품 이름", key="q_name", placeholder="예: 샤오미 무선 핸디 청소기")
        with q2:
            st.number_input("우리 공구가(원)", min_value=0, step=1000, key="q_price")
        with q3:
            st.selectbox(
                "비교 기준",
                options=[filters.COMPARE_LE, filters.COMPARE_LT],
                format_func=lambda v: filters.COMPARE_OPTIONS[v],
                key="q_compare",
                help="배송비까지 더한 실구매가로 비교합니다. '이하'는 같을 때도, '미만'은 더 쌀 때만 알립니다.",
            )
        with q4:
            st.selectbox(
                "배송 조건 필터",
                options=[filters.SHIPPING_ALL, filters.SHIPPING_FREE],
                format_func=lambda v: filters.SHIPPING_OPTIONS[v],
                key="q_shipping",
                help="'무료배송·로켓배송만'은 배송비가 드는 상품과 배송비를 확인하지 못한 상품을 뺍니다.",
            )
        with q5:
            st.markdown("<div style='height:1.72rem'></div>", unsafe_allow_html=True)
            submitted = st.form_submit_button("등록", type="primary", use_container_width=True)
    st.caption(
        "제외 키워드·최소 정상가·감시 주기는 [⚙️ 설정] 탭의 기본값으로 들어갑니다. "
        "등록한 뒤 [📦 감시 상품] 탭에서 상품마다 바꿀 수 있어요."
    )
    if submitted:
        name = st.session_state["q_name"].strip()
        price = int(st.session_state["q_price"])
        if not name:
            st.error("상품 이름을 적어 주세요.")
        elif price <= 0:
            st.error("우리 공구가를 1원 이상으로 적어 주세요.")
        else:
            defaults = storage.load_settings().get("products") or {}
            product = {
                "id": uuid.uuid4().hex[:10],
                "name": name,
                "keyword": name,
                "our_price": price,
                "compare_mode": st.session_state["q_compare"],
                "shipping_filter": st.session_state["q_shipping"],
                "match_keyword": True,
                "exclude_keywords": "",
                "min_price_enabled": bool(defaults.get("default_min_price_enabled", True)),
                "min_price_ratio": int(defaults.get("default_min_price_ratio") or 40),
                "interval_minutes": int(defaults.get("default_interval_minutes") or 60),
                "enabled": True,
                "memo": "",
                "created_at": storage.iso(),
            }
            storage.upsert_product(product)
            st.session_state["_quick_reset"] = True
            flash(f"'{product['name']}' 상품을 등록했습니다. [🔍 지금 바로 전체 점검]을 눌러 확인해 보세요.")
            st.rerun()


# ---------------------------------------------------------------- 점검 결과
def source_foot(result: dict) -> str:
    parts = []
    for label, key in (("네이버", "naver"), ("쿠팡", "coupang")):
        src = (result.get("sources") or {}).get(key) or {}
        state = src.get("status")
        if state == "ok":
            extra = f" ({src['method']})" if src.get("method") else ""
            parts.append(f"{label} {src.get('count', 0)}건{extra}")
        elif state == "error":
            parts.append(f"{label} 오류: {src.get('message', '')}")
        elif state == "skipped":
            parts.append(f"{label} 꺼짐")
    stats = result.get("stats") or {}
    if stats:
        dropped = [f"제외 {stats.get('excluded', 0)}"] if stats.get("excluded") else []
        if stats.get("keyword_mismatch"):
            dropped.append(f"제외(검색어 불일치) {stats['keyword_mismatch']}")
        if stats.get("cheap"):
            dropped.append(f"최소가 미달 {stats['cheap']}")
        if stats.get("shipping"):
            dropped.append(f"배송 조건 미달 {stats['shipping']}")
        tail = f" ({', '.join(dropped)})" if dropped else ""
        parts.append(f"모은 {stats.get('total', 0)}건 → 남은 {stats.get('kept', 0)}건{tail}")
        if stats.get("keyword_mismatch") and not stats.get("kept"):
            parts.append("검색어 일치 필터로 모두 제외 — [검색 키워드]를 줄이거나 체크를 꺼 보세요")
    alert = (result.get("alert") or {}).get("message")
    if alert:
        parts.append(f"알림: {alert}")
    return " · ".join(parts)


def item_rows(items: list[dict], product: dict) -> list[dict]:
    rows = []
    for item in items:
        view = filters.describe(item)
        below = item.get("below")
        if below is None:
            below = filters.is_hit(int(view.get("total_price") or 0), int(product.get("our_price") or 0), filters.compare_mode(product))
        rows.append(
            {
                "판정": "🚨 특가" if below else "—",
                "실구매가": won(view.get("total_price")),
                "상품가": won(view.get("price")),
                "배송비": view.get("shipping_text") or shipping.fee_text(view.get("shipping_fee")),
                "배송유형": view.get("shipping_type") or shipping.UNKNOWN_TYPE,
                "판매처": item.get("mall") or "-",
                "상품명": item.get("title") or "",
                "바로가기": item.get("link") or "",
            }
        )
    return rows


ITEM_COLUMNS = {
    "판정": st.column_config.TextColumn("판정", width="small"),
    "실구매가": st.column_config.TextColumn("실구매가", width="small"),
    "상품가": st.column_config.TextColumn("상품가", width="small"),
    "배송비": st.column_config.TextColumn("배송비", width="small"),
    "배송유형": st.column_config.TextColumn("배송유형", width="small"),
    "판매처": st.column_config.TextColumn("판매처", width="small"),
    "상품명": st.column_config.TextColumn("상품명", width="large"),
    "바로가기": st.column_config.LinkColumn("바로가기", display_text="열기", width="small"),
}


def render_result_card(product: dict, result: dict | None) -> None:
    badge_html, tone, state = result_badge(product, result)
    sub = (
        f"공구가 {won(product['our_price'])} · {filters.compare_label(product)} · {filters.shipping_label(product)}"
    )
    if result:
        metrics = [
            ("최저 실구매가", won(result.get("lowest_price")) if result.get("lowest_price") else "-", state == "hit"),
            ("최저가 판매처", result.get("lowest_mall") or "-", False),
            ("발견 시각", when_text(result.get("checked_at")), False),
            ("공구가", won(product["our_price"]), False),
        ]
    else:
        metrics = [("공구가", won(product["our_price"]), False), ("최저 실구매가", "-", False)]
    st.markdown(product_card(product["name"], sub, badge_html, tone, metrics), unsafe_allow_html=True)

    if not result:
        st.caption("아직 점검한 적이 없습니다. 위의 [🔍 지금 바로 전체 점검]을 눌러 주세요.")
        return

    hits = result.get("hits") or []
    if hits:
        st.markdown(
            f'<div class="ls-foot" style="margin-top:8px"><b style="color:#b91c1c">🚨 {esc(filters.hit_label(product))} '
            f"{len(hits)}건</b> — 실구매가가 공구가 {esc(won(product['our_price']))}보다 낮습니다.</div>",
            unsafe_allow_html=True,
        )
        st.dataframe(
            item_rows(hits[:20], product),
            hide_index=True,
            use_container_width=True,
            column_config=ITEM_COLUMNS,
        )

    items = result.get("items") or []
    if items:
        label = f"📋 전체 비교 표 {len(items)}건"
        with st.expander(label, expanded=False):
            st.dataframe(
                item_rows(items, product),
                hide_index=True,
                use_container_width=True,
                height=min(38 * len(items) + 40, 420),
                column_config=ITEM_COLUMNS,
            )

    foot = source_foot(result)
    if foot:
        st.markdown(f'<div class="ls-foot">{esc(foot)}</div>', unsafe_allow_html=True)
    st.write("")


tab_results, tab_products, tab_history, tab_settings, tab_help = st.tabs(
    ["📊 점검 결과", "📦 감시 상품", "📜 점검 이력", "⚙️ 설정", "📖 도움말"]
)

with tab_results:
    @st.fragment(run_every=15)
    def live_results() -> None:
        mode = st.session_state.get("res_filter", RESULT_FILTERS[0])
        products_now = storage.load_products()
        latest_now = storage.load_latest()
        if not products_now:
            st.info("아직 등록된 상품이 없습니다. 위의 [➕ 새 공구 상품 등록]에서 첫 상품을 추가해 보세요.")
            return
        shown = 0
        for product in products_now:
            result = latest_now.get(product["id"])
            _, _, state = result_badge(product, result)
            if mode == "🚨 특가만" and state != "hit":
                continue
            if mode == "⚠️ 오류만" and state != "error":
                continue
            shown += 1
            render_result_card(product, result)
        if shown == 0:
            if mode == "🚨 특가만":
                st.info("지금은 공구가보다 싼 상품이 없습니다. 😌 조건에 맞는 상품이 나오면 여기에 표시됩니다.")
            elif mode == "⚠️ 오류만":
                st.info("오류로 끝난 점검이 없습니다. 모두 정상적으로 읽었습니다.")
            else:
                st.info("표시할 결과가 없습니다.")

    top_l, top_r = st.columns([1.7, 1])
    with top_l:
        st.radio(
            "보기",
            options=RESULT_FILTERS,
            horizontal=True,
            key="res_filter",
            label_visibility="collapsed",
        )
    with top_r:
        st.markdown(
            '<div style="text-align:right;font-size:.74rem;color:#6b7280;padding-top:.55rem">'
            "15초마다 자동으로 새로 고칩니다</div>",
            unsafe_allow_html=True,
        )
    live_results()


# ---------------------------------------------------------------- 감시 상품
def product_fields(prefix: str) -> dict:
    st.text_input("상품 이름", key=f"{prefix}_name", placeholder="예: 샤오미 무선 핸디 청소기")
    st.text_input(
        "검색 키워드",
        key=f"{prefix}_keyword",
        placeholder="비우면 상품 이름으로 검색합니다",
    )
    st.number_input("우리 공구가(원)", min_value=0, step=1000, key=f"{prefix}_price")
    st.selectbox(
        "비교 기준",
        options=[filters.COMPARE_LE, filters.COMPARE_LT],
        format_func=lambda v: filters.COMPARE_OPTIONS[v],
        key=f"{prefix}_compare",
        help="배송비까지 더한 실구매가로 비교합니다. '이하'는 같을 때도, '미만'은 더 쌀 때만 알립니다.",
    )
    st.selectbox(
        "배송 조건 필터",
        options=[filters.SHIPPING_ALL, filters.SHIPPING_FREE],
        format_func=lambda v: filters.SHIPPING_OPTIONS[v],
        key=f"{prefix}_shipping",
        help="'무료배송·로켓배송만'을 고르면 배송비가 드는 상품과 배송비를 확인하지 못한 상품은 뺍니다.",
    )
    st.checkbox(
        "상품명에 검색 키워드가 그대로 들어간 것만 보기",
        key=f"{prefix}_match",
        help=(
            "켜 두면 등록한 검색 키워드가 상품명에 띄어쓰기까지 그대로 들어간 상품만 남깁니다. "
            "예: 검색 키워드 '카이스 시티트럭' → '하하컴퍼니 카이스 시티트럭 4종 세트'는 남고 "
            "'꼬마버스 타요'·'시티트럭 시리즈'는 빠집니다. 검색 키워드 끝에 '4종·세트' 같은 "
            "수량·단위가 붙어 있으면 그것만 덜어 내고 봅니다. 검색 키워드를 비워 두면 "
            "상품명에서 핵심 단어를 뽑아 씁니다."
        ),
    )
    st.text_input(
        "제외 키워드 (쉼표로 구분)",
        key=f"{prefix}_exclude",
        placeholder="예: 사은품,리필,케이스,필터",
        help="상품명에 이 단어가 들어가면 후보에서 뺍니다.",
    )
    st.checkbox(
        "최소 정상가 필터 사용",
        key=f"{prefix}_min_on",
        help="공구가보다 너무 싼 소모품·미끼 상품을 걸러 냅니다.",
    )
    st.slider("공구가의 몇 % 미만은 제외", 10, 100, step=5, key=f"{prefix}_min_ratio")
    st.selectbox("감시 주기", options=list(INTERVAL_OPTIONS.keys()), key=f"{prefix}_interval")
    st.checkbox("감시 켜기", key=f"{prefix}_enabled")
    st.text_input("메모 (선택)", key=f"{prefix}_memo")

    return {
        "name": st.session_state[f"{prefix}_name"].strip(),
        "keyword": st.session_state[f"{prefix}_keyword"].strip(),
        "our_price": int(st.session_state[f"{prefix}_price"]),
        "compare_mode": st.session_state[f"{prefix}_compare"],
        "shipping_filter": st.session_state[f"{prefix}_shipping"],
        "match_keyword": bool(st.session_state[f"{prefix}_match"]),
        "exclude_keywords": st.session_state[f"{prefix}_exclude"].strip(),
        "min_price_enabled": bool(st.session_state[f"{prefix}_min_on"]),
        "min_price_ratio": int(st.session_state[f"{prefix}_min_ratio"]),
        "interval_minutes": INTERVAL_OPTIONS[st.session_state[f"{prefix}_interval"]],
        "enabled": bool(st.session_state[f"{prefix}_enabled"]),
        "memo": st.session_state[f"{prefix}_memo"].strip(),
    }


def seed_product_state(prefix: str, product: dict | None = None) -> None:
    values = {
        "name": product["name"] if product else "",
        "keyword": product["keyword"] if product else "",
        "price": product["our_price"] if product else 0,
        "compare": product.get("compare_mode", filters.COMPARE_LE) if product else filters.COMPARE_LE,
        "shipping": product.get("shipping_filter", filters.SHIPPING_ALL) if product else filters.SHIPPING_ALL,
        "match": bool(product.get("match_keyword", filters.MATCH_KEYWORD_DEFAULT)) if product else True,
        "exclude": product["exclude_keywords"] if product else "",
        "min_on": product["min_price_enabled"] if product else True,
        "min_ratio": product["min_price_ratio"] if product else 40,
        "interval": INTERVAL_LABELS.get(product["interval_minutes"], "1시간마다") if product else "1시간마다",
        "enabled": product["enabled"] if product else True,
        "memo": product["memo"] if product else "",
    }
    for key, value in values.items():
        st.session_state[f"{prefix}_{key}"] = value


def run_check_ui(product_ids: list[str] | None) -> None:
    with st.status("점검 중입니다…", expanded=True) as status:
        st.write("네이버와 쿠팡에서 가격을 읽고 있습니다. 상품 수에 따라 1~3분 걸립니다.")
        try:
            outcome = monitor.run_check(product_ids=product_ids, settings=storage.load_settings())
        except Exception as exc:  # 화면이 죽지 않게
            status.update(label="점검 중 오류", state="error")
            st.error(f"점검 중 문제가 생겼습니다: {exc}")
            return
        if outcome.get("busy"):
            status.update(label="이미 점검 중", state="error")
            st.warning(outcome.get("message", "이미 점검 중입니다."))
            return
        status.update(label="점검 완료", state="complete")
        for result in outcome.get("results", []):
            note = result.get("alert", {}).get("message", "")
            if note:
                st.write(f"· {result.get('product_name', '')} — {note}")
        flash(outcome.get("message", "점검을 마쳤습니다."))
    st.rerun()


with tab_products:
    if st.session_state.pop("_new_reset", False) or "new_seeded" not in st.session_state:
        seed_product_state("new")
        st.session_state["new_seeded"] = True

    head_l, head_r = st.columns([1, 1])
    with head_l:
        st.markdown('<div class="ls-section-title">감시 상품</div>', unsafe_allow_html=True)
    with head_r:
        st.caption(f"등록 {len(products)}개 · 감시 켜짐 {enabled_count}개")

    if not products:
        st.info("아직 등록된 상품이 없습니다. 위의 [➕ 새 공구 상품 등록]에서 바로 추가할 수 있어요.")

    for product in products:
        result = latest.get(product["id"], {})
        badge_html, _, _ = result_badge(product, result or None)
        if not product["enabled"]:
            badge_html = badge("⏸ 감시 꺼짐", "gray")
        interval_label = INTERVAL_LABELS.get(product["interval_minutes"], "수동")
        last = storage.last_checked(product["id"])
        last_text = last.strftime("%m-%d %H:%M") if last else "아직 없음"
        next_check = monitor.next_check_time(product)
        next_text = next_check.strftime("%m-%d %H:%M") if next_check and product["enabled"] else "—"
        sub = (
            f"공구가 {won(product['our_price'])} · {filters.compare_label(product)} · "
            f"{filters.shipping_label(product)} · 주기 {esc(interval_label)}"
            + ("" if product.get("match_keyword", True) else " · 검색어 일치 필터 끔")
        )
        st.markdown(
            product_card(
                product["name"],
                sub,
                badge_html,
                "off" if not product["enabled"] else ("hit" if result.get("hits") else "ok"),
                [
                    ("최저 실구매가", won(result.get("lowest_price")) if result.get("lowest_price") else "-", bool(result.get("hits"))),
                    ("최근 점검", last_text, False),
                    ("다음 점검", next_text, False),
                    ("최소 정상가", won(filters.min_price_floor(product)) if product["min_price_enabled"] else "끔", False),
                ],
            ),
            unsafe_allow_html=True,
        )
        en_key = f"en_{product['id']}_{1 if product['enabled'] else 0}"
        c1, c2, c3 = st.columns([1.6, 1, 1])
        with c1:
            st.toggle(
                "감시 켜기",
                value=product["enabled"],
                key=en_key,
                on_change=on_product_toggle,
                args=(product["id"], en_key),
            )
        with c2:
            if st.button("🔍 이 상품만 점검", key=f"check_{product['id']}", use_container_width=True):
                run_check_ui([product["id"]])
        with c3:
            if st.button("🗑 삭제", key=f"del_{product['id']}", use_container_width=True):
                st.session_state[f"confirm_del_{product['id']}"] = True

        if st.session_state.get(f"confirm_del_{product['id']}"):
            st.warning(f"'{product['name']}' 상품을 정말 지울까요? 점검 기록은 남습니다.")
            cc1, cc2 = st.columns([1, 1])
            if cc1.button("정말 삭제", key=f"confirm_yes_{product['id']}", type="primary"):
                storage.delete_product(product["id"])
                st.session_state.pop(f"confirm_del_{product['id']}", None)
                flash("상품을 삭제했습니다.")
                st.rerun()
            if cc2.button("취소", key=f"confirm_no_{product['id']}"):
                st.session_state.pop(f"confirm_del_{product['id']}", None)
                st.rerun()

        prefix = f"edit_{product['id']}"
        if f"{prefix}_name" not in st.session_state:
            seed_product_state(prefix, product)

        with st.expander("✏️ 조건 수정 (제외 키워드·최소 정상가·감시 주기)"):
            st.caption(
                f"검색어: {product['keyword']} · 제외: {product['exclude_keywords'] or '없음'}"
                + (f" · 메모: {product['memo']}" if product["memo"] else "")
            )
            with st.form(f"edit_form_{product['id']}"):
                product_fields(prefix)
                saved = st.form_submit_button("수정 저장", type="primary")

        if saved:
            new_name = st.session_state[f"{prefix}_name"].strip()
            if not new_name:
                st.error("상품 이름을 적어 주세요.")
            else:
                updated = dict(product)
                updated.update(
                    {
                        "name": new_name,
                        "keyword": st.session_state[f"{prefix}_keyword"].strip() or new_name,
                        "our_price": int(st.session_state[f"{prefix}_price"]),
                        "compare_mode": st.session_state[f"{prefix}_compare"],
                        "shipping_filter": st.session_state[f"{prefix}_shipping"],
                        "match_keyword": bool(st.session_state[f"{prefix}_match"]),
                        "exclude_keywords": st.session_state[f"{prefix}_exclude"].strip(),
                        "min_price_enabled": bool(st.session_state[f"{prefix}_min_on"]),
                        "min_price_ratio": int(st.session_state[f"{prefix}_min_ratio"]),
                        "interval_minutes": INTERVAL_OPTIONS[st.session_state[f"{prefix}_interval"]],
                        "enabled": bool(st.session_state[f"{prefix}_enabled"]),
                        "memo": st.session_state[f"{prefix}_memo"].strip(),
                    }
                )
                storage.upsert_product(updated)
                flash(f"'{updated['name']}' 상품을 수정했습니다.")
                st.rerun()
        st.write("")

    st.divider()
    with st.expander("➖ 상세 옵션까지 넣어 등록 (제외 키워드·최소 정상가·감시 주기)", expanded=False):
        product_fields("new")
        if st.button("상품 등록", type="primary", key="add_product"):
            data = {
                "name": st.session_state["new_name"].strip(),
                "keyword": st.session_state["new_keyword"].strip() or st.session_state["new_name"].strip(),
                "our_price": int(st.session_state["new_price"]),
            }
            if not data["name"]:
                st.error("상품 이름을 적어 주세요.")
            elif data["our_price"] <= 0:
                st.error("우리 공구가를 1원 이상으로 적어 주세요.")
            else:
                product = {
                    "id": uuid.uuid4().hex[:10],
                    "name": data["name"],
                    "keyword": data["keyword"],
                    "our_price": data["our_price"],
                    "compare_mode": st.session_state["new_compare"],
                    "shipping_filter": st.session_state["new_shipping"],
                    "match_keyword": bool(st.session_state["new_match"]),
                    "exclude_keywords": st.session_state["new_exclude"].strip(),
                    "min_price_enabled": bool(st.session_state["new_min_on"]),
                    "min_price_ratio": int(st.session_state["new_min_ratio"]),
                    "interval_minutes": INTERVAL_OPTIONS[st.session_state["new_interval"]],
                    "enabled": bool(st.session_state["new_enabled"]),
                    "memo": st.session_state["new_memo"].strip(),
                    "created_at": storage.iso(),
                }
                storage.upsert_product(product)
                st.session_state["_new_reset"] = True
                flash(f"'{product['name']}' 상품을 등록했습니다.")
                st.rerun()


# ---------------------------------------------------------------- 점검 이력
with tab_history:
    st.markdown('<div class="ls-section-title">점검 이력</div>', unsafe_allow_html=True)
    history = storage.load_history()
    if not history:
        st.info("아직 점검 기록이 없습니다. [🔍 지금 바로 전체 점검]을 한 번 눌러 보세요.")
    else:
        f1, f2, f3 = st.columns([1, 1.1, 1])
        with f1:
            period = st.selectbox("기간", options=PERIOD_FILTERS, key="hist_period")
        with f2:
            names = ["전체 상품"] + sorted({str(r.get("product") or "") for r in history if r.get("product")})
            picked_name = st.selectbox("상품", options=names, key="hist_product")
        with f3:
            statuses = ["전체 상태"] + sorted({str(r.get("status") or "") for r in history if r.get("status")})
            picked_status = st.selectbox("상태", options=statuses, key="hist_status")

        now = storage.now_kst()
        cutoffs = {
            "전체 기간": None,
            "오늘": now.replace(hour=0, minute=0, second=0, microsecond=0),
            "최근 7일": now - timedelta(days=7),
            "최근 30일": now - timedelta(days=30),
        }
        cutoff = cutoffs.get(period)
        filtered = []
        for record in history:
            when = storage.parse_iso(record.get("time"))
            if cutoff is not None and (when is None or when < cutoff):
                continue
            if picked_name != "전체 상품" and str(record.get("product") or "") != picked_name:
                continue
            if picked_status != "전체 상태" and str(record.get("status") or "") != picked_status:
                continue
            filtered.append(record)

        st.caption(f"조건에 맞는 기록 {len(filtered)}건 / 전체 {len(history)}건")
        rows = []
        for record in reversed(filtered[-500:]):
            rows.append(
                {
                    "점검 시각": when_text(record.get("time")),
                    "상품": record.get("product", ""),
                    "상태": record.get("status", ""),
                    "최저 실구매가": won(record.get("lowest_price")) if record.get("lowest_price") else "-",
                    "최저 상품가": won(record.get("lowest_product_price")) if record.get("lowest_product_price") else "-",
                    "배송비": shipping.fee_text(record.get("lowest_shipping_fee"))
                    if record.get("lowest_shipping_fee") not in ("", None)
                    else "-",
                    "배송유형": record.get("lowest_shipping_type", "") or "-",
                    "최저가 판매처": record.get("lowest_mall", ""),
                    "조건 충족": record.get("hits", 0),
                    "네이버": record.get("naver", ""),
                    "쿠팡": record.get("coupang", ""),
                    "알림": record.get("alert", ""),
                    "비고": record.get("note", ""),
                }
            )
        if rows:
            st.dataframe(
                rows,
                hide_index=True,
                use_container_width=True,
                height=min(38 * len(rows) + 40, 520),
                column_config={
                    "점검 시각": st.column_config.TextColumn("점검 시각", width="small"),
                    "상태": st.column_config.TextColumn("상태", width="small"),
                    "최저 실구매가": st.column_config.TextColumn("최저 실구매가", width="small"),
                    "최저 상품가": st.column_config.TextColumn("최저 상품가", width="small"),
                    "배송비": st.column_config.TextColumn("배송비", width="small"),
                    "배송유형": st.column_config.TextColumn("배송유형", width="small"),
                    "조건 충족": st.column_config.NumberColumn("조건 충족", width="small"),
                    "상품": st.column_config.TextColumn("상품", width="medium"),
                },
            )
        else:
            st.info("고른 조건에 맞는 기록이 없습니다.")

        c1, c2 = st.columns([1.4, 1])
        c1.download_button(
            "⬇ 이력 CSV 내려받기 (엑셀에서 열림)",
            data=storage.history_csv_text(filtered),
            file_name="liveselek_점검이력.csv",
            mime="text/csv",
            use_container_width=True,
        )
        if c2.button("이력 지우기", use_container_width=True, key="clear_history"):
            st.session_state["confirm_clear_history"] = True
        if st.session_state.get("confirm_clear_history"):
            st.warning("점검 이력을 모두 지울까요? 되돌릴 수 없습니다.")
            d1, d2 = st.columns(2)
            if d1.button("정말 지우기", type="primary", key="clear_history_yes"):
                storage.clear_history()
                st.session_state.pop("confirm_clear_history", None)
                flash("점검 이력을 지웠습니다.")
                st.rerun()
            if d2.button("취소", key="clear_history_no"):
                st.session_state.pop("confirm_clear_history", None)
                st.rerun()


# ---------------------------------------------------------------- 설정
with tab_settings:
    st.markdown('<div class="ls-section-title">설정</div>', unsafe_allow_html=True)
    st.caption("여기서 바꾼 값은 아래 [💾 설정 저장]을 눌러야 반영됩니다.")

    # 사이드바를 접어 두어도 찾을 수 있게 로그인 창·업데이트를 여기에도 둔다(왼쪽 사이드바와 같은 동작).
    quick1, quick2 = st.columns(2)
    with quick1:
        if st.button(
            LOGIN_BUTTON_LABEL,
            use_container_width=True,
            key="settings_open_login_window",
            help=LOGIN_BUTTON_HELP,
        ):
            open_login_window_action()
    with quick2:
        if st.button(
            UPDATE_BUTTON_LABEL,
            use_container_width=True,
            key="settings_run_update",
            help=UPDATE_BUTTON_HELP,
        ):
            run_update_action()
    settings_version = updater.local_version() or {}
    st.caption(
        "지금 버전: "
        + (updater.short_sha(settings_version.get("sha")) if settings_version else "아직 기록 없음")
        + " · 사이드바를 접어 두어도 여기서 로그인 창과 업데이트를 그대로 쓸 수 있습니다."
    )

    left, right = st.columns(2)

    with left:
        st.markdown('<div class="ls-sub">🕒 자동 감시</div>', unsafe_allow_html=True)
        st.toggle(
            "자동 감시 켜기",
            key="auto_on",
            help="이 프로그램(검은 창)이 켜져 있는 동안만 자동으로 점검합니다.",
        )
        st.selectbox(
            "새 상품 기본 감시 주기",
            options=list(INTERVAL_OPTIONS.keys()),
            key="pr_interval",
            help="새로 등록하는 상품의 기본 주기입니다. 상품마다 [📦 감시 상품] 탭에서 따로 바꿀 수 있습니다.",
        )
        st.checkbox("새 상품에 최소 정상가 필터 기본으로 켜기", key="pr_min_on")
        st.slider(
            "가짜 최저가 제외 — 공구가의 몇 % 미만은 뺄까요",
            10,
            100,
            step=5,
            key="pr_min_ratio",
            help="공구가의 이 비율보다 싼 상품은 미끼·소모품으로 보고 후보에서 뺍니다(새 상품 기본값).",
        )

        st.divider()
        st.markdown('<div class="ls-sub">🔐 브라우저·차단 회피</div>', unsafe_allow_html=True)
        st.checkbox(
            "브라우저 창 보이기 (네이버 차단 방지 권장)",
            key="br_headless",
            help=(
                "켜 두면 이 PC에 설치된 크롬이 실제 창으로 뜨고(자동화 표시 없이), 네이버가 "
                "'자동 접속 확인'을 띄웠을 때 45초 동안 창에서 한 번 눌러 통과할 수 있습니다. "
                "끄면 창을 숨겨(헤드리스) 돌립니다. "
                "네이버는 통합검색에서 바로 읽고, 그것이 막힐 때만 모바일 쇼핑으로 다시 시도합니다."
            ),
        )
        if bool((settings.get("browser") or {}).get("headless_migrated")):
            st.caption(
                "예전 설정에 저장돼 있던 '창 숨기기'를 '창 보이기'로 바꿔 두었습니다. "
                "네이버 쇼핑의 자동 접속 확인을 피하려면 이대로 두는 것을 권합니다."
            )
        st.checkbox(
            "설치된 크롬을 그대로 써서 접속 (권장)",
            key="br_real_chrome",
            help="이 PC의 크롬을 자동화 도구 없이(순수 CDP) 띄워 붙입니다. 자동화 흔적(Runtime.enable)을 남기지 않고, 검색은 홈에서 검색창에 입력해 Enter 를 누르는 방식입니다. 크롬·엣지가 없으면 저절로 내장 브라우저로 넘어갑니다.",
        )
        st.checkbox(
            "검색 전에 사이트 홈을 한 번 거치기 (권장)",
            key="br_warmup",
            help="네이버·쿠팡 검색은 홈에서 검색창에 입력하는 방식이라 항상 홈을 거칩니다. 이 설정은 그 밖의 페이지를 읽을 때 홈을 한 번 거쳐 쿠키를 받을지 정합니다.",
        )
        st.slider("페이지 기다리는 시간(초)", 15, 90, step=5, key="br_timeout")

    with right:
        st.markdown('<div class="ls-sub">🌐 조회 설정</div>', unsafe_allow_html=True)
        st.radio(
            "조회 방식",
            options=["auto", "api", "page"],
            format_func=lambda v: {"auto": "자동 (권장)", "api": "공식 API 키만", "page": "페이지 수집만"}[v],
            key="naver_mode",
            horizontal=True,
        )
        st.caption(
            "네이버 공식 쇼핑 검색 API 는 2026-07-31 부로 종료되었습니다. "
            "키를 비워 두면 자동으로 네이버 통합검색에서 읽습니다(쇼핑 검색 화면은 CAPTCHA가 떠서 쓰지 않습니다)."
        )
        n1, n2 = st.columns(2)
        with n1:
            st.text_input("Client ID (선택)", key="naver_id", placeholder="키가 없으면 비워 두세요")
        with n2:
            st.text_input("Client Secret (선택)", key="naver_secret", type="password")
        st.slider("한 번에 볼 상품 수", 10, 100, step=10, key="naver_display")
        c1, c2 = st.columns([1, 1])
        with c1:
            st.checkbox("쿠팡도 함께 조회", key="cp_enabled")
        with c2:
            st.slider("쿠팡 상품 수", 5, 40, step=5, key="cp_max")

        st.divider()
        st.markdown('<div class="ls-sub">🔔 알림</div>', unsafe_allow_html=True)
        st.toggle("텔레그램으로 받기", key="tg_enabled")
        t1, t2 = st.columns([1.4, 1])
        with t1:
            st.text_input("봇 토큰", key="tg_token", type="password", placeholder="123456:ABC-DEF...")
        with t2:
            st.text_input("대화 ID(chat_id)", key="tg_chat", placeholder="예: 123456789")

        st.toggle("이메일로 받기", key="em_enabled")
        e1, e2 = st.columns([1, 1])
        with e1:
            st.selectbox(
                "메일 서버",
                options=["네이버 메일", "Gmail", "직접 입력"],
                key="em_preset",
                on_change=apply_email_preset,
            )
        with e2:
            st.number_input("포트", min_value=1, max_value=65535, step=1, key="em_port")
        st.text_input("SMTP 주소", key="em_host")
        st.checkbox("SSL(465) 사용", key="em_ssl")
        st.text_input("보내는 메일 주소", key="em_user", placeholder="예: naver_id@naver.com")
        st.text_input("비밀번호 / 앱 비밀번호", key="em_pass", type="password")
        st.text_input("받는 메일 주소", key="em_to", placeholder="비우면 보내는 주소로")
        with st.expander("앱 비밀번호 받는 방법"):
            st.markdown(
                "**네이버 메일** — 네이버 메일 왼쪽 아래 [환경설정] → [POP3/IMAP 설정] → "
                "[IMAP/SMTP 설정]을 '사용함'으로 저장한 뒤, 2단계 인증을 켠 계정은 [앱 비밀번호]를 만들어 넣으세요.\n\n"
                "**Gmail** — Google 계정 → 보안 → 2단계 인증을 켠 뒤 [앱 비밀번호] 16자리를 만들어 넣으세요. "
                "(Gmail 일반 비밀번호는 막혀 있습니다.)"
            )
        st.slider("같은 가격 재알림 쉬는 시간(시간)", 1, 48, step=1, key="cooldown")

    st.divider()
    current = collect_settings_from_widgets(settings)
    b1, b2, b3 = st.columns([1, 1, 2])
    if b1.button("💾 설정 저장", type="primary", use_container_width=True, key="save_settings"):
        storage.save_settings(current)
        flash("설정을 저장했습니다.")
        st.rerun()
    if b2.button("🔔 테스트 알림", use_container_width=True, key="test_alert"):
        results = notifier.send_test(current)
        for res in results:
            if res["ok"]:
                flash(f"{res['channel']} 테스트 알림을 보냈습니다. ({res['detail']})")
            else:
                flash(f"{res['channel']} 실패: {res['detail']}", "error")
        st.rerun()
    with b3:
        st.caption("설정은 이 PC의 data 폴더에만 저장됩니다. 비밀번호는 화면에 그대로 남지 않습니다.")


# ---------------------------------------------------------------- 도움말
with tab_help:
    st.markdown('<div class="ls-section-title">빠른 사용법</div>', unsafe_allow_html=True)
    st.markdown(
        """
1. **상품 등록**: 맨 위 **[➕ 새 공구 상품 등록]** 을 펼쳐 상품 이름·우리 공구가만 넣고 [등록]을 누르면 끝입니다.
   · **비교 기준**: '공구가 이하(<=)'는 같을 때도, '공구가 미만(<)'은 더 쌀 때만 알립니다. (기본: 이하)
   · **배송 조건 필터**: '무료배송·로켓배송만'을 고르면 배송비가 드는 상품과 배송비를 확인하지 못한 상품은 뺍니다. (기본: 전체)
   · 제외 키워드·최소 정상가·감시 주기는 **[📦 감시 상품]** 탭에서 상품마다 바꿀 수 있습니다.
2. **점검**: 맨 위 **[🔍 지금 바로 전체 점검]** 을 누르면 등록한 상품을 한 번에 점검합니다.
   · 상품 하나만 볼 때는 [📦 감시 상품] 탭에서 [🔍 이 상품만 점검]을 누르세요.
3. **알림 설정**: **[⚙️ 설정]** 탭 오른쪽에서 텔레그램(봇 토큰·대화 ID) 또는 이메일 정보를 넣고 [💾 설정 저장] → [🔔 테스트 알림]으로 확인하세요.
4. **자동 감시**: [⚙️ 설정] 탭에서 '자동 감시 켜기'를 켜 두면 프로그램이 켜져 있는 동안 정해진 주기마다 알아서 점검합니다.
5. **결과 확인**: [📊 점검 결과] 탭에서 🚨 배지가 붙은 상품의 **실구매가(상품가+배송비)** 가 우리 공구가보다 낮습니다.
   표의 '상품가 / 배송비 / 실구매가 / 배송유형' 열을 보면 왜 그런지 바로 알 수 있습니다.
   배송비를 읽지 못한 상품은 '배송비 별도확인'으로 표시됩니다.
6. **이력**: [📜 점검 이력] 탭에서 기간·상품·상태로 걸러 보고, CSV로 내려받아 엑셀에서 볼 수 있습니다.
7. **로그인 창·업데이트**: 왼쪽 사이드바나 **[⚙️ 설정]** 탭 맨 위의 **[🌐 네이버·쿠팡 로그인 창 열기]**·**[🔄 업데이트 받기]** 로 실행합니다.
   사이드바를 접었을 때는 화면 왼쪽 위 **[>]** 를 누르면 다시 펼쳐집니다.
        """
    )
    st.info(
        "처음 설치·네이버 API·텔레그램·이메일 설정 방법은 프로그램 폴더의 **사용설명서.txt** 에 사진 없이도 따라 할 수 있게 단계별로 적어 두었습니다."
    )
    st.markdown("#### 데이터가 저장되는 곳")
    st.code(str(paths.data_dir()))
    st.caption("이 폴더를 통째로 복사해 두면 상품·설정·이력이 그대로 백업됩니다.")
