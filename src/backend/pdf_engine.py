from __future__ import annotations

import html as html_lib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


_THEMES_CSS: dict[str, str] = {
    "modern": """
        :root {
            --ink: #1e293b;
            --muted: #475569;
            --accent: #2563eb;
            --accent-soft: #eff6ff;
            --border: #cbd5e1;
            --code-bg: #f1f5f9;
        }
        body { font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; color: var(--ink); line-height: 1.62; font-size: 11pt; }
        .doc-header { border-left: 5px solid var(--accent); padding: 10px 16px; background: var(--accent-soft); border-radius: 0 8px 8px 0; margin-bottom: 22px; }
        .doc-title { font-size: 22pt; font-weight: 700; color: #0f172a; margin: 0 0 4px 0; line-height: 1.2; }
        .doc-subtitle { font-size: 11.5pt; color: var(--muted); margin: 0; }
        .doc-meta { font-size: 9pt; color: var(--muted); margin-top: 6px; }
        h1 { font-size: 17pt; color: #0f172a; border-bottom: 2px solid var(--accent); padding-bottom: 4px; margin-top: 22px; }
        h2 { font-size: 13.5pt; color: var(--accent); margin-top: 18px; }
        h3 { font-size: 11.5pt; color: #0f172a; margin-top: 14px; }
    """,
    "corporate": """
        :root {
            --ink: #111827;
            --muted: #4b5563;
            --accent: #1e3a8a;
            --accent-soft: #f8fafc;
            --border: #d1d5db;
            --code-bg: #f3f4f6;
        }
        body { font-family: 'Segoe UI', Calibri, Arial, sans-serif; color: var(--ink); line-height: 1.58; font-size: 10.5pt; }
        .doc-header { background: var(--accent); color: #ffffff; padding: 18px 22px; border-radius: 6px; margin-bottom: 22px; }
        .doc-title { font-size: 21pt; font-weight: 700; color: #ffffff; margin: 0 0 4px 0; }
        .doc-subtitle { font-size: 11pt; color: #dbeafe; margin: 0; }
        .doc-meta { font-size: 9pt; color: #bfdbfe; margin-top: 8px; }
        h1 { font-size: 16pt; color: var(--accent); border-bottom: 1.5px solid var(--accent); padding-bottom: 4px; margin-top: 22px; }
        h2 { font-size: 13pt; color: #1f2937; margin-top: 16px; }
        h3 { font-size: 11pt; color: var(--accent); margin-top: 12px; }
    """,
    "editorial": """
        :root {
            --ink: #262626;
            --muted: #525252;
            --accent: #9a3412;
            --accent-soft: #fff7ed;
            --border: #d6d3d1;
            --code-bg: #fafaf9;
        }
        body { font-family: Georgia, 'Times New Roman', serif; color: var(--ink); line-height: 1.75; font-size: 11.5pt; }
        .doc-header { text-align: center; border-top: 2px solid var(--accent); border-bottom: 1px solid var(--border); padding: 18px 12px; margin-bottom: 26px; }
        .doc-title { font-size: 24pt; font-weight: 700; color: #1c1917; margin: 0 0 6px 0; letter-spacing: -0.3px; }
        .doc-subtitle { font-size: 12pt; font-style: italic; color: var(--muted); margin: 0; }
        .doc-meta { font-size: 9.5pt; color: var(--muted); margin-top: 8px; }
        h1 { font-size: 17pt; color: var(--accent); margin-top: 24px; }
        h2 { font-size: 14pt; color: #1c1917; margin-top: 18px; }
        h3 { font-size: 12pt; color: var(--muted); margin-top: 14px; }
        p { text-align: justify; }
    """,
    "minimal": """
        :root {
            --ink: #18181b;
            --muted: #52525b;
            --accent: #18181b;
            --accent-soft: #fafafa;
            --border: #e4e4e7;
            --code-bg: #f4f4f5;
        }
        body { font-family: 'Segoe UI', Arial, sans-serif; color: var(--ink); line-height: 1.6; font-size: 10.5pt; }
        .doc-header { border-bottom: 2px solid var(--ink); padding-bottom: 12px; margin-bottom: 20px; }
        .doc-title { font-size: 20pt; font-weight: 700; margin: 0 0 4px 0; }
        .doc-subtitle { font-size: 11pt; color: var(--muted); margin: 0; }
        .doc-meta { font-size: 9pt; color: var(--muted); margin-top: 6px; }
        h1 { font-size: 15.5pt; margin-top: 20px; }
        h2 { font-size: 13pt; margin-top: 16px; }
        h3 { font-size: 11pt; margin-top: 12px; }
    """,
}


