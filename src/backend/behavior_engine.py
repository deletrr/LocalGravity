from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from . import hardware, learning_db
from .config import load_config


# ---------------------------------------------------------------------------
# Unlimited-Size Streaming File Reader (reads 100% of multi-million-char files)
# ---------------------------------------------------------------------------

def _resolve_input_path(file_path: str, workspace: str = "") -> Path:
    raw = (file_path or "").strip().strip('"').strip("'")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not p.is_absolute() and workspace:
        cand = Path(workspace) / p
        if cand.exists():
            return cand.resolve()
    return p.resolve()


def _extract_json_conversation_lines(obj: Any) -> Iterator[str]:
    """Yield readable conversation lines from ChatGPT, Claude, LocalGravity, or generic JSON structures."""
    if isinstance(obj, list):
        for item in obj:
            yield from _extract_json_conversation_lines(item)
    elif isinstance(obj, dict):
        # ChatGPT export format: {"title": ..., "mapping": {node_id: {"message": {...}}}}
        if isinstance(obj.get("mapping"), dict):
            if obj.get("title"):
                yield f"=== Conversa: {obj['title']} ==="
            for node in obj["mapping"].values():
                if not isinstance(node, dict):
                    continue
                msg = node.get("message")
                if not isinstance(msg, dict):
                    continue
                role = ((msg.get("author") or {}).get("role") or "msg").strip()
                content = msg.get("content") or {}
                parts = content.get("parts") if isinstance(content, dict) else None
                if isinstance(parts, list):
                    txt = " ".join(str(p) for p in parts if isinstance(p, str)).strip()
                    if txt:
                        yield f"{role}: {txt}"
                elif isinstance(content, str) and content.strip():
                    yield f"{role}: {content.strip()}"
            return

        # Standard messages array (Claude / OpenAI / LocalGravity)
        for key in ("messages", "chat_messages", "conversation", "history", "turns"):
            if isinstance(obj.get(key), list):
                yield from _extract_json_conversation_lines(obj[key])
                return

        # Single message dict
        role = obj.get("role") or obj.get("sender") or obj.get("author") or obj.get("speaker")
        text = obj.get("content") or obj.get("text") or obj.get("message") or obj.get("body")
        if isinstance(role, dict):
            role = role.get("role") or role.get("name") or "msg"
        if isinstance(text, str) and text.strip():
            yield f"{role or 'msg'}: {text.strip()}"
            return

        # Generic dict fallback
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                yield from _extract_json_conversation_lines(v)
            elif isinstance(v, str) and len(v.strip()) > 3:
                yield f"{k}: {v.strip()}"


