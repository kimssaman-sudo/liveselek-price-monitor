# 리브셀렉 공구 최저가 감시 (LiveSelek Price Monitor)

리브셀렉(인스타그램 공동구매 중개) 공구 상품의 경쟁 가격을 네이버 쇼핑과 쿠팡에서 찾아,
**배송비까지 더한 실구매가**가 우리 공구가 이하(또는 미만)인 상품이 나오면 화면에 빨갛게 표시하고
텔레그램·이메일로 알려 주는 윈도우용 프로그램입니다.
제3자 유료 서비스를 쓰지 않습니다(모두 무료 기능).

## 윈도우에서 시작하기 (비개발자용)

1. `1_처음설치.bat` 두 번 클릭
   - 파이썬 확인(없으면 python.org 안내) → `.venv` 생성 → `pip install -r requirements.txt` → `playwright install chromium`
   - 한글 깨짐 방지를 위해 `chcp 65001` 적용
2. `2_프로그램실행.bat` 두 번 클릭
   - `.venv` 활성화 후 `streamlit run app.py` 실행, 브라우저 자동 오픈(`http://localhost:8501`)
3. 자세한 사용법은 **사용설명서.txt** 참고

압축 해제 시 한글 파일명이 깨지는 경우를 위해 `install.bat` / `run.bat`(영문)을 함께 넣었습니다.

## 기능

| 기능 | 내용 |
|---|---|
| 상품 관리 | 상품명, 검색 키워드, 우리 공구가, 제외 키워드, **상품명에 검색 키워드가 그대로 들어간 것만 보기**(검색어 끝의 '4종·세트' 같은 수량·단위는 덜어 내고 봄), 최소 정상가 필터(공구가의 % 미만 제외), **비교 기준(공구가 이하/미만)**, **배송 조건 필터(전체/무료배송·로켓배송만)**, 감시 주기(30분/1시간/2시간/수동) · `data/products.json` |
| 네이버 조회 | 공식 쇼핑 검색 API(`/v1/search/shop.json`, 최저가순+정확도순) 우선, 실패/키 없음 시 **네이버 통합검색(`search.naver.com?where=nexearch`)의 쇼핑 영역(내장 `_INITIAL_STATE` JSON·카드 DOM)에서 바로 읽음**(2026-11-29부터 1순위 — 쇼핑 검색 화면은 열 때마다 CAPTCHA 45초 대기가 걸려 더 이상 쓰지 않음). 통합검색이 막히면(로그인·접근 제한·확인 창) 모바일 쇼핑(`msearch.shopping.naver.com`)에서 한 번 더 읽음. 경로 안내 문구는 결과 메시지에 남기지 않음. 배송비·무료배송·로켓배송 문구도 함께 읽음 |
| 쿠팡 조회 | **이 PC에 설치된 실제 크롬을 `--remote-debugging-port` 로 직접 띄워, Playwright 없이 순수 CDP(`core/raw_cdp.py`)로만 접속**(`--no-sandbox`·`--enable-automation` 없음, `Runtime.enable`·`addScriptToEvaluateOnNewDocument` 를 보내지 않음 — 쿠팡 Akamai·네이버 봇 탐지의 사이드채널 제거). 검색은 주소로 바로 들어가지 않고 **홈 → 검색창에 검색어 입력 → Enter → 스크롤** 순서(사람과 같은 동작)로 함. 검색창 후보(`DOM.querySelectorAll`)를 모두 모아 보이는 요소(`DOM.getBoxModel` 성공)부터 `DOM.focus`·`Input.insertText`를 차례로 시도하고, `Element is not focusable`로 거부되면 다음 후보로 넘어가며, **모든 후보가 막히면 예외 없이 검색 주소로 폴백**함. 설치된 크롬/엣지가 없을 때만 Playwright 크로미움으로 폴백(기본 인자에서 자동화 플래그 제거). headless 선택, 요청 간 3~6초 랜덤 대기, **무료배송·배송비·로켓배송** 표시를 함께 읽음, 차단·시간초과 시 오류만 기록하고 계속 진행 |
| 네이버·쿠팡 로그인 | 사이드바 또는 **[⚙️ 설정] 탭 맨 위**의 **🌐 네이버·쿠팡 로그인 창 열기** — `data/browser_profile` 프로필로 보이는 크롬 창을 별도 프로세스로 띄워 네이버 로그인·쿠팡 탭을 열어 줌. **Playwright 없이 순수 크롬**이라(`launch_chrome_process()` + 크롬 명령줄 탭 인자, CDP 접속 없음) `navigator.webdriver`·`Runtime.enable` 같은 봇 지문이 남지 않음. 한 번 로그인하면 쿠키·세션이 그 폴더에 남아 다음 점검부터 로그인 상태로 읽음(비밀번호는 저장하지 않음). 네이버가 로그인 화면으로 넘기면 사이드바 버튼을 안내 |
| 비교·알림 | **배송비를 더한 실구매가**를 우리 공구가와 비교(이하/미만 선택) → 화면 🔴 강조 + 텔레그램 봇/이메일(SMTP) 발송. 알림에 `상품가 + 배송비 = 실구매가`와 배송유형 표시, `(상품·판매처·실구매가)` 기준 쿨다운(기본 12시간) 중복 방지, 테스트 알림 버튼 |
| 자동 점검 | 앱 실행 중 백그라운드 스레드가 상품별 주기에 맞춰 점검, 화면 맨 위 **[🔍 지금 바로 전체 점검]** 버튼, 이력 탭 필터(기간·상품·상태) + CSV 다운로드(상품가·배송비·실구매가·배송유형 포함) |
| 자동 업데이트 | 사이드바 하단 또는 **[⚙️ 설정] 탭 맨 위**의 **🔄 업데이트 받기** 버튼 한 번으로 GitHub(`kimssaman-sudo/liveselek-price-monitor`) main 브랜치 최신 커밋을 받아 적용. `git` 없이 `urllib`+`zipfile`만 사용, `data/`·`.venv/`·로그는 건드리지 않고 바뀈는 파일은 `data/backup/updates/` 에 백업, 적용 SHA는 `data/.version` |

