from __future__ import annotations

import base64
import difflib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import psutil
from bs4 import BeautifulSoup

from . import behavior_engine, browser_engine, database, hardware, learning_db, media_engine, multi_model, skills_manager
from .config import SCREENSHOTS_DIR


def _resolve_path(path_str: str, workspace: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(path_str)))
    if not p.is_absolute():
        p = Path(workspace) / p
    return p.resolve()


def _truncate(text: str, limit: int = 16000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n... [truncado: {len(text) - limit} caracteres restantes]"


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def tool_list_directory(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    target = _resolve_path(args.get("path", "."), workspace)
    max_depth = int(args.get("max_depth", 2))
    if not target.exists():
        return {"ok": False, "error": f"Caminho não encontrado: {target}"}
    if not target.is_dir():
        return {"ok": False, "error": f"Não é um diretório: {target}"}

    entries: list[str] = []
    ignore = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache"}

    def walk(cur: Path, depth: int) -> None:
        if depth > max_depth or len(entries) >= 300:
            return
        try:
            items = sorted(cur.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except PermissionError:
            return
        for item in items:
            if item.name in ignore:
                continue
            rel = item.relative_to(target)
            if item.is_dir():
                entries.append(f"[DIR]  {rel}/")
                walk(item, depth + 1)
            else:
                try:
                    sz = item.stat().st_size
                except OSError:
                    sz = 0
                entries.append(f"[FILE] {rel} ({sz} bytes)")
            if len(entries) >= 300:
                entries.append("... [limite de 300 itens atingido]")
                return

    walk(target, 1)
    return {"ok": True, "path": str(target), "output": "\n".join(entries) or "(diretório vazio)"}


def tool_read_file(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    target = _resolve_path(args["path"], workspace)
    if not target.exists() or not target.is_file():
        return {"ok": False, "error": f"Arquivo não encontrado: {target}"}

    ext = target.suffix.lower()
    start_line = int(args.get("start_line", 1))
    end_line = int(args.get("end_line", 0))

    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(target))
            pages = []
            for idx, page in enumerate(reader.pages[:40], 1):
                pages.append(f"--- Página {idx} ---\n{page.extract_text() or ''}")
            return {"ok": True, "path": str(target), "output": _truncate("\n\n".join(pages))}

        if ext == ".docx":
            from docx import Document

            doc = Document(str(target))
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables[:20]:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            return {"ok": True, "path": str(target), "output": _truncate("\n".join(parts))}

        if ext in (".xlsx", ".xlsm"):
            import openpyxl

            wb = openpyxl.load_workbook(str(target), data_only=True, read_only=True)
            out = []
            for sheet_name in wb.sheetnames[:10]:
                ws = wb[sheet_name]
                out.append(f"=== Planilha: {sheet_name} ===")
                for i, row in enumerate(ws.iter_rows(values_only=True)):
                    if i >= 200:
                        out.append("... [máximo 200 linhas exibidas]")
                        break
                    out.append("\t".join("" if v is None else str(v) for v in row))
            return {"ok": True, "path": str(target), "output": _truncate("\n".join(out))}

        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            b64 = base64.b64encode(target.read_bytes()).decode("ascii")
            return {
                "ok": True,
                "path": str(target),
                "output": f"Imagem carregada ({target.name}, {target.stat().st_size} bytes). Ela foi anexada para análise visual.",
                "attach_image_b64": b64,
            }

        text = target.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        total = len(lines)
        if start_line > 1 or end_line > 0:
            s = max(1, start_line) - 1
            e = end_line if end_line > 0 else total
            sliced = lines[s:e]
            numbered = [f"{i}: {line}" for i, line in enumerate(sliced, start=s + 1)]
            return {"ok": True, "path": str(target), "total_lines": total, "output": _truncate("\n".join(numbered))}
        numbered = [f"{i}: {line}" for i, line in enumerate(lines, start=1)]
        return {"ok": True, "path": str(target), "total_lines": total, "output": _truncate("\n".join(numbered))}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao ler {target}: {e}"}


def tool_write_file(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    target = _resolve_path(args["path"], workspace)
    content = str(args.get("content", ""))
    append = bool(args.get("append", False))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8", newline="\n") as f:
            f.write(content)
        return {
            "ok": True,
            "path": str(target),
            "output": f"Arquivo {'atualizado (append)' if append else 'salvo'} com sucesso: {target} ({len(content)} chars).",
        }
    except Exception as e:
        return {"ok": False, "error": f"Erro ao escrever {target}: {e}"}


def tool_edit_file(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    target = _resolve_path(args["path"], workspace)
    old_text = str(args["old_text"])
    new_text = str(args["new_text"])
    if not target.exists():
        return {"ok": False, "error": f"Arquivo não encontrado: {target}"}
    try:
        original = target.read_text(encoding="utf-8", errors="replace")
        if old_text not in original:
            return {"ok": False, "error": "Trecho `old_text` não encontrado exatamente no arquivo. Leia o arquivo primeiro."}
        updated = original.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8", newline="\n")
        diff = "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=f"a/{target.name}",
                tofile=f"b/{target.name}",
                n=3,
            )
        )
        return {"ok": True, "path": str(target), "output": f"Arquivo editado com sucesso.\n\n```diff\n{_truncate(diff, 6000)}\n```"}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao editar {target}: {e}"}


def tool_search_files(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    query = str(args["query"])
    root = _resolve_path(args.get("path", "."), workspace)
    is_regex = bool(args.get("regex", False))
    if not root.exists():
        return {"ok": False, "error": f"Caminho não encontrado: {root}"}
    pattern = re.compile(query if is_regex else re.escape(query), re.IGNORECASE)
    ignore = {".git", "__pycache__", "node_modules", ".venv", "venv"}
    matches: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ignore]
        for fname in filenames:
            fp = Path(dirpath) / fname
            try:
                if fp.stat().st_size > 2_000_000:
                    continue
                text = fp.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    rel = fp.relative_to(root)
                    matches.append(f"{rel}:{idx}: {line.strip()[:200]}")
                    if len(matches) >= 120:
                        matches.append("... [limite de 120 ocorrências]")
                        return {"ok": True, "output": "\n".join(matches)}
    return {"ok": True, "output": "\n".join(matches) or "Nenhuma ocorrência encontrada."}


def tool_find_files(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    pattern = str(args.get("pattern", "*"))
    root = _resolve_path(args.get("path", "."), workspace)
    if not root.exists():
        return {"ok": False, "error": f"Caminho não encontrado: {root}"}
    ignore = {".git", "__pycache__", "node_modules", ".venv", "venv"}
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ignore]
        for fname in filenames:
            if fnmatch.fnmatch(fname.lower(), pattern.lower()):
                found.append(str(Path(dirpath) / fname))
                if len(found) >= 200:
                    found.append("... [limite de 200 arquivos]")
                    return {"ok": True, "output": "\n".join(found)}
    return {"ok": True, "output": "\n".join(found) or "Nenhum arquivo encontrado."}


def tool_move_or_copy(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    src = _resolve_path(args["source"], workspace)
    dst = _resolve_path(args["destination"], workspace)
    op = str(args.get("operation", "move")).lower()
    if not src.exists():
        return {"ok": False, "error": f"Origem não encontrada: {src}"}
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if op == "copy":
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
            return {"ok": True, "output": f"Copiado: {src} -> {dst}"}
        else:
            shutil.move(str(src), str(dst))
            return {"ok": True, "output": f"Movido: {src} -> {dst}"}
    except Exception as e:
        return {"ok": False, "error": f"Erro em {op}: {e}"}


def tool_delete_path(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    target = _resolve_path(args["path"], workspace)
    if not target.exists():
        return {"ok": False, "error": f"Caminho não encontrado: {target}"}
    # Safety guard against wiping drive roots
    if len(target.parts) <= 2:
        return {"ok": False, "error": f"Recusado por segurança: não é permitido deletar raiz ({target})."}
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"ok": True, "output": f"Removido com sucesso: {target}"}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao remover {target}: {e}"}


_BLOCKED_IE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\biexplore(?:\.exe)?\b", "iexplore.exe"),
    (r"internetexplorer\.application", "COM InternetExplorer.Application"),
    (r"\binternet\s+explorer\b", "Internet Explorer"),
    (r"\bmicrosoft\.htmlfile\b", "COM Microsoft.HTMLFile"),
    (r"(?:-com|-comobject)\s+['\"]?(?:htmlfile|shdocvw|internetexplorer|mshtml|object)['\"]?", "COM legado/inexistente do IE"),
    (r"\bmshta(?:\.exe)?\b", "mshta.exe (engine legado do IE)"),
    (r"\bshdocvw\b", "SHDocVw (Internet Explorer)"),
)


def _check_blocked_command(raw_cmd: str) -> str | None:
    """Block legacy Internet Explorer / broken COM invocations and return a clear corrective error."""
    low = raw_cmd.lower()
    for pat, label in _BLOCKED_IE_PATTERNS:
        if re.search(pat, low, re.IGNORECASE):
            return (
                f"BLOQUEADO: O uso de {label} (antigo Internet Explorer / COM legado) e totalmente proibido no LocalGravity. "
                "Alternativas validas: use `browser_open`/`browser_search_and_read` para web, `read_file`/`write_file` para HTML/arquivos, "
                "Python para processamento de texto/arquivos, ou `msedge --headless --disable-gpu --print-to-pdf=\"saida.pdf\" \"arquivo.html\"` para gerar PDF."
            )
    return None


def _prepare_powershell_command(cmd: str) -> str:
    """Normalize common Unix/CMD/LLM idioms so Windows PowerShell 5.1 runs reliably without syntax errors or IE engine."""
    s = cmd.strip()
    # Fix common LLM PowerShell parameter typos (--erroraction -> -ErrorAction, silentycontinue -> SilentlyContinue)
    s = re.sub(r"--erroraction\b", "-ErrorAction", s, flags=re.IGNORECASE)
    s = re.sub(r"\bsilentycontinue\b", "SilentlyContinue", s, flags=re.IGNORECASE)
    # Prevent PowerShell 5.1 Invoke-WebRequest / iwr from loading the legacy Internet Explorer DOM engine
    if re.search(r"\b(?:Invoke-WebRequest|iwr)\b", s, re.IGNORECASE) and not re.search(r"-UseBasicParsing\b", s, re.IGNORECASE):
        s = re.sub(r"\b(Invoke-WebRequest|iwr)\b", r"\1 -UseBasicParsing", s, flags=re.IGNORECASE)
    # Make bare `mkdir <path>` idempotent in PowerShell so it never fails if directory already exists
    m_mkdir = re.match(r'^mkdir\s+(?:-p\s+)?("[^"]+"|\'[^\']+\'|\S+)\s*$', s, flags=re.IGNORECASE)
    if m_mkdir:
        target_dir = m_mkdir.group(1)
        s = f"New-Item -ItemType Directory -Force -Path {target_dir} | Out-Null"
    # PowerShell 5.1 does not support `&&` chaining; translate top-level ` && ` to `; if ($?) { ... }`
    if " && " in s and not s.lstrip().startswith(("function ", "if ", "for ", "while ")):
        parts = [p.strip() for p in s.split(" && ") if p.strip()]
        if len(parts) > 1:
            chained = parts[0]
            for nxt in parts[1:]:
                chained = f"{chained}; if ($LASTEXITCODE -eq $null -or $LASTEXITCODE -eq 0) {{ {nxt} }}"
            s = chained
    # Prepend UTF-8 console setup so accented chars and Python scripts never fail with CP1252 encoding errors
    preamble = (
        "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$env:PYTHONIOENCODING = 'utf-8'; "
    )
    return preamble + s


def tool_run_command(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    raw_cmd = str(args.get("command", "")).strip()
    if not raw_cmd:
        return {"ok": False, "error": "Comando vazio."}

    blocked_msg = _check_blocked_command(raw_cmd)
    if blocked_msg:
        return {"ok": False, "error": blocked_msg}

    cwd_arg = str(args.get("cwd", ".") or ".")
    cwd = _resolve_path(cwd_arg, workspace)
    if cwd.is_file():
        cwd = cwd.parent
    if not cwd.exists():
        cwd = Path(workspace) if Path(workspace).exists() else Path.home()

    timeout = max(5, min(int(args.get("timeout", 90)), 300))
    ps_cmd = _prepare_powershell_command(raw_cmd)

    # Ensure working Python (app venv or pyenv 3.11) and modern browsers (Edge/Chrome) are reachable on PATH
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    extra_paths: list[str] = []
    app_venv_scripts = Path(__file__).resolve().parent.parent.parent / ".venv" / "Scripts"
    if app_venv_scripts.is_dir():
        extra_paths.append(str(app_venv_scripts))
    pyenv_311 = Path.home() / ".pyenv" / "pyenv-win" / "versions" / "3.11.9"
    if pyenv_311.is_dir():
        extra_paths.append(str(pyenv_311))
    for browser_dir in (
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application"),
        Path(r"C:\Program Files\Microsoft\Edge\Application"),
        Path(r"C:\Program Files\Google\Chrome\Application"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application"),
    ):
        if browser_dir.is_dir():
            extra_paths.append(str(browser_dir))
    if extra_paths:
        env["PATH"] = os.pathsep.join(extra_paths) + os.pathsep + env.get("PATH", "")

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        out = stdout
        if stderr:
            out += ("\n[STDERR]\n" if out else "[STDERR]\n") + stderr

        low_err = stderr.lower()
        ps_runtime_err = bool(
            stderr
            and any(
                k in low_err
                for k in (
                    "categoryinfo",
                    "fullyqualifiederrorid",
                    "regdb_e_classnotreg",
                    "hresult:",
                    "is not recognized",
                    "nao e reconhecido",
                    "não é reconhecido",
                    "cannot find path",
                    "nao e possivel localizar",
                    "não é possível localizar",
                    "não pode encontrar o arquivo",
                    "nao pode encontrar o arquivo",
                    "commandnotfoundexception",
                )
            )
        )

        if proc.returncode != 0 or ps_runtime_err:
            hint = ""
            if any(k in low_err for k in ("nao e reconhecido", "não é reconhecido", "is not recognized", "commandnotfoundexception")):
                hint = "\n[DICA] Comando ou executavel inexistente no PATH. Verifique antes com `Get-Command <nome> -ErrorAction SilentlyContinue` ou use Python / `msedge`."
            elif any(k in low_err for k in ("não pode encontrar o arquivo", "nao pode encontrar o arquivo", "cannot find path", "nao e possivel localizar", "não é possível localizar")):
                hint = f"\n[DICA] Arquivo ou executavel nao encontrado (cwd atual: {cwd}). Verifique o caminho exato ou use `msedge` em vez de `chrome.exe` se o Chrome nao estiver instalado."
            elif "regdb_e_classnotreg" in low_err or "hresult:" in low_err:
                hint = "\n[DICA] Objeto COM invalido ou indisponivel neste Windows. Nao use objetos COM legados; use ferramentas nativas ou Python."
            return {
                "ok": False,
                "exit_code": proc.returncode if proc.returncode != 0 else 1,
                "cwd": str(cwd),
                "error": _truncate((out or f"Comando falhou com codigo {proc.returncode}") + hint),
            }
        return {
            "ok": True,
            "exit_code": 0,
            "cwd": str(cwd),
            "output": _truncate(out or "(comando executado com sucesso, sem saida)"),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Comando excedeu o tempo limite de {timeout}s em {cwd}."}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao executar comando: {e}"}


def tool_get_system_info(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    snap = hardware.get_hardware_snapshot()
    top_procs = []
    for p in sorted(psutil.process_iter(["pid", "name", "memory_percent"]), key=lambda x: x.info.get("memory_percent") or 0, reverse=True)[:10]:
        top_procs.append(
            {
                "pid": p.info["pid"],
                "name": p.info["name"],
                "ram_pct": round(p.info.get("memory_percent") or 0.0, 2),
            }
        )
    snap["top_processes_by_ram"] = top_procs
    snap["ollama_running"] = hardware.is_ollama_running()
    snap["ollama_running_models"] = hardware.list_running_models()
    return {"ok": True, "output": json.dumps(snap, indent=2, ensure_ascii=False)}


def tool_list_processes(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    filt = str(args.get("filter", "")).lower()
    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
        try:
            name = p.info.get("name") or ""
            if filt and filt not in name.lower():
                continue
            mem_mb = round((p.info["memory_info"].rss / (1024**2)), 1) if p.info.get("memory_info") else 0.0
            procs.append((mem_mb, p.info["pid"], name))
        except Exception:
            continue
    procs.sort(reverse=True)
    lines = [f"PID {pid:<7} | {mem:>7.1f} MB | {name}" for mem, pid, name in procs[:40]]
    return {"ok": True, "output": "\n".join(lines) or "Nenhum processo encontrado."}


def tool_kill_process(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    pid = args.get("pid")
    name = args.get("name")
    killed = []
    try:
        if pid is not None:
            p = psutil.Process(int(pid))
            pname = p.name()
            p.terminate()
            killed.append(f"{pname} (PID {pid})")
        elif name:
            for p in psutil.process_iter(["pid", "name"]):
                if (p.info.get("name") or "").lower() == str(name).lower():
                    p.terminate()
                    killed.append(f"{p.info['name']} (PID {p.info['pid']})")
        else:
            return {"ok": False, "error": "Informe `pid` ou `name`."}
        return {"ok": True, "output": f"Encerrado(s): {', '.join(killed)}" if killed else "Nenhum processo correspondente."}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao encerrar processo: {e}"}


def tool_open_app_or_url(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    target = str(args["target"]).strip()
    low = target.lower()
    if any(k in low for k in ("iexplore", "internet explorer", "mshta")):
        return {
            "ok": False,
            "error": "BLOQUEADO: O antigo Internet Explorer / mshta e proibido no LocalGravity. Use `browser_open` ou abra a URL no navegador moderno padrao.",
        }
    try:
        if target.startswith(("http://", "https://")):
            webbrowser.open(target)
            return {"ok": True, "output": f"URL aberta no navegador padrao: {target}"}
        os.startfile(target)  # type: ignore[attr-defined]
        return {"ok": True, "output": f"Aberto com sucesso: {target}"}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao abrir '{target}': {e}"}


def tool_clipboard_get(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    try:
        import pyperclip

        return {"ok": True, "output": _truncate(pyperclip.paste() or "(área de transferência vazia)")}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao ler clipboard: {e}"}


def tool_clipboard_set(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    try:
        import pyperclip

        text = str(args.get("text", ""))
        pyperclip.copy(text)
        return {"ok": True, "output": f"Copiado para a área de transferência ({len(text)} chars)."}
    except Exception as e:
        return {"ok": False, "error": f"Erro ao escrever no clipboard: {e}"}


def tool_take_screenshot(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    try:
        import mss
        from PIL import Image

        fname = f"screenshot_{int(time.time())}.png"
        out_path = SCREENSHOTS_DIR / fname
        with mss.mss() as sct:
            mon_idx = int(args.get("monitor", 1))
            mon = sct.monitors[min(mon_idx, len(sct.monitors) - 1)]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            # Resize slightly if huge so local vision models process fast
            img.thumbnail((1600, 1600))
            img.save(out_path, format="PNG")
        b64 = base64.b64encode(out_path.read_bytes()).decode("ascii")
        return {
            "ok": True,
            "path": str(out_path),
            "output": f"Screenshot salvo em {out_path} ({img.width}x{img.height}). Imagem anexada para visão.",
            "attach_image_b64": b64,
        }
    except Exception as e:
        return {"ok": False, "error": f"Erro ao capturar tela: {e}"}


def tool_gui_action(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        action = str(args["action"]).lower()
        if action == "click":
            x, y = int(args["x"]), int(args["y"])
            clicks = int(args.get("clicks", 1))
            button = str(args.get("button", "left"))
            pyautogui.click(x=x, y=y, clicks=clicks, button=button)
            return {"ok": True, "output": f"Clique ({button}, x{clicks}) em ({x}, {y})."}
        if action == "move":
            x, y = int(args["x"]), int(args["y"])
            pyautogui.moveTo(x, y, duration=0.2)
            return {"ok": True, "output": f"Mouse movido para ({x}, {y})."}
        if action == "type":
            text = str(args.get("text", ""))
            pyautogui.write(text, interval=0.02)
            return {"ok": True, "output": f"Texto digitado ({len(text)} chars)."}
        if action == "hotkey":
            keys = args.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+")]
            pyautogui.hotkey(*keys)
            return {"ok": True, "output": f"Atalho pressionado: {'+'.join(keys)}"}
        if action == "press":
            key = str(args.get("key", "enter"))
            pyautogui.press(key)
            return {"ok": True, "output": f"Tecla pressionada: {key}"}
        if action == "scroll":
            amount = int(args.get("amount", -300))
            pyautogui.scroll(amount)
            return {"ok": True, "output": f"Scroll executado: {amount}"}
        if action == "screen_size":
            w, h = pyautogui.size()
            x, y = pyautogui.position()
            return {"ok": True, "output": f"Tela: {w}x{h} | Posição atual do mouse: ({x}, {y})"}
        return {"ok": False, "error": f"Ação GUI desconhecida: {action}"}
    except Exception as e:
        return {"ok": False, "error": f"Erro na automação GUI: {e}"}


def _search_ddg_html(query: str, max_results: int) -> list[dict[str, str]]:
    from urllib.parse import parse_qs, unquote, urlparse

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    }
    resp = httpx.post("https://html.duckduckgo.com/html/", data={"q": query}, headers=headers, follow_redirects=True, timeout=12.0)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    out: list[dict[str, str]] = []
    for block in soup.select(".result"):
        a = block.select_one(".result__a")
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        href = a.get("href", "")
        if "uddg=" in href:
            qs = parse_qs(urlparse(href).query)
            if qs.get("uddg"):
                href = unquote(qs["uddg"][0])
        if href.startswith("//"):
            href = "https:" + href
        snip_el = block.select_one(".result__snippet")
        body = snip_el.get_text(" ", strip=True) if snip_el else ""
        if title and href.startswith("http"):
            out.append({"title": title, "href": href, "body": body})
        if len(out) >= max_results:
            break
    return out


def _decode_bing_url(href: str) -> str:
    if "bing.com/ck/a" not in href:
        return href
    try:
        from urllib.parse import parse_qs, urlparse

        u_vals = parse_qs(urlparse(href).query).get("u")
        if u_vals and u_vals[0].startswith("a1"):
            raw = u_vals[0][2:]
            pad = "=" * ((4 - len(raw) % 4) % 4)
            decoded = base64.urlsafe_b64decode(raw + pad).decode("utf-8", errors="ignore")
            if decoded.startswith("http"):
                return decoded
    except Exception:
        pass
    return href


def _search_bing_html(query: str, max_results: int) -> list[dict[str, str]]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    }
    resp = httpx.get(
        "https://www.bing.com/search",
        params={"q": query, "setlang": "pt-BR"},
        headers=headers,
        follow_redirects=True,
        timeout=12.0,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    out: list[dict[str, str]] = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a")
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        href = _decode_bing_url(a.get("href", ""))
        p = li.select_one(".b_caption p") or li.select_one("p")
        body = p.get_text(" ", strip=True) if p else ""
        if title and href.startswith("http"):
            out.append({"title": title, "href": href, "body": body})
        if len(out) >= max_results:
            break
    return out


def _search_ddgs_bing(query: str, max_results: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    rows = list(DDGS().text(query, max_results=max_results, backend="bing"))
    return [
        {"title": r.get("title", ""), "href": r.get("href", ""), "body": r.get("body", "")}
        for r in rows
        if r.get("href")
    ]


def _search_google_news_rss(query: str, max_results: int) -> list[dict[str, str]]:
    resp = httpx.get(
        "https://news.google.com/rss/search",
        params={"q": query, "hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"},
        follow_redirects=True,
        timeout=10.0,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "xml")
    out: list[dict[str, str]] = []
    for item in soup.find_all("item")[:max_results]:
        title = item.title.get_text(strip=True) if item.title else ""
        href = item.link.get_text(strip=True) if item.link else ""
        pub = item.pubDate.get_text(strip=True) if item.pubDate else ""
        if title and href:
            out.append({"title": title, "href": href, "body": f"Publicado em: {pub}" if pub else ""})
    return out


def tool_web_search(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    query = str(args["query"]).strip()
    max_results = min(int(args.get("max_results", 8)), 15)
    if not query:
        return {"ok": False, "error": "Consulta de pesquisa vazia."}

    results: list[dict[str, str]] = []
    errors: list[str] = []
    used_sources: list[str] = []

    for name, fn in (
        ("DuckDuckGo", _search_ddg_html),
        ("Bing", _search_bing_html),
        ("DDGS-Bing", _search_ddgs_bing),
        ("GoogleNews", _search_google_news_rss),
    ):
        if len(results) >= max_results:
            break
        try:
            batch = fn(query, max_results)
            if batch:
                used_sources.append(name)
                seen = {r["href"] for r in results}
                for item in batch:
                    if item["href"] not in seen:
                        results.append(item)
                        seen.add(item["href"])
                    if len(results) >= max_results:
                        break
        except Exception as e:
            errors.append(f"{name}: {e}")

    if not results:
        return {"ok": False, "error": "Nenhum motor de busca retornou resultados. Detalhes: " + "; ".join(errors)}

    lines = [f"Fontes consultadas: {', '.join(used_sources)}\n"]
    for idx, r in enumerate(results, 1):
        lines.append(f"{idx}. **{r['title']}**\n   URL: {r['href']}\n   Resumo: {r['body']}")
    return {"ok": True, "output": "\n\n".join(lines)}


def tool_browser_open(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    url = str(args["url"]).strip()
    wait_ms = int(args.get("wait_ms", 2000))
    mode = str(args.get("mode", "smart"))
    actions = args.get("actions") or []
    try:
        return browser_engine.browse_url(url=url, wait_ms=wait_ms, mode=mode, actions=actions)
    except Exception as e:
        return {"ok": False, "error": f"Erro no navegador integrado ao abrir {url}: {e}"}


def tool_browser_search_and_read(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    query = str(args["query"]).strip()
    max_pages = min(int(args.get("max_pages", 2)), 3)
    search_res = tool_web_search({"query": query, "max_results": 6}, workspace)
    if not search_res.get("ok"):
        return search_res

    urls = re.findall(r"URL:\s*(https?://\S+)", search_res.get("output", ""))
    opened_sections: list[str] = []
    for u in urls[:max_pages]:
        try:
            page_res = browser_engine.browse_url(url=u, wait_ms=1800, mode="smart")
            if page_res.get("ok"):
                opened_sections.append(_truncate(page_res["output"], 7500))
        except Exception as e:
            opened_sections.append(f"Falha ao abrir {u}: {e}")

    combined = "=== RESULTADOS DA BUSCA ===\n" + search_res["output"]
    if opened_sections:
        combined += "\n\n=== CONTEUDO RENDERIZADO PELO NAVEGADOR INTEGRADO ===\n\n" + "\n\n---\n\n".join(opened_sections)
    return {"ok": True, "output": _truncate(combined, 18000)}


def tool_fetch_webpage(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    url = str(args["url"])
    render_js = bool(args.get("render_js", False))
    if render_js:
        return tool_browser_open({"url": url}, workspace)
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LocalGravity/1.0"}
        r = httpx.get(url, headers=headers, follow_redirects=True, timeout=15.0)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
            tag.decompose()
        title = soup.title.string.strip() if soup.title and soup.title.string else url
        text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
        # Auto-fallback to headless browser when static HTML looks like an empty JS/SPA page
        if len(text) < 500:
            try:
                return browser_engine.browse_url(url=url, wait_ms=2000, mode="smart")
            except Exception:
                pass
        return {"ok": True, "output": f"# {title}\nURL: {url}\n\n{_truncate(text, 12000)}"}
    except Exception:
        # Fallback to headless browser on HTTP block/403
        try:
            return browser_engine.browse_url(url=url, wait_ms=2000, mode="smart")
        except Exception as e:
            return {"ok": False, "error": f"Erro ao acessar {url}: {e}"}


def tool_download_file(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    url = str(args["url"])
    dst = _resolve_path(args["destination"], workspace)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as r:
            r.raise_for_status()
            total = 0
            with open(dst, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
                    total += len(chunk)
        return {"ok": True, "output": f"Download concluído: {dst} ({total} bytes)."}
    except Exception as e:
        return {"ok": False, "error": f"Erro no download: {e}"}


def tool_list_skills(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    sks = skills_manager.list_skills()
    lines = [f"- {s['id']} ({'ativa' if s['enabled'] else 'inativa'}): {s['description']}" for s in sks]
    return {"ok": True, "output": "\n".join(lines) or "Nenhuma skill instalada."}


def tool_read_skill(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    sid = str(args["skill_id"])
    content = skills_manager.read_skill(sid)
    if content is None:
        return {"ok": False, "error": f"Skill '{sid}' não encontrada."}
    return {"ok": True, "output": content}


def tool_create_skill(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    res = skills_manager.create_skill(
        skill_id=str(args["skill_id"]),
        name=str(args["name"]),
        description=str(args["description"]),
        instructions=str(args["instructions"]),
    )
    return {"ok": True, "output": f"Skill criada com sucesso: {res['id']} em {res['path']}"}


def tool_save_memory(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    res = database.save_memory(str(args["key"]), str(args["value"]), str(args.get("tags", "")))
    return {"ok": True, "output": f"Memória salva: [{res['key']}] = {res['value']}"}


def tool_search_memory(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    rows = database.search_memory(str(args.get("query", "")))
    if not rows:
        return {"ok": True, "output": "Nenhuma memoria encontrada."}
    lines = [f"- **{r['key']}**: {r['value']} (tags: {r['tags']})" for r in rows]
    return {"ok": True, "output": "\n".join(lines)}


def tool_query_learning(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    rows = learning_db.query_learning(str(args.get("query", "")), limit=int(args.get("limit", 10)))
    if not rows:
        return {"ok": True, "output": "Nenhum registro de feedback/aprendizado encontrado no learning.db."}
    lines = []
    for r in rows:
        tag = "CURTIDO" if r["rating"] > 0 else "NAO CURTIDO"
        note = f" | Nota: {r['note']}" if r.get("note") else ""
        lines.append(f"- [{tag}] Pedido: {r['user_prompt'][:120]}{note}")
    return {"ok": True, "output": "\n".join(lines)}


def tool_record_lesson(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    res = learning_db.save_lesson(str(args["topic"]), str(args["guidance"]))
    return {"ok": True, "output": f"Licao registrada em learning.db: [{res['topic']}] {res['guidance']}"}


def tool_delegate_to_specialist(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    role = str(args.get("role", "coder")).lower()
    task = str(args.get("task", "")).strip()
    image_path = args.get("image_path")
    if role not in ("coder", "vision", "research", "planner"):
        return {"ok": False, "error": f"Especialista invalido: '{role}'. Use 'coder', 'vision', 'research' ou 'planner'."}
    if not task:
        return {"ok": False, "error": "Informe a tarefa em `task`."}
    return multi_model.run_specialist_subagent(role=role, task=task, workspace=workspace, image_path=image_path)


def tool_generate_image(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    return media_engine.generate_media(
        kind="image",
        prompt=str(args.get("prompt", "")),
        workspace=workspace,
        filename=str(args.get("filename", "")),
        width=int(args.get("width") or 1024),
        height=int(args.get("height") or 1024),
        steps=int(args.get("steps") or 4),
    )


def tool_generate_video(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    return media_engine.generate_media(
        kind="video",
        prompt=str(args.get("prompt", "")),
        workspace=workspace,
        filename=str(args.get("filename", "")),
        num_frames=int(args.get("num_frames") or 24),
        fps=int(args.get("fps") or 8),
    )


def tool_generate_audio(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    return media_engine.generate_media(
        kind="audio",
        prompt=str(args.get("prompt", "")),
        workspace=workspace,
        filename=str(args.get("filename", "")),
    )


def tool_create_behavior(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    res = behavior_engine.create_behavior_from_source(
        name=str(args.get("name", "")),
        file_path=str(args.get("file_path", "")),
        instructions=str(args.get("instructions", "")),
        description=str(args.get("description", "")),
        workspace=workspace,
    )
    if not res.get("ok"):
        return res
    b = res.get("behavior") or {}
    return {
        "ok": True,
        "behavior_id": b.get("id", ""),
        "behavior_name": b.get("name", ""),
        "output": res.get("output") or f"Comportamento '{b.get('name')}' salvo com sucesso em learning.db e adicionado ao menu Comportamentos.",
    }


def tool_list_behaviors(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    items = learning_db.list_behaviors()
    if not items:
        return {"ok": True, "output": "Nenhum comportamento salvo em learning.db ainda."}
    lines = [
        f"- {b['name']} (id={b['id']}, {b['source_chars']} chars analisados, {b['traits_count']} tracos): {b['description']}"
        for b in items
    ]
    return {"ok": True, "output": "\n".join(lines)}


def tool_create_pdf(args: dict[str, Any], workspace: str) -> dict[str, Any]:
    from . import pdf_engine

    out_raw = str(args.get("output_path") or args.get("path") or "documento.pdf").strip()
    out_path = _resolve_path(out_raw, workspace)
    src_raw = str(args.get("source_file") or "").strip()
    src_path = _resolve_path(src_raw, workspace) if src_raw else None
    md_text = str(args.get("markdown") or args.get("content") or "")
    html_text = str(args.get("html") or "")

    return pdf_engine.create_pdf_document(
        output_path=out_path,
        markdown_text=md_text,
        html_text=html_text,
        source_file=src_path,
        title=str(args.get("title") or ""),
        subtitle=str(args.get("subtitle") or ""),
        author=str(args.get("author") or ""),
        theme=str(args.get("theme") or "modern"),
        page_size=str(args.get("page_size") or "A4"),
        orientation=str(args.get("orientation") or "portrait"),
        margin_mm=int(args.get("margin_mm") or 18),
        base_dir=Path(workspace),
    )


# ---------------------------------------------------------------------------
# Tool registry & Ollama JSON Schemas
# ---------------------------------------------------------------------------

TOOL_HANDLERS = {
    "list_directory": tool_list_directory,
    "read_file": tool_read_file,
    "write_file": tool_write_file,
    "edit_file": tool_edit_file,
    "create_pdf": tool_create_pdf,
    "search_files": tool_search_files,
    "find_files": tool_find_files,
    "move_or_copy": tool_move_or_copy,
    "delete_path": tool_delete_path,
    "run_command": tool_run_command,
    "get_system_info": tool_get_system_info,
    "list_processes": tool_list_processes,
    "kill_process": tool_kill_process,
    "open_app_or_url": tool_open_app_or_url,
    "clipboard_get": tool_clipboard_get,
    "clipboard_set": tool_clipboard_set,
    "take_screenshot": tool_take_screenshot,
    "gui_action": tool_gui_action,
    "web_search": tool_web_search,
    "browser_open": tool_browser_open,
    "browser_search_and_read": tool_browser_search_and_read,
    "fetch_webpage": tool_fetch_webpage,
    "download_file": tool_download_file,
    "list_skills": tool_list_skills,
    "read_skill": tool_read_skill,
    "create_skill": tool_create_skill,
    "save_memory": tool_save_memory,
    "search_memory": tool_search_memory,
    "query_learning": tool_query_learning,
    "record_lesson": tool_record_lesson,
    "delegate_to_specialist": tool_delegate_to_specialist,
    "generate_image": tool_generate_image,
    "generate_video": tool_generate_video,
    "generate_audio": tool_generate_audio,
    "create_behavior": tool_create_behavior,
    "list_behaviors": tool_list_behaviors,
}

CRITICAL_TOOLS = {"run_command", "delete_path", "kill_process", "gui_action"}


def _schema(name: str, desc: str, props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": required or [],
            },
        },
    }


OLLAMA_TOOL_SCHEMAS: list[dict[str, Any]] = [
    _schema(
        "list_directory",
        "Lista arquivos e subpastas de um diretório.",
        {
            "path": {"type": "string", "description": "Caminho relativo ao workspace ou absoluto. Padrão '.'"},
            "max_depth": {"type": "integer", "description": "Profundidade máxima (padrão 2)."},
        },
    ),
    _schema(
        "read_file",
        "Lê conteúdo de arquivos de texto/código, PDF, DOCX, XLSX ou imagens.",
        {
            "path": {"type": "string", "description": "Caminho do arquivo."},
            "start_line": {"type": "integer", "description": "Linha inicial opcional (1-based)."},
            "end_line": {"type": "integer", "description": "Linha final opcional."},
        },
        ["path"],
    ),
    _schema(
        "write_file",
        "Cria ou sobrescreve (ou anexa) um arquivo de texto/código.",
        {
            "path": {"type": "string", "description": "Caminho do arquivo."},
            "content": {"type": "string", "description": "Conteúdo completo a gravar."},
            "append": {"type": "boolean", "description": "Se true, adiciona ao final do arquivo."},
        },
        ["path", "content"],
    ),
    _schema(
        "edit_file",
        "Substitui um trecho exato em um arquivo existente e retorna o diff.",
        {
            "path": {"type": "string", "description": "Caminho do arquivo."},
            "old_text": {"type": "string", "description": "Trecho exato atual a substituir."},
            "new_text": {"type": "string", "description": "Novo conteúdo substituto."},
        },
        ["path", "old_text", "new_text"],
    ),
    _schema(
        "create_pdf",
        "Cria um arquivo PDF profissional e bem diagramado diretamente a partir de Markdown estruturado, HTML/CSS ou convertendo um arquivo .md/.html existente (suporta capas, titulos, subtitulos, tabelas, listas, blocos de codigo, imagens locais, quebras de pagina e 4 temas visuais). Use SEMPRE esta ferramenta para criar PDFs em vez de gambiarras no PowerShell.",
        {
            "output_path": {"type": "string", "description": "Caminho do arquivo PDF de saida (ex: relatorio.pdf ou C:\\Users\\...\\historia.pdf)."},
            "markdown": {"type": "string", "description": "Conteudo estruturado em Markdown (titulos #, ##, tabelas, listas, citacoes, codigo, <div class='page-break'></div>)."},
            "html": {"type": "string", "description": "Opcional: HTML/CSS customizado em vez de Markdown para layouts sob medida (curriculos, faturas, livros ilustrados)."},
            "source_file": {"type": "string", "description": "Opcional: caminho de um arquivo .md ou .html ja existente no disco para converter diretamente em PDF."},
            "title": {"type": "string", "description": "Titulo principal exibido no cabecalho/capa do PDF."},
            "subtitle": {"type": "string", "description": "Subtitulo opcional abaixo do titulo."},
            "author": {"type": "string", "description": "Autor ou metadado opcional (ex: data/departamento)."},
            "theme": {"type": "string", "enum": ["modern", "corporate", "editorial", "minimal"], "description": "Tema visual: modern (padrao), corporate (relatorios), editorial (livros/historias/artigos), minimal (limpo)."},
            "page_size": {"type": "string", "enum": ["A4", "Letter"], "description": "Tamanho da pagina (padrao A4)."},
            "orientation": {"type": "string", "enum": ["portrait", "landscape"], "description": "Orientacao da pagina (padrao portrait)."},
        },
        ["output_path"],
    ),
    _schema(
        "search_files",
        "Busca texto ou regex dentro dos arquivos de uma pasta.",
        {
            "query": {"type": "string", "description": "Texto ou expressão regular."},
            "path": {"type": "string", "description": "Pasta raiz da busca (padrão '.')."},
            "regex": {"type": "boolean", "description": "Se true, interpreta query como regex."},
        },
        ["query"],
    ),
    _schema(
        "find_files",
        "Encontra arquivos pelo nome usando padrão glob (ex: '*.py', '*relatorio*').",
        {
            "pattern": {"type": "string", "description": "Padrão glob."},
            "path": {"type": "string", "description": "Pasta raiz (padrão '.')."},
        },
        ["pattern"],
    ),
    _schema(
        "move_or_copy",
        "Move, renomeia ou copia um arquivo ou pasta.",
        {
            "source": {"type": "string", "description": "Caminho de origem."},
            "destination": {"type": "string", "description": "Caminho de destino."},
            "operation": {"type": "string", "enum": ["move", "copy"], "description": "move ou copy."},
        },
        ["source", "destination"],
    ),
    _schema(
        "delete_path",
        "Deleta um arquivo ou pasta.",
        {"path": {"type": "string", "description": "Caminho a deletar."}},
        ["path"],
    ),
    _schema(
        "run_command",
        "Executa um comando no Windows PowerShell 5.1 e retorna stdout/stderr e exit code. PROIBIDO usar Internet Explorer (iexplore, InternetExplorer.Application, Microsoft.HTMLFile, mshta) ou objetos COM legados. Use apenas cmdlets validos do PowerShell 5.1 (ex: -ErrorAction SilentlyContinue, nunca --erroraction), `python` ou `msedge --headless --disable-gpu --print-to-pdf=...` para converter HTML em PDF.",
        {
            "command": {"type": "string", "description": "Comando PowerShell 5.1 valido a executar (sem Internet Explorer / COM legado)."},
            "cwd": {"type": "string", "description": "Diretorio de trabalho (opcional)."},
            "timeout": {"type": "integer", "description": "Timeout em segundos (padrao 60)."},
        },
        ["command"],
    ),
    _schema(
        "get_system_info",
        "Retorna informações em tempo real de CPU, RAM, discos, GPUs NVIDIA, processos e Ollama.",
        {},
    ),
    _schema(
        "list_processes",
        "Lista processos rodando no Windows ordenados por uso de RAM.",
        {"filter": {"type": "string", "description": "Filtro opcional por nome do processo."}},
    ),
    _schema(
        "kill_process",
        "Encerra um processo no Windows por PID ou nome.",
        {
            "pid": {"type": "integer", "description": "PID do processo."},
            "name": {"type": "string", "description": "Nome do executável (ex: notepad.exe)."},
        },
    ),
    _schema(
        "open_app_or_url",
        "Abre um programa, arquivo ou URL no Windows.",
        {"target": {"type": "string", "description": "URL, caminho de arquivo ou nome de programa."}},
        ["target"],
    ),
    _schema("clipboard_get", "Lê o texto atual da área de transferência do Windows.", {}),
    _schema(
        "clipboard_set",
        "Copia um texto para a área de transferência do Windows.",
        {"text": {"type": "string", "description": "Texto a copiar."}},
        ["text"],
    ),
    _schema(
        "take_screenshot",
        "Captura um screenshot da tela do Windows para inspeção visual.",
        {"monitor": {"type": "integer", "description": "Índice do monitor (1 = principal)."}},
    ),
    _schema(
        "gui_action",
        "Controla mouse e teclado no Windows (click, move, type, hotkey, press, scroll, screen_size).",
        {
            "action": {"type": "string", "enum": ["click", "move", "type", "hotkey", "press", "scroll", "screen_size"]},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "clicks": {"type": "integer"},
            "button": {"type": "string"},
            "text": {"type": "string"},
            "keys": {"type": "array", "items": {"type": "string"}},
            "key": {"type": "string"},
            "amount": {"type": "integer"},
        },
        ["action"],
    ),
    _schema(
        "web_search",
        "Pesquisa na internet em tempo real e retorna titulos, URLs e resumos.",
        {
            "query": {"type": "string", "description": "Consulta de pesquisa."},
            "max_results": {"type": "integer", "description": "Quantidade de resultados (padrao 8)."},
        },
        ["query"],
    ),
    _schema(
        "browser_open",
        "Abre uma URL no navegador integrado invisivel (headless Edge), executa todo o JavaScript da pagina, extrai tabelas em Markdown, texto renderizado ou HTML sem usar a tela do usuario.",
        {
            "url": {"type": "string", "description": "URL completa (http/https)."},
            "wait_ms": {"type": "integer", "description": "Tempo extra em ms apos carregar para JS dinamico (padrao 2000)."},
            "mode": {"type": "string", "enum": ["smart", "links", "html"], "description": "smart (tabelas+texto), links (inclui links), html (DOM limpo)."},
            "actions": {
                "type": "array",
                "description": "Acoes opcionais na pagina: [{type: 'click'|'fill'|'press'|'scroll'|'wait', selector, value, key, pixels, ms}].",
                "items": {"type": "object"},
            },
        },
        ["url"],
    ),
    _schema(
        "browser_search_and_read",
        "Pesquisa na internet e ja abre automaticamente as melhores paginas no navegador integrado headless (com JavaScript) para ler dados reais, tabelas e noticias atualizadas.",
        {
            "query": {"type": "string", "description": "Consulta de pesquisa."},
            "max_pages": {"type": "integer", "description": "Quantas paginas abrir no navegador integrado (1 a 3, padrao 2)."},
        },
        ["query"],
    ),
    _schema(
        "fetch_webpage",
        "Baixa e extrai o texto principal limpo de uma pagina web (com fallback automatico para navegador headless se for pagina JS).",
        {
            "url": {"type": "string", "description": "URL completa (http/https)."},
            "render_js": {"type": "boolean", "description": "Se true, usa direto o navegador integrado headless."},
        },
        ["url"],
    ),
    _schema(
        "download_file",
        "Baixa um arquivo da internet para o disco local.",
        {
            "url": {"type": "string", "description": "URL do arquivo."},
            "destination": {"type": "string", "description": "Caminho local de destino."},
        },
        ["url", "destination"],
    ),
    _schema("list_skills", "Lista todas as skills disponíveis na pasta skills/.", {}),
    _schema(
        "read_skill",
        "Lê as instruções completas (SKILL.md) de uma skill específica.",
        {"skill_id": {"type": "string", "description": "ID da skill."}},
        ["skill_id"],
    ),
    _schema(
        "create_skill",
        "Cria uma nova skill reutilizável na pasta skills/.",
        {
            "skill_id": {"type": "string"},
            "name": {"type": "string"},
            "description": {"type": "string"},
            "instructions": {"type": "string"},
        },
        ["skill_id", "name", "description", "instructions"],
    ),
    _schema(
        "save_memory",
        "Salva uma preferência, fato ou informação importante na memória persistente local.",
        {
            "key": {"type": "string"},
            "value": {"type": "string"},
            "tags": {"type": "string"},
        },
        ["key", "value"],
    ),
    _schema(
        "search_memory",
        "Busca informacoes salvas na memoria persistente local.",
        {"query": {"type": "string"}},
    ),
    _schema(
        "query_learning",
        "Consulta avaliacoes (curtidas e nao curtidas) e preferencias do usuario salvas no banco SQLite learning.db.",
        {"query": {"type": "string"}, "limit": {"type": "integer"}},
    ),
    _schema(
        "record_lesson",
        "Registra uma licao ou ajuste de comportamento aprendido no banco SQLite learning.db para melhorar respostas futuras.",
        {
            "topic": {"type": "string", "description": "Tema curto (ex: edicao-arquivos, pesquisa, estilo)."},
            "guidance": {"type": "string", "description": "Regra ou preferencia aprendida."},
        },
        ["topic", "guidance"],
    ),
    _schema(
        "delegate_to_specialist",
        "Delega uma subtarefa para outro modelo local especialista (coder para programar/editar arquivos, vision para analisar imagens/screenshots, research para pesquisar na web, planner para planejar/revisar).",
        {
            "role": {"type": "string", "enum": ["coder", "vision", "research", "planner"], "description": "Especialista alvo."},
            "task": {"type": "string", "description": "Instrucao clara e completa do que o especialista deve fazer."},
            "image_path": {"type": "string", "description": "Opcional (apenas para role='vision'): caminho da imagem no disco."},
        },
        ["role", "task"],
    ),
    _schema(
        "generate_image",
        "Aciona automaticamente o modelo Ollama predefinido de Criacao de Imagens para gerar e salvar uma imagem PNG no workspace.",
        {
            "prompt": {"type": "string", "description": "Descricao detalhada em ingles ou portugues da imagem a gerar."},
            "filename": {"type": "string", "description": "Nome opcional do arquivo (ex: banner.png)."},
            "width": {"type": "integer", "description": "Largura em pixels (padrao 1024)."},
            "height": {"type": "integer", "description": "Altura em pixels (padrao 1024)."},
            "steps": {"type": "integer", "description": "Passos de inferencia (padrao 4 para modelos turbo/schnell)."},
        },
        ["prompt"],
    ),
    _schema(
        "generate_video",
        "Aciona automaticamente o modelo predefinido de Criacao de Videos para gerar e salvar um video MP4 no workspace.",
        {
            "prompt": {"type": "string", "description": "Descricao detalhada da cena e movimento do video."},
            "filename": {"type": "string", "description": "Nome opcional do arquivo (ex: clipe.mp4)."},
            "num_frames": {"type": "integer", "description": "Numero de quadros (padrao 24)."},
            "fps": {"type": "integer", "description": "Quadros por segundo (padrao 8)."},
        },
        ["prompt"],
    ),
    _schema(
        "generate_audio",
        "Aciona automaticamente o modelo predefinido de Criacao de Audios/Voz (TTS ou musica) para gerar e salvar um arquivo WAV no workspace.",
        {
            "prompt": {"type": "string", "description": "Texto a narrar ou descricao da musica/efeito sonoro."},
            "filename": {"type": "string", "description": "Nome opcional do arquivo (ex: narracao.wav)."},
        },
        ["prompt"],
    ),
    _schema(
        "create_behavior",
        "Cria um perfil de comportamento reutilizavel salvo em learning.db e adicionado ao menu Comportamentos. Le 100% de arquivos de conversa de QUALQUER tamanho (inclusive milhoes de caracteres, sem truncamento) via streaming Map-Reduce.",
        {
            "name": {"type": "string", "description": "Nome exato do comportamento definido pelo usuario no prompt (ex: Fotografo Editorial, Estilo Danilo)."},
            "file_path": {"type": "string", "description": "Caminho completo ou relativo do arquivo de conversa/documento a analisar completamente sem limite de tamanho."},
            "instructions": {"type": "string", "description": "Instrucoes extras ou regras diretas do comportamento definidas pelo usuario."},
            "description": {"type": "string", "description": "Descricao curta opcional do comportamento."},
        },
        ["name"],
    ),
    _schema(
        "list_behaviors",
        "Lista todos os perfis de comportamento salvos no banco learning.db.",
        {},
    ),
]


def execute_tool(name: str, args: dict[str, Any], workspace: str) -> dict[str, Any]:
    fn = TOOL_HANDLERS.get(name)
    if not fn:
        return {"ok": False, "error": f"Ferramenta desconhecida: {name}"}
    try:
        return fn(args or {}, workspace)
    except Exception as e:
        return {"ok": False, "error": f"Falha inesperada em {name}: {e}"}