def iter_full_file_chunks(file_path: str, workspace: str = "", chunk_chars: int = 20000) -> Iterator[str]:
    """Stream the ENTIRE file from start to EOF in fixed-size chunks with ZERO size truncation limit."""
    p = _resolve_input_path(file_path, workspace)
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Arquivo nao encontrado: {p}")

    ext = p.suffix.lower()
    buf: list[str] = []
    buf_len = 0

    def _flush() -> str:
        nonlocal buf, buf_len
        out = "\n".join(buf)
        buf = []
        buf_len = 0
        return out

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(p))
        for page in reader.pages:
            txt = (page.extract_text() or "").strip()
            if not txt:
                continue
            buf.append(txt)
            buf_len += len(txt) + 1
            if buf_len >= chunk_chars:
                yield _flush()
        if buf:
            yield _flush()
        return

    if ext == ".docx":
        from docx import Document

        doc = Document(str(p))
        for para in doc.paragraphs:
            t = para.text.strip()
            if not t:
                continue
            buf.append(t)
            buf_len += len(t) + 1
            if buf_len >= chunk_chars:
                yield _flush()
        for table in doc.tables:
            for row in table.rows:
                line = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                if line:
                    buf.append(line)
                    buf_len += len(line) + 1
                    if buf_len >= chunk_chars:
                        yield _flush()
        if buf:
            yield _flush()
        return

    if ext in (".html", ".htm"):
        from bs4 import BeautifulSoup

        raw = p.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        for line in soup.get_text("\n").splitlines():
            s = line.strip()
            if not s:
                continue
            buf.append(s)
            buf_len += len(s) + 1
            if buf_len >= chunk_chars:
                yield _flush()
        if buf:
            yield _flush()
        return

    if ext == ".json" and p.stat().st_size <= 250 * 1024 * 1024:
        try:
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            for line in _extract_json_conversation_lines(data):
                buf.append(line)
                buf_len += len(line) + 1
                if buf_len >= chunk_chars:
                    yield _flush()
            if buf:
                yield _flush()
            return
        except Exception:
            # Fall through to raw streaming reader if malformed/giant JSON
            buf = []
            buf_len = 0

    if ext == ".jsonl":
        with open(p, "r", encoding="utf-8", errors="replace") as fp:
            for raw_line in fp:
                s = raw_line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                    for line in _extract_json_conversation_lines(obj):
                        buf.append(line)
                        buf_len += len(line) + 1
                except Exception:
                    buf.append(s)
                    buf_len += len(s) + 1
                if buf_len >= chunk_chars:
                    yield _flush()
        if buf:
            yield _flush()
        return

    # Plain text / Markdown / WhatsApp export / CSV / Logs: true streaming line-by-line (handles multi-GB files!)
    with open(p, "r", encoding="utf-8", errors="replace") as fp:
        for raw_line in fp:
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                continue
            buf.append(line)
            buf_len += len(line) + 1
            if buf_len >= chunk_chars:
                yield _flush()
    if buf:
        yield _flush()


# ---------------------------------------------------------------------------
# Full-Corpus Statistical Profiling + Map-Reduce LLM Distillation
# ---------------------------------------------------------------------------

_STOPWORDS_PT_EN = {
    "que", "com", "para", "uma", "por", "mais", "como", "mas", "foi", "ser", "tem", "nao", "não",
    "isso", "esta", "está", "esse", "essa", "pelo", "pela", "dos", "das", "nos", "nas", "seu", "sua",
    "voce", "você", "sobre", "aqui", "onde", "quando", "muito", "tambem", "também", "pode", "fazer",
    "the", "and", "for", "that", "with", "this", "from", "you", "are", "have", "not", "but", "what",
    "user", "assistant", "system", "role", "content", "message", "http", "https",
}