## 화면 구성

| 위치 | 내용 |
|---|---|
| 왼쪽(사이드바) | 브랜드·현재 상태(자동 감시 ON/OFF, 다음 점검, 감시 상품 수), **🌐 네이버·쿠팡 로그인 창 열기**, 버전과 **🔄 업데이트 받기** — 설정 위젯은 두지 않아 스크롤이 짧음. 접어도 왼쪽 위 **[>]** 펼치기 버튼은 늘 보이게 CSS로 고정 |
| 맨 위 | 요약 카드 4개(등록 상품 / 최저가 포착 / 마지막 점검 / 자동 감시) + **[🔍 지금 바로 전체 점검]** + **[➕ 새 공구 상품 등록]**(한 줄 폼, 상품이 없으면 자동으로 펼쳐짐) |
| 📊 점검 결과 | 상품별 카드(공구가·최저 실구매가·최저가 판매처·발견 시각 + 🚨 특가 포착/✅ 정상/⚠️ 확인 필요 배지) + 비교 표(판정·실구매가·상품가·배송비·배송유형·판매처·상품명·바로가기), [전체]/[🚨 특가만]/[⚠️ 오류만] 필터, 15초 자동 새로고침 |
| 📦 감시 상품 | 상품별 카드 + [감시 켜기] 스위치, [이 상품만 점검], [삭제], [조건 수정](제외 키워드·최소 정상가·감시 주기) |
| 📜 점검 이력 | 기간·상품·상태 필터 + 표(최저 실구매가·배송비·배송유형 등) + 걸러진 기록만 CSV로 내려받기 |
| ⚙️ 설정 | 맨 위에 **🌐 네이버·쿠팡 로그인 창 열기**·**🔄 업데이트 받기**(사이드바를 접어 두어도 쓰도록) → 2열: (좌) 자동 감시·새 상품 기본값(감시 주기·가짜 최저가 제외 %)·브라우저/차단 회피 / (우) 네이버·쿠팡 조회, 텔레그램·이메일 알림(앱 비밀번호 안내), 재알림 쉬는 시간 → [💾 설정 저장] [🔔 테스트 알림] |
| 📖 도움말 | 빠른 사용법, 데이터 폴더 위치 |

