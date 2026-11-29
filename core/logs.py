"""로그 설정: 화면 콘솔 + data/monitor.log 파일(10MB 마다 새 파일)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from . import paths

_configured = False


class SafeStreamHandler(logging.StreamHandler):
    """윈도우 콘솔 인코딩(cp949) 때문에 한글 로그가 오류를 내지 않게 한다."""

    def emit(self, record) -> None:
        try:
            super().emit(record)
        except Exception:
            try:
                text = self.format(record).encode("ascii", "replace").decode("ascii")
                self.stream.write(text + "\n")
            except Exception:
                pass


def setup_logging(level: int = logging.INFO) -> None:
    """프로그램 전체(루트 로거)의 기록 방식을 한 번만 설정한다."""
    global _configured
    if _configured:
        return
    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    try:
        handler = RotatingFileHandler(
            paths.log_file(), maxBytes=10 * 1024 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)
    except OSError:
        pass

    console = SafeStreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)
    _configured = True