def _analyze_full_corpus(
    file_path: str,
    workspace: str = "",
    max_llm_slices: int = 12,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Read 100% of the file without size limits, computing corpus stats and collecting evenly distributed slices."""
    total_chars = 0
    total_lines = 0
    chunks_count = 0
    questions = 0
    bullets = 0
    code_fences = 0
    speakers: Counter[str] = Counter()
    word_freq: Counter[str] = Counter()

    # Reservoir of chunk previews indexed by chunk number so we can pick evenly distributed windows across 0%..100%
    all_slice_candidates: list[tuple[int, str]] = []
    # Keep at most 48 candidate checkpoints in memory (thinning smoothly on massive 100M+ char files)
    keep_every = 1

    wa_pat = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}[,\s]+\d{1,2}:\d{2}(?::\d{2})?\s*-\s*([^:]{1,36}):")
    role_pat = re.compile(r"^([A-Za-zÀ-ÿ0-9 _.-]{2,28}):\s+")

    for chunk in iter_full_file_chunks(file_path, workspace=workspace, chunk_chars=20000):
        chunks_count += 1
        total_chars += len(chunk)
        lines = chunk.splitlines()
        total_lines += len(lines)
        questions += chunk.count("?")
        code_fences += chunk.count("```")

        for ln in lines:
            st = ln.strip()
            if st.startswith(("-", "*", "•")) or re.match(r"^\d+\.\s", st):
                bullets += 1
            m_wa = wa_pat.match(st)
            if m_wa:
                speakers[m_wa.group(1).strip()] += 1
            else:
                m_r = role_pat.match(st)
                if m_r:
                    sp = m_r.group(1).strip()
                    if not sp.lower().startswith(("http", "www", "erro", "nota")):
                        speakers[sp] += 1

        # Sample vocabulary across 100% of chunks
        for w in re.findall(r"[A-Za-zÀ-ÿ]{4,22}", chunk.lower()):
            if w not in _STOPWORDS_PT_EN:
                word_freq[w] += 1

        if (chunks_count - 1) % keep_every == 0:
            all_slice_candidates.append((chunks_count, chunk[:11000]))
            if len(all_slice_candidates) > 48:
                # Thin by 2x while ALWAYS preserving first and last!
                all_slice_candidates = [all_slice_candidates[0]] + all_slice_candidates[2::2]
                keep_every *= 2

        if progress_cb and (chunks_count == 1 or chunks_count % 10 == 0):
            progress_cb(f"Lendo arquivo completo: {total_chars:,} caracteres ({chunks_count} blocos)...".replace(",", "."))

    # Select up to `max_llm_slices` evenly distributed slices covering 0% -> 100% of the entire file
    if len(all_slice_candidates) <= max_llm_slices:
        selected_slices = all_slice_candidates
    else:
        step = (len(all_slice_candidates) - 1) / max(1, max_llm_slices - 1)
        idxs = sorted({round(i * step) for i in range(max_llm_slices)})
        selected_slices = [all_slice_candidates[i] for i in idxs]

    avg_line_len = round(total_chars / max(1, total_lines), 1)
    top_words = [w for w, _ in word_freq.most_common(18)]
    top_speakers = [f"{s} ({c}x)" for s, c in speakers.most_common(6)]

    stats_summary = (
        f"Arquivo analisado integralmente (100% lido sem cortes): {total_chars:,} caracteres, "
        f"{total_lines:,} linhas em {chunks_count} blocos.\n"
        f"- Tamanho medio por linha/turno: {avg_line_len} caracteres.\n"
        f"- Participantes/papeis detectados: {', '.join(top_speakers) if top_speakers else 'nao delimitado'}.\n"
        f"- Estrutura: {bullets} itens em lista, {code_fences // 2} blocos de codigo, {questions} perguntas.\n"
        f"- Vocabulario recorrente: {', '.join(top_words)}."
    ).replace(",", ".")

    return {
        "total_chars": total_chars,
        "total_lines": total_lines,
        "chunks_count": chunks_count,
        "stats_summary": stats_summary,
        "top_words": top_words,
        "top_speakers": top_speakers,
        "selected_slices": selected_slices,
    }


def _call_ollama_distill(model: str, system_msg: str, user_msg: str, cfg: dict[str, Any]) -> str:
    ollama_url = str(cfg.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    local = hardware._is_local_ollama_url(ollama_url)
    options, _ = hardware.compute_optimal_options(model, cfg, precise=True)
    options["num_ctx"] = min(int(options.get("num_ctx", 8192)), 8192)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        "stream": False,
        "keep_alive": cfg.get("keep_alive", "15m"),
        "options": options,
    }
    with httpx.Client(trust_env=not local, timeout=httpx.Timeout(240.0, connect=8.0)) as client:
        r = client.post(f"{ollama_url}/api/chat", json=payload)
        if r.status_code != 200:
            return ""
        data = r.json()
        txt = str((data.get("message") or {}).get("content") or "")
        # Strip any <think>...</think> reasoning block
        txt = re.sub(r"<think>[\s\S]*?</think>", "", txt).strip()
        return txt


def _parse_consolidated_json(raw: str, name: str, stats_summary: str, extra_notes: str) -> tuple[str, str, list[dict[str, Any]]]:
    """Parse LLM JSON output cleanly with a resilient fallback if model responds in plain Markdown."""
    m = re.search(r"\{[\s\S]*\}", raw or "")
    if m:
        try:
            obj = json.loads(m.group(0))
            desc = str(obj.get("description") or "").strip()
            instr = str(obj.get("instructions") or "").strip()
            traits_raw = obj.get("traits") or []
            traits: list[dict[str, Any]] = []
            for t in traits_raw:
                if isinstance(t, dict) and (t.get("trait_text") or t.get("text")):
                    traits.append(
                        {
                            "category": str(t.get("category") or "padrao"),
                            "trait_text": str(t.get("trait_text") or t.get("text")).strip(),
                            "weight": int(t.get("weight") or 2),
                        }
                    )
            if instr:
                return desc or f"Comportamento '{name}' destilado da conversa completa.", instr, traits
        except Exception:
            pass

    cleaned = (raw or "").strip()
    if cleaned:
        return f"Comportamento '{name}' aprendido a partir da analise completa.", cleaned[:3500], []

    # Pure deterministic fallback if Ollama was offline
    fallback_instr = (
        f"Adote o comportamento '{name}' baseado nas metricas reais extraidas do arquivo:\n"
        f"{stats_summary}\n"
        + (f"Orientacoes adicionais do usuario: {extra_notes}\n" if extra_notes else "")
        + "Mantenha consistencia de tom, vocabulario e extensao de resposta coerentes com esse historico."
    )
    return f"Comportamento '{name}' gerado por analise estatistica completa.", fallback_instr, []


def create_behavior_from_source(
    name: str,
    file_path: str = "",
    instructions: str = "",
    description: str = "",
    workspace: str = "",
    model: str = "",
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Build and persist a named behavior in learning.db (reading 100% of any file size via Map-Reduce)."""
    clean_name = (name or "").strip()
    if not clean_name:
        return {"ok": False, "error": "Informe o nome do comportamento a ser criado."}

    cfg = load_config()
    active_model = (model or cfg.get("default_model") or "").strip()
    if not active_model:
        installed = hardware.list_ollama_models(cfg.get("ollama_url"))
        if installed:
            active_model = installed[0]["name"]

    # Case 1: Direct behavior creation from prompt instructions (no file)
    if not (file_path or "").strip():
        if not (instructions or "").strip():
            return {"ok": False, "error": "Informe o caminho do arquivo de conversa ou as instrucoes do comportamento."}
        if progress_cb:
            progress_cb(f"Salvando comportamento '{clean_name}' em learning.db...")
        saved = learning_db.save_behavior(
            name=clean_name,
            instructions=instructions.strip(),
            description=description.strip() or f"Comportamento '{clean_name}' definido pelo usuario.",
            traits=[{"category": "regra", "trait_text": instructions.strip()[:380], "weight": 3}],
            source_file="",
            source_chars=len(instructions),
            chunks_processed=1,
        )
        return {"ok": True, "behavior": saved}

    # Case 2: Unlimited-size file ingestion + Map-Reduce distillation
    resolved = _resolve_input_path(file_path, workspace)
    if not resolved.exists() or not resolved.is_file():
        return {"ok": False, "error": f"Arquivo nao encontrado: {resolved}"}

    if progress_cb:
        progress_cb(f"Lendo integralmente '{resolved.name}' sem limite de tamanho...")
    hardware.log_ollama_activity(f"[COMPORTAMENTO] Iniciando leitura completa de {resolved} para '{clean_name}'...")

    corpus = _analyze_full_corpus(str(resolved), workspace=workspace, max_llm_slices=10, progress_cb=progress_cb)
    total_chars = corpus["total_chars"]
    chunks_count = corpus["chunks_count"]
    slices = corpus["selected_slices"]

    if total_chars == 0:
        return {"ok": False, "error": f"O arquivo '{resolved.name}' nao contem texto legivel."}

    map_notes: list[str] = []
    if active_model and hardware.is_ollama_running(cfg.get("ollama_url")):
        map_sys = (
            "Voce e um analista de estilo e comportamento conversacional. Extraia de forma fiel e sem emojis "
            "exatamente COMO o interlocutor/personagem fala neste trecho: tom de voz, nivel de informalidade, "
            "girias, expressoes recorrentes, vicios de linguagem, pontuacao, humor, ritmo e tamanho das respostas, "
            "alem de 2 a 3 exemplos literais curtos de falas caracteristicas. Responda em no maximo 10 topicos curtos."
        )
        for idx, (chunk_num, slice_txt) in enumerate(slices, 1):
            if progress_cb:
                progress_cb(
                    f"Analisando padroes ({total_chars:,} chars lidos) — trecho {idx}/{len(slices)} (bloco {chunk_num}/{chunks_count})...".replace(",", ".")
                )
            user_m = (
                f"Nome do comportamento: {clean_name}\n"
                + (f"Orientacao do usuario: {instructions}\n" if instructions else "")
                + f"Trecho {idx}/{len(slices)} (bloco {chunk_num} de {chunks_count} do arquivo):\n\n{slice_txt}"
            )
            note = _call_ollama_distill(active_model, map_sys, user_m, cfg)
            if note:
                map_notes.append(f"[Bloco {chunk_num}/{chunks_count}]\n{note[:950]}")

        if progress_cb:
            progress_cb(f"Consolidando perfil comportamental '{clean_name}' com {active_model}...")

        reduce_sys = (
            "Voce e um arquiteto de personas e comportamentos de IA. Consolide as analises parciais e estatisticas abaixo "
            "em um guia fiel para o modelo responder TOTALMENTE IGUAL ao comportamento original (incluindo girias, "
            "expressoes tipicas, informalidade, ritmo, humor, pontuacao e 3 a 5 exemplos literais curtos de falas). "
            "Retorne APENAS um JSON valido neste formato exato:\n"
            '{"description": "resumo curto em 1 frase", '
            '"instructions": "instrucoes detalhadas em portugues de como responder exatamente igual a este comportamento (tom, girias, expressoes, ritmo, estrutura, o que sempre falar/evitar e exemplos reais de falas)", '
            '"traits": [{"category": "tom|estilo|girias|vocabulario|estrutura|regra|exemplo", "trait_text": "padrao ou exemplo especifico", "weight": 3}]}'
        )
        reduce_user = (
            f"Comportamento alvo: {clean_name}\n"
            + (f"Orientacao explicita do usuario: {instructions}\n" if instructions else "")
            + f"\nEstatisticas de 100% do arquivo:\n{corpus['stats_summary']}\n\n"
            + "Analises extraidas ao longo de todo o arquivo:\n\n"
            + "\n\n".join(map_notes)[:14000]
        )
        raw_final = _call_ollama_distill(active_model, reduce_sys, reduce_user, cfg)
    else:
        raw_final = ""

    final_desc, final_instr, final_traits = _parse_consolidated_json(
        raw_final, clean_name, corpus["stats_summary"], instructions
    )
    if description.strip():
        final_desc = description.strip()
    if not final_traits:
        final_traits = [
            {"category": "estilo", "trait_text": corpus["stats_summary"].splitlines()[1].lstrip("- "), "weight": 2},
            {"category": "vocabulario", "trait_text": "Termos recorrentes: " + ", ".join(corpus["top_words"][:10]), "weight": 2},
        ]

    saved = learning_db.save_behavior(
        name=clean_name,
        instructions=final_instr,
        description=final_desc,
        traits=final_traits,
        source_file=str(resolved),
        source_chars=total_chars,
        chunks_processed=chunks_count,
    )
    hardware.log_ollama_activity(
        f"[COMPORTAMENTO] '{clean_name}' salvo em learning.db ({total_chars} chars, {chunks_count} blocos, {len(final_traits)} tracos)"
    )
    return {
        "ok": True,
        "behavior": saved,
        "total_chars": total_chars,
        "chunks_processed": chunks_count,
        "output": (
            f"Comportamento '{saved['name']}' criado e salvo em learning.db com sucesso!\n"
            f"- Arquivo lido 100% sem restricao de tamanho: {resolved} ({total_chars:,} caracteres em {chunks_count} blocos).\n"
            f"- Tracos extraidos: {len(saved.get('traits', []))}.\n"
            f"- Disponivel agora no menu Comportamentos."
        ).replace(",", "."),
    }
