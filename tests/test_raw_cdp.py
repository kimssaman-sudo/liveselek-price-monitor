"""core/raw_cdp.py — 표준 라이브러리만으로 만든 WebSocket/CDP 클라이언트 검증.

진짜 크롬을 띄우지 않고 다음을 확인한다.
- RFC 6455 프레임 인코딩(클라이언트 마스킹)·디코딩(마스크 해제, 조각 이어 붙이기, 핑 처리)
- 핸드셰이크(Sec-WebSocket-Key → Sec-WebSocket-Accept)
- CDP 연결이 Runtime.enable·Runtime.evaluate·addScriptToEvaluateOnNewDocument 를 절대 보내지 않음
- 검색창 찾기 → 입력 → Enter → 스크롤 → HTML 순서와 폴백 동작
"""

import json
import struct

import pytest

from core import raw_cdp


# ---------------------------------------------------------------- 가짜 소켓·연결
class FakeSocket:
    """미리 넣어 둔 바이트를 돌려주고, 보낸 바이트를 모으는 소켓."""

    def __init__(self, incoming=b""):
        self.incoming = bytearray(incoming)
        self.sent = bytearray()
        self.closed = False
        self.timeout = None

    def recv(self, size):
        if not self.incoming:
            return b""
        chunk = bytes(self.incoming[:size])
        del self.incoming[:size]
        return chunk

    def sendall(self, data):
        self.sent += data

    def settimeout(self, value):
        self.timeout = value

    def close(self):
        self.closed = True


class FakeWSClient:
    def __init__(self, replies=None):
        self.sent = []
        self.replies = list(replies or [])
        self.closed = False

    def connect(self):
        return self

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self):
        if not self.replies:
            raise raw_cdp.RawCDPError("응답 없음")
        return self.replies.pop(0)

    def close(self):
        self.closed = True


class FakeCDP:
    """RawCDPPage 가 쓰는 connection 대역. 보낸 메서드를 모두 기록한다.

    ``focus_failures`` 에 든 nodeId 의 ``DOM.focus`` 는 실제 크롬처럼
    ``Element is not focusable`` 오류를 낸다. ``box_failures`` 는 getBoxModel 실패(숨은 요소).
    ``html_sequence`` 를 주면 ``DOM.getOuterHTML`` 을 읽을 때마다 다음 HTML 로 바꾼다
    (마지막 HTML 은 계속 반복). 확인 창이 떴다가 풀리는 흐름을 흉내낼 때 쓴다.
    """

    def __init__(
        self,
        html=None,
        input_node=42,
        results=True,
        input_nodes=None,
        focus_failures=(),
        box_failures=(),
        insert_failures=0,
        html_sequence=None,
        enter_url=None,
        current_url="about:blank",
        outer_html_failures=0,
    ):
        self.calls = []
        self.closed = False
        self.html = html if html is not None else (
            '<html><body><ul><li class="search-product">상품</li></ul>'
            + ("내용 " * 300)
            + "</body></html>"
        )
        if input_nodes is None:
            input_nodes = [input_node] if input_node else []
        self.input_nodes = [int(node) for node in input_nodes]
        self.focus_failures = set(int(node) for node in focus_failures)
        self.box_failures = set(int(node) for node in box_failures)
        #: 앞에서부터 이 횟수만큼 Input.insertText 를 실패시킨다(포커스는 되는데 입력이 안 되는 경우).
        self.insert_failures = int(insert_failures)
        if not results:
            self.html = "<html><body>" + ("결과 없음 " * 200) + "</body></html>"
        self.results = bool(results)
        #: 읽을 때마다 바뀌는 HTML 목록(없으면 html 그대로).
        self.html_sequence = [str(item) for item in (html_sequence or [])]
        #: Enter 를 누른 뒤 열릴 주소(기본: 지금 사이트의 검색 주소, results=False 이면 그대로 머무름).
        self.enter_url = enter_url
        #: 방문 기록(Page.getNavigationHistory 가 돌려준다).
        self.history = [str(current_url)]
        #: 마지막으로 입력한 검색어(Enter 뒤 검색 주소를 만들 때 쓴다).
        self.last_text = ""
        #: 앞에서부터 이 횟수만큼 DOM.getOuterHTML 이 수신 시간 초과(CDPTimeout)를 낸다.
        self.outer_html_failures = int(outer_html_failures)

    def _search_url_for_current_site(self) -> str:
        key = raw_cdp.site_for_url(self.history[-1])
        if key:
            return raw_cdp.SITES[key].search_url(self.last_text)
        return self.history[-1]

    def send(self, method, params=None, timeout=None):
        self.calls.append((method, params))
        params = params or {}
        if method == "DOM.getDocument":
            return {"root": {"nodeId": 1}}
        if method == "Page.navigate":
            self.history.append(str(params.get("url") or ""))
            return {"frameId": "F"}
        if method == "Page.getNavigationHistory":
            return {
                "currentIndex": len(self.history) - 1,
                "entries": [{"id": index, "url": url} for index, url in enumerate(self.history)],
            }
        if method == "Input.insertText":
            self.last_text = str(params.get("text") or "")
        if method == "DOM.querySelector":
            return {"nodeId": self.input_nodes[0] if self.input_nodes else 0}
        if method == "DOM.querySelectorAll":
            return {"nodeIds": list(self.input_nodes)}
        if method == "DOM.getBoxModel":
            if int(params.get("nodeId") or 0) in self.box_failures:
                raise raw_cdp.CDPProtocolError("DOM.getBoxModel 실패: Could not compute box model")
            return {"model": {}}
        if method == "DOM.focus":
            if int(params.get("nodeId") or 0) in self.focus_failures:
                raise raw_cdp.CDPProtocolError("DOM.focus 실패: Element is not focusable")
            return {}
        if method == "Input.insertText" and self.insert_failures > 0:
            self.insert_failures -= 1
            raise raw_cdp.CDPProtocolError("Input.insertText 실패: Element is not focusable")
        if method == "DOM.getOuterHTML":
            if self.outer_html_failures > 0:
                self.outer_html_failures -= 1
                raise raw_cdp.CDPTimeout("브라우저 응답을 기다리다 시간이 초과했습니다.")
            if self.html_sequence:
                # 마지막 항목은 계속 그대로 돌려준다(그 뒤로 바뀌지 않는 상황).
                self.html = self.html_sequence.pop(0) if len(self.html_sequence) > 1 else self.html_sequence[0]
            return {"outerHTML": self.html}
        if method == "Input.dispatchKeyEvent" and params.get("type") == "keyDown":
            # Enter 를 누르면 크롬이 검색 결과로 이동한다(그 주소를 기록에 남긴다).
            target = self.enter_url
            if target is None:
                target = self._search_url_for_current_site() if self.results else self.history[-1]
            self.history.append(str(target))
        return {}

    def close(self):
        self.closed = True

    def methods(self):
        return [method for method, _ in self.calls]

    def params_for(self, method):
        return [params for called, params in self.calls if called == method]


