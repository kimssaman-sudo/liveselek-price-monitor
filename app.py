"""리브셀렉 공구 최저가 감시 — 화면(Streamlit).

실행: 2_프로그램실행.bat (내부적으로 streamlit run app.py)
"""

from __future__ import annotations

import os
import sys
import uuid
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
    page_icon="🔎",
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


def won(value) -> str:
    try:
        return f"{int(value):,}원"
    except (TypeError, ValueError):
        return "-"


def flash(message: str, kind: str = "success") -> None:
    st.session_state.setdefault("flash", []).append((kind, message))


def show_flash() -> None:
    for kind, message in st.session_state.get("flash", []):
        getattr(st, kind, st.info)(message)
    st.session_state["flash"] = []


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
        "br_headless": not bool(browser.get("headless", True)),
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


# ---------------------------------------------------------------- 사이드바
with st.sidebar:
    st.markdown("## 🔎 공구 최저가 감시")
    st.caption("리브셀렉 · 내 공구가보다 싼 상품을 찾아 알려 드립니다.")

    auto_on = st.toggle(
        "자동 감시 켜기",
        value=bool(settings["schedule"].get("auto_enabled", True)),
        help="이 프로그램(검은 창)이 켜져 있는 동안만 자동으로 점검합니다.",
    )
    if auto_on != bool(settings["schedule"].get("auto_enabled", True)):
        settings["schedule"]["auto_enabled"] = auto_on
        storage.save_settings(settings)

    st.divider()
    st.markdown("### 네이버 조회")
    st.caption(
        "네이버 공식 쇼핑 검색 API 는 2026-07-31 부로 종료되었습니다. "
        "키를 비워 두면 자동으로 쇼핑 검색 페이지에서 읽습니다."
    )
    st.radio(
        "조회 방식",
        options=["auto", "api", "page"],
        format_func=lambda v: {"auto": "자동 (권장)", "api": "공식 API 키만", "page": "페이지 수집만"}[v],
        key="naver_mode",
        horizontal=True,
    )
    st.text_input("Client ID (선택)", key="naver_id", placeholder="키가 없으면 비워 두세요")
    st.text_input("Client Secret (선택)", key="naver_secret", type="password")
    st.slider("한 번에 볼 상품 수", 10, 100, step=10, key="naver_display")

    st.divider()
    st.markdown("### 쿠팡 조회")
    st.checkbox("쿠팡도 함께 조회", key="cp_enabled")
    st.slider("쿠팡 상품 수", 5, 40, step=5, key="cp_max")
    st.checkbox(
        "브라우저 창 보이기 (막힐 때 켜 보세요)",
        key="br_headless",
        help="차단이 잦으면 켜 두면 실제 사람처럼 보여 성공률이 올라갑니다. 이 PC에 설치된 크롬을 자동화 표시 없이 띄웁니다(창이 잠깐 떠요).",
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

    st.divider()
    st.markdown("### 네이버·쿠팡 로그인")
    st.caption(
        "네이버 쇼핑이 로그인 화면으로 넘기거나 쿠팡이 막으면, 여기서 **한 번만** 로그인해 두세요. "
        "로그인 상태(쿠키)는 이 PC의 `data/browser_profile` 폴더에만 남고, 비밀번호는 저장하지 않습니다."
    )
    if st.button(
        "🌐 네이버·쿠팡 로그인 창 열기",
        use_container_width=True,
        key="open_login_window",
        help="보이는 크롬 창이 열립니다. 네이버·쿠팡에 로그인한 뒤 창을 닫으면 다음 점검부터 로그인 상태로 읽습니다.",
    ):
        with st.spinner("로그인 창을 여는 중입니다…"):
            outcome = login_window.open_login_window()
        if outcome.get("ok"):
            flash(login_window.LOGIN_GUIDE)
        else:
            flash(outcome.get("message") or "로그인 창을 열지 못했습니다.", "error")
        st.rerun()
    st.caption("창을 닫은 뒤부터 자동 점검이 이 로그인 상태를 씁니다(창이 열려 있는 동안은 한 회차를 건너뜁니다).")

    st.divider()
    st.markdown("### 알림")
    st.checkbox("텔레그램으로 받기", key="tg_enabled")
    st.text_input("봇 토큰", key="tg_token", type="password", placeholder="123456:ABC-DEF...")
    st.text_input("대화 ID(chat_id)", key="tg_chat", placeholder="예: 123456789")

    st.checkbox("이메일로 받기", key="em_enabled")
    st.selectbox(
        "메일 서버",
        options=["네이버 메일", "Gmail", "직접 입력"],
        key="em_preset",
        on_change=apply_email_preset,
    )
    st.text_input("SMTP 주소", key="em_host")
    st.number_input("포트", min_value=1, max_value=65535, step=1, key="em_port")
    st.checkbox("SSL(465) 사용", key="em_ssl")
    st.text_input("보내는 메일 주소", key="em_user", placeholder="예: naver_id@naver.com")
    st.text_input("비밀번호 / 앱 비밀번호", key="em_pass", type="password")
    st.text_input("받는 메일 주소", key="em_to", placeholder="비우면 보내는 주소로")
    st.slider("같은 가격 재알림 쉬는 시간(시간)", 1, 48, step=1, key="cooldown")

    current = collect_settings_from_widgets(settings)
    col_save, col_test = st.columns(2)
    if col_save.button("💾 설정 저장", type="primary", use_container_width=True):
        storage.save_settings(current)
        flash("설정을 저장했습니다.")
        st.rerun()
    if col_test.button("🔔 테스트 알림", use_container_width=True):
        results = notifier.send_test(current)
        for res in results:
            if res["ok"]:
                flash(f"{res['channel']} 테스트 알림을 보냈습니다. ({res['detail']})")
            else:
                flash(f"{res['channel']} 실패: {res['detail']}", "error")
        st.rerun()

    st.divider()
    st.caption("사용설명서: 프로그램 폴더의 **사용설명서.txt**")
    if runner is not None:
        st.caption(f"자동 점검기: {'작동 중' if runner.running else '멈춤'}")

    st.divider()
    st.markdown("### 프로그램 업데이트")
    st.caption(f"지금 버전: {updater.version_label()}")
    if st.button(
        "🔄 업데이트 받기",
        use_container_width=True,
        key="run_update",
        help="새 버전이 있으면 프로그램 코드를 받아 바꿔 줍니다. 상품·설정·이력(data 폴더)은 그대로 남습니다.",
    ):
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


# ---------------------------------------------------------------- 화면 머리
show_flash()
products = storage.load_products()
latest = storage.load_latest()

head_left, head_mid, head_right = st.columns([2, 1, 1])
with head_left:
    st.markdown("### 리브셀렉 공구 최저가 감시")
    st.caption("내 공구가보다 싼 상품이 나오면 화면에 빨갛게 표시하고, 텔레그램·메일로 알려 드립니다.")
with head_mid:
    st.metric("감시 상품", f"{len([p for p in products if p['enabled']])}개")
with head_right:
    hits_total = sum(len(result.get("hits", [])) for result in latest.values())
    st.metric("최근 조건 충족", f"{hits_total}건")

def render_items(result: dict, limit: int = 20) -> None:
    rows = []
    for item in result.get("items", [])[:limit]:
        view = filters.describe(item)
        rows.append(
            {
                "조건 충족": "🔴" if item.get("below") else "",
                "상품가": won(view.get("price")),
                "배송비": view.get("shipping_text") or shipping.fee_text(view.get("shipping_fee")),
                "실구매가": won(view.get("total_price")),
                "배송유형": view.get("shipping_type") or shipping.UNKNOWN_TYPE,
                "판매처": item.get("mall") or "-",
                "상품명": item.get("title") or "",
                "링크": item.get("link") or "",
            }
        )
    if rows:
        st.dataframe(
            rows,
            hide_index=True,
            use_container_width=True,
            column_config={
                "링크": st.column_config.LinkColumn("링크", display_text="열기"),
                "조건 충족": st.column_config.TextColumn("조건 충족", width="small"),
                "배송비": st.column_config.TextColumn("배송비", width="small"),
                "배송유형": st.column_config.TextColumn("배송유형", width="small"),
                "실구매가": st.column_config.TextColumn("실구매가", width="small"),
            },
        )


tabs = st.tabs(["📦 감시 상품", "🔍 점검 결과", "📊 점검 이력", "📖 도움말"])


# ---------------------------------------------------------------- 상품 폼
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
        results = outcome.get("results", [])
        for result in results:
            note = result.get("alert", {}).get("message", "")
            if note:
                st.write(f"· {result.get('product_name','')} — {note}")
        flash(outcome.get("message", "점검을 마쳤습니다."))
    st.rerun()


# ---------------------------------------------------------------- 탭 1: 상품
with tabs[0]:
    st.subheader("상품 등록")
    if "new_seeded" not in st.session_state:
        seed_product_state("new")
        st.session_state["new_seeded"] = True

    with st.expander("➕ 새 상품 추가", expanded=not products):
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
                    "exclude_keywords": st.session_state["new_exclude"].strip(),
                    "min_price_enabled": bool(st.session_state["new_min_on"]),
                    "min_price_ratio": int(st.session_state["new_min_ratio"]),
                    "interval_minutes": INTERVAL_OPTIONS[st.session_state["new_interval"]],
                    "enabled": bool(st.session_state["new_enabled"]),
                    "memo": st.session_state["new_memo"].strip(),
                    "created_at": storage.iso(),
                }
                storage.upsert_product(product)
                for key in list(st.session_state.keys()):
                    if key.startswith("new_"):
                        del st.session_state[key]
                flash(f"'{product['name']}' 상품을 등록했습니다.")
                st.rerun()

    st.subheader(f"등록된 상품 ({len(products)}개)")
    if not products:
        st.info("아직 등록된 상품이 없습니다. 위에서 첫 상품을 추가해 보세요.")

    for product in products:
        result = latest.get(product["id"], {})
        interval_label = INTERVAL_LABELS.get(product["interval_minutes"], "수동")
        last_checked = storage.last_checked(product["id"])
        last_text = last_checked.strftime("%m-%d %H:%M") if last_checked else "아직 없음"
        hits = len(result.get("hits", []))

        title = (
            f"{'🟢' if product['enabled'] else '⚪'} **{product['name']}** · "
            f"공구가 {won(product['our_price'])} · {interval_label} · 최근 점검 {last_text}"
            + (f" · 🔴 {filters.hit_label(product)} {hits}건" if hits else "")
        )
        with st.expander(title):
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("최저 실구매가", won(result.get("lowest_price")) if result.get("lowest_price") else "-")
            c2.metric("최저가 판매처", result.get("lowest_mall") or "-")
            c3.metric(filters.hit_label(product), f"{hits}건")
            c4.metric("최소 정상가", won(filters.min_price_floor(product)) if product["min_price_enabled"] else "끔")

            st.caption(
                f"비교: {filters.compare_label(product)} · 배송 조건: {filters.shipping_label(product)}"
            )
            st.caption(
                f"검색어: {product['keyword']} · 제외: {product['exclude_keywords'] or '없음'}"
                + (f" · 메모: {product['memo']}" if product["memo"] else "")
            )
            next_check = monitor.next_check_time(product)
            if next_check and product["enabled"]:
                st.caption(f"다음 자동 점검: {next_check.strftime('%m-%d %H:%M')}")

            prefix = f"edit_{product['id']}"
            if f"{prefix}_name" not in st.session_state:
                seed_product_state(prefix, product)

            with st.form(f"edit_form_{product['id']}"):
                st.markdown("**상품 수정**")
                product_fields(prefix)
                saved = st.form_submit_button("수정 저장")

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

            b1, b2 = st.columns([1, 1])
            if b1.button("🔍 이 상품만 지금 점검", key=f"check_{product['id']}"):
                run_check_ui([product["id"]])
            if b2.button("🗑 삭제", key=f"del_{product['id']}"):
                st.session_state[f"confirm_del_{product['id']}"] = True
            if st.session_state.get(f"confirm_del_{product['id']}"):
                st.warning(f"'{product['name']}' 상품을 정말 지울까요? 점검 기록은 남습니다.")
                cc1, cc2 = st.columns(2)
                if cc1.button("정말 삭제", key=f"confirm_yes_{product['id']}", type="primary"):
                    storage.delete_product(product["id"])
                    st.session_state.pop(f"confirm_del_{product['id']}", None)
                    flash("상품을 삭제했습니다.")
                    st.rerun()
                if cc2.button("취소", key=f"confirm_no_{product['id']}"):
                    st.session_state.pop(f"confirm_del_{product['id']}", None)
                    st.rerun()

            if result.get("items"):
                render_items(result)