카드·배지·여백은 `app.py` 의 `CSS`(라이트 카드 스타일) 한 곳에서 관리합니다.

## 폴더 구조

```
liveselek-price-monitor/
├─ 1_처음설치.bat / install.bat      설치
├─ 2_프로그램실행.bat / run.bat      실행
├─ 사용설명서.txt / README.md
├─ requirements.txt
├─ app.py                            Streamlit 화면(카드·배지 UI, 설정 탭)
├─ core/
│  ├─ paths.py       데이터 경로
│  ├─ storage.py     JSON 저장(설정·상품·이력·알림기록, 원자적 쓰기)
│  ├─ filters.py     검색어 일치(상품명에 검색 키워드가 그대로)·제외 키워드·최소 정상가·비교 기준(이하/미만)·배송 조건 필터·실구매가 비교
│  ├─ shipping.py    배송비·배송유형 해석, 실구매가(상품가+배송비) 계산
│  ├─ naver_api.py   네이버 공식 쇼핑 검색 API
│  ├─ naver_shopping.py  네이버 쇼핑 페이지 수집(JSON→RSC→DOM, 배송비 포함)
│  ├─ coupang.py     쿠팡 검색 결과 파싱(로켓배송·무료배송·배송비)
│  ├─ browser.py     실제 크롬 페이지 수집기(영구 프로필 `data/browser_profile`, 자동화 플래그 없음, 홈 워밍업)
│  ├─ raw_cdp.py     순수 CDP 클라이언트(표준 라이브러리만으로 RFC 6455 WebSocket, Runtime.enable 없음, 검색창 입력·Enter)
│  ├─ login_window.py  네이버·쿠팡 로그인 창 별도 프로세스로 띄우기(순수 크롬, Playwright 없음)
│  ├─ notifier.py    텔레그램/SMTP 알림
│  ├─ monitor.py     점검 오케스트레이션
│  ├─ scheduler.py   주기 실행 스레드
│  ├─ updater.py     1클릭 자동 업데이트(GitHub 최신 커밋 확인·압축본 적용, data/ 보존)
│  └─ logs.py        로그 설정
├─ data/             (실행하면 생성) products.json, settings.json, history.json, browser_profile/ …
└─ tests/            pytest 단위 테스트 + fixtures
```

## 데이터 형식

`data/products.json`
```json
[
  {
    "id": "a1b2c3d4e5",
    "name": "샤오미 무선 핸디 청소기",
    "keyword": "샤오미 미지아 무선 청소기",
    "our_price": 39900,
    "exclude_keywords": "사은품,리필,케이스",
    "min_price_enabled": true,
    "min_price_ratio": 40,
    "compare_mode": "le",
    "shipping_filter": "all",
    "match_keyword": true,
    "interval_minutes": 60,
    "enabled": true,
    "memo": "",
    "created_at": "2026-11-29T14:00:00+09:00"
  }
]
```

`data/history.json` 항목: `time, product, status, naver, coupang, lowest_product_price, lowest_shipping_fee, lowest_price(실구매가), lowest_shipping_type, lowest_mall, hits, alert, note`

- `compare_mode`: `le`(공구가 이하, 기본) / `lt`(공구가 미만)
- `shipping_filter`: `all`(전체, 기본) / `free`(무료배송·로켓배송만)
- `match_keyword`: `true`(기본 — 상품명에 검색 키워드가 그대로 들어간 상품만) / `false`(끔)
- `shipping_fee`: 원 단위 정수, `0`은 무료배송, `null`은 배송비 미확인(화면에 `배송비 별도확인`)
- `total_price`(실구매가) = `price` + (`shipping_fee` or 0)

## 개발자용: 테스트