# ---------------------------------------------------------------- 프레임 인코딩/디코딩
def test_encode_frame_masks_client_payload():
    frame = raw_cdp.encode_frame("하이", mask_key=b"\x01\x02\x03\x04")

    fin, opcode, payload, consumed = raw_cdp.parse_frame(frame)
    assert fin is True
    assert opcode == raw_cdp.OP_TEXT
    assert payload.decode("utf-8") == "하이"
    assert consumed == len(frame)
    # 클라이언트 프레임은 반드시 마스킹 비트가 켜져 있다
    assert frame[1] & 0x80


@pytest.mark.parametrize("size", [0, 5, 125, 126, 300, 65535, 65536, 70000])
def test_frame_round_trip_all_length_forms(size):
    payload = bytes((index * 7) % 256 for index in range(size))
    frame = raw_cdp.encode_frame(payload, mask_key=b"\xaa\xbb\xcc\xdd")

    if size < 126:
        assert frame[1] & 0x7F == size
    elif size < 65536:
        assert frame[1] & 0x7F == 126
        assert struct.unpack("!H", frame[2:4])[0] == size
    else:
        assert frame[1] & 0x7F == 127
        assert struct.unpack("!Q", frame[2:10])[0] == size

    fin, opcode, decoded, consumed = raw_cdp.parse_frame(frame)
    assert (fin, opcode) == (True, raw_cdp.OP_TEXT)
    assert decoded == payload
    assert consumed == len(frame)


def test_parse_frame_reads_unmasked_server_frame():
    payload = b'{"id":1,"result":{}}'
    frame = bytes([0x81, len(payload)]) + payload

    fin, opcode, decoded, consumed = raw_cdp.parse_frame(frame)
    assert fin is True and opcode == raw_cdp.OP_TEXT
    assert decoded == payload
    assert consumed == len(frame)


