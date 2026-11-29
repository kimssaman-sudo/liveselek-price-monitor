"""프로그램이 사용하는 폴더·파일 경로를 한곳에서 관리한다.

데이터는 기본적으로 프로그램 폴더 안의 data/ 에 저장한다.
(테스트나 백업용으로 쓸 때는 환경변수 LIVESELEK_DATA_DIR 로 위치를 바꿀 수 있다.)
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """데이터 폴더. 없으면 만든다."""
    override = os.environ.get("LIVESELEK_DATA_DIR", "").strip()
    path = Path(override) if override else BASE_DIR / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def products_file() -> Path:
    return data_dir() / "products.json"


def settings_file() -> Path:
    return data_dir() / "settings.json"


def history_file() -> Path:
    return data_dir() / "history.json"


def latest_file() -> Path:
    return data_dir() / "latest.json"


def alert_state_file() -> Path:
    return data_dir() / "alert_state.json"


def state_file() -> Path:
    return data_dir() / "state.json"


def log_file() -> Path:
    return data_dir() / "monitor.log"


def version_file() -> Path:
    """적용한 업데이트 버전(커밋 SHA)을 적어 두는 파일."""
    return data_dir() / ".version"


def backup_dir() -> Path:
    path = data_dir() / "backup"
    path.mkdir(parents=True, exist_ok=True)
    return path


def browser_profile_dir() -> Path:
    """크롬 프로필 폴더(네이버·쿠팡 로그인 쿠키가 여기에 남는다).

    data/ 안에 두므로 백업·업데이트에서 보호되고, .gitignore 의 data/ 로 GitHub 에 올라가지 않는다.
    """
    path = data_dir() / "browser_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def login_log_file() -> Path:
    """로그인 창(별도 프로세스)이 남기는 기록 파일."""
    return data_dir() / "browser_login.log"
