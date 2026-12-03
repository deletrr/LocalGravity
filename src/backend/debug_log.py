from __future__ import annotations

import datetime
import threading
import traceback

from .config import DATA_DIR

DEBUG_LOG_FILE = DATA_DIR / "startup_debug.log"
_LOG_LOCK = threading.Lock()


def clear_debug_log() -> None:
    with _LOG_LOCK:
        try:
            DEBUG_LOG_FILE.write_text("", encoding="utf-8")
        except Exception:
            pass


def log_event(source: str, message: str) -> None:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"[{ts}] [{source}] {message}\n"
    with _LOG_LOCK:
        try:
            with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass


def log_exception(source: str, exc: BaseException) -> None:
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log_event(source, f"EXCEPTION:\n{tb}")