def test_accept_key_matches_rfc_example():
    # RFC 6455 §1.3 의 예시 값
    assert raw_cdp.accept_for("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_build_handshake_has_required_headers_without_origin():
    request = raw_cdp.build_handshake("127.0.0.1", 9222, "/devtools/page/ABC", "key123").decode("ascii")

    assert request.startswith("GET /devtools/page/ABC HTTP/1.1\r\n")
    assert "Host: 127.0.0.1:9222" in request
    assert "Upgrade: websocket" in request
    assert "Connection: Upgrade" in request
    assert "Sec-WebSocket-Key: key123" in request
    assert "Sec-WebSocket-Version: 13" in request
    assert "Origin:" not in request          # Origin 을 넣으면 크롬이 연결을 거부한다
    assert request.endswith("\r\n\r\n")


def test_parse_ws_url():
    assert raw_cdp.parse_ws_url("ws://127.0.0.1:9222/devtools/page/X?y=1") == (
        "127.0.0.1", 9222, "/devtools/page/X?y=1", False,
    )
    with pytest.raises(raw_cdp.RawCDPError):
        raw_cdp.parse_ws_url("http://127.0.0.1:9222")


# ---------------------------------------------------------------- WebSocket 클라이언트
def _handshake_response(key: str, status: str = "101 Switching Protocols") -> bytes:
    return (
        f"HTTP/1.1 {status}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {raw_cdp.accept_for(key)}\r\n"
        "\r\n"
    ).encode("ascii")


def _serve_after_handshake(frames: bytes) -> FakeSocket:
    """핸드셰이크 응답은 클라이언트 키를 알아야 만들 수 있어, connect() 가 키를 만든 뒤 채워 준다."""
    return FakeSocket()


def test_websocket_connect_and_send_text():
    sock = FakeSocket()
    client = raw_cdp.WebSocketClient("ws://127.0.0.1:9222/devtools/page/X", sock=sock)
    # connect() 가 만든 키를 미리 알 수 없으므로, 응답은 연결 중에 끼워 넣는다
    original_sendall = sock.sendall

    def sendall_then_answer(data):
        original_sendall(data)
        key = [line for line in data.decode("ascii").split("\r\n") if line.startswith("Sec-WebSocket-Key: ")][0]
        sock.incoming += _handshake_response(key.split(": ", 1)[1])

    sock.sendall = sendall_then_answer
    client.connect()
    sock.sendall = original_sendall          # 핸드쉐이크는 끝 — 이후에는 그대로 기록만

    assert client.handshake_key
    before = len(sock.sent)
    client.send_text("안녕")
    fin, opcode, payload, _ = raw_cdp.parse_frame(bytes(sock.sent[before:]))
    assert payload.decode("utf-8") == "안녕"
    assert sock.sent.startswith(b"GET /devtools/page/X HTTP/1.1")


def test_websocket_rejects_non_101():
    sock = FakeSocket()

    def sendall_then_reject(data):
        sock.incoming += b"HTTP/1.1 403 Forbidden\r\n\r\n"

    sock.sendall = sendall_then_reject
    client = raw_cdp.WebSocketClient("ws://127.0.0.1:9222/devtools/page/X", sock=sock)
    with pytest.raises(raw_cdp.RawCDPError) as caught:
        client.connect()
    assert "403" in str(caught.value)


def test_websocket_rejects_wrong_accept_value():
    sock = FakeSocket()

    def sendall_then_answer(data):
        sock.incoming += (
            "HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: 틀린값\r\n\r\n".encode("utf-8")
        )

    sock.sendall = sendall_then_answer
    client = raw_cdp.WebSocketClient("ws://127.0.0.1:9222/devtools/page/X", sock=sock)
    with pytest.raises(raw_cdp.RawCDPError) as caught:
        client.connect()
    assert "확인값" in str(caught.value)


def _server_text(text: str, fin: bool = True, opcode: int = raw_cdp.OP_TEXT) -> bytes:
    """서버 → 클라이언트 프레임(마스킹 없음)."""
    payload = text.encode("utf-8")
    first = (0x80 if fin else 0) | opcode
    if len(payload) < 126:
        return bytes([first, len(payload)]) + payload
    return bytes([first, 126]) + struct.pack("!H", len(payload)) + payload


def _client():
    sock = FakeSocket()
    client = raw_cdp.WebSocketClient("ws://127.0.0.1:9222/devtools/page/X", sock=sock)
    client._reader = raw_cdp._Reader(sock)      # 핸드셰이크 없이 수신만 검사
    return client, sock


def test_recv_text_answers_ping_and_joins_fragments():
    client, sock = _client()
    sock.incoming += _server_text("핑", opcode=raw_cdp.OP_PING)
    sock.incoming += _server_text('{"id":', fin=False)
    sock.incoming += _server_text('1}', opcode=raw_cdp.OP_CONTINUATION)

    assert client.recv_text() == '{"id":1}'
    # 핑에 대한 퐁이 나갔는지(마스킹된 제어 프레임)
    fin, opcode, payload, _ = raw_cdp.parse_frame(bytes(sock.sent))
    assert opcode == raw_cdp.OP_PONG
    assert payload.decode("utf-8") == "핑"


def test_recv_text_reports_closed_connection():
    client, sock = _client()
    sock.incoming += bytes([0x88, 2]) + struct.pack("!H", 1000)
    with pytest.raises(raw_cdp.RawCDPError) as caught:
        client.recv_text()
    assert "닫았습니다" in str(caught.value)


# ---------------------------------------------------------------- CDP 연결(금지 메서드)
@pytest.mark.parametrize("method", list(raw_cdp.FORBIDDEN_METHODS))
def test_cdp_connection_refuses_forbidden_methods(method):
    client = FakeWSClient()
    connection = raw_cdp.CDPConnection(client=client)

    with pytest.raises(raw_cdp.CDPForbiddenMethod):
        connection.send(method, {"expression": "navigator.webdriver"})

    assert client.sent == []                 # 브라우저로 아무것도 나가지 않았다
    assert connection.sent_methods == []


def test_cdp_connection_skips_events_and_matches_id():
    client = FakeWSClient(
        replies=[
            json.dumps({"method": "Page.frameNavigated", "params": {}}),
            json.dumps({"id": 1, "result": {"frameId": "A"}}),
        ]
    )
    connection = raw_cdp.CDPConnection(client=client)

    assert connection.send("Page.navigate", {"url": "https://example.com"}) == {"frameId": "A"}
    assert connection.sent_methods == ["Page.navigate"]
    sent = json.loads(client.sent[0])
    assert sent["id"] == 1
    assert sent["method"] == "Page.navigate"
    assert connection.events[0]["method"] == "Page.frameNavigated"


def test_cdp_connection_raises_on_error_reply():
    client = FakeWSClient(replies=[json.dumps({"id": 1, "error": {"message": "No node"}})])
    connection = raw_cdp.CDPConnection(client=client)
    with pytest.raises(raw_cdp.CDPProtocolError) as caught:
        connection.send("DOM.focus", {"nodeId": 9})
    assert "No node" in str(caught.value)


class TimeoutThenReplyClient(FakeWSClient):
    """처음 몇 번은 수신 시간 초과를 내고 그 뒤에 답을 준다(느리게 응답하는 크롬)."""

    def __init__(self, timeouts=1, replies=None):
        super().__init__(replies=replies)
        self.timeouts = int(timeouts)
        self.recv_calls = 0

    def recv_text(self):
        self.recv_calls += 1
        if self.timeouts > 0:
            self.timeouts -= 1
            raise raw_cdp.CDPTimeout("브라우저 응답을 기다리다 시간이 초과했습니다.")
        return super().recv_text()


def test_cdp_connection_waits_once_more_when_reply_is_late():
    """한 번 수신 시간 초과가 나도 메시지를 다시 보내지 않고 '받기'만 한 번 더 한다."""
    client = TimeoutThenReplyClient(replies=[json.dumps({"id": 1, "result": {"root": {"nodeId": 1}}})])
    connection = raw_cdp.CDPConnection(client=client)

    assert connection.send("DOM.getDocument", {"depth": 0}) == {"root": {"nodeId": 1}}
    assert connection.timeout_recoveries == 1
    assert len(client.sent) == 1          # 같은 명령을 두 번 보내지 않는다
    assert client.recv_calls == 2


def test_cdp_connection_gives_up_after_one_recovery():
    client = TimeoutThenReplyClient(timeouts=5, replies=[])
    connection = raw_cdp.CDPConnection(client=client)

    with pytest.raises(raw_cdp.CDPTimeout) as caught:
        connection.send("DOM.getOuterHTML", {"nodeId": 1})

    assert "시간이 초과" in str(caught.value)
    assert client.recv_calls == 2         # 처음 + 안전 재시도 한 번까지만


def test_reader_keeps_partial_frame_after_timeout():
    """시간 초과로 끊겨도 이미 받은 조각은 남겨 둔다 — 다시 기다리면 이어서 읽을 수 있다."""
    import socket as socket_module

    class ChoppySocket:
        def __init__(self):
            self.steps = [b"\x81", socket_module.timeout("timed out"), b"\x03"]

        def recv(self, size):
            step = self.steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

    reader = raw_cdp._Reader(ChoppySocket())

    with pytest.raises(raw_cdp.CDPTimeout):
        reader.read_exact(2)
    assert reader.read_exact(2) == b"\x81\x03"


# ---------------------------------------------------------------- 검색창 입력 흐름
def test_search_types_keyword_and_presses_enter():
    cdp = FakeCDP()
    page = raw_cdp.RawCDPPage(cdp)

    html = page.search("coupang", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert "search-product" in html
    methods = cdp.methods()
    assert methods[0] == "Page.enable"               # 이동 전에 한 번만
    assert methods.count("Page.enable") == 1
    assert cdp.params_for("Page.navigate")[0] == {"url": "https://www.coupang.com"}
    assert 'input[name="q"]' in cdp.params_for("DOM.querySelectorAll")[0]["selector"]
    assert cdp.params_for("DOM.focus")[0] == {"nodeId": 42}
    assert cdp.params_for("Input.insertText")[0] == {"text": "무선 청소기"}
    key_events = cdp.params_for("Input.dispatchKeyEvent")
    assert [event["type"] for event in key_events] == ["keyDown", "keyUp"]
    assert key_events[0]["key"] == "Enter"
    assert key_events[0]["windowsVirtualKeyCode"] == 13
    assert cdp.params_for("Input.dispatchMouseEvent")[0]["type"] == "mouseWheel"
    # HTML 은 문서 루트(depth=0)를 받은 뒤 DOM.getOuterHTML 로 읽는다(무거운 페이지 대비)
    doc_calls = cdp.params_for("DOM.getDocument")
    assert doc_calls[-1]["depth"] == 0
    assert "DOM.getOuterHTML" in methods
    assert page.used_search_url_fallback is False


def test_search_never_sends_forbidden_methods():
    cdp = FakeCDP()
    raw_cdp.RawCDPPage(cdp).search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    for method in raw_cdp.FORBIDDEN_METHODS:
        assert method not in cdp.methods()


def test_search_uses_only_allowed_methods():
    cdp = FakeCDP()
    raw_cdp.RawCDPPage(cdp).search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)
    assert set(cdp.methods()) <= set(raw_cdp.ALLOWED_METHODS)


def test_search_falls_back_to_search_url_when_box_not_found():
    cdp = FakeCDP(input_node=0)
    page = raw_cdp.RawCDPPage(cdp)

    page.search("coupang", "청소기", settle_ms=0, scroll_wait_ms=0)

    navigated = [params["url"] for params in cdp.params_for("Page.navigate")]
    assert navigated == [
        "https://www.coupang.com",
        "https://www.coupang.com/np/search?q=%EC%B2%AD%EC%86%8C%EA%B8%B0&channel=user&listSize=36&page=1",
    ]
    assert page.used_search_url_fallback is True
    assert "Input.insertText" not in cdp.methods()


def test_search_types_into_next_candidate_when_first_is_not_focusable():
    """네이버 쇼핑: 첫 검색창이 'Element is not focusable'이면 다음 보이는 검색창에 입력한다."""
    cdp = FakeCDP(
        html='<html><body><div class="productTitle">상품</div>' + ("내용 " * 300) + "</body></html>",
        input_nodes=[11, 22],
        focus_failures={11},
    )
    page = raw_cdp.RawCDPPage(cdp)

    html = page.search("naver", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["nodeId"] for params in cdp.params_for("DOM.focus")] == [11, 22]
    assert cdp.params_for("Input.insertText") == [{"text": "무선 청소기"}]
    assert [event["type"] for event in cdp.params_for("Input.dispatchKeyEvent")] == ["keyDown", "keyUp"]
    assert page.used_search_url_fallback is False
    assert [params["url"] for params in cdp.params_for("Page.navigate")] == ["https://shopping.naver.com"]
    assert "productTitle" in html


def test_search_tries_visible_candidate_before_hidden_one():
    """문서에서 먼저 나와도 숨은 요소(getBoxModel 실패)보다 보이는 검색창을 먼저 포커스한다."""
    cdp = FakeCDP(
        html='<html><body><div class="productTitle">상품</div>' + ("내용 " * 300) + "</body></html>",
        input_nodes=[5, 9],
        box_failures={5},
    )
    page = raw_cdp.RawCDPPage(cdp)

    page.search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["nodeId"] for params in cdp.params_for("DOM.focus")] == [9]
    assert page.used_search_url_fallback is False


