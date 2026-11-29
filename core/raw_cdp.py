"""설치된 실제 크롬을 '사람이 쓰는 것과 같은' 방식으로 조종하는 순수 CDP 클라이언트.

왜 필요한가
- Playwright 의 ``connect_over_cdp()`` 는 붙는 순간 ``Runtime.enable`` 과 유틸리티 스크립트
  (``Page.addScriptToEvaluateOnNewDocument`` 등)를 몰래 넣는다. 쿠팡(Akamai ``_abck``)과
  네이버 봇 탐지가 바로 이 사이드채널을 본다.
- 그래서 pip 패키지를 하나도 더 설치하지 않고, 표준 라이브러리(socket·hashlib·base64·struct·
  json·urllib.request)만으로 RFC 6455 WebSocket 을 열어 CDP 를 직접 주고받는다.

절대 쓰지 않는 메서드
    ``Runtime.enable``, ``Runtime.evaluate``, ``Page.addScriptToEvaluateOnNewDocument``
CDPConnection.send() 가 이 셋을 막는다 — 실수로도 나가지 않는다.

쓰는 메서드
    ``Page.enable``, ``Page.navigate``, ``Page.getNavigationHistory``,
    ``DOM.getDocument``, ``DOM.querySelector``, ``DOM.querySelectorAll``, ``DOM.getBoxModel``,
    ``DOM.focus``, ``DOM.getOuterHTML``, ``Input.insertText``, ``Input.dispatchKeyEvent``,
    ``Input.dispatchMouseEvent``(마우스 휠 스크롤), ``Browser.close``

사람처럼 검색하는 흐름(``RawCDPPage.search``)
1. 사이트 홈으로 이동 → 3초 대기(쿠키·JS 센서가 끝날 때까지)
2. ``DOM.getDocument`` → ``DOM.querySelectorAll`` 로 검색창 **후보를 모두** 모으고,
   화면에 보이는 요소(``DOM.getBoxModel`` 성공)를 앞세워 ``DOM.focus`` → ``Input.insertText``
   를 차례로 시도한다. ``DOM.focus`` 가 ``Element is not focusable`` 로 거부하면 다음 후보로 넘어간다.
3. 입력에 성공한 후보에서 ``Input.dispatchKeyEvent`` 로 Enter
4. 3.5초 대기 → 마우스 휠로 한 번 스크롤 → 1초 대기
5. ``DOM.getDocument(depth=-1)`` + ``DOM.getOuterHTML`` 로 화면 전체 HTML 을 읽어 돌려준다
검색창 후보가 없거나 **모든 후보에서 포커스·입력이 실패하면** 예외로 끝내지 않고
검색 주소(``fallback_url``)로 직접 이동한다(폴백, ``used_search_url_fallback=True``).
Enter 를 믿었는데 결과가 열리지 않았을 때도 같은 폴백을 한 번 쓴다:
``Page.getNavigationHistory`` 로 **지금 주소**를 확인해 검색 결과 주소로 넘어가지 않았으면(홈에 머물렀거나
로그인 화면 등 다른 곳으로 튀었으면) 검색 주소로 직접 이동하고, 주소는 결과인데 결과 표시가 없으면
(개편된 화면 구조) 한 번 더 같은 주소로 들어가 본다.

느린 페이지(쿠팡)에서 시간 초과로 버리지 않기
쿠팡은 이미지·추적 스크립트가 늦게 끝나 문서가 무겁고, 브라우저가 HTML 을 만들어 보내기까지
20~30초 넘게 조용할 때가 있다. 그래서 ① 문서 트리는 루트만(``depth=0``) 받고
``DOM.getOuterHTML`` 로 HTML 만 받아 응답을 가볍게 하며, ② HTML 읽기에는 더 넉넉한
응답 여유(``HTML_READ_TIMEOUT``)를 주고, ③ 응답이 한 번 늦어도(수신 시간 초과) 소켓을
그대로 둔 채 한 번 더 기다린다(``CDPConnection.send``·``RawCDPPage.outer_html``).
Enter 뒤 결과 표시가 아직 없으면 잠깐 기다렸다 몇 번 더 읽어(``_settle_results``) 느린
렌더링을 기다리며, 그래도 HTML 이 이미 읽혔다면 시간 초과 오류로 버리지 않고 그 HTML 을 쓴다.

네이버 '자동 접속 확인'(CAPTCHA)
``--headless=new`` 로 숨긴 창에서는 네이버 쇼핑이 거의 항상 확인 창을 띄운다. 그래서 기본값은
창 보이기(``headless=False``)이고, 창이 보이는 상태에서 확인 창이 감지되면 바로 실패하지 않고
최대 45초 동안 2초 간격으로 DOM 을 다시 읽으며 사용자가 한 번 클릭해 통과하기를 기다린다
(``_wait_for_captcha_pass``). 결과 마커가 뜨거나 확인 창이 사라지면 즉시 그 HTML 을 돌려준다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import socket
import struct
import time
import urllib.request
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import parse_qs, quote, urlparse

log = logging.getLogger(__name__)

#: 이 클라이언트가 절대 보내면 안 되는 CDP 메서드(봇 탐지의 사이드채널).
FORBIDDEN_METHODS = (
    "Runtime.enable",
    "Runtime.evaluate",
    "Page.addScriptToEvaluateOnNewDocument",
)

#: 탐지 우회용으로만 쓰는, 허용된 메서드 목록(테스트·문서용).
ALLOWED_METHODS = (
    "Page.enable",
    "Page.navigate",
    "Page.getNavigationHistory",
    "DOM.getDocument",
    "DOM.querySelector",
    "DOM.querySelectorAll",
    "DOM.getBoxModel",
    "DOM.focus",
    "DOM.getOuterHTML",
    "Input.insertText",
    "Input.dispatchKeyEvent",
    "Input.dispatchMouseEvent",
    "Browser.close",
)

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

#: 홈에서 검색창에 입력하고 Enter 를 누른 뒤 기다리는 시간(밀리초).
HOME_SETTLE_MS = 3000
SUBMIT_WAIT_MS = 3500
SCROLL_WAIT_MS = 1000

#: 네이버 '자동 접속 확인'(CAPTCHA)을 알아보는 문구.
CAPTCHA_MARKERS = ("자동 접속 확인", "보안 확인", "captcha")

#: 창이 보이는 상태에서 CAPTCHA 가 떴을 때, 사람이 한 번 풀 때까지 기다리는 시간(초)과 확인 간격(초).
CAPTCHA_WAIT_SECONDS = 45.0
CAPTCHA_POLL_SECONDS = 2.0

#: 브라우저 응답을 기다리는 여유(초). 연결할 때 정한 값이 기본이다.
RESPONSE_TIMEOUT = 60.0
#: HTML 읽기(DOM.getDocument + DOM.getOuterHTML) 전용 여유(초).
#: 쿠팡은 문서가 무거워 응답이 20~30초 넘게 늦을 때가 있어 넉넉히 잡는다.
HTML_READ_TIMEOUT = 90.0
#: 응답이 한 번 끊겨도(수신 시간 초과) 처음부터 다시 보내지 않고 **받기만** 한 번 더 한다.
RECV_RETRIES = 1
#: HTML 을 다시 읽기 전 잠깐 쉬는 시간(밀리초).
HTML_RETRY_WAIT_MS = 1500
#: Enter 뒤 결과 표시가 아직 없을 때 다시 읽어 보는 횟수와 간격(밀리초).
RESULT_RECHECK_TRIES = 3
RESULT_RECHECK_MS = 2500


class RawCDPError(Exception):
    """순수 CDP 클라이언트로 페이지를 다루지 못했을 때. 한국어 메시지를 담는다."""


class CDPForbiddenMethod(RawCDPError):
    """봇 탐지에 걸리는 금지 메서드를 보내려 했을 때."""


class CDPProtocolError(RawCDPError):
    """CDP 가 오류 응답을 돌려줬을 때."""


class CDPTimeout(RawCDPError):
    """브라우저가 제때 응답하지 않았을 때(소켓 수신 시간 초과).

    페이지가 무거워 브라우저가 아직 HTML 을 만들고 있는 경우가 많다. 이 오류는
    '실패'가 아니라 '아직'일 수 있으므로 부르는 쪽이 한 번 더 기다려 볼 수 있게 따로 둔다.
    """


# ---------------------------------------------------------------- RFC 6455 WebSocket
def websocket_key() -> str:
    """Sec-WebSocket-Key 로 쓸 무작위 16바이트(base64)."""
    return base64.b64encode(os.urandom(16)).decode("ascii")


def accept_for(key: str) -> str:
    """서버가 돌려줘야 하는 Sec-WebSocket-Accept 값."""
    digest = hashlib.sha1((str(key) + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def build_handshake(host: str, port: int, path: str, key: str) -> bytes:
    """WebSocket 업그레이드 요청(HTTP/1.1). Origin 헤더는 넣지 않는다(크롬이 거부한다)."""
    if not str(path).startswith("/"):
        path = "/" + str(path)
    lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}:{int(port)}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
        "",
        "",
    ]
    return "\r\n".join(lines).encode("ascii")


def parse_ws_url(url: str) -> tuple[str, int, str, bool]:
    """ws://host:port/path → (host, port, path, secure)."""
    parsed = urlparse(str(url))
    if parsed.scheme not in ("ws", "wss"):
        raise RawCDPError(f"WebSocket 주소가 아닙니다: {url}")
    secure = parsed.scheme == "wss"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if secure else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    return host, int(port), path, secure