# ---------------------------------------------------------------- 탭 2: 결과
with tabs[1]:
    st.subheader("점검 결과")
    left, right = st.columns([1, 2])
    with left:
        if st.button("🔄 지금 바로 전체 점검", type="primary", use_container_width=True):
            run_check_ui(None)
    with right:
        st.caption("자동 감시가 켜져 있으면 설정한 주기마다 알아서 점검합니다. 아래 화면은 15초마다 새로 고쳐집니다.")

    @st.fragment(run_every=15)
    def live_results() -> None:
        products_now = storage.load_products()
        latest_now = storage.load_latest()
        if not products_now:
            st.info("등록된 상품이 없습니다. '감시 상품' 탭에서 먼저 추가해 주세요.")
            return
        for product in products_now:
            result = latest_now.get(product["id"])
            st.markdown(f"#### {product['name']} <span style='font-size:0.8em;color:gray'>공구가 {won(product['our_price'])}</span>", unsafe_allow_html=True)
            if not result:
                st.caption("아직 점검한 적이 없습니다. '이 상품만 지금 점검'을 눌러 보세요.")
                continue
            st.caption(f"마지막 점검: {result.get('checked_at', '-').replace('T', ' ')[:16]} · 결과 {result.get('status','-')}")
            hits = result.get("hits", [])
            if hits:
                st.error(
                    f"🔴 {filters.hit_label(product)} {len(hits)}건 — 아래 실구매가(상품가+배송비)가 "
                    f"우리 공구가 {won(product['our_price'])}보다 낮습니다."
                )
                for hit in hits[:10]:
                    view = filters.describe(hit)
                    title = hit.get("title") or ""
                    link = hit.get("link") or ""
                    line = f"**실구매 {won(view['total_price'])}** · {hit.get('mall','')} — {title}"
                    if view["shipping_fee"] is None:
                        detail = f"상품 {won(view['price'])} + 배송비 별도확인"
                    elif view["shipping_fee"] == 0:
                        detail = f"상품 {won(view['price'])} + 배송비 무료"
                    else:
                        detail = f"상품 {won(view['price'])} + 배송비 {won(view['shipping_fee'])}"
                    line += f" ({detail} · {view['shipping_type']})"
                    if link:
                        st.markdown(f"🔴 :red[{line}] · [상품 열기]({link})")
                    else:
                        st.markdown(f"🔴 :red[{line}]")
                if len(hits) > 10:
                    st.caption(f"… 외 {len(hits) - 10}건은 아래 표에서 확인하세요.")

            stats = result.get("stats", {})
            st.caption(
                f"모은 상품 {stats.get('total', 0)}건 → 남은 {stats.get('kept', 0)}건 "
                f"(제외 키워드 {stats.get('excluded', 0)}건, 최소가 미달 {stats.get('cheap', 0)}건"
                + (f", 배송 조건 미달 {stats['shipping']}건" if stats.get("shipping") else "")
                + ")"
            )

            for label, key in (("네이버", "naver"), ("쿠팡", "coupang")):
                src = (result.get("sources") or {}).get(key, {})
                state = src.get("status")
                if state == "ok":
                    extra = f" · {src.get('message')}" if src.get("message") else ""
                    st.caption(f"{label}: {src.get('count', 0)}건 ({src.get('method', '')}){extra}")
                elif state == "error":
                    st.warning(f"{label} 조회 오류: {src.get('message', '')}")
                elif state == "skipped":
                    st.caption(f"{label}: 설정에서 꺼져 있음")

            alert = result.get("alert", {})
            if alert.get("message"):
                st.caption(f"알림: {alert['message']}")
            render_items(result)
            st.divider()

    live_results()