def test_search_moves_to_next_candidate_when_insert_text_fails():
    """포커스는 되는데 글자 입력이 거부되면 다음 후보로 넘어간다."""
    cdp = FakeCDP(
        html='<html><body><div class="productTitle">상품</div>' + ("내용 " * 300) + "</body></html>",
        input_nodes=[11, 22],
        insert_failures=1,
    )
    page = raw_cdp.RawCDPPage(cdp)

    page.search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["nodeId"] for params in cdp.params_for("DOM.focus")] == [11, 22]
    assert cdp.params_for("Input.insertText")[-1] == {"text": "청소기"}
    assert page.used_search_url_fallback is False


def test_search_falls_back_to_url_when_no_candidate_is_focusable():
    """모든 후보가 focusable이 아니면 예외 대신 검색 주소로 들어가 결과를 읽는다."""
    cdp = FakeCDP(
        html='<html><body><div class="productTitle">상품</div>' + ("내용 " * 300) + "</body></html>",
        input_nodes=[11, 22],
        focus_failures={11, 22},
    )
    page = raw_cdp.RawCDPPage(cdp)

    html = page.search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["url"] for params in cdp.params_for("Page.navigate")] == [
        "https://shopping.naver.com",
        "https://search.shopping.naver.com/search/all?query=%EC%B2%AD%EC%86%8C%EA%B8%B0&sort=asc",
    ]
    assert page.used_search_url_fallback is True
    assert "Input.insertText" not in cdp.methods()
    assert "Input.dispatchKeyEvent" not in cdp.methods()
    assert "productTitle" in html


def test_search_prefers_given_fallback_url():
    """호출한 쪽이 준 fallback_url 이 있으면 사이트 규격 주소 대신 그 주소로 간다."""
    cdp = FakeCDP(
        html='<html><body><div class="productTitle">상품</div>' + ("내용 " * 300) + "</body></html>",
        input_nodes=[11],
        focus_failures={11},
    )
    page = raw_cdp.RawCDPPage(cdp)
    given = "https://search.shopping.naver.com/search/all?query=%EC%B2%AD%EC%86%8C%EA%B8%B0&pagingIndex=2"

    page.search("naver", "청소기", settle_ms=0, scroll_wait_ms=0, fallback_url=given)

    assert [params["url"] for params in cdp.params_for("Page.navigate")] == ["https://shopping.naver.com", given]
    assert page.used_search_url_fallback is True