```bash
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

- `tests/test_filters.py` 검색어 일치(상품명에 검색 키워드가 그대로 — 카이스 시티트럭 실제 사례)·제외 키워드·최소 정상가·이하/미만 경계값·실구매가 비교·배송 조건 필터
- `tests/test_shipping.py` 배송비 문구 파싱(무료배송/배송비 3,000원/조건부 무료), 실구매가·배송유형 계산
- `tests/test_naver_api.py` 응답 파싱(mock), 401/429/연결 오류 처리
- `tests/test_naver_shopping.py` `__NEXT_DATA__`/RSC/DOM 파싱, 배송비·로켓배송 추출, 차단 페이지, 로그인 화면 감지(제목·`frmNIDLogin` 폼 기준, 머리말 로그인 링크·개편된 검색 결과 DOM 오판 방지), 오류 메시지의 페이지 제목(40자)
- `tests/test_browser.py` 영구 프로필 경로(`data/browser_profile`), 인위적 헤더·UA 미사용, 브라우저 후보 폴백, 프로필 잠금 안내, 대기·스크롤, 실제 크롬 순수 CDP 우선·검색창 입력 경로
- `tests/test_raw_cdp.py` RFC 6455 프레임 인코딩(마스킹)·디코딩(조각·핑·큰 메시지), 핸드셰이크, `Runtime.enable` 미호출 검증, 검색창 입력→Enter→스크롤→HTML 흐름과 폴백, `Page.getNavigationHistory` 로 주소 확인(Enter 뒤 홈에 머물면 검색 주소로 폴백·로그인 화면으로 튀면 폴백), 포커스 불가 후보 건너뛰기·전부 불가 시 검색 주소 폴백, 실제 WebSocket 서버와의 송수신
- `tests/test_login_window.py` 로그인 창 명령줄, 별도 프로세스 띄우기·실패 안내, 순수 크롬(Playwright·CDP 접속 없음)으로 두 탭 열기·닫을 때까지 대기
- `tests/test_coupang.py` 마크업 파싱, 광고 제외, 무료배송·배송비·로켓배송 추출, 차단 감지, 링크 폴백
- `tests/test_notifier.py` 메시지 구성(상품가+배송비=실구매가), 텔레그램/이메일 성공·실패
- `tests/test_monitor.py` 알림 판정, 배송비로 공구가를 넘는 사례, 이하/미만 경계, 배송 조건 필터, 검색어 일치(제외(검색어 불일치)) 집계, 이력·CSV, 오류 시 계속 진행, 주기 계산
- `tests/test_storage.py` 설정 병합, JSON 원자적 저장, CSV
- `tests/test_app_smoke.py` 화면이 오류 없이 뜨는지 · 짧은 사이드바(설정 위젯 없음) · KPI·전체 점검 버튼 · 빠른 상품 등록(폼·검증) · 설정 저장 반영 · 결과 필터 · 감시 토글·개별 점검 · 이력 필터 · 업데이트/로그인 창 안내
- `tests/test_updater.py` 업데이트 대상 파일 필터링(data/·.venv/·로그 제외), zip 적용 시 `data/` 보존, 버전 기록, 백업, 손상 압축본·경로 이탈 처리

## 업데이트 받기

사이드바 맨 아래의 **🔄 업데이트 받기**를 누르면 GitHub 저장소의 `main` 최신 커밋을 확인하고,
새 버전이 있으면 압축본(zipball)을 받아 프로그램 파일만 덮어씁니다.

- 저장소: `https://github.com/kimssaman-sudo/liveselek-price-monitor` (public — 내 PC에서 별도 로그인/토큰 없이 동작)
- 최신 커밋 SHA: `https://api.github.com/repos/kimssaman-sudo/liveselek-price-monitor/commits/main`
- 코드 압축본: `https://github.com/kimssaman-sudo/liveselek-price-monitor/archive/refs/heads/main.zip`
- 건드리지 않는 것: `data/`, `.venv/`, `venv/`, `__pycache__/`, `.git/`, `.pytest_cache/`, `*.log`, `*.pyc`, `.env`
- 덮어쓰는 파일은 먼저 `data/backup/updates/<YYYYMMDD-HHMMSS>/` 에 백업
- 적용한 커밋 SHA는 `data/.version`(JSON: `sha`, `applied_at`, `source`, `repo`)에 기록
- 업데이트 후에는 검은 창을 닫고 `2_프로그램실행.bat` 을 다시 실행