def encode_frame(payload: bytes | str, opcode: int = OP_TEXT, fin: bool = True, mask_key: bytes | None = None) -> bytes:
    """클라이언트 → 서버 프레임. 클라이언트는 반드시 마스킹한다(RFC 6455)."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    first = (0x80 if fin else 0x00) | (int(opcode) & 0x0F)
    length = len(payload)
    header = bytearray([first])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header += struct.pack("!H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack("!Q", length)
    key = mask_key if mask_key is not None else os.urandom(4)
    key = bytes(key)[:4]
    header += key
    masked = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return bytes(header) + masked


def unmask(payload: bytes, key: bytes) -> bytes:
    """서버 → 클라이언트 프레임의 마스크를 푼다."""
    if not key:
        return bytes(payload)
    key = bytes(key)[:4]
    return bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))


def parse_frame(data: bytes) -> tuple[bool, int, bytes, int]:
    """메모리에 있는 바이트에서 프레임 하나를 읽는다 → (fin, opcode, payload, 길이).

    테스트와 검증용. 실제 수신은 :class:`_Reader` 가 소켓에서 필요한 만큼만 읽는다.
    """
    raw = bytes(data)
    if len(raw) < 2:
        raise RawCDPError("WebSocket 프레임이 너무 짧습니다.")
    fin = bool(raw[0] & 0x80)
    opcode = raw[0] & 0x0F
    masked = bool(raw[1] & 0x80)
    length = raw[1] & 0x7F
    index = 2
    if length == 126:
        if len(raw) < index + 2:
            raise RawCDPError("WebSocket 프레임 길이 정보가 모자랍니다.")
        length = struct.unpack("!H", raw[index:index + 2])[0]
        index += 2
    elif length == 127:
        if len(raw) < index + 8:
            raise RawCDPError("WebSocket 프레임 길이 정보가 모자랍니다.")
        length = struct.unpack("!Q", raw[index:index + 8])[0]
        index += 8
    key = b""
    if masked:
        key = raw[index:index + 4]
        index += 4
    payload = raw[index:index + length]
    consumed = index + length
    return fin, opcode, unmask(payload, key), consumed


class _Reader:
    """소켓에서 정확히 n바이트를 읽어 주는 버퍼."""

    def __init__(self, sock, chunk_size: int = 65536):
        self.sock = sock
        self.chunk_size = int(chunk_size)
        self.buffer = bytearray()

    def read_exact(self, count: int) -> bytes:
        while len(self.buffer) < count:
            try:
                chunk = self.sock.recv(self.chunk_size)
            except socket.timeout as exc:
                # 이미 받은 조각(self.buffer)은 그대로 둔다 — 다시 기다리면 이어서 읽을 수 있다.
                raise CDPTimeout("브라우저 응답을 기다리다 시간이 초과했습니다.") from exc
            except OSError as exc:
                raise RawCDPError(f"브라우저와의 연결이 끊어졌습니다: {exc}") from exc
            if not chunk:
                raise RawCDPError("브라우저와의 연결이 끊어졌습니다(크롬이 닫혔을 수 있습니다).")
            self.buffer += chunk
        out = bytes(self.buffer[:count])
        del self.buffer[:count]
        return out

    def read_frame(self) -> tuple[bool, int, bytes]:
        head = self.read_exact(2)
        fin = bool(head[0] & 0x80)
        opcode = head[0] & 0x0F
        masked = bool(head[1] & 0x80)
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self.read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self.read_exact(8))[0]
        key = self.read_exact(4) if masked else b""
        payload = self.read_exact(length) if length else b""
        return fin, opcode, unmask(payload, key)


def read_handshake_response(sock, limit: int = 65536) -> bytes:
    """101 Switching Protocols 응답 헤더가 끝날 때까지 읽는다."""
    data = bytearray()
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise RawCDPError("브라우저가 WebSocket 연결을 거절했습니다.")
        data += chunk
        if len(data) > limit:
            raise RawCDPError("브라우저의 WebSocket 응답이 너무 깁니다.")
    return bytes(data)


def parse_http_response(response: bytes) -> tuple[int, dict]:
    """HTTP 응답 → (상태 코드, 소문자 헤더 사전)."""
    text = response.decode("iso-8859-1", "replace")
    lines = text.split("\r\n")
    status_line = lines[0] if lines else ""
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        raise RawCDPError(f"브라우저의 응답을 이해하지 못했습니다: {status_line[:80]}")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line or ":" not in line:
            continue
        name, value = line.split(":", 1)
        headers[name.strip().lower()] = value.strip()
    return int(parts[1]), headers


class WebSocketClient:
    """RFC 6455 클라이언트(텍스트 메시지 전용). 크롬 DevTools 엔드포인트에 붙는다."""

    def __init__(self, url: str, timeout: float = RESPONSE_TIMEOUT, sock=None):
        self.url = str(url)
        self.timeout = float(timeout)
        self.sock = sock
        self._reader: _Reader | None = None
        self._closed = False
        self._fragments: list[bytes] = []
        self._fragment_opcode = OP_TEXT
        self.handshake_key = ""

    # -------------------------------------------------------------- 연결
    def connect(self):
        host, port, path, secure = parse_ws_url(self.url)
        if secure:
            raise RawCDPError("wss(보안 WebSocket)는 이 클라이언트에서 지원하지 않습니다.")
        if self.sock is None:
            try:
                self.sock = socket.create_connection((host, port), timeout=self.timeout)
            except OSError as exc:
                raise RawCDPError(f"브라우저에 연결하지 못했습니다: {exc}") from exc
        try:
            self.sock.settimeout(self.timeout)
        except Exception:
            pass
        self.handshake_key = websocket_key()
        self.sock.sendall(build_handshake(host, port, path, self.handshake_key))
        response = read_handshake_response(self.sock)
        # 헤더 뒤에 첫 프레임의 앞부분이 같이 왔을 수 있으므로 버리지 않고 넘긴다.
        header, _, leftover = response.partition(b"\r\n\r\n")
        status, headers = parse_http_response(header + b"\r\n\r\n")
        if status != 101:
            raise RawCDPError(f"브라우저가 WebSocket 연결을 거절했습니다(HTTP {status}).")
        expected = accept_for(self.handshake_key)
        if headers.get("sec-websocket-accept") != expected:
            raise RawCDPError("브라우저의 WebSocket 응답 확인값이 맞지 않습니다.")
        self._reader = _Reader(self.sock)
        if leftover:
            self._reader.buffer += leftover
        return self

    def set_timeout(self, seconds: float) -> None:
        """수신 여유(초)를 바꾼다 — 무거운 페이지를 읽을 때만 늘려 쓴다."""
        try:
            self.timeout = max(0.5, float(seconds))
        except (TypeError, ValueError):
            return
        if self.sock is not None:
            try:
                self.sock.settimeout(self.timeout)
            except Exception:
                pass

    # -------------------------------------------------------------- 송수신
    def send_text(self, text: str) -> None:
        if self.sock is None:
            raise RawCDPError("WebSocket 이 연결되어 있지 않습니다.")
        try:
            self.sock.sendall(encode_frame(text, OP_TEXT))
        except OSError as exc:
            raise RawCDPError(f"브라우저로 보내지 못했습니다: {exc}") from exc

    def recv_text(self) -> str:
        """텍스트 메시지 하나를 받는다. 핑은 자동으로 퐁, 조각은 이어 붙인다."""
        if self._reader is None:
            raise RawCDPError("WebSocket 이 연결되어 있지 않습니다.")
        while True:
            fin, opcode, payload = self._reader.read_frame()
            if opcode == OP_PING:
                self._send_control(OP_PONG, payload)
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                self._closed = True
                raise RawCDPError(f"브라우저가 연결을 닫았습니다(code={code}).")
            if opcode in (OP_TEXT, OP_BINARY):
                self._fragments = [payload]
                self._fragment_opcode = opcode
            elif opcode == OP_CONTINUATION:
                if not self._fragments:
                    continue
                self._fragments.append(payload)
            else:  # 알 수 없는 제어 프레임은 무시한다
                continue
            if not fin:
                continue
            data = b"".join(self._fragments)
            self._fragments = []
            return data.decode("utf-8", "replace")

    def _send_control(self, opcode: int, payload: bytes = b"") -> None:
        if self.sock is None:
            return
        try:
            self.sock.sendall(encode_frame(payload, opcode))
        except OSError:
            pass

    def close(self) -> None:
        if self._closed or self.sock is None:
            self._closed = True
            return
        try:
            self.sock.sendall(encode_frame(struct.pack("!H", 1000), OP_CLOSE))
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
        self._closed = True


# ---------------------------------------------------------------- CDP 연결
class CDPConnection:
    """CDP 메시지(id/method/params)를 주고받고, 응답 id 가 맞을 때까지 이벤트는 버린다."""

    def __init__(self, ws_url: str | None = None, timeout: float = RESPONSE_TIMEOUT, client: WebSocketClient | None = None):
        self.ws_url = ws_url
        self.timeout = float(timeout)
        self.client = client or WebSocketClient(str(ws_url), timeout=self.timeout)
        self._next_id = 0
        #: 실제로 보낸 메서드 이름(테스트·진단용 — 금지 메서드가 없음을 확인한다).
        self.sent_methods: list[str] = []
        self.events: list[dict] = []
        #: 응답이 늦어 '받기'를 다시 한 횟수(진단·보고용).
        self.timeout_recoveries = 0

    def connect(self) -> "CDPConnection":
        self.client.connect()
        return self

    def set_timeout(self, seconds: float) -> None:
        """이 연결의 **소켓 수신 대기**만 바꾼다(HTML 처럼 무거운 응답을 기다릴 때).

        명령별 응답 여유(``self.timeout``)는 그대로 두어, 다음 명령이 지나치게 오래
        매달리지 않게 한다.
        """
        try:
            seconds = max(0.5, float(seconds))
        except (TypeError, ValueError):
            return
        setter = getattr(self.client, "set_timeout", None)
        if callable(setter):
            setter(seconds)

    def send(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        if method in FORBIDDEN_METHODS:
            raise CDPForbiddenMethod(f"'{method}' 는 봇 탐지에 걸리므로 보내지 않습니다.")
        self._next_id += 1
        message: dict = {"id": self._next_id, "method": method}
        if params:
            message["params"] = params
        self.sent_methods.append(method)
        self.client.send_text(json.dumps(message, ensure_ascii=False))

        budget = float(timeout if timeout is not None else self.timeout)
        deadline = time.time() + budget
        retries = 0
        while True:
            try:
                raw = self.client.recv_text()
            except CDPTimeout as exc:
                # 브라우저가 아직 답을 만들고 있을 수 있다. 메시지를 다시 보내지 않고
                # (같은 동작을 두 번 하지 않도록) 한 번만 더 기다려 본다.
                retries += 1
                if retries > RECV_RETRIES:
                    raise CDPTimeout(
                        f"브라우저 응답을 기다리다 시간이 초과했습니다({method})."
                    ) from exc
                self.timeout_recoveries += 1
                log.warning("%s 응답이 늦습니다 — %.0f초 더 기다려 봅니다.", method, budget)
                deadline = time.time() + budget
                continue
            except socket.timeout as exc:  # pragma: no cover - 소켓 타임아웃
                raise CDPTimeout(f"브라우저 응답이 없습니다({method}).") from exc
            try:
                reply = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(reply, dict):
                continue
            if reply.get("id") != self._next_id:
                if reply.get("method"):
                    self.events.append(reply)
                    if len(self.events) > 200:
                        del self.events[:100]
                if time.time() >= deadline:
                    raise CDPTimeout(f"브라우저 응답이 없습니다({method}).")
                continue
            if "error" in reply:
                error = reply.get("error") or {}
                raise CDPProtocolError(
                    f"{method} 실패: {error.get('message') or error}"
                )
            return reply.get("result") or {}

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 대상(target) 찾기
def _get_json(url: str, timeout: float = 2.0, method: str = "GET"):
    request = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
    return json.loads(body.decode("utf-8", "replace"))


def list_targets(port: int, timeout: float = 2.0) -> list[dict]:
    """``/json/list`` — 크롬이 열어 둔 탭 목록."""
    data = _get_json(f"http://127.0.0.1:{int(port)}/json/list", timeout=timeout)
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def page_target(port: int, timeout: float = 15.0) -> dict:
    """페이지 탭 하나의 target 정보(webSocketDebuggerUrl 포함). 없으면 하나 연다."""
    deadline = time.time() + max(0.5, float(timeout))
    last_error = ""
    while time.time() < deadline:
        try:
            targets = list_targets(port)
        except Exception as exc:
            last_error = str(exc)
            time.sleep(0.25)
            continue
        pages = [target for target in targets if target.get("type") == "page"]
        if pages:
            # about:blank 로 열린 빈 탭을 우선 쓴다(첫 탭).
            for target in pages:
                if str(target.get("url", "")).startswith("about:"):
                    return target
            return pages[0]
        try:
            created = _get_json(f"http://127.0.0.1:{int(port)}/json/new?about:blank", timeout=2.0, method="PUT")
            if isinstance(created, dict) and created.get("webSocketDebuggerUrl"):
                return created
        except Exception as exc:
            last_error = str(exc)
        time.sleep(0.25)
    raise RawCDPError(f"크롬에서 페이지 탭을 찾지 못했습니다. {last_error}".strip())


def close_browser(port: int, timeout: float = 5.0) -> bool:
    """브라우저 수준 연결로 Browser.close 를 보낸다(쿠키를 저장하고 정상 종료)."""
    try:
        version = _get_json(f"http://127.0.0.1:{int(port)}/json/version", timeout=2.0)
        ws_url = version.get("webSocketDebuggerUrl") if isinstance(version, dict) else None
        if not ws_url:
            return False
        connection = CDPConnection(ws_url, timeout=timeout)
        connection.connect()
        try:
            connection.send("Browser.close", timeout=timeout)
        finally:
            connection.close()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 사이트 규격
@dataclass(frozen=True)
class SiteSpec:
    key: str
    home: str
    search: str
    selectors: tuple[str, ...]
    result_markers: tuple[str, ...]
    hosts: tuple[str, ...]
    #: 검색 결과 화면의 주소에 들어 있는 문자열(지금 주소가 결과인지 확인할 때).
    result_url_markers: tuple[str, ...] = ()

    def search_url(self, keyword: str) -> str:
        return self.search.format(q=quote(str(keyword).strip()))


SITES: dict[str, SiteSpec] = {
    "coupang": SiteSpec(
        key="coupang",
        home="https://www.coupang.com",
        search="https://www.coupang.com/np/search?q={q}&channel=user&listSize=36&page=1",
        selectors=('input[name="q"]', "input.headerSearchKeyword", "input#headerSearchKeyword"),
        result_markers=("search-product", "/vp/products/"),
        hosts=("coupang.com",),
        result_url_markers=("/np/search", "/vp/products", "/np/categories"),
    ),
    #: 통합검색이 확인 창(CAPTCHA)·접근 제한으로 막혔을 때만 쓰는 폴백 경로.
    #: 모바일 쇼핑(msearch)이 데스크톱 쇼핑과 같은 상품 목록을 준다.
    "naver_mobile": SiteSpec(
        key="naver_mobile",
        home="https://msearch.shopping.naver.com",
        search="https://msearch.shopping.naver.com/search/all?query={q}&sort=price_asc",
        selectors=('input[type="search"]', 'input[placeholder*="검색"]', 'input[name="query"]'),
        result_markers=('"productName"', '"productTitle"', "/catalog/", "nv_mid="),
        hosts=("msearch.shopping.naver.com",),
        result_url_markers=("msearch.shopping.naver.com/search", "/search/all"),
    ),
    #: 네이버 통합검색(search.naver.com)의 쇼핑 영역 — 2026-11-29부터 네이버 조회의 1순위다.
    #: 쇼핑 검색 화면과 달리 '자동 접속 확인(CAPTCHA)'을 거의 띄우지 않아 기다림 없이 읽힌다.
    "naver_search": SiteSpec(
        key="naver_search",
        home="https://www.naver.com",
        search="https://search.naver.com/search.naver?where=nexearch&query={q}",
        selectors=('input#query', 'input[name="query"]', 'input[title*="검색어"]', 'input[class*="search_input"]'),
        result_markers=('"productName"', "nv_mid=", "searchGate"),
        hosts=("search.naver.com",),
        result_url_markers=("search.naver.com/search", "where=nexearch"),
    ),
    "naver": SiteSpec(
        key="naver",
        home="https://shopping.naver.com",
        search="https://search.shopping.naver.com/search/all?query={q}&sort=asc",
        selectors=('input[title="검색어 입력"]', 'input[placeholder*="검색"]', 'input[class*="searchInput"]'),
        result_markers=('"productTitle"', "/catalog/", "productTitle"),
        hosts=("shopping.naver.com", "search.shopping.naver.com", "naver.com"),
        result_url_markers=("search.shopping.naver.com/search", "/search/all", "/ns/search"),
    ),
}

#: 네이버 안에서도 검색 경로를 골라 부를 수 있는 이름들(통합검색·모바일 쇼핑).
NAVER_ALTERNATE_SITES = ("naver_search", "naver_mobile")

#: 쿠팡·네이버 쇼핑 말고도 점검 설정에 쓰일 수 있는 별칭.
SITE_ALIASES = {
    "coupang": "coupang",
    "쿠팡": "coupang",
    "naver": "naver",
    "naver_shopping": "naver",
    "naver-shopping": "naver",
    "naver_shopping_search": "naver",
    "naver_search": "naver_search",
    "naver_nexearch": "naver_search",
    "nexearch": "naver_search",
    "통합검색": "naver_search",
    "네이버통합검색": "naver_search",
    "naver_mobile": "naver_mobile",
    "naver_mobile_shopping": "naver_mobile",
    "msearch": "naver_mobile",
    "모바일쇼핑": "naver_mobile",
    "네이버": "naver",
    "네이버쇼핑": "naver",
    "네이버 쇼핑": "naver",
}


def normalize_site(site: str | None) -> str | None:
    """'coupang'/'쿠팡'/'naver_shopping'/주소 → 규격 키('coupang'·'naver')."""
    text = str(site or "").strip()
    if not text:
        return None
    key = SITE_ALIASES.get(text.lower().replace(" ", "_")) or SITE_ALIASES.get(text)
    if key:
        return key
    guessed = site_for_url(text)
    return guessed


def site_for_url(url: str) -> str | None:
    """주소만 보고 어느 사이트인지 알아낸다."""
    try:
        host = (urlparse(str(url)).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    for spec in SITES.values():
        for suffix in spec.hosts:
            if host == suffix or host.endswith("." + suffix):
                return spec.key
    return None


def keyword_from_url(url: str) -> str:
    """검색 주소에서 검색어를 꺼낸다(``q``/``query``)."""
    try:
        query = parse_qs(urlparse(str(url)).query)
    except ValueError:
        return ""
    for name in ("q", "query", "keyword"):
        values = query.get(name)
        if values and str(values[0]).strip():
            return str(values[0]).strip()
    return ""


def looks_like_captcha(html: str) -> bool:
    """HTML 앞부분에 네이버 '자동 접속 확인'(CAPTCHA) 문구가 있는지.

    띄어쓰기·대소문자가 달라도 잡히도록 공백을 지우고 비교한다.
    """
    head = (html or "")[:5000]
    compact = "".join(head.split()).lower()
    return any("".join(marker.split()).lower() in compact for marker in CAPTCHA_MARKERS)


# ---------------------------------------------------------------- 페이지 조종
class RawCDPPage:
    """페이지 탭 하나를 CDP 로 다룬다(사람 입력 흉내 + HTML 읽기)."""

    def __init__(
        self,
        connection: CDPConnection | None = None,
        port: int | None = None,
        timeout: float = 60.0,
        sleep=time.sleep,
        headless: bool = True,
        captcha_wait_seconds: float = CAPTCHA_WAIT_SECONDS,
        captcha_poll_seconds: float = CAPTCHA_POLL_SECONDS,
        on_captcha=None,
    ):
        self.connection = connection
        self.port = int(port) if port is not None else None
        self.timeout = float(timeout)
        self._sleep = sleep
        self._page_enabled = False
        #: 검색창 입력 대신 검색 주소로 직접 들어간 경우 True(진단·보고용).
        self.used_search_url_fallback = False
        #: 마지막으로 확인한 화면 주소(진단·보고용). ``Page.getNavigationHistory`` 로 읽는다.
        self.last_url = ""
        #: 창을 숨겼는지(headless). 숨긴 창에서는 확인 창을 풀 수 없으므로 기다릴 이유가 없다.
        self.headless = bool(headless)
        #: 확인 창이 떴을 때 사람이 풀 때까지 기다리는 시간·확인 간격(초).
        self.captcha_wait_seconds = float(captcha_wait_seconds)
        self.captcha_poll_seconds = max(0.1, float(captcha_poll_seconds))
        #: 확인 창을 기다리기 시작할 때 부를 콜백(인자: 기다리는 초). 화면·로그 안내용.
        self.on_captcha = on_captcha
        #: 확인 창을 기다리는 중인지, 기다려서 통과됐었는지(진단·보고용).
        self.captcha_waiting = False
        self.waited_for_captcha = False
        self.captcha_passed = False

    # ------------------------------------------------------------ 열기
    @classmethod
    def open_port(
        cls,
        port: int,
        timeout: float = 60.0,
        sleep=time.sleep,
        headless: bool = True,
        captcha_wait_seconds: float = CAPTCHA_WAIT_SECONDS,
        captcha_poll_seconds: float = CAPTCHA_POLL_SECONDS,
        on_captcha=None,
    ) -> "RawCDPPage":
        """``127.0.0.1:{port}`` 의 크롬 페이지 탭에 WebSocket 으로 붙는다."""
        target = page_target(port, timeout=min(max(timeout, 5.0), 20.0))
        ws_url = target.get("webSocketDebuggerUrl")
        if not ws_url:
            raise RawCDPError("페이지 탭의 WebSocket 주소를 받지 못했습니다.")
        connection = CDPConnection(str(ws_url), timeout=timeout)
        connection.connect()
        return cls(
            connection,
            port=port,
            timeout=timeout,
            sleep=sleep,
            headless=headless,
            captcha_wait_seconds=captcha_wait_seconds,
            captcha_poll_seconds=captcha_poll_seconds,
            on_captcha=on_captcha,
        )

    # ------------------------------------------------------------ 기본 동작
    def _send(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        if self.connection is None:
            raise RawCDPError("CDP 연결이 없습니다.")
        if timeout is not None:
            return self.connection.send(method, params, timeout=timeout)
        return self.connection.send(method, params)

    def _set_response_timeout(self, seconds: float) -> None:
        """이 페이지와의 응답 여유를 바꾼다(연결이 늦은 응답을 기다릴 수 있게)."""
        setter = getattr(self.connection, "set_timeout", None)
        if callable(setter):
            try:
                setter(float(seconds))
            except Exception:
                pass

    def navigate(self, url: str) -> dict:
        """페이지 이동. 첫 이동 전에만 Page.enable 을 켠다."""
        if not self._page_enabled:
            self._send("Page.enable")
            self._page_enabled = True
        return self._send("Page.navigate", {"url": str(url)})

    def current_url(self) -> str:
        """지금 화면의 주소(``Page.getNavigationHistory`` 의 현재 항목).

        ``Page.getNavigationHistory`` 는 봇 탐지의 사이드채널이 아닌 일반 메서드다(``ALLOWED_METHODS``).
        주소를 읽지 못하면 빈 문자열을 돌려줄 뿐 예외를 내지 않는다(검색은 계속된다).
        """
        try:
            result = self._send("Page.getNavigationHistory")
        except RawCDPError:
            return ""
        entries = result.get("entries") or []
        try:
            index = int(result.get("currentIndex") or 0)
        except (TypeError, ValueError):
            index = 0
        url = ""
        if 0 <= index < len(entries) and isinstance(entries[index], dict):
            url = str(entries[index].get("url") or "")
        self.last_url = url
        return url

    def on_search_results_url(self, spec: SiteSpec) -> bool:
        """지금 주소가 **검색 결과** 화면인가(홈·로그인 화면에 머물렀는지 구분).

        주소를 읽지 못했으면 True 를 돌려준다 — 모르는 채로 다시 이동해 화면을 잃지 않도록
        판단은 HTML(결과 표시) 쪽에 맡긴다.
        """
        url = self.current_url()
        if not url:
            return True
        lowered = url.lower()
        if lowered.startswith("about:"):
            return False
        if spec.key.startswith("naver") and ("nid.naver.com" in lowered or "/login" in lowered):
            return False
        if spec.result_url_markers and not any(marker in lowered for marker in spec.result_url_markers):
            return False
        return True

    def document_root(self, depth: int = 0, timeout: float | None = None) -> int:
        """문서 노드 id."""
        result = self._send("DOM.getDocument", {"depth": int(depth), "pierce": False}, timeout=timeout)
        root = result.get("root") or {}
        node_id = root.get("nodeId")
        if not node_id:
            raise RawCDPError("페이지 문서를 읽지 못했습니다.")
        return int(node_id)

    def find_nodes(self, selectors: Iterable[str]) -> list[int]:
        """CSS 선택자들에 맞는 **모든** 요소의 nodeId(선택자 순서, 중복 없음).

        같은 검색창이 여러 선택자에 걸리거나, 화면에 숨은 복제 검색창이 첫 번째로
        잡히는 사이트가 있어서(네이버 쇼핑) 하나만 고르지 않고 후보를 모두 모은다.
        """
        root = self.document_root(depth=0)
        found: list[int] = []
        seen: set[int] = set()
        for selector in selectors:
            try:
                result = self._send("DOM.querySelectorAll", {"nodeId": root, "selector": selector})
            except CDPProtocolError:
                continue  # 잘못된 선택자는 건너뛴다
            for node_id in result.get("nodeIds") or []:
                try:
                    value = int(node_id)
                except (TypeError, ValueError):
                    continue
                if value and value not in seen:
                    seen.add(value)
                    found.append(value)
        return found

    def find_node(self, selectors: Iterable[str]) -> int:
        """CSS 선택자들 중 처음으로 찾히는 요소의 nodeId(없으면 0). 호환용."""
        nodes = self.find_nodes(selectors)
        return nodes[0] if nodes else 0

    def visible_nodes(self, node_ids: Iterable[int]) -> list[int]:
        """후보 중 화면에 보이는 요소(``DOM.getBoxModel`` 성공)를 앞으로 보낸 목록.

        숨은 검색창이 ``Element is not focusable`` 로 거부되어도 보이는 검색창을
        먼저 만나도록 순서만 바꾼다(보이지 않는 후보도 버리지 않고 뒤에 남긴다).
        """
        ids = [int(node_id) for node_id in node_ids if node_id]
        if not ids or self.connection is None:
            return ids
        visible: list[int] = []
        hidden: list[int] = []
        for node_id in ids:
            try:
                self._send("DOM.getBoxModel", {"nodeId": int(node_id)})
            except CDPProtocolError:
                hidden.append(node_id)
                continue
            visible.append(node_id)
        return visible + hidden

    def focus(self, node_id: int) -> None:
        self._send("DOM.focus", {"nodeId": int(node_id)})

    def type_into_candidate(self, selectors: Iterable[str], text: str) -> int:
        """검색창 후보를 차례로 시도해 글자를 넣는다. 성공한 후보의 nodeId(전부 실패하면 0).

        ``DOM.focus`` 가 ``Element is not focusable`` 같은 오류(``CDPProtocolError``)를
        내면 그 후보는 건너뛰고 다음 후보로 간다. 브라우저 연결 자체가 끊긴 오류는
        후보를 바꿔도 풀리지 않으므로 그대로 올린다.
        """
        for node_id in self.visible_nodes(self.find_nodes(selectors)):
            try:
                self.focus(node_id)
                self.insert_text(text)
            except CDPProtocolError:
                continue
            return int(node_id)
        return 0

    def insert_text(self, text: str) -> None:
        """포커스된 입력창에 사람이 타이핑하듯 글자를 넣는다."""
        self._send("Input.insertText", {"text": str(text)})

    def press_enter(self) -> None:
        """Enter 키 keyDown/keyUp — 검색창의 기본 동작(검색)을 그대로 부른다."""
        base = {
            "key": "Enter",
            "code": "Enter",
            "windowsVirtualKeyCode": 13,
            "nativeVirtualKeyCode": 13,
        }
        self._send("Input.dispatchKeyEvent", {**base, "type": "keyDown", "text": "\r", "unmodifiedText": "\r"})
        self._send("Input.dispatchKeyEvent", {**base, "type": "keyUp"})

    def scroll(self, delta_y: int = 1500, x: int = 400, y: int = 400) -> None:
        """마우스 휠 한 번(사람이 화면을 살짝 내리는 동작)."""
        self._send(
            "Input.dispatchMouseEvent",
            {"type": "mouseWheel", "x": int(x), "y": int(y), "deltaX": 0, "deltaY": int(delta_y)},
        )

    def outer_html(self, timeout: float | None = None, retries: int = RECV_RETRIES) -> str:
        """화면 전체 HTML.

        쿠팡처럼 무거운 페이지는 브라우저가 HTML 을 만들어 보내기까지 20~30초 넘게 조용하다.
        그래서
        ① 문서 트리는 루트만(``depth=0``) 받고 ``DOM.getOuterHTML`` 로 HTML 만 받는다 —
           ``depth=-1`` 로 트리 전체를 받으면 응답이 수 MB 로 커져 '브라우저 응답을 기다리다
           시간이 초과했습니다' 로 버려졌다.
        ② 응답 여유를 ``HTML_READ_TIMEOUT``(기본 90초)까지 늘리고,
        ③ 그래도 늦으면 잠깐 쉬었다가 한 번 더 읽는다(이미 그려진 HTML 이면 그대로 살린다).
        """
        try:
            budget = float(timeout if timeout is not None else max(self.timeout, HTML_READ_TIMEOUT))
        except (TypeError, ValueError):
            budget = HTML_READ_TIMEOUT
        tries = max(0, int(retries))
        self._set_response_timeout(budget)
        last_error: Exception | None = None
        try:
            for attempt in range(tries + 1):
                try:
                    return self._outer_html_once(budget)
                except CDPForbiddenMethod:
                    raise
                except (CDPTimeout, CDPProtocolError) as exc:
                    last_error = exc
                    if attempt >= tries:
                        break
                    log.warning("페이지 HTML 을 읽지 못했습니다(%s) — 잠시 뒤 한 번 더 읽습니다.", exc)
                    self._wait_ms(HTML_RETRY_WAIT_MS)
        finally:
            # 다음 명령은 원래 응답 여유로 돌려 놓는다(멈춘 브라우저에 오래 매달리지 않게).
            self._set_response_timeout(self.timeout)
        raise RawCDPError(f"페이지 HTML 을 읽지 못했습니다: {last_error}")

    def _outer_html_once(self, timeout: float | None = None) -> str:
        """가벼운 문서 읽기 한 번 — 루트(depth=0) + DOM.getOuterHTML."""
        node_id = self.document_root(depth=0, timeout=timeout)
        result = self._send("DOM.getOuterHTML", {"nodeId": int(node_id)}, timeout=timeout)
        return str(result.get("outerHTML") or "")

    # ------------------------------------------------------------ 사람처럼 검색
    def search(
        self,
        site: str,
        keyword: str,
        settle_ms: int = HOME_SETTLE_MS,
        submit_wait_ms: int = SUBMIT_WAIT_MS,
        scroll: bool = True,
        scroll_wait_ms: int = SCROLL_WAIT_MS,
        fallback_url: str | None = None,
    ) -> str:
        """홈 → 검색창 입력 → Enter → 스크롤 → HTML.

        검색창에 입력하지 못하면 ``fallback_url``(없으면 사이트 규격의 검색 주소)로
        직접 이동한다. 예외로 끝내지 않아 한 사이트의 검색창이 막혀도 점검이 이어진다.
        """
        key = normalize_site(site)
        if key is None:
            raise RawCDPError(f"어느 사이트인지 알 수 없습니다: {site}")
        spec = SITES[key]
        word = str(keyword or "").strip()
        if not word:
            raise RawCDPError("검색어가 비어 있습니다.")

        direct_url = str(fallback_url or spec.search_url(word))

        # 이번 검색의 상태(폴백·확인 창 대기)를 새로 잡는다.
        self.used_search_url_fallback = False
        self.waited_for_captcha = False
        self.captcha_passed = False

        self.navigate(spec.home)
        self._wait_ms(settle_ms)
        # 홈에서 바로 확인 창이 뜨기도 한다 — 창이 보이면 사람이 풀 때까지 기다린다(아직 입력 전).
        # 홈 화면을 읽지 못해도(무거운 페이지·늦은 응답) 검색 자체는 계속한다.
        if spec.key.startswith("naver") and not self.headless:
            home_html = ""
            try:
                home_html = self.outer_html()
            except RawCDPError as exc:
                log.warning("홈 화면을 읽지 못했습니다(%s) — 검색을 계속합니다.", exc)
            if home_html and self._needs_captcha_wait(home_html, spec):
                self._wait_for_captcha_pass(spec)

        node_id = self.type_into_candidate(spec.selectors, word)
        if node_id:
            self.press_enter()
            self._wait_ms(submit_wait_ms)
        else:
            # 검색창을 못 찾았거나 모든 후보가 포커스·입력을 거부했을 때 검색 주소로 직접 들어간다.
            self.used_search_url_fallback = True
            self.navigate(direct_url)
            self._wait_ms(settle_ms)

        if scroll:
            self.scroll()
            self._wait_ms(scroll_wait_ms)

        html = self._read_html()
        if self._needs_captcha_wait(html, spec):
            # 확인 창이 떠 있으면 다시 이동하지 않고(풀던 창을 잃지 않게) 통과를 기다린다.
            html = self._wait_for_captcha_pass(spec)
            return html
        if settle_ms:
            # 쿠팡처럼 결과가 늦게 그려지는 페이지: 결과 표시가 아직 없으면 잠깐 기다렸다 다시 읽는다.
            html = self._settle_results(html, spec)
        if node_id and not self.on_search_results_url(spec):
            # Enter 를 눌렀는데 주소가 검색 결과로 넘어가지 않았다(홈에 머물렀거나 다른 곳으로 튐).
            # 검색창이 먹히지 않은 것이므로 검색 주소로 직접 들어가 결과를 읽는다.
            log.info("검색 결과 주소로 넘어가지 않았습니다(지금 주소: %s) — 검색 주소로 직접 이동합니다.", self.last_url)
            html = self._goto_search_url(direct_url, spec, settle_ms, scroll, scroll_wait_ms, fallback=html)
        elif node_id and not self._looks_like_results(html, spec):
            # 주소는 결과인데 결과 표시가 없을 때(개편된 화면 구조·자동완성 팝업 등) 한 번만 주소로 직접 확인한다.
            html = self._goto_search_url(direct_url, spec, settle_ms, scroll, scroll_wait_ms, fallback=html)
        return html

    def _goto_search_url(
        self,
        url: str,
        spec: SiteSpec | None = None,
        settle_ms: int = HOME_SETTLE_MS,
        scroll: bool = True,
        scroll_wait_ms: int = SCROLL_WAIT_MS,
        fallback: str = "",
    ) -> str:
        """검색 주소로 직접 이동해 HTML 을 읽는다(Enter 로 결과가 열리지 않았을 때의 폴백).

        이동한 뒤 HTML 을 다시 읽다 시간 초과가 나도, ``fallback`` 으로 준 이미 읽은 HTML 이 있으면
        그것으로 계속한다(무거운 페이지에서 한 번 늦었다고 결과를 통째로 버리지 않는다).
        """
        self.used_search_url_fallback = True
        self.navigate(url)
        self._wait_ms(settle_ms)
        if scroll:
            self.scroll()
            self._wait_ms(scroll_wait_ms)
        html = self._read_html(fallback)
        if spec is not None:
            landed = self.current_url()
            if landed and spec.result_url_markers and not any(
                marker in landed.lower() for marker in spec.result_url_markers
            ):
                log.warning("검색 주소(%s)로 이동했는데 결과 화면이 아닙니다(지금 주소: %s)", url, landed)
        if self._needs_captcha_wait(html, spec):
            html = self._wait_for_captcha_pass(spec)
        return html

    def fetch(
        self,
        url: str,
        settle_ms: int = HOME_SETTLE_MS,
        scroll: bool = True,
        scroll_wait_ms: int = SCROLL_WAIT_MS,
    ) -> str:
        """주소로 바로 이동해 HTML 을 읽는다(검색어가 없는 일반 주소용)."""
        self.waited_for_captcha = False
        self.captcha_passed = False
        self.navigate(url)
        self._wait_ms(settle_ms)
        spec = SITES.get(site_for_url(url) or "")
        if not self.headless and spec is not None and spec.key.startswith("naver"):
            # 확인 창이 떠 있으면 스크롤로 건드리지 않고 사람이 풀 때까지 기다린다.
            html = self._read_html()
            if self._needs_captcha_wait(html, spec):
                return self._wait_for_captcha_pass(spec)
        if scroll:
            self.scroll()
            self._wait_ms(scroll_wait_ms)
        html = self._read_html()
        if self._needs_captcha_wait(html, spec):
            html = self._wait_for_captcha_pass(spec)
        elif settle_ms:
            html = self._settle_results(html, spec)
        return html

    # ------------------------------------------------------------ CAPTCHA 통과 대기
    def _needs_captcha_wait(self, html: str, spec: SiteSpec | None = None) -> bool:
        """확인 창이 떴는데 "창이 보이는 상태라 사람이 풀 수 있는" 상황인지.

        - 창을 숨겼으면(headless) 풀 수 없으니 기다리지 않는다(곧바로 실패로 알린다).
        - 검색 결과가 이미 떠 있으면 결과를 우선한다(본문에 'captcha' 글자가 섞인 오탐 방지).
        - 네이버(쇼핑)만 대상으로 한다 — 쿠팡 차단 페이지는 core/coupang.py 가 따로 알린다.
        """
        if self.headless:
            return False
        if spec is not None:
            if not spec.key.startswith("naver"):
                return False
            if self._looks_like_results(html, spec):
                return False
        return looks_like_captcha(html)

    def _wait_for_captcha_pass(self, spec: SiteSpec | None = None) -> str:
        """창이 보이는 상태에서 사람이 확인 창을 풀 때까지 조금씩 다시 읽는다.

        ``captcha_wait_seconds``(기본 45초) 동안 ``captcha_poll_seconds``(기본 2초) 간격으로 DOM 을
        다시 읽어, 검색 결과 마커가 뜨거나 확인 창이 사라지면 **곧바로** 그 HTML 을 돌려준다.
        시간이 다하면 마지막 HTML 을 돌려주고(부르는 쪽이 막힘으로 판단), 예외로 끝내지 않는다.
        """
        total = max(0.0, float(self.captcha_wait_seconds))
        poll = max(0.1, float(self.captcha_poll_seconds))
        tries = max(1, int(math.ceil(total / poll))) if total else 1
        self.captcha_waiting = True
        log.warning(
            "네이버 '자동 접속 확인' 창이 떴습니다. %d초 동안 사용자가 풀기를 기다립니다.", int(total)
        )
        if self.on_captcha is not None:
            try:
                self.on_captcha(total)
            except Exception:  # 안내 콜백이 실패해도 기다리기는 계속한다
                pass

        html = self.outer_html()
        passed = not self._needs_captcha_wait(html, spec)
        deadline = time.time() + total
        for _ in range(tries):
            if passed or time.time() >= deadline:
                break
            self._wait_ms(int(poll * 1000))
            try:
                html = self.outer_html()
            except RawCDPError as exc:
                # 창이 닫혔다 — 마지막 HTML 을 돌려주고 판단은 부르는 쪽에 맡긴다.
                log.warning("확인 창을 기다리던 중 페이지를 읽지 못했습니다: %s", exc)
                break
            passed = not self._needs_captcha_wait(html, spec)
        self.captcha_waiting = False

        if passed:
            self.waited_for_captcha = True
            self.captcha_passed = True
            log.info("네이버 확인 창을 통과했습니다.")
            # 확인 창은 사라졌는데 결과가 아직 그려지기 전일 수 있어 잠깐 더 기다려 한 번 더 읽는다.
            if spec is not None and not self._looks_like_results(html, spec):
                self._wait_ms(1200)
                try:
                    html = self.outer_html()
                except RawCDPError:
                    pass
        return html

    @staticmethod
    def _looks_like_results(html: str, spec: SiteSpec) -> bool:
        text = html or ""
        return any(marker in text for marker in spec.result_markers)

    def _read_html(self, fallback: str = "") -> str:
        """HTML 을 읽되, 이미 읽어 둔 HTML 이 있으면 시간 초과로 버리지 않는다."""
        try:
            return self.outer_html()
        except RawCDPError as exc:
            if fallback:
                log.warning("페이지 HTML 을 새로 읽지 못했습니다(%s) — 이미 읽은 HTML 로 계속합니다.", exc)
                return fallback
            raise

    def _settle_results(
        self,
        html: str,
        spec: SiteSpec | None,
        tries: int = RESULT_RECHECK_TRIES,
        wait_ms: int = RESULT_RECHECK_MS,
    ) -> str:
        """결과 표시가 아직 없으면 잠깐 기다렸다 몇 번 더 읽는다(느리게 그려지는 페이지 대비).

        쿠팡은 상품 목록이 이미지·추적 스크립트 뒤에 그려져서, Enter 직후에 읽으면 결과가
        비어 있다. 그 화면을 '결과 없음'으로 단정해 같은 주소로 다시 이동하지 않도록,
        먼저 몇 초 기다렸다 다시 읽어 본다. 다시 읽다 시간 초과가 나도 마지막 HTML 을 돌려준다.
        """
        if spec is None or int(tries) <= 0 or self._looks_like_results(html, spec):
            return html
        for _ in range(int(tries)):
            self._wait_ms(wait_ms)
            try:
                html = self.outer_html()
            except RawCDPError as exc:
                log.warning("결과를 다시 읽지 못했습니다(%s) — 마지막으로 읽은 HTML 로 계속합니다.", exc)
                break
            if self._looks_like_results(html, spec):
                break
        return html

    def _wait_ms(self, ms: int) -> None:
        seconds = max(0.0, float(ms) / 1000.0)
        if seconds:
            try:
                self._sleep(seconds)
            except Exception:
                time.sleep(seconds)

    # ------------------------------------------------------------ 닫기
    def close_browser(self) -> bool:
        """Browser.close 로 크롬을 정상 종료한다(쿠키 저장). 브라우저 수준 연결을 쓴다."""
        if self.port is None:
            return False
        return close_browser(self.port)

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
