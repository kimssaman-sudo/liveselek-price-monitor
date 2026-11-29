"""무료 알림 보내기: 텔레그램 봇 / 이메일(SMTP).

둘 다 무료다. 텔레그램은 봇 토큰+대화 ID, 이메일은 네이버·Gmail 계정의 SMTP 를 쓴다.
알림 문구는 사용자가 바로 읽고 판단할 수 있게 상품·공구가·발견 가격·판매처·링크 순서로 적는다.
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from email.utils import formatdate

import requests

from . import filters, shipping

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
MAX_HITS_IN_MESSAGE = 10


class NotifyError(Exception):
    pass


def _won(value) -> str:
    try:
        return f"{int(value):,}원"
    except (TypeError, ValueError):
        return "-"


def build_message(product: dict, hits: list[dict], checked_at: str = "") -> str:
    """텔레그램·이메일 공통 본문.

    가격은 배송비 포함 실구매가 기준으로 적고, 상품가·배송비·배송유형을 함께 보여 준다.
    """
    name = product.get("name") or product.get("keyword") or "상품"
    our_price = _won(product.get("our_price"))
    label = filters.hit_label(product)

    lines = [
        f"🔔 {label} 상품이 나왔어요",
        "",
        f"■ {name}",
        f"  우리 공구가 {our_price}",
        f"  기준: 배송비 포함 실구매가 · {filters.compare_label(product)}",
        "",
    ]
    for idx, item in enumerate(hits[:MAX_HITS_IN_MESSAGE], start=1):
        lines.append(f"{idx}. {item.get('mall') or '판매처 미상'} · {shipping.summary(item)}")
        lines.append(f"   {item.get('title') or ''}")
        if item.get("link"):
            lines.append(f"   {item['link']}")
    if len(hits) > MAX_HITS_IN_MESSAGE:
        lines.append(f"… 외 {len(hits) - MAX_HITS_IN_MESSAGE}건 더 (프로그램 화면에서 확인)")
    if checked_at:
        lines.append("")
        lines.append(f"점검 시각: {checked_at}")
    return "\n".join(lines)


def build_subject(product: dict) -> str:
    name = product.get("name") or product.get("keyword") or "상품"
    return f"[리브셀렉] {filters.hit_label(product)} 발견 - {name}"


def test_message() -> str:
    return (
        "🔔 테스트 알림입니다.\n"
        "리브셀렉 공구 최저가 감시 프로그램이 이 채널로 알림을 보낼 수 있습니다.\n"
        "배송비까지 더한 실구매가가 공구가보다 싼 상품이 나오면 이렇게 알려 드릴게요."
    )


# ---------------------------------------------------------------- 텔레그램
def send_telegram(cfg: dict, text: str, session: requests.Session | None = None, timeout: int = 20) -> dict:
    token = str(cfg.get("bot_token") or "").strip()
    chat_id = str(cfg.get("chat_id") or "").strip()
    channel = "텔레그램"
    if not token or not chat_id:
        return {"channel": channel, "ok": False, "detail": "봇 토큰 또는 대화 ID 가 비어 있습니다."}

    own = session is None
    session = session or requests.Session()
    try:
        resp = session.post(
            TELEGRAM_API.format(token=token),
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            timeout=timeout,
        )
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code == 200 and data.get("ok"):
            return {"channel": channel, "ok": True, "detail": "발송 완료"}
        if resp.status_code == 401:
            detail = "봇 토큰이 올바르지 않습니다. BotFather 에서 받은 토큰을 다시 확인해 주세요."
        elif resp.status_code == 400 and "chat not found" in str(data.get("description", "")).lower():
            detail = (
                "대화 ID 를 찾지 못했습니다. 봇에게 먼저 말을 한 번 걸고, @userinfobot 등으로 받은 "
                "숫자 ID 를 넣어 주세요."
            )
        elif resp.status_code == 403:
            detail = "봇이 이 대화에 메시지를 보낼 수 없습니다. 텔레그램에서 봇을 시작(Start)해 주세요."
        else:
            detail = f"텔레그램 오류(HTTP {resp.status_code}): {data.get('description') or resp.text[:120]}"
        return {"channel": channel, "ok": False, "detail": detail}
    except requests.RequestException as exc:
        return {"channel": channel, "ok": False, "detail": f"텔레그램에 연결하지 못했습니다: {exc}"}
    finally:
        if own:
            session.close()


# ---------------------------------------------------------------- 이메일
def send_email(cfg: dict, subject: str, body: str, smtp_factory=None, timeout: int = 20) -> dict:
    channel = "이메일"
    host = str(cfg.get("smtp_host") or "").strip()
    username = str(cfg.get("username") or "").strip()
    password = str(cfg.get("password") or "")
    to_addr = str(cfg.get("to") or "").strip() or username

    if not host or not username or not password or not to_addr:
        return {"channel": channel, "ok": False, "detail": "SMTP 주소·아이디·비밀번호·받는 주소를 모두 채워 주세요."}

    try:
        port = int(cfg.get("smtp_port") or 587)
    except (TypeError, ValueError):
        port = 587

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = username
    message["To"] = to_addr
    message["Date"] = formatdate(localtime=True)
    message.set_content(body)

    factory = smtp_factory
    try:
        if factory is not None:
            server = factory(host, port)
        elif cfg.get("use_ssl"):
            server = smtplib.SMTP_SSL(host, port, timeout=timeout)
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
        with server as conn:
            if not cfg.get("use_ssl"):
                try:
                    conn.starttls()
                except smtplib.SMTPException:
                    pass
            conn.login(username, password)
            conn.send_message(message)
        return {"channel": channel, "ok": True, "detail": f"{to_addr} 로 발송 완료"}
    except smtplib.SMTPAuthenticationError as exc:
        return {
            "channel": channel,
            "ok": False,
            "detail": (
                "메일 로그인에 실패했습니다. 네이버는 '환경설정 > POP3/IMAP 설정'을 사용함으로 바꿔야 하고, "
                "Gmail 은 2단계 인증 후 '앱 비밀번호'를 넣어야 합니다. "
                f"(서버 응답: {str(exc)[:120]})"
            ),
        }
    except (smtplib.SMTPException, OSError) as exc:
        return {"channel": channel, "ok": False, "detail": f"메일을 보내지 못했습니다: {exc}"}


# ---------------------------------------------------------------- 묶음 발송
def enabled_channels(settings: dict) -> list[str]:
    alerts = settings.get("alerts", {})
    names = []
    if alerts.get("telegram", {}).get("enabled"):
        names.append("텔레그램")
    if alerts.get("email", {}).get("enabled"):
        names.append("이메일")
    return names


def dispatch(settings: dict, product: dict, hits: list[dict], checked_at: str = "") -> list[dict]:
    """설정된 채널로 알림을 보낸다. 채널별 결과를 돌려준다."""
    alerts = settings.get("alerts", {})
    body = build_message(product, hits, checked_at)
    results = []
    if alerts.get("telegram", {}).get("enabled"):
        results.append(send_telegram(alerts["telegram"], body))
    if alerts.get("email", {}).get("enabled"):
        results.append(send_email(alerts["email"], build_subject(product), body))
    return results


def send_test(settings: dict) -> list[dict]:
    """설정 화면의 '테스트 알림 보내기'."""
    alerts = settings.get("alerts", {})
    text = test_message()
    results = []
    if alerts.get("telegram", {}).get("enabled"):
        results.append(send_telegram(alerts["telegram"], text))
    if alerts.get("email", {}).get("enabled"):
        results.append(send_email(alerts["email"], "[리브셀렉] 테스트 알림", text))
    if not results:
        results.append({"channel": "알림", "ok": False, "detail": "켜져 있는 알림 채널이 없습니다. 텔레그램이나 이메일을 먼저 켜 주세요."})
    return results
