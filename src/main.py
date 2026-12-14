from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

# Ensure src/ is on sys.path when launched directly
SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _ensure_streams() -> None:
    if sys.stdout is None or sys.stderr is None:
        from backend.config import DATA_DIR

        log_path = DATA_DIR / "app.log"
        log_file = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = log_file  # type: ignore[assignment]


def _patch_silent_subprocesses() -> None:
    """Prevent ANY child console window (CMD/PowerShell/nvidia-smi/Ollama/Playwright) from flashing on Windows."""
    if os.name != "nt":
        return
    orig_popen = subprocess.Popen
    if getattr(orig_popen, "_lg_silent_patched", False):
        return

    class _SilentPopen(orig_popen):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            flags = int(kwargs.get("creationflags", 0))
            # Never combine DETACHED_PROCESS with CREATE_NO_WINDOW (causes console flashes on Windows)
            flags = (flags & ~subprocess.DETACHED_PROCESS) | subprocess.CREATE_NO_WINDOW
            kwargs["creationflags"] = flags
            si = kwargs.get("startupinfo")
            if si is None:
                si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            kwargs["startupinfo"] = si
            super().__init__(*args, **kwargs)

    _SilentPopen._lg_silent_patched = True  # type: ignore[attr-defined]
    subprocess.Popen = _SilentPopen  # type: ignore[misc]


def run_backend_server(port: int) -> None:
    """Entry point for the isolated backend API process (no pythonnet/WebView2 GIL contention)."""
    _ensure_streams()
    _patch_silent_subprocesses()
    import threading
    import uvicorn
    from backend import debug_log, hardware
    from backend.config import save_config
    from backend.server import app

    debug_log.log_event("SERVER", f"Processo backend iniciado (PID={os.getpid()}, port={port})")
    cfg = save_config({"ollama_url": "http://127.0.0.1:11434"})

    hardware.start_background_monitor()
    if cfg.get("auto_start_ollama", True):
        def _bg_ollama() -> None:
            debug_log.log_event("OLLAMA", "Encerrando processos antigos/orfaos e iniciando Ollama local limpo...")
            res = hardware.start_ollama_optimized(force_restart=True)
            debug_log.log_event("OLLAMA", f"Resultado reinicio limpo: {res}")

        threading.Thread(target=_bg_ollama, daemon=True, name="ollama-autostart").start()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    server = uvicorn.Server(config)
    server.run()


def find_free_port(start: int = 18765) -> int:
    for port in range(start, start + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 18799


def _spawn_backend_process(port: int) -> subprocess.Popen:
    _patch_silent_subprocesses()
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--server", "--port", str(port)]
    else:
        cmd = [sys.executable, str(Path(__file__).resolve()), "--server", "--port", str(port)]

    si = subprocess.STARTUPINFO() if os.name == "nt" else None
    if si is not None:
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    return subprocess.Popen(cmd, creationflags=creationflags, startupinfo=si)


_MAIN_WINDOW = None


class DesktopBridge:
    """JS-to-Python native desktop bridge for folder pickers and window actions.
    IMPORTANT: Keep zero public attributes referencing pywebview Window objects,
    otherwise pywebview recursively introspects window.native (.NET WinForms) and freezes the UI.
    """

    def pick_folder(self) -> str | None:
        if _MAIN_WINDOW is None:
            return None
        import webview

        res = _MAIN_WINDOW.create_file_dialog(webview.FileDialog.FOLDER)
        if res and len(res) > 0:
            return str(res[0])
        return None

    def pick_file(self) -> str | None:
        if _MAIN_WINDOW is None:
            return None
        import webview

        res = _MAIN_WINDOW.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=(
                "Conversas e Documentos (*.txt;*.json;*.jsonl;*.md;*.csv;*.log;*.pdf;*.docx;*.html)",
                "Todos os Arquivos (*.*)",
            ),
        )
        if res and len(res) > 0:
            return str(res[0])
        return None


def run_desktop_ui() -> None:
    global _MAIN_WINDOW
    _ensure_streams()
    import webview
    from backend import debug_log

    debug_log.clear_debug_log()
    debug_log.log_event("MAIN", f"Iniciando LocalGravity UI (PID={os.getpid()}, exe={sys.executable})")

    port = find_free_port()
    debug_log.log_event("MAIN", f"Porta selecionada: {port}. Iniciando processo backend isolado...")
    t0 = time.perf_counter()
    backend_proc = _spawn_backend_process(port)

    bound = False
    for _ in range(100):
        if backend_proc.poll() is not None:
            debug_log.log_event("MAIN", f"ERRO: processo backend saiu cedo com codigo {backend_proc.returncode}")
            break
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                bound = True
                break
        time.sleep(0.08)

    debug_log.log_event("MAIN", f"Backend pronto={bound} em {int((time.perf_counter()-t0)*1000)}ms (backend PID={backend_proc.pid})")

    def _cleanup() -> None:
        debug_log.log_event("MAIN", "Janela fechada - encerrando processo backend")
        try:
            backend_proc.terminate()
            backend_proc.wait(timeout=2)
        except Exception:
            try:
                backend_proc.kill()
            except Exception:
                pass
        os._exit(0)

    bridge = DesktopBridge()
    win = webview.create_window(
        title="LocalGravity - Local Agentic Studio",
        url=f"http://127.0.0.1:{port}",
        width=1440,
        height=900,
        min_size=(1024, 680),
        background_color="#0b0f17",
        js_api=bridge,
    )
    _MAIN_WINDOW = win
    win.events.shown += lambda: debug_log.log_event("WEBVIEW", "Evento shown disparado")
    win.events.loaded += lambda: debug_log.log_event("WEBVIEW", "Evento loaded disparado")
    win.events.closed += _cleanup

    debug_log.log_event("WEBVIEW", "Chamando webview.start(gui='edgechromium')")
    webview.start(gui="edgechromium", debug=False)


def main() -> None:
    if "--server" in sys.argv:
        port = 18765
        if "--port" in sys.argv:
            idx = sys.argv.index("--port")
            if idx + 1 < len(sys.argv):
                port = int(sys.argv[idx + 1])
        run_backend_server(port)
    else:
        run_desktop_ui()


if __name__ == "__main__":
    main()
