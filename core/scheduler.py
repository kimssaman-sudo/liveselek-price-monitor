"""프로그램이 켜져 있는 동안 주기적으로 점검하는 백그라운드 스레드."""

from __future__ import annotations

import logging
import threading

from . import monitor, storage

log = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, tick_seconds: int = 20, first_delay_seconds: int = 15):
        self.tick_seconds = max(5, int(tick_seconds))
        self.first_delay_seconds = max(0, int(first_delay_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_tick: str = ""
        self.last_message: str = ""

    # ------------------------------------------------------------ 수명
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="liveselek-scheduler", daemon=True)
        self._thread.start()
        log.info("자동 점검 스레드 시작(주기 %d초)", self.tick_seconds)

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ------------------------------------------------------------ 본체
    def _run(self) -> None:
        if self.first_delay_seconds and self._stop.wait(self.first_delay_seconds):
            return
        while not self._stop.wait(self.tick_seconds):
            try:
                self.tick()
            except Exception as exc:  # 스레드는 어떤 경우에도 죽지 않게
                log.exception("자동 점검 중 오류")
                self.last_message = f"오류: {exc}"
                storage.record_scheduler_note(self.last_message)

    def tick(self) -> None:
        settings = storage.load_settings()
        if not settings.get("schedule", {}).get("auto_enabled", True):
            return
        due = monitor.due_product_ids(settings=settings)
        if not due:
            self.last_tick = storage.iso()
            return
        log.info("자동 점검 시작: %d개 상품", len(due))
        outcome = monitor.run_check(product_ids=due, settings=settings)
        self.last_tick = storage.iso()
        if outcome.get("busy"):
            self.last_message = "이전 점검이 아직 진행 중이라 이번 주기는 건너뛰었습니다."
        else:
            self.last_message = outcome.get("message", "")
        storage.record_scheduler_note(self.last_message)
