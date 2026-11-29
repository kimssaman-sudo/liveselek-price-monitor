from core import notifier, storage


PRODUCT = {"id": "p1", "name": "무선 핸디 청소기", "our_price": 39900}
HITS = [
    {"mall": "11번가", "title": "샤오미 미지아 무선 핸디 청소기", "price": 32800, "link": "https://example.com/a"},
    {"mall": "쿠팡", "title": "홈플러스 미니 청소기", "price": 35900, "link": ""},
]


def test_build_message_contains_key_facts():
    text = notifier.build_message(PRODUCT, HITS, "2026-11-29 14:30")
    assert "무선 핸디 청소기" in text
    assert "39,900원" in text
    assert "32,800원" in text
    assert "11번가" in text
    assert "쿠팡" in text
    assert "2026-11-29 14:30" in text


def test_build_message_limits_to_ten():
    many = [{"mall": "쿠팡", "title": "상품", "price": 1000, "link": ""} for _ in range(13)]
    text = notifier.build_message(PRODUCT, many)
    assert "외 3건" in text


def test_build_message_shows_shipping_breakdown():
    hits = [
        {"mall": "11번가", "title": "유료배송 상품", "price": 31800, "shipping_fee": 3000, "link": ""},
        {"mall": "쿠팡", "title": "로켓 상품", "price": 29900, "rocket": True, "link": ""},
        {"mall": "G마켓", "title": "배송비 미표기 상품", "price": 28000, "link": ""},
    ]
    text = notifier.build_message(PRODUCT, hits)
    assert "실구매 34,800원" in text
    assert "상품 31,800원 + 배송비 3,000원" in text
    assert "유료배송" in text
    assert "실구매 29,900원" in text
    assert "로켓배송" in text
    assert "배송비 별도확인" in text
    assert "기준: 배송비 포함 실구매가" in text


def test_build_message_uses_compare_label():
    lt_product = dict(PRODUCT, compare_mode="lt")
    text = notifier.build_message(lt_product, HITS)
    assert "공구가 미만" in text
    assert notifier.build_subject(lt_product).startswith("[리브셀렉] 공구가 미만 발견")


def test_subject_has_brand_and_product():
    subject = notifier.build_subject(PRODUCT)
    assert "[리브셀렉]" in subject
    assert "무선 핸디 청소기" in subject


class FakeResponse:
    ok_json = None
    status_code = 200

    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.closed = False

    def post(self, url, json=None, timeout=None):
        self.calls.append({"url": url, "json": json})
        return self.response

    def close(self):
        self.closed = True


def test_send_telegram_success():
    session = FakeSession(FakeResponse(200, {"ok": True, "result": {}}))
    result = notifier.send_telegram({"bot_token": "123:ABC", "chat_id": "777"}, "안녕", session=session)
    assert result["ok"] is True
    assert result["channel"] == "텔레그램"
    assert session.calls[0]["url"].endswith("/bot123:ABC/sendMessage")
    assert session.calls[0]["json"]["chat_id"] == "777"


def test_send_telegram_bad_token_message():
    session = FakeSession(FakeResponse(401, {"ok": False, "description": "Unauthorized"}))
    result = notifier.send_telegram({"bot_token": "bad", "chat_id": "777"}, "안녕", session=session)
    assert result["ok"] is False
    assert "토큰" in result["detail"]


def test_send_telegram_chat_not_found_message():
    session = FakeSession(FakeResponse(400, {"ok": False, "description": "Bad Request: chat not found"}))
    result = notifier.send_telegram({"bot_token": "123:ABC", "chat_id": "0"}, "안녕", session=session)
    assert result["ok"] is False
    assert "대화 ID" in result["detail"]


def test_send_telegram_missing_settings():
    result = notifier.send_telegram({"bot_token": "", "chat_id": ""}, "안녕")
    assert result["ok"] is False


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.logged_in = None
        self.started_tls = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        self.started_tls = True

    def login(self, user, password):
        self.logged_in = (user, password)

    def send_message(self, message):
        FakeSMTP.sent.append(message)


def test_send_email_builds_and_sends():
    FakeSMTP.sent = []
    cfg = {
        "smtp_host": "smtp.naver.com",
        "smtp_port": 587,
        "username": "tester@example.com",
        "password": "app-password",
        "to": "",
    }
    result = notifier.send_email(cfg, "[리브셀렉] 테스트", "본문입니다", smtp_factory=FakeSMTP)
    assert result["ok"] is True
    assert "tester@example.com" in result["detail"]
    message = FakeSMTP.sent[0]
    assert message["Subject"] == "[리브셀렉] 테스트"
    assert message["To"] == "tester@example.com"
    assert "본문입니다" in message.get_content()


def test_send_email_missing_fields():
    result = notifier.send_email({"smtp_host": "", "username": "", "password": "", "to": ""}, "s", "b")
    assert result["ok"] is False


def test_enabled_channels():
    settings = storage.load_settings()
    assert notifier.enabled_channels(settings) == []
    settings["alerts"]["telegram"]["enabled"] = True
    assert notifier.enabled_channels(settings) == ["텔레그램"]


def test_send_test_without_channels_returns_guidance():
    settings = storage.load_settings()
    results = notifier.send_test(settings)
    assert len(results) == 1
    assert results[0]["ok"] is False
    assert "채널" in results[0]["detail"]
