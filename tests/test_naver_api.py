import pytest

from core import naver_api


SAMPLE = {
    "lastBuildDate": "Sat, 29 Nov 2026 10:00:00 +0900",
    "total": 3,
    "start": 1,
    "display": 3,
    "items": [
        {
            "title": "<b>무선 청소기</b> &amp; 거치대 세트",
            "link": "https://search.shopping.naver.com/catalog/1",
            "lprice": "32800",
            "hprice": "",
            "mallName": "11번가",
            "productId": "1",
            "brand": "샤오미",
        },
        {
            "title": "홈플러스 <b>미니</b> 청소기",
            "link": "https://search.shopping.naver.com/catalog/2",
            "lprice": "41,500",
            "mallName": "G마켓",
            "productId": "2",
        },
        {
            "title": "가격 정보 없는 상품",
            "link": "https://search.shopping.naver.com/catalog/3",
            "lprice": "0",
            "mallName": "",
            "productId": "3",
        },
    ],
}


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.closed = False

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        return self.responses.pop(0)

    def close(self):
        self.closed = True


def test_parse_items_strips_tags_and_entities():
    items = naver_api.parse_items(SAMPLE)
    assert len(items) == 2                      # 가격 0 인 상품은 빠진다
    assert items[0]["title"] == "무선 청소기 & 거치대 세트"
    assert items[0]["price"] == 32800
    assert items[0]["mall"] == "11번가"
    assert items[1]["price"] == 41500           # 콤마 허용


def test_search_merges_two_sorts_and_dedupes():
    session = FakeSession([FakeResponse(200, SAMPLE), FakeResponse(200, SAMPLE)])
    items = naver_api.search("무선 청소기", "id", "secret", session=session)
    assert len(session.calls) == 2
    assert session.calls[0]["params"]["sort"] == "asc"
    assert session.calls[1]["params"]["sort"] == "sim"
    assert session.calls[0]["headers"]["X-Naver-Client-Id"] == "id"
    assert len(items) == 2                      # 두 번 조회했지만 중복은 하나
    assert items[0]["price"] == 32800


def test_search_reports_auth_error():
    session = FakeSession([FakeResponse(401, {"errorCode": "024"}, text="auth failed")])
    with pytest.raises(naver_api.NaverApiError) as excinfo:
        naver_api.search("무선 청소기", "bad", "bad", session=session)
    assert "인증" in str(excinfo.value)


def test_search_reports_quota_error():
    session = FakeSession([FakeResponse(429, None, text="quota")])
    with pytest.raises(naver_api.NaverApiError) as excinfo:
        naver_api.search("무선 청소기", "id", "secret", session=session)
    assert "한도" in str(excinfo.value)


def test_search_requires_keys():
    with pytest.raises(naver_api.NaverApiError):
        naver_api.search("무선 청소기", "", "")


def test_search_rejects_html_response():
    session = FakeSession([FakeResponse(200, None, text="<html>차단</html>")])
    with pytest.raises(naver_api.NaverApiError):
        naver_api.search("무선 청소기", "id", "secret", session=session)


def test_connection_error_is_wrapped(monkeypatch):
    import requests

    class Boom:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("boom")

        def close(self):
            pass

    with pytest.raises(naver_api.NaverApiError) as excinfo:
        naver_api.search("무선 청소기", "id", "secret", session=Boom())
    assert "연결" in str(excinfo.value)
