"""프로그램 스스로 최신 버전을 내려받아 적용한다(1클릭 업데이트).

인터넷의 GitHub 저장소(kimssaman-sudo/liveselek-price-monitor) main 브랜치를 그대로 쓴다.
PC 에 git 이 설치되어 있지 않아도 되도록 파이썬 표준 라이브러리(urllib, zipfile)만 쓴다.

지켜야 하는 것
- `data/`(상품·설정·이력·백업)는 절대 건드리지 않는다.
- `.venv/`, `__pycache__/`, `.git/`, `*.log` 같은 실행 환경·로그 파일도 건드리지 않는다.
- 덮어쓰기 전에 기존 파일을 `data/backup/updates/<시각>/` 에 백업해 둔다.
- 적용한 커밋 SHA 를 `data/.version` 에 저장한다.
"""

from __future__ import annotations

import io
import json
import shutil
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import paths

REPO = "kimssaman-sudo/liveselek-price-monitor"
BRANCH = "main"
API_URL = f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"
ZIP_URL = f"https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"
USER_AGENT = "LiveSelekPriceMonitor-Updater"
TIMEOUT = 30

# 내려받은 압축본에서 절대 덮어쓰지 않는 이름들
PROTECTED_DIR_NAMES = {
    "data",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".git",
    ".pytest_cache",
    ".mypy_cache",
    ".idea",
    ".vscode",
    "site-packages",
}
PROTECTED_FILE_NAMES = {".env", ".version"}
PROTECTED_SUFFIXES = (".log", ".pyc", ".pyo", ".sqlite", ".sqlite3", ".db")

# 줄바꿈을 윈도우 방식(CRLF)으로 맞춰야 하는 파일
CRLF_SUFFIXES = (".bat", ".cmd")


class UpdaterError(RuntimeError):
    """업데이트 과정에서 생긴 문제를 사용자에게 그대로 보여 줄 수 있는 문장으로 감싼다."""


# ------------------------------------------------------------------ 버전 읽기/쓰기
def local_version() -> dict | None:
    """지금 설치된 버전 정보(data/.version). 없으면 None."""
    path = paths.version_file()
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError:
        return None
    if not text:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        # 예전 방식으로 SHA 한 줄만 저장된 경우도 받아 준다.
        return {"sha": text, "applied_at": ""}
    if isinstance(payload, dict) and payload.get("sha"):
        return payload
    return None


def save_version(sha: str, applied_at: str | None = None, source: str = "github") -> dict:
    """적용한 커밋 SHA 를 data/.version 에 저장한다."""
    payload = {
        "sha": str(sha),
        "applied_at": applied_at or now_iso(),
        "source": source,
        "repo": REPO,
    }
    path = paths.version_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def short_sha(sha: str | None) -> str:
    """긴 SHA 를 앞 7자리로 줄인다."""
    text = str(sha or "").strip()
    return text[:7] if text else "-"


def version_label() -> str:
    """화면에 보여 줄 현재 버전 문구."""
    info = local_version()
    if not info:
        return "아직 기록 없음"
    stamp = str(info.get("applied_at") or "").replace("T", " ")[:16]
    return f"{short_sha(info.get('sha'))}" + (f" · {stamp}" if stamp else "")


# ------------------------------------------------------------------ 내려받기
def _request(url: str, timeout: int = TIMEOUT) -> bytes:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json, application/zip, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdaterError(
                "GitHub 에서 저장소나 파일을 찾지 못했습니다(HTTP 404)."
            ) from exc
        if exc.code in (403, 429):
            raise UpdaterError(
                "GitHub 가 잠시 요청을 막았습니다(HTTP " + str(exc.code) + "). 잠시 뒤 다시 시도해 주세요."
            ) from exc
        raise UpdaterError(
            f"GitHub 에서 파일을 받지 못했습니다(HTTP {exc.code}). 잠시 뒤 다시 시도해 주세요."
        ) from exc
    except urllib.error.URLError as exc:
        raise UpdaterError(
            "인터넷에 연결하지 못했습니다. 와이파이·인터넷 연결을 확인한 뒤 다시 시도해 주세요."
        ) from exc
    except TimeoutError as exc:
        raise UpdaterError("응답이 너무 늦습니다. 잠시 뒤 다시 시도해 주세요.") from exc


def latest_sha(timeout: int = TIMEOUT) -> str:
    """GitHub main 브랜치의 최신 커밋 SHA."""
    raw = _request(API_URL, timeout=timeout)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UpdaterError("GitHub 응답을 읽지 못했습니다. 잠시 뒤 다시 시도해 주세요.") from exc
    sha = payload.get("sha") if isinstance(payload, dict) else None
    if not sha:
        raise UpdaterError("GitHub 에서 최신 버전 정보를 찾지 못했습니다.")
    return str(sha)


def download_zip(url: str = ZIP_URL, timeout: int = TIMEOUT) -> bytes:
    return _request(url, timeout=timeout)


def check(remote_sha: str | None = None) -> dict:
    """지금 버전과 GitHub 최신 버전을 비교한다."""
    remote = remote_sha or latest_sha()
    local = local_version()
    current = (local or {}).get("sha")
    return {
        "remote": remote,
        "current": current,
        "update_available": current != remote,
        "first_check": current is None,
        "checked_at": now_iso(),
    }


