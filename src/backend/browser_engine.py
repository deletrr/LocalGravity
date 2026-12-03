from __future__ import annotations

import os
import re
from typing import Any

from bs4 import BeautifulSoup


def _find_edge_or_chrome() -> tuple[str | None, str | None]:
    """Return (channel, executable_path) for installed Chromium-based browser on Windows."""
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for p in edge_paths:
        if os.path.isfile(p):
            return ("msedge", p)
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for p in chrome_paths:
        if os.path.isfile(p):
            return ("chrome", p)
    return ("msedge", None)


def _extract_tables_markdown(soup: BeautifulSoup) -> list[str]:
    md_tables: list[str] = []
    for table in soup.find_all("table")[:6]:
        rows = []
        for tr in table.find_all("tr")[:60]:
            cells = [c.get_text(" ", strip=True).replace("|", "/") for c in tr.find_all(["th", "td"])]
            if any(cells):
                rows.append(cells)
        if len(rows) < 2:
            continue
        col_count = max(len(r) for r in rows)
        norm_rows = [r + [""] * (col_count - len(r)) for r in rows]
        header = "| " + " | ".join(norm_rows[0]) + " |"
        sep = "| " + " | ".join(["---"] * col_count) + " |"
        body = ["| " + " | ".join(r) + " |" for r in norm_rows[1:]]
        md_tables.append("\n".join([header, sep] + body))
    return md_tables


def _clean_dom_content(html: str, visible_text: str, mode: str = "smart", max_chars: int = 16000) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()

    if mode == "html":
        cleaned = re.sub(r"\s+", " ", str(soup))
        return cleaned[:max_chars]

    parts: list[str] = []
    tables = _extract_tables_markdown(soup)
    if tables:
        parts.append("## Tabelas Extraidas da Pagina\n\n" + "\n\n".join(tables))

    # Prefer rendered inner_text (reflects dynamic JS content accurately)
    text_lines = [line.strip() for line in (visible_text or "").splitlines() if line.strip()]
    dedup_lines: list[str] = []
    for line in text_lines:
        if not dedup_lines or dedup_lines[-1] != line:
            dedup_lines.append(line)
    parts.append("## Conteudo Renderizado\n\n" + "\n".join(dedup_lines))

    if mode == "links":
        links = []
        seen = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            label = a.get_text(" ", strip=True)
            if href.startswith("http") and label and href not in seen:
                seen.add(href)
                links.append(f"- [{label[:80]}]({href})")
            if len(links) >= 40:
                break
        if links:
            parts.append("## Links Principais\n\n" + "\n".join(links))

    combined = "\n\n".join(parts)
    if len(combined) > max_chars:
        combined = combined[:max_chars] + f"\n\n... [truncado: {len(combined) - max_chars} chars restantes]"
    return combined


def browse_url(
    url: str,
    wait_ms: int = 2000,
    mode: str = "smart",
    actions: list[dict[str, Any]] | None = None,
    timeout_ms: int = 25000,
) -> dict[str, Any]:
    """Open URL in a hidden headless Microsoft Edge browser, execute JS/actions, and return rendered DOM/text."""
    from playwright.sync_api import sync_playwright

    channel, exe_path = _find_edge_or_chrome()
    launch_kwargs: dict[str, Any] = {
        "headless": True,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--disable-gpu",
            "--no-sandbox",
        ],
    }
    if exe_path:
        launch_kwargs["executable_path"] = exe_path
    elif channel:
        launch_kwargs["channel"] = channel

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            context = browser.new_context(
                locale="pt-BR",
                viewport={"width": 1366, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"
                ),
            )
            page = context.new_page()

            # Block heavy media/fonts to load dynamic JS pages fast
            page.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type in ("image", "media", "font")
                else route.continue_(),
            )

            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=min(8000, timeout_ms))
            except Exception:
                pass

            if wait_ms > 0:
                page.wait_for_timeout(min(wait_ms, 8000))

            # Optional scripted browser interactions (click, fill, press, scroll, wait)
            for act in actions or []:
                atype = str(act.get("type", "")).lower()
                sel = act.get("selector", "")
                if atype == "click" and sel:
                    page.locator(sel).first.click(timeout=6000)
                elif atype == "fill" and sel:
                    page.locator(sel).first.fill(str(act.get("value", "")), timeout=6000)
                elif atype == "press":
                    page.keyboard.press(str(act.get("key", "Enter")))
                elif atype == "scroll":
                    px = int(act.get("pixels", 800))
                    page.evaluate(f"window.scrollBy(0, {px})")
                elif atype == "wait":
                    page.wait_for_timeout(min(int(act.get("ms", 1500)), 6000))

            title = page.title()
            final_url = page.url
            html = page.content()
            visible_text = page.inner_text("body")
            extracted = _clean_dom_content(html, visible_text, mode=mode)
            return {
                "ok": True,
                "title": title,
                "url": final_url,
                "output": f"# {title}\nURL: {final_url}\n\n{extracted}",
            }
        finally:
            browser.close()