# ---------------------------------------------------------------- 탭 3: 이력
with tabs[2]:
    st.subheader("점검 이력")
    history = storage.load_history()
    if not history:
        st.info("아직 점검 기록이 없습니다.")
    else:
        rows = []
        for record in reversed(history[-500:]):
            rows.append(
                {
                    "점검 시각": str(record.get("time", "")).replace("T", " ")[:16],
                    "상품": record.get("product", ""),
                    "상태": record.get("status", ""),
                    "네이버": record.get("naver", ""),
                    "쿠팡": record.get("coupang", ""),
                    "최저 상품가": won(record.get("lowest_product_price")) if record.get("lowest_product_price") else "-",
                    "배송비": shipping.fee_text(record.get("lowest_shipping_fee"))
                    if record.get("lowest_shipping_fee") not in ("", None)
                    else "-",
                    "최저 실구매가": won(record.get("lowest_price")) if record.get("lowest_price") else "-",
                    "배송유형": record.get("lowest_shipping_type", "") or "-",
                    "최저가 판매처": record.get("lowest_mall", ""),
                    "조건 충족": record.get("hits", 0),
                    "알림": record.get("alert", ""),
                    "비고": record.get("note", ""),
                }
            )
        st.dataframe(rows, hide_index=True, use_container_width=True, height=520)

    c1, c2 = st.columns([1, 1])
    c1.download_button(
        "⬇ 점검 이력 CSV 내려받기 (엑셀에서 열림)",
        data=storage.history_csv_text(),
        file_name="liveselek_점검이력.csv",
        mime="text/csv",
        use_container_width=True,
    )
    if c2.button("이력 지우기", use_container_width=True):
        st.session_state["confirm_clear_history"] = True
    if st.session_state.get("confirm_clear_history"):
        st.warning("점검 이력을 모두 지울까요? 되돌릴 수 없습니다.")
        d1, d2 = st.columns(2)
        if d1.button("정말 지우기", type="primary"):
            storage.clear_history()
            st.session_state.pop("confirm_clear_history", None)
            flash("점검 이력을 지웠습니다.")
            st.rerun()
        if d2.button("취소"):
            st.session_state.pop("confirm_clear_history", None)
            st.rerun()