def test_search_retries_with_url_when_enter_produced_no_results():
    cdp = FakeCDP(results=False)
    page = raw_cdp.RawCDPPage(cdp)

    page.search("coupang", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    navigated = [params["url"] for params in cdp.params_for("Page.navigate")]
    assert len(navigated) == 2
    assert navigated[1].startswith("https://www.coupang.com/np/search?q=")
    assert page.used_search_url_fallback is True


# ---------------------------------------------------------------- 주소(Page.getNavigationHistory) 확인
NAVER_RESULTS_HTML = (
    "<html><head><title>무선 청소기 : 네이버 쇼핑</title></head><body>"
    '<div class="productTitle">상품</div>' + ("내용 " * 300) + "</body></html>"
)
NAVER_SEARCH_URL = (
    "https://search.shopping.naver.com/search/all?query=%EB%AC%B4%EC%84%A0%20%EC%B2%AD%EC%86%8C%EA%B8%B0&sort=asc"
)


def test_navigation_history_is_an_allowed_method():
    assert "Page.getNavigationHistory" in raw_cdp.ALLOWED_METHODS
    assert "Page.getNavigationHistory" not in raw_cdp.FORBIDDEN_METHODS


def test_current_url_reads_current_index_of_history():
    class HistoryCDP:
        def __init__(self, result):
            self.result = result
            self.calls = []

        def send(self, method, params=None):
            self.calls.append(method)
            return self.result

        def close(self):
            pass

    cdp = HistoryCDP({
        "currentIndex": 1,
        "entries": [{"url": "https://shopping.naver.com/"}, {"url": "https://search.shopping.naver.com/search/all?query=x"}],
    })
    page = raw_cdp.RawCDPPage(cdp)

    assert page.current_url() == "https://search.shopping.naver.com/search/all?query=x"
    assert page.last_url == "https://search.shopping.naver.com/search/all?query=x"
    assert cdp.calls == ["Page.getNavigationHistory"]


def test_current_url_is_empty_when_history_unavailable():
    class BrokenCDP:
        def send(self, method, params=None):
            raise raw_cdp.CDPProtocolError(f"{method} 실패: not found")

        def close(self):
            pass

    page = raw_cdp.RawCDPPage(BrokenCDP())

    assert page.current_url() == ""
    assert page.last_url == ""
    # 주소를 모를 때는 다시 이동하지 않고 HTML(결과 표시)로 판단한다
    assert page.on_search_results_url(raw_cdp.SITES["naver"]) is True


def test_on_search_results_url_tells_home_login_and_results_apart():
    naver = raw_cdp.SITES["naver"]

    class UrlCDP:
        def __init__(self, url):
            self.url = url

        def send(self, method, params=None):
            return {"currentIndex": 0, "entries": [{"url": self.url}]}

        def close(self):
            pass

    assert raw_cdp.RawCDPPage(UrlCDP("https://search.shopping.naver.com/search/all?query=x")).on_search_results_url(naver) is True
    assert raw_cdp.RawCDPPage(UrlCDP("https://shopping.naver.com/")).on_search_results_url(naver) is False
    assert raw_cdp.RawCDPPage(UrlCDP("https://nid.naver.com/nidlogin.login?mode=form")).on_search_results_url(naver) is False
    assert raw_cdp.RawCDPPage(UrlCDP("about:blank")).on_search_results_url(naver) is False


def test_search_asks_for_current_url_after_enter():
    cdp = FakeCDP(html=NAVER_RESULTS_HTML, input_nodes=[11])
    raw_cdp.RawCDPPage(cdp).search("naver", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert "Page.getNavigationHistory" in cdp.methods()
    assert set(cdp.methods()) <= set(raw_cdp.ALLOWED_METHODS)


def test_search_keeps_results_when_enter_reaches_search_url():
    """Enter 로 검색 결과 주소에 들어갔으면 같은 주소로 다시 이동하지 않는다."""
    cdp = FakeCDP(html=NAVER_RESULTS_HTML, input_nodes=[11])
    page = raw_cdp.RawCDPPage(cdp)

    html = page.search("naver", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["url"] for params in cdp.params_for("Page.navigate")] == ["https://shopping.naver.com"]
    assert page.used_search_url_fallback is False
    assert cdp.history == ["about:blank", "https://shopping.naver.com", NAVER_SEARCH_URL]
    assert page.last_url == NAVER_SEARCH_URL
    assert "productTitle" in html


def test_search_falls_back_when_enter_leaves_url_on_home():
    """검색창에서 Enter 를 눌렀는데 주소가 검색 결과로 넘어가지 않았으면 검색 주소로 직접 이동한다."""
    cdp = FakeCDP(
        html=NAVER_RESULTS_HTML,
        input_nodes=[11],
        enter_url="https://shopping.naver.com/",      # 주소가 그대로(홈에 머묿)
    )
    page = raw_cdp.RawCDPPage(cdp)

    html = page.search("naver", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["url"] for params in cdp.params_for("Page.navigate")] == [
        "https://shopping.naver.com",
        NAVER_SEARCH_URL,
    ]
    assert page.used_search_url_fallback is True
    assert "productTitle" in html


def test_search_falls_back_when_enter_lands_on_login_page():
    """Enter 뒤 로그인 화면으로 튰어도 검색 주소로 다시 이동해 결과를 읽는다."""
    cdp = FakeCDP(
        html=NAVER_RESULTS_HTML,
        input_nodes=[11],
        enter_url="https://nid.naver.com/nidlogin.login?mode=form",
    )
    page = raw_cdp.RawCDPPage(cdp)

    page.search("naver", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert [params["url"] for params in cdp.params_for("Page.navigate")][-1] == NAVER_SEARCH_URL
    assert page.used_search_url_fallback is True


def test_search_reports_home_stay_once_without_extra_retry():
    """주소 확인으로 한 번만 폴백하고(결과 표시 검사로 또 이동하지 않는다) 결과를 돌려준다."""
    cdp = FakeCDP(
        html=NAVER_RESULTS_HTML,
        input_nodes=[11],
        enter_url="https://shopping.naver.com/",
    )
    page = raw_cdp.RawCDPPage(cdp)

    page.search("naver", "무선 청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert cdp.methods().count("Page.navigate") == 2


CAPTCHA_HTML = (
    "<html><head><title>네이버 쇼핑</title></head><body>"
    "<h2>자동 접속 확인</h2><p>보안 확인을 위해 아래 버튼을 눌러 주세요.</p>"
    + ("\n<div class='challenge'>" * 60)
    + "</body></html>"
)
NAVER_HOME_HTML = "<html><body>" + ("네이버 쇼핑 홈 " * 60) + "</body></html>"
NAVER_RESULTS_HTML = "<html><body><ul>" + ('<li><span class="productTitle">상품</span></li>' * 30) + "</ul></body></html>"


def test_looks_like_captcha_markers():
    assert raw_cdp.looks_like_captcha(CAPTCHA_HTML) is True
    assert raw_cdp.looks_like_captcha("<html><body>자동접속확인</body></html>") is True
    assert raw_cdp.looks_like_captcha("<html><body>Security CAPTCHA required</body></html>") is True
    assert raw_cdp.looks_like_captcha(NAVER_RESULTS_HTML) is False


def test_visible_window_waits_for_captcha_then_returns_results():
    """창이 보이는 상태에서 네이버 확인 창이 뜨면 기다렸다가, 풀리면 바로 결과 HTML 을 돌려준다."""
    cdp = FakeCDP(
        input_node=42,
        html_sequence=[NAVER_HOME_HTML, CAPTCHA_HTML, CAPTCHA_HTML, NAVER_RESULTS_HTML],
    )
    slept = []
    page = raw_cdp.RawCDPPage(cdp, sleep=slept.append, headless=False)

    html = page.search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert "productTitle" in html
    assert page.waited_for_captcha is True
    assert page.captcha_passed is True
    assert slept == [raw_cdp.CAPTCHA_POLL_SECONDS]        # 2초 간격으로 확인
    # 확인 창이 떠 있는 동안 다시 이동해 풀던 창을 잃지 않는다
    assert [params["url"] for params in cdp.params_for("Page.navigate")] == ["https://shopping.naver.com"]
    assert page.used_search_url_fallback is False


def test_hidden_window_does_not_wait_for_captcha():
    """창을 숨긴(헤드리스) 상태에서는 풀 수 없으므로 기다리지 않는다."""
    cdp = FakeCDP(html=CAPTCHA_HTML)
    slept = []
    page = raw_cdp.RawCDPPage(cdp, sleep=slept.append, headless=True)

    html = page.search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert "자동 접속 확인" in html
    assert page.waited_for_captcha is False
    assert slept == []


def test_visible_window_gives_up_after_wait_budget():
    """사람이 풀지 않으면 45초(2초 간격)만 기다리고 마지막 HTML 을 돌려준다(예외로 끝내지 않음)."""
    cdp = FakeCDP(html=CAPTCHA_HTML, html_sequence=[NAVER_HOME_HTML, CAPTCHA_HTML])
    slept = []
    page = raw_cdp.RawCDPPage(
        cdp,
        sleep=slept.append,
        headless=False,
        captcha_wait_seconds=raw_cdp.CAPTCHA_WAIT_SECONDS,
        captcha_poll_seconds=raw_cdp.CAPTCHA_POLL_SECONDS,
    )

    html = page.search("naver", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert "자동 접속 확인" in html
    assert page.waited_for_captcha is False
    assert page.captcha_passed is False
    assert len(slept) == 23                                  # 45초 / 2초
    assert set(slept) == {raw_cdp.CAPTCHA_POLL_SECONDS}


def test_captcha_wait_calls_on_captcha_callback_once():
    cdp = FakeCDP(html_sequence=[CAPTCHA_HTML, NAVER_RESULTS_HTML])
    told = []
    page = raw_cdp.RawCDPPage(cdp, sleep=lambda _s: None, headless=False, on_captcha=told.append)

    html = page._wait_for_captcha_pass(raw_cdp.SITES["naver"])

    assert "productTitle" in html
    assert told == [raw_cdp.CAPTCHA_WAIT_SECONDS]


def test_coupang_page_does_not_wait_for_captcha_marker():
    """쿠팡은 차단 페이지를 core/coupang.py 가 따로 알리므로 여기서 45초를 기다리지 않는다."""
    cdp = FakeCDP(html=CAPTCHA_HTML)
    slept = []
    page = raw_cdp.RawCDPPage(cdp, sleep=slept.append, headless=False)

    page.search("coupang", "청소기", settle_ms=0, submit_wait_ms=0, scroll_wait_ms=0)

    assert page.waited_for_captcha is False
    assert slept == []


def test_search_waits_for_late_results_instead_of_reloading():
    """Enter 직후 결과가 비어 있어도 잠깐 기다렸다 다시 읽어, 같은 주소로 다시 이동하지 않는다."""
    loading = "<html><body>" + ("로딩 중 " * 100) + "</body></html>"
    loaded = '<html><body><ul><li class="search-product">상품</li></ul></body></html>'
    cdp = FakeCDP(html_sequence=[loading, loaded], input_nodes=[11])
    slept = []
    page = raw_cdp.RawCDPPage(cdp, sleep=slept.append)

    html = page.search("coupang", "청소기", settle_ms=1000, submit_wait_ms=0, scroll=False)

    assert "search-product" in html
    assert [params["url"] for params in cdp.params_for("Page.navigate")] == ["https://www.coupang.com"]
    assert raw_cdp.RESULT_RECHECK_MS / 1000.0 in slept
    assert page.used_search_url_fallback is False


def test_search_keeps_html_when_recheck_times_out():
    """결과 확인 중 다시 읽다 시간 초과가 나도 이미 읽은 HTML 로 계속한다(오류로 버리지 않는다)."""

    class LateTimeoutCDP(FakeCDP):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.html_reads = 0

        def send(self, method, params=None, timeout=None):
            if method == "DOM.getOuterHTML":
                self.html_reads += 1
                if self.html_reads > 1:
                    raise raw_cdp.CDPTimeout("브라우저 응답을 기다리다 시간이 초과했습니다.")
            return super().send(method, params, timeout=timeout)

    cdp = LateTimeoutCDP(
        html="<html><body>" + ("로딩 " * 200) + "</body></html>",
        input_nodes=[11],
        current_url="https://www.coupang.com/",
    )
    page = raw_cdp.RawCDPPage(cdp, sleep=lambda _s: None)

    html = page.search("coupang", "청소기", settle_ms=1000, submit_wait_ms=0, scroll=False)

    assert "로딩" in html                   # 마지막으로 읽은 HTML 을 돌려준다


def test_navigate_enables_page_only_once():
    cdp = FakeCDP()
    page = raw_cdp.RawCDPPage(cdp)
    page.navigate("https://www.coupang.com")
    page.navigate("https://www.coupang.com/np/search?q=1")

    assert cdp.methods().count("Page.enable") == 1
    assert cdp.methods().count("Page.navigate") == 2


def test_outer_html_reads_root_only():
    """HTML 은 문서 트리 전체(depth=-1)가 아니라 루트(depth=0) + getOuterHTML 로 읽는다.

    depth=-1 은 쿠팡처럼 노드가 많은 페이지에서 응답이 수 MB 로 커져 60초 넘게 조용해지고
    '브라우저 응답을 기다리다 시간이 초과했습니다' 로 버려졌다.
    """
    cdp = FakeCDP(html="<html><body>전체</body></html>")
    assert raw_cdp.RawCDPPage(cdp).outer_html() == "<html><body>전체</body></html>"
    assert cdp.params_for("DOM.getDocument")[-1]["depth"] == 0
    assert cdp.params_for("DOM.getOuterHTML")[-1] == {"nodeId": 1}


def test_outer_html_waits_longer_than_plain_commands():
    """HTML 읽기는 기본 응답 여유보다 넉넉하게(HTML_READ_TIMEOUT) 기다린다."""
    assert raw_cdp.HTML_READ_TIMEOUT > raw_cdp.RESPONSE_TIMEOUT

    cdp = FakeCDP(html="<html><body>전체</body></html>")
    seen = []

    class RecordingConnection:
        def __init__(self, inner):
            self.inner = inner
            self.timeouts = []

        def send(self, method, params=None, timeout=None):
            seen.append((method, timeout))
            return self.inner.send(method, params, timeout=timeout)

        def set_timeout(self, seconds):
            self.timeouts.append(seconds)

        def close(self):
            pass

    connection = RecordingConnection(cdp)
    raw_cdp.RawCDPPage(connection, timeout=60.0).outer_html()

    assert connection.timeouts[0] == raw_cdp.HTML_READ_TIMEOUT
    assert connection.timeouts[-1] == 60.0          # 읽고 나면 원래 여유로 돌려 놓는다
    assert all(timeout == raw_cdp.HTML_READ_TIMEOUT for _method, timeout in seen)


def test_outer_html_reads_again_after_one_timeout():
    """브라우저가 한 번 늦게 답해도(수신 시간 초과) 버리지 않고 한 번 더 읽어 살린다."""
    cdp = FakeCDP(html="<html><body>상품 목록</body></html>", outer_html_failures=1)
    slept = []
    page = raw_cdp.RawCDPPage(cdp, sleep=slept.append)

    html = page.outer_html()

    assert html == "<html><body>상품 목록</body></html>"
    assert slept == [raw_cdp.HTML_RETRY_WAIT_MS / 1000.0]
    assert cdp.methods().count("DOM.getOuterHTML") == 2


def test_outer_html_gives_up_after_retrying():
    """계속 응답이 없으면 시간 초과 이유를 담아 한 번만 알린다(무한 재시도 없음)."""
    cdp = FakeCDP(html="<html></html>", outer_html_failures=5)
    page = raw_cdp.RawCDPPage(cdp, sleep=lambda _s: None)

    with pytest.raises(raw_cdp.RawCDPError) as caught:
        page.outer_html()

    assert "시간이 초과" in str(caught.value)
    assert cdp.methods().count("DOM.getOuterHTML") == 2      # 처음 + 한 번 더


def test_outer_html_never_swallows_forbidden_method_error():
    class ForbiddenCDP(FakeCDP):
        def send(self, method, params=None, timeout=None):
            raise raw_cdp.CDPForbiddenMethod("금지된 메서드")

    with pytest.raises(raw_cdp.CDPForbiddenMethod):
        raw_cdp.RawCDPPage(ForbiddenCDP(), sleep=lambda _s: None).outer_html()


def test_fetch_navigates_without_search_box():
    cdp = FakeCDP(html="<html>" + ("일반 페이지 " * 200) + "</html>")
    page = raw_cdp.RawCDPPage(cdp)

    page.fetch("https://example.com", settle_ms=0, scroll_wait_ms=0)

    assert cdp.params_for("Page.navigate")[0] == {"url": "https://example.com"}
    assert "Input.insertText" not in cdp.methods()


# ---------------------------------------------------------------- 사이트·검색어 해석
def test_site_and_keyword_from_url():
    assert raw_cdp.site_for_url("https://www.coupang.com/np/search?q=청소기") == "coupang"
    assert raw_cdp.site_for_url("https://m.coupang.com/nm/search") == "coupang"
    assert raw_cdp.site_for_url("https://search.shopping.naver.com/search/all?query=청소기") == "naver"
    assert raw_cdp.site_for_url("https://example.com") is None
    assert raw_cdp.keyword_from_url("https://www.coupang.com/np/search?q=%EC%B2%AD%EC%86%8C%EA%B8%B0") == "청소기"
    assert raw_cdp.keyword_from_url("https://search.shopping.naver.com/search/all?query=선풍기&sort=asc") == "선풍기"
    assert raw_cdp.keyword_from_url("https://example.com") == ""


def test_normalize_site_accepts_labels_and_urls():
    assert raw_cdp.normalize_site("쿠팡") == "coupang"
    assert raw_cdp.normalize_site("coupang") == "coupang"
    assert raw_cdp.normalize_site("naver_shopping") == "naver"
    assert raw_cdp.normalize_site("네이버 쇼핑") == "naver"
    assert raw_cdp.normalize_site("https://www.coupang.com/np/search?q=1") == "coupang"
    assert raw_cdp.normalize_site("") is None


def test_search_url_quotes_keyword():
    assert raw_cdp.SITES["coupang"].search_url("무선 청소기").endswith(
        "q=%EB%AC%B4%EC%84%A0%20%EC%B2%AD%EC%86%8C%EA%B8%B0&channel=user&listSize=36&page=1"
    )
    assert "sort=asc" in raw_cdp.SITES["naver"].search_url("청소기")


# ---------------------------------------------------------------- 탭·브라우저 종료
def test_page_target_prefers_blank_page(monkeypatch):
    targets = [
        {"type": "service_worker", "url": "https://x"},
        {"type": "page", "url": "https://www.coupang.com", "webSocketDebuggerUrl": "ws://a"},
        {"type": "page", "url": "about:blank", "webSocketDebuggerUrl": "ws://b"},
    ]
    monkeypatch.setattr(raw_cdp, "list_targets", lambda port, timeout=2.0: targets)

    assert raw_cdp.page_target(9515)["webSocketDebuggerUrl"] == "ws://b"


def test_page_target_opens_new_tab_when_none(monkeypatch):
    monkeypatch.setattr(raw_cdp, "list_targets", lambda port, timeout=2.0: [])
    created = {"ok": False, "calls": []}

    def fake_get_json(url, timeout=2.0, method="GET"):
        created["calls"].append((url, method))
        created["ok"] = True
        return {"type": "page", "webSocketDebuggerUrl": "ws://new"}

    monkeypatch.setattr(raw_cdp, "_get_json", fake_get_json)

    assert raw_cdp.page_target(9515)["webSocketDebuggerUrl"] == "ws://new"
    assert created["calls"][0][1] == "PUT"      # 최신 크롬은 PUT 으로만 새 탭을 연다


def test_close_browser_sends_browser_close(monkeypatch):
    class FakeConnection:
        instances = []

        def __init__(self, url, timeout=5.0):
            self.url = url
            self.timeout = timeout
            self.sent = []
            self.closed = False
            FakeConnection.instances.append(self)

        def connect(self):
            return self

        def send(self, method, params=None, timeout=None):
            self.sent.append((method, params))
            return {}

        def close(self):
            self.closed = True

    monkeypatch.setattr(raw_cdp, "_get_json", lambda url, timeout=2.0, method="GET": {
        "webSocketDebuggerUrl": "ws://127.0.0.1:9515/devtools/browser/ABC"
    })
    monkeypatch.setattr(raw_cdp, "CDPConnection", FakeConnection)

    assert raw_cdp.close_browser(9515) is True
    connection = FakeConnection.instances[0]
    assert connection.sent == [("Browser.close", None)]
    assert connection.closed is True


def test_close_browser_reports_failure_when_endpoint_missing(monkeypatch):
    monkeypatch.setattr(raw_cdp, "_get_json", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    assert raw_cdp.close_browser(9515) is False


# ---------------------------------------------------------------- 실제 WebSocket 서버와 통신
def test_websocket_client_talks_to_real_server():
    """표준을 구현한 websockets 서버와 실제 소켓으로 핸드셰이크·마스킹·큰 메시지를 주고받는다."""
    websockets = pytest.importorskip("websockets")
    import asyncio
    import threading

    ready = threading.Event()
    state = {}

    async def handler(ws):
        async for message in ws:
            if message == "큰 메시지":
                await ws.send("가" * 70000)
            else:
                await ws.send("echo:" + message)

    loop = asyncio.new_event_loop()

    async def serve():
        server = await websockets.serve(handler, "127.0.0.1", 0)
        state["server"] = server
        state["port"] = server.sockets[0].getsockname()[1]
        ready.set()
        await server.wait_closed()

    thread = threading.Thread(target=lambda: loop.run_until_complete(serve()), daemon=True)
    thread.start()
    assert ready.wait(10), "테스트 WebSocket 서버가 뜨지 않았습니다"

    client = raw_cdp.WebSocketClient(f"ws://127.0.0.1:{state['port']}/", timeout=10)
    try:
        client.connect()
        client.send_text("안녕")
        assert client.recv_text() == "echo:안녕"

        client.send_text("큰 메시지")          # 64비트 길이 프레임(210KB) 수신
        big = client.recv_text()
        assert len(big) == 70000
        assert big == "가" * 70000
    finally:
        client.close()
        loop.call_soon_threadsafe(state["server"].close)


def test_websocket_keeps_bytes_that_arrived_with_handshake():
    """101 응답 뒤에 첫 프레임이 같이 와도 잎어버리지 않고 다음 수신에서 읽는다."""
    sock = FakeSocket()
    client = raw_cdp.WebSocketClient("ws://127.0.0.1:9222/devtools/page/X", sock=sock)
    original_sendall = sock.sendall

    def sendall_then_answer(data):
        original_sendall(data)
        key = [line for line in data.decode("ascii").split("\r\n") if line.startswith("Sec-WebSocket-Key: ")][0]
        sock.incoming += _handshake_response(key.split(": ", 1)[1])
        sock.incoming += _server_text('{"id":1,"result":{"ok":true}}')

    sock.sendall = sendall_then_answer
    client.connect()

    assert client.recv_text() == '{"id":1,"result":{"ok":true}}'


# ---------------------------------------------------------------- 네이버 대안 경로
def test_site_for_url_recognizes_alternate_naver_routes():
    assert raw_cdp.site_for_url("https://search.naver.com/search.naver?where=nexearch&query=청소기") == "naver_search"
    assert raw_cdp.site_for_url("https://msearch.shopping.naver.com/search/all?query=청소기") == "naver_mobile"
    assert raw_cdp.site_for_url("https://search.shopping.naver.com/search/all?query=청소기") == "naver"
    assert raw_cdp.site_for_url("https://shopping.naver.com") == "naver"
    assert raw_cdp.keyword_from_url("https://search.naver.com/search.naver?where=nexearch&query=카이스+시티트럭") == "카이스 시티트럭"


def test_alternate_naver_search_urls():
    assert raw_cdp.SITES["naver_search"].search_url("청소기").startswith(
        "https://search.naver.com/search.naver?where=nexearch&query="
    )
    assert "sort=price_asc" in raw_cdp.SITES["naver_mobile"].search_url("청소기")
    assert raw_cdp.SITES["naver_search"].home == "https://www.naver.com"


def test_normalize_site_accepts_alternate_naver_names():
    assert raw_cdp.normalize_site("naver_search") == "naver_search"
    assert raw_cdp.normalize_site("통합검색") == "naver_search"
    assert raw_cdp.normalize_site("naver_nexearch") == "naver_search"
    assert raw_cdp.normalize_site("naver_mobile") == "naver_mobile"
    assert raw_cdp.normalize_site("모바일쇼핑") == "naver_mobile"
    assert raw_cdp.normalize_site("네이버 쇼핑") == "naver"


def test_on_search_results_url_tells_nexearch_home_apart():
    class UrlCDP:
        def __init__(self, url):
            self.url = url

        def send(self, method, params=None):
            return {"currentIndex": 0, "entries": [{"url": self.url}]}

        def close(self):
            pass

    spec = raw_cdp.SITES["naver_search"]
    results = "https://search.naver.com/search.naver?where=nexearch&query=%EC%B9%B4%EC%9D%B4%EC%8A%A4"
    assert raw_cdp.RawCDPPage(UrlCDP(results)).on_search_results_url(spec) is True
    assert raw_cdp.RawCDPPage(UrlCDP("https://www.naver.com/")).on_search_results_url(spec) is False
    assert raw_cdp.RawCDPPage(UrlCDP("https://nid.naver.com/nidlogin.login?mode=form")).on_search_results_url(spec) is False


def test_nexearch_search_waits_for_captcha_in_visible_window():
    """통합검색도 네이버이므로 확인 창이 뜨면 창이 보일 때 사람이 풀기를 기다린다."""
    cdp = FakeCDP(html=CAPTCHA_HTML)
    page = raw_cdp.RawCDPPage(cdp, sleep=lambda _s: None, headless=False)

    assert page._needs_captcha_wait(CAPTCHA_HTML, raw_cdp.SITES["naver_search"]) is True
    assert page._needs_captcha_wait(CAPTCHA_HTML, raw_cdp.SITES["naver_mobile"]) is True

    hidden = raw_cdp.RawCDPPage(cdp, sleep=lambda _s: None, headless=True)
    assert hidden._needs_captcha_wait(CAPTCHA_HTML, raw_cdp.SITES["naver_search"]) is False


def test_nexearch_search_flow_goes_home_then_types_keyword():
    html = "<html><body>" + ("쇼핑 결과 " * 200) + '"productName"' + "</body></html>"
    cdp = FakeCDP(html=html, input_nodes=[21], enter_url="https://search.naver.com/search.naver?where=nexearch&query=x")
    page = raw_cdp.RawCDPPage(cdp, sleep=lambda _s: None)

    page.search("naver_search", "카이스 시티트럭", settle_ms=0, submit_wait_ms=0, scroll=False)

    assert cdp.params_for("Page.navigate")[0] == {"url": "https://www.naver.com"}
    assert page.last_url.startswith("https://search.naver.com/search.naver")
    assert "Input.insertText" in cdp.methods()