def _find_chromium_browser() -> str | None:
    """Locate Microsoft Edge or Google Chrome on Windows/Linux for native headless PDF printing."""
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        shutil.which("chromium"),
        shutil.which("google-chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _markdown_to_html_body(md_text: str) -> str:
    try:
        import markdown as md_lib

        return md_lib.markdown(
            md_text,
            extensions=["tables", "fenced_code", "sane_lists", "nl2br"],
            output_format="html5",
        )
    except Exception:
        # Clean built-in fallback if markdown package is unavailable
        lines = md_text.splitlines()
        out: list[str] = []
        for line in lines:
            s = line.strip()
            if not s:
                continue
            if s.startswith("### "):
                out.append(f"<h3>{html_lib.escape(s[4:])}</h3>")
            elif s.startswith("## "):
                out.append(f"<h2>{html_lib.escape(s[3:])}</h2>")
            elif s.startswith("# "):
                out.append(f"<h1>{html_lib.escape(s[2:])}</h1>")
            elif s in ("---", "***"):
                out.append("<hr />")
            else:
                esc = html_lib.escape(s)
                esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
                esc = re.sub(r"\*(.+?)\*", r"<em>\1</em>", esc)
                esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
                out.append(f"<p>{esc}</p>")
        return "\n".join(out)


def _build_styled_html(
    body_html: str,
    title: str = "",
    subtitle: str = "",
    author: str = "",
    theme: str = "modern",
    page_size: str = "A4",
    orientation: str = "portrait",
    margin_mm: int = 18,
    base_dir: Path | None = None,
) -> str:
    theme_key = theme.strip().lower()
    if theme_key not in _THEMES_CSS:
        theme_key = "modern"
    orient = "landscape" if str(orientation).strip().lower() == "landscape" else "portrait"
    psize = "Letter" if str(page_size).strip().lower() == "letter" else "A4"
    margin = max(8, min(35, int(margin_mm or 18)))

    header_html = ""
    if title or subtitle or author:
        parts = []
        if title:
            parts.append(f'<div class="doc-title">{html_lib.escape(title)}</div>')
        if subtitle:
            parts.append(f'<div class="doc-subtitle">{html_lib.escape(subtitle)}</div>')
        if author:
            parts.append(f'<div class="doc-meta">{html_lib.escape(author)}</div>')
        header_html = f'<header class="doc-header">{"".join(parts)}</header>'

    base_tag = f'<base href="{base_dir.as_uri()}/" />' if base_dir else ""

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
{base_tag}
<title>{html_lib.escape(title or "Documento")}</title>
<style>
  @page {{
    size: {psize} {orient};
    margin: {margin}mm;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 0; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  {_THEMES_CSS[theme_key]}
  h1, h2, h3, h4 {{ page-break-after: avoid; break-after: avoid; }}
  p {{ margin: 0 0 10px 0; orphans: 3; widows: 3; }}
  ul, ol {{ margin: 0 0 12px 0; padding-left: 22px; }}
  li {{ margin-bottom: 4px; }}
  blockquote {{
    margin: 12px 0; padding: 10px 14px;
    border-left: 4px solid var(--accent); background: var(--accent-soft);
    color: var(--muted); border-radius: 0 6px 6px 0;
  }}
  table {{
    width: 100%; border-collapse: collapse; margin: 14px 0;
    font-size: 9.8pt; page-break-inside: auto;
  }}
  thead {{ display: table-header-group; }}
  tr {{ page-break-inside: avoid; break-inside: avoid; }}
  th, td {{ border: 1px solid var(--border); padding: 7px 9px; text-align: left; vertical-align: top; }}
  th {{ background: var(--accent-soft); font-weight: 700; color: var(--ink); }}
  pre {{
    background: var(--code-bg); border: 1px solid var(--border);
    border-radius: 6px; padding: 10px 12px; overflow-x: hidden;
    white-space: pre-wrap; word-break: break-word;
    font-family: Consolas, 'Courier New', monospace; font-size: 9pt;
    page-break-inside: avoid; break-inside: avoid;
  }}
  code {{
    background: var(--code-bg); padding: 1px 4px; border-radius: 3px;
    font-family: Consolas, 'Courier New', monospace; font-size: 9.2pt;
  }}
  pre code {{ background: transparent; padding: 0; }}
  img {{ max-width: 100%; height: auto; border-radius: 6px; margin: 10px 0; page-break-inside: avoid; }}
  hr {{ border: none; border-top: 1px solid var(--border); margin: 18px 0; }}
  .page-break {{ page-break-before: always; break-before: page; }}
</style>
</head>
<body>
{header_html}
<main>
{body_html}
</main>
</body>
</html>
"""


def _render_pdf_chromium(browser_exe: str, html_path: Path, output_pdf: Path) -> tuple[bool, str]:
    file_url = html_path.resolve().as_uri()
    cmd = [
        browser_exe,
        "--headless",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-extensions",
        "--no-pdf-header-footer",
        f"--print-to-pdf={output_pdf.resolve()}",
        file_url,
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            creationflags=creationflags,
        )
        if output_pdf.exists() and output_pdf.stat().st_size > 200:
            return True, f"chromium ({Path(browser_exe).name})"
        return False, (proc.stderr or proc.stdout or f"exit={proc.returncode}")[:300]
    except Exception as e:
        return False, str(e)


def _render_pdf_fpdf2(html_body: str, title: str, output_pdf: Path, page_size: str, orientation: str) -> tuple[bool, str]:
    try:
        from fpdf import FPDF

        orient = "L" if str(orientation).strip().lower() == "landscape" else "P"
        fmt = "Letter" if str(page_size).strip().lower() == "letter" else "A4"
        pdf = FPDF(orientation=orient, unit="mm", format=fmt)
        pdf.set_auto_page_break(auto=True, margin=16)
        pdf.add_page()
        # Use Windows Arial TTF when available for full UTF-8 / Portuguese accents
        font_loaded = False
        for fname, fpath in (
            ("ArialUTF8", r"C:\Windows\Fonts\arial.ttf"),
            ("ArialUTF8", r"C:\Windows\Fonts\segoeui.ttf"),
        ):
            if os.path.isfile(fpath):
                pdf.add_font(fname, "", fpath)
                pdf.set_font(fname, size=11)
                font_loaded = True
                break
        if not font_loaded:
            pdf.set_font("Helvetica", size=11)

        full_html = f"<h1>{html_lib.escape(title)}</h1>{html_body}" if title else html_body
        pdf.write_html(full_html)
        pdf.output(str(output_pdf))
        if output_pdf.exists() and output_pdf.stat().st_size > 200:
            return True, "fpdf2"
        return False, "fpdf2 nao gerou arquivo valido"
    except Exception as e:
        return False, f"fpdf2 erro: {e}"


def create_pdf_document(
    output_path: Path,
    markdown_text: str = "",
    html_text: str = "",
    source_file: Path | None = None,
    title: str = "",
    subtitle: str = "",
    author: str = "",
    theme: str = "modern",
    page_size: str = "A4",
    orientation: str = "portrait",
    margin_mm: int = 18,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a clean, structured PDF from Markdown, HTML, or an existing .md/.html source file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.suffix.lower() != ".pdf":
        output_path = output_path.with_suffix(".pdf")

    if source_file is not None:
        if not source_file.exists() or not source_file.is_file():
            return {"ok": False, "error": f"Arquivo de origem nao encontrado: {source_file}"}
        raw = source_file.read_text(encoding="utf-8", errors="replace")
        if source_file.suffix.lower() in (".html", ".htm"):
            html_text = raw
        else:
            markdown_text = raw
        if not base_dir:
            base_dir = source_file.parent

    if not markdown_text.strip() and not html_text.strip():
        return {"ok": False, "error": "Informe `markdown`, `html` ou `source_file` com conteudo para gerar o PDF."}

    is_full_html = bool(html_text.strip() and re.search(r"<html\b|<!doctype\s+html", html_text, re.IGNORECASE))
    if is_full_html:
        final_html = html_text
        body_for_fallback = html_text
    else:
        body_html = html_text if html_text.strip() else _markdown_to_html_body(markdown_text)
        body_for_fallback = body_html
        final_html = _build_styled_html(
            body_html=body_html,
            title=title,
            subtitle=subtitle,
            author=author,
            theme=theme,
            page_size=page_size,
            orientation=orientation,
            margin_mm=margin_mm,
            base_dir=base_dir or output_path.parent,
        )

    engine_used = ""
    errors: list[str] = []

    browser_exe = _find_chromium_browser()
    if browser_exe:
        with tempfile.TemporaryDirectory(prefix="lg_pdf_") as tmpdir:
            tmp_html = Path(tmpdir) / "document.html"
            tmp_html.write_text(final_html, encoding="utf-8")
            ok, info = _render_pdf_chromium(browser_exe, tmp_html, output_path)
            if ok:
                engine_used = info
            else:
                errors.append(f"Edge/Chrome headless: {info}")

    if not engine_used:
        ok, info = _render_pdf_fpdf2(body_for_fallback, title, output_path, page_size, orientation)
        if ok:
            engine_used = info
        else:
            errors.append(info)

    if not engine_used:
        return {"ok": False, "error": "Falha ao gerar PDF: " + " | ".join(errors)}

    size_kb = round(output_path.stat().st_size / 1024.0, 1)
    pages = 0
    try:
        from pypdf import PdfReader

        pages = len(PdfReader(str(output_path)).pages)
    except Exception:
        pass

    return {
        "ok": True,
        "path": str(output_path),
        "pages": pages,
        "size_kb": size_kb,
        "engine": engine_used,
        "output": (
            f"PDF criado com sucesso em `{output_path}` "
            f"({pages or '?'} pagina(s), {size_kb} KB, tema={theme}, motor={engine_used})."
        ),
    }