# ---------------------------------------------------------------- 탭 4: 도움말
with tabs[3]:
    st.subheader("빠른 사용법")
    st.markdown(
        """
1. **상품 등록**: '감시 상품' 탭에서 상품 이름·검색 키워드·우리 공구가를 적고 저장하세요.
   · **비교 기준**: '공구가 이하(<=)'는 같을 때도, '공구가 미만(<)'은 더 쌀 때만 알립니다. (기본: 이하)
   · **배송 조건 필터**: '무료배송·로켓배송만'을 고르면 배송비가 드는 상품과 배송비를 확인하지 못한 상품은 뺍니다. (기본: 전체)
2. **알림 설정**: 왼쪽에서 텔레그램(봇 토큰·대화 ID) 또는 이메일 정보를 넣고 '설정 저장' → '테스트 알림'으로 확인하세요.
3. **자동 감시**: 왼쪽 '자동 감시 켜기'를 켜 두면 프로그램이 켜져 있는 동안 30분·1시간·2시간마다 알아서 점검합니다.
4. **결과 확인**: '점검 결과'에서 빨간색으로 표시된 **실구매가(상품가+배송비)** 가 우리 공구가보다 낮은 상품입니다.
   표의 '상품가 / 배송비 / 실구매가 / 배송유형' 열을 보면 왜 그런지 바로 알 수 있습니다.
   배송비를 읽지 못한 상품은 '배송비 별도확인'으로 표시됩니다.
5. **이력**: '점검 이력'에서 CSV로 내려받아 엑셀에서 볼 수 있습니다.
        """
    )
    st.info(
        "처음 설치·네이버 API·텔레그램·이메일 설정 방법은 프로그램 폴더의 **사용설명서.txt** 에 사진 없이도 따라 할 수 있게 단계별로 적어 두었습니다."
    )
    st.markdown("#### 데이터가 저장되는 곳")
    st.code(str(paths.data_dir()))
    st.caption("이 폴더를 통째로 복사해 두면 상품·설정·이력이 그대로 백업됩니다.")
