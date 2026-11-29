"""자동 업데이트(core/updater.py) 단위 테스트.

- 내려받은 압축본에서 어떤 파일만 덮어쓰는지(목록 필터링)
- data/·.venv/·로그를 건드리지 않는지
- 가짜 zip 을 실제로 적용했을 때 코드만 바뀌고 버전이 기록되는지
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from core import paths, updater

TOP = "liveselek-price-monitor-main/"
SHA = "0123456789abcdef0123456789abcdef01234567"


def make_zip(entries: dict[str, bytes], top: str = TOP) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(top + name if top and not name.startswith("..") else name, data)
    return buffer.getvalue()


def default_entries() -> dict[str, bytes]:
    return {
        "app.py": b"print('new version')\n",
        "core/updater.py": b"# updater\n",
        "README.md": b"# readme\n",
        "2_\ud504\ub85c\uadf8\ub7a8\uc2e4\ud589.bat": b"@echo off\npython -m streamlit run app.py\n",
        "data/products.json": b'{"from": "zip"}',
        "data/.version": b'{"sha": "zip"}',
        ".venv/pyvenv.cfg": b"home = C:\\Python\n",
        "__pycache__/app.cpython-312.pyc": b"\x00\x01",
        "monitor.log": b"log line\n",
        "core/monitor.log": b"log line\n",
        ".env": b"SECRET=1\n",
    }


# ---------------------------------------------------------------- 목록 필터링
def test_select_names_keeps_only_code_and_docs():
    names = [TOP + name for name in default_entries()]
    picked = updater.select_names(names)

    assert "app.py" in picked
    assert "core/updater.py" in picked
    assert "README.md" in picked
    assert "2_\ud504\ub85c\uadf8\ub7a8\uc2e4\ud589.bat" in picked
    # 개인 데이터·실행 환경·로그·캐시는 빠진다
    assert not [name for name in picked if name.startswith("data/")]
    assert not [name for name in picked if name.startswith(".venv/")]
    assert not [name for name in picked if "__pycache__" in name]
    assert not [name for name in picked if name.endswith(".log")]
    assert ".env" not in picked


def test_select_names_drops_directory_entries():
    names = [TOP, TOP + "core/", TOP + "app.py"]
    assert updater.select_names(names) == ["app.py"]


@pytest.mark.parametrize(
    "rel",
    [
        "data/products.json",
        "data/settings.json",
        "data/backup/updates/x/app.py",
        ".venv/Lib/site.py",
        "venv/pyvenv.cfg",
        "__pycache__/x.pyc",
        ".git/config",
        ".pytest_cache/v/cache",
        "monitor.log",
        "logs/2026-11-29.log",
        "app.pyc",
        ".env",
        ".version",
        "../outside.py",
        "core/../../outside.py",
    ],
)
def test_is_protected_true(rel):
    assert updater.is_protected(rel) is True


@pytest.mark.parametrize(
    "rel",
    [
        "app.py",
        "core/updater.py",
        "README.md",
        "1_\ucc98\uc74c\uc124\uce58.bat",
        "install.bat",
        "\uc0ac\uc6a9\uc124\uba85\uc11c.txt",
        "tests/test_updater.py",
        ".gitignore",
    ],
)
def test_is_protected_false(rel):
    assert updater.is_protected(rel) is False


def test_relative_strips_github_top_folder():
    assert updater._relative(TOP + "core/updater.py", TOP) == "core/updater.py"
    assert updater._relative("core/updater.py", "") == "core/updater.py"


# ---------------------------------------------------------------- 적용
def test_apply_zip_keeps_data_and_writes_version(tmp_path):
    base = tmp_path / "app"
    (base / "data").mkdir(parents=True)
    (base / "app.py").write_bytes(b"print('old')\n")
    (base / "data" / "products.json").write_text('{"mine": true}', encoding="utf-8")
    old_bat = (base / "2_\ud504\ub85c\uadf8\ub7a8\uc2e4\ud589.bat")
    old_bat.write_bytes(b"@echo off\r\npython old\r\n")

    result = updater.apply_zip(make_zip(default_entries()), sha=SHA, base_dir=base)

    # 코드는 새 버전으로 바뀐다
    assert (base / "app.py").read_bytes() == b"print('new version')\n"
    assert (base / "core" / "updater.py").exists()
    assert (base / "README.md").exists()
    assert "app.py" in result["applied"]
    assert "core/updater.py" in result["applied"]

    # 개인 데이터는 그대로
    assert (base / "data" / "products.json").read_text(encoding="utf-8") == '{"mine": true}'
    assert "data/products.json" in result["skipped"]
    assert "data/products.json" not in result["applied"]

    # 실행 환경·로그 파일은 만들지도 않는다
    assert not (base / ".venv").exists()
    assert not (base / "__pycache__").exists()
    assert not (base / "monitor.log").exists()
    assert not (base / ".env").exists()

    # 버전 기록
    info = updater.local_version()
    assert info is not None and info["sha"] == SHA
    assert paths.version_file().exists()
    assert paths.version_file().parent == Path(str(paths.data_dir()))


def test_apply_zip_normalizes_bat_to_crlf(tmp_path):
    base = tmp_path / "app"
    base.mkdir()
    bat = "2_\ud504\ub85c\uadf8\ub7a8\uc2e4\ud589.bat"

    updater.apply_zip(make_zip({bat: b"@echo off\npython -m streamlit run app.py\n"}), sha=SHA, base_dir=base)

    data = (base / bat).read_bytes()
    assert b"\r\n" in data
    assert data.replace(b"\r\n", b"").count(b"\n") == 0


def test_apply_zip_unchanged_files_are_not_rewritten(tmp_path):
    base = tmp_path / "app"
    base.mkdir()
    entries = {"app.py": b"print('same')\n"}
    (base / "app.py").write_bytes(b"print('same')\n")

    result = updater.apply_zip(make_zip(entries), sha=SHA, base_dir=base)

    assert result["applied"] == []
    assert result["unchanged"] == ["app.py"]
    assert result["backups"] == []


def test_apply_zip_backs_up_replaced_files(tmp_path):
    base = tmp_path / "app"
    base.mkdir()
    (base / "app.py").write_bytes(b"print('old')\n")

    result = updater.apply_zip(make_zip({"app.py": b"print('new')\n"}), sha=SHA, base_dir=base)

    assert result["backups"] == ["app.py"]
    backup_dir = Path(result["backup_dir"])
    assert backup_dir.exists()
    assert (backup_dir / "app.py").read_bytes() == b"print('old')\n"
    assert backup_dir.is_relative_to(paths.data_dir())


def test_apply_zip_ignores_paths_escaping_base(tmp_path):
    base = tmp_path / "app"
    base.mkdir()
    payload = make_zip({"app.py": b"x\n"}, top="")
    # 최상위 폴더가 없고 상위로 나가는 경로가 섞인 압축본
    buffer = io.BytesIO(payload)
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr("../../evil.txt", b"bad")

    result = updater.apply_zip(buffer.getvalue(), sha=SHA, base_dir=base)

    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path.parent / "evil.txt").exists()
    assert not (base.parent / "evil.txt").exists()


def test_apply_zip_rejects_broken_zip(tmp_path):
    with pytest.raises(updater.UpdaterError):
        updater.apply_zip(b"not a zip", sha=SHA, base_dir=tmp_path)


# ---------------------------------------------------------------- 버전/확인
def test_check_reports_update_available(tmp_path):
    updater.save_version("aaaaaaa", applied_at="2026-11-29T15:00:00+09:00")
    status = updater.check(remote_sha="bbbbbbb")
    assert status["update_available"] is True
    assert status["current"] == "aaaaaaa"
    assert status["remote"] == "bbbbbbb"

    same = updater.check(remote_sha="aaaaaaa")
    assert same["update_available"] is False


def test_check_first_time_has_no_version(tmp_path):
    status = updater.check(remote_sha="bbbbbbb")
    assert status["first_check"] is True
    assert status["update_available"] is True


def test_local_version_reads_plain_sha_file(tmp_path):
    paths.version_file().write_text("deadbee\n", encoding="utf-8")
    info = updater.local_version()
    assert info is not None and info["sha"] == "deadbee"


def test_version_label(monkeypatch):
    updater.save_version(SHA, applied_at="2026-11-29T15:30:00+09:00")
    assert updater.version_label() == "0123456 \u00b7 2026-11-29 15:30"


def test_latest_sha_parses_github_api(monkeypatch):
    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"sha": SHA, "commit": {"message": "x"}}).encode("utf-8")

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["ua"] = req.headers.get("User-agent")
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    assert updater.latest_sha() == SHA
    assert seen["url"] == "https://api.github.com/repos/kimssaman-sudo/liveselek-price-monitor/commits/main"
    assert seen["ua"] == updater.USER_AGENT


def test_latest_sha_network_error(monkeypatch):
    import urllib.error

    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("boom")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(updater.UpdaterError) as info:
        updater.latest_sha()
    assert "인터넷" in str(info.value)


def test_update_now_when_already_latest(tmp_path, monkeypatch):
    updater.save_version(SHA)
    called = {"zip": False}

    def fake_download(*args, **kwargs):
        called["zip"] = True
        return b""

    monkeypatch.setattr(updater, "download_zip", fake_download)

    result = updater.update_now(base_dir=tmp_path, remote_sha=SHA)

    assert result["up_to_date"] is True
    assert called["zip"] is False


def test_update_now_applies_new_version(tmp_path, monkeypatch):
    base = tmp_path / "app"
    base.mkdir()
    (base / "data").mkdir()
    (base / "data" / "settings.json").write_text('{"keep": 1}', encoding="utf-8")
    updater.save_version("oldever")

    payload = make_zip({"app.py": b"print('v2')\n", "data/settings.json": b"{}"})
    monkeypatch.setattr(updater, "download_zip", lambda *a, **k: payload)

    result = updater.update_now(base_dir=base, remote_sha=SHA)

    assert result["up_to_date"] is False
    assert (base / "app.py").read_bytes() == b"print('v2')\n"
    assert (base / "data" / "settings.json").read_text(encoding="utf-8") == '{"keep": 1}'
    assert updater.local_version()["sha"] == SHA