# ------------------------------------------------------------------ 압축본 적용
def _root_prefix(names: list[str]) -> str:
    """GitHub 압축본 최상위 폴더(liveselek-price-monitor-main/) 이름."""
    tops = {name.split("/", 1)[0] for name in names if name}
    if len(tops) == 1:
        top = tops.pop()
        if all(not name.startswith(top + "/") for name in names if name):
            return ""
        return top + "/"
    return ""


def _relative(name: str, prefix: str) -> str:
    rel = name[len(prefix):] if prefix and name.startswith(prefix) else name
    return rel.replace("\\", "/").lstrip("/")


def is_protected(rel_path: str) -> bool:
    """이 경로를 덮어쓰면 안 되는지(개인 데이터·실행 환경·로그)."""
    parts = PurePosixPath(rel_path).parts
    if not parts:
        return True
    for part in parts:
        if part in ("", ".", "..") or ":" in part:
            return True
    if parts[0].lower() in PROTECTED_DIR_NAMES:
        return True
    if any(part.lower() in PROTECTED_DIR_NAMES for part in parts[:-1]):
        return True
    name = parts[-1].lower()
    if name in PROTECTED_FILE_NAMES:
        return True
    if name.endswith(PROTECTED_SUFFIXES):
        return True
    return False


def select_names(names: list[str]) -> list[str]:
    """압축본 파일 목록에서 실제로 덮어쓸 파일(프로그램 코드·문서·배치)만 골라 낸다."""
    prefix = _root_prefix(names)
    picked: list[str] = []
    for name in names:
        if not name or name.endswith("/"):
            continue
        rel = _relative(name, prefix)
        if not rel or is_protected(rel):
            continue
        picked.append(rel)
    return picked


def _prepare_bytes(rel_path: str, data: bytes) -> bytes:
    """윈도우 배치 파일은 CRLF 로 맞춰 준다(그대로 두면 실행이 어긋날 수 있음)."""
    if rel_path.lower().endswith(CRLF_SUFFIXES):
        text = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        return text.replace(b"\n", b"\r\n")
    return data


def apply_zip(zip_bytes: bytes, sha: str | None = None, base_dir: str | Path | None = None) -> dict:
    """내려받은 압축본을 프로그램 폴더에 적용한다.

    data/·.venv/·로그는 건너뛰고, 덮어쓰는 파일은 먼저 data/backup/updates/ 에 백업한다.
    """
    base = Path(base_dir) if base_dir is not None else paths.BASE_DIR
    base = base.resolve()

    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise UpdaterError("내려받은 압축 파일이 손상되었습니다. 다시 시도해 주세요.") from exc

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = paths.backup_dir() / "updates" / stamp

    applied: list[str] = []
    unchanged: list[str] = []
    skipped: list[str] = []
    backups: list[str] = []

    with archive:
        prefix = _root_prefix(archive.namelist())
        for info in archive.infolist():
            if info.is_dir():
                continue
            rel = _relative(info.filename, prefix)
            if not rel:
                continue
            if is_protected(rel):
                skipped.append(rel)
                continue
            target = (base / PurePosixPath(rel)).resolve()
            try:
                target.relative_to(base)
            except ValueError:
                skipped.append(rel)
                continue
            if target.exists() and target.is_dir():
                skipped.append(rel)
                continue

            data = _prepare_bytes(rel, archive.read(info))
            if target.exists():
                try:
                    if target.read_bytes() == data:
                        unchanged.append(rel)
                        continue
                except OSError:
                    pass
                backup = backup_root / PurePosixPath(rel)
                try:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    backups.append(rel)
                except OSError as exc:
                    raise UpdaterError(
                        f"기존 파일을 백업하지 못해 업데이트를 멈췄습니다({rel}). "
                        "프로그램을 닫고 다시 시도해 주세요."
                    ) from exc

            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            except OSError as exc:
                raise UpdaterError(
                    f"파일을 바꾸지 못했습니다({rel}). 프로그램을 닫고 다시 시도해 주세요."
                ) from exc
            applied.append(rel)

    version = save_version(sha) if sha else None
    return {
        "ok": True,
        "applied": applied,
        "unchanged": unchanged,
        "skipped": skipped,
        "backups": backups,
        "backup_dir": str(backup_root) if backups else "",
        "version": version,
    }


# ------------------------------------------------------------------ 한 번에 실행
def update_now(base_dir: str | Path | None = None, remote_sha: str | None = None) -> dict:
    """최신 버전을 확인하고, 새 버전이면 내려받아 적용한다.

    이미 최신이면 {"up_to_date": True, ...} 를 돌려준다.
    """
    status = check(remote_sha=remote_sha)
    if not status["update_available"]:
        return {"ok": True, "up_to_date": True, **status}
    payload = download_zip()
    result = apply_zip(payload, sha=status["remote"], base_dir=base_dir)
    result.update(status)
    result["up_to_date"] = False
    result["bytes"] = len(payload)
    return result