## 알려진 한계

- 네이버 **공식 쇼핑 검색 API는 2026-07-31 종료**되었습니다(개발자센터 공지, 대체 API 없음).
  프로그램은 키 없이도 페이지 수집으로 동작하며, 키가 살아 있으면 API를 먼저 씁니다.
- 네이버 조회는 **통합검색(쇼핑 영역)이 1순위**입니다. 쇼핑 검색 화면은 열 때마다 CAPTCHA가
  떠서 45초씩 기다려야 해 2026-11-29부터 쓰지 않습니다. 통합검색이 막히면(로그인·접근 제한·
  확인 창) 모바일 쇼핑에서 한 번 더 읽고, 두 경로가 모두 막혔을 때만 '오류'로 남깁니다.
  통합검색은 상품 카드 8개 정도라 상품명·가격·판매처·배송비·링크가 모두 들어 있어
  최저가 확인에는 충분합니다. 모바일 쇼핑은 로그인하지 않은 브라우저를
  로그인 화면으로 넘기는 일이 있어 폴백으로만 씁니다.
- 네이버·쿠팡은 자동 접속을 자주 막습니다. 차단 시 해당 회차는 '오류'로 기록하고
  다음 상품/다음 주기로 넘어갑니다. 기본값이 '브라우저 창 보이기'라 실제 크롬 창이 뜨고,
  네이버가 '자동 접속 확인'(CAPTCHA)을 띄우면 창에서 한 번 눌러 주면 이어서 읽습니다(최대 45초 대기).
- 쿠팡은 문서가 무거워 HTML 응답이 늦습니다. 그래서 HTML 은 루트(depth=0) + `DOM.getOuterHTML`
  로 가볍게 받고, 응답 여유를 90초까지 늘리며, 결과 표시가 아직 없으면 몇 초 기다렸다 몇 번 더
  읽습니다. 응답이 한 번 늦어도(수신 시간 초과) 명령을 다시 보내지 않고 '받기'만 한 번 더 하며,
  이미 읽은 HTML 이 있으면 시간 초과로 버리지 않고 그 HTML 로 계속합니다.
- 네이버는 로그인하지 않은 브라우저를 로그인 화면으로 넘기는 일이 있습니다.
  이때는 사이드바의 **🌐 네이버·쿠팡 로그인 창 열기**로 한 번만 로그인해 두면 됩니다.
  로그인 상태는 `data/browser_profile/` 의 쿠키로만 남고 비밀번호는 저장하지 않습니다.
  "로그인을 요구했습니다"는 실제 네이버 로그인 화면(제목 `NAVER 로그인`, `frmNIDLogin` 폼)일 때만 나옵니다 —
  쇼핑 페이지 머리말의 로그인 링크만 있고 상품 데이터가 아직 없는 홈·개편된 검색 결과를 로그인 화면으로
  잘못 보던 문제를 고쳤습니다. 상품을 못 읽으면 오류 메시지에 그때 페이지 제목을 함께 보여 줍니다.
  검색창에서 Enter 를 눌렀는데 주소가 검색 결과로 넘어가지 않으면
  (`Page.getNavigationHistory` 로 확인) 검색 주소로 직접 이동합니다.
- 프로필 하나를 두 프로세스가 동시에 쓸 수는 없습니다. 로그인 창이 열려 있는 동안 점검은
  '이미 같은 프로필로 열린 크롬 창이 있습니다' 로 한 회차를 건너뛰고, 창을 닫으면 다시 돕니다.
- 가격은 사이트에 표시된 상품가와 배송비를 읽어 더한 값입니다. 쿠폰·카드할인이 추가로 붙으면 실제 결제액은 더 낮을 수 있고,
  배송비를 표시하지 않은 상품은 `배송비 별도확인`으로 남겨 실제 금액과 차이가 날 수 있습니다.
  로켓배송은 무료배송으로 봅니다(유료 로켓 옵션은 구분하지 않음).
- 자동 감시는 프로그램(검은 창)이 켜져 있는 동안만 동작합니다.
