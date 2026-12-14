from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
import zlib
from typing import Any

from .config import DATA_DIR

LEARNING_DB_FILE = DATA_DIR / "learning.db"


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(LEARNING_DB_FILE), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_learning_db() -> None:
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS feedback (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                message_id TEXT NOT NULL UNIQUE,
                model TEXT NOT NULL DEFAULT '',
                user_prompt TEXT NOT NULL DEFAULT '',
                assistant_response TEXT NOT NULL DEFAULT '',
                tools_used TEXT NOT NULL DEFAULT '',
                rating INTEGER NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS lessons (
                id TEXT PRIMARY KEY,
                topic TEXT NOT NULL,
                guidance TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS conversation_checkpoints (
                conversation_id TEXT PRIMARY KEY,
                workspace TEXT NOT NULL DEFAULT '',
                last_model TEXT NOT NULL DEFAULT '',
                turn_count INTEGER NOT NULL DEFAULT 0,
                last_message_id TEXT NOT NULL DEFAULT '',
                summary_z BLOB NOT NULL,
                files_touched TEXT NOT NULL DEFAULT '[]',
                raw_bytes INTEGER NOT NULL DEFAULT 0,
                compressed_bytes INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS conversation_turn_digests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                turn_index INTEGER NOT NULL,
                message_id TEXT NOT NULL DEFAULT '',
                digest_z BLOB NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_turn_digests_conv
                ON conversation_turn_digests (conversation_id, turn_index);

            CREATE TABLE IF NOT EXISTS behaviors (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                instructions_z BLOB NOT NULL,
                source_file TEXT NOT NULL DEFAULT '',
                source_chars INTEGER NOT NULL DEFAULT 0,
                chunks_processed INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS behavior_traits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                behavior_id TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'padrao',
                trait_text TEXT NOT NULL,
                weight INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_behavior_traits_bid
                ON behavior_traits (behavior_id);
            """
        )


def save_feedback(
    conversation_id: str,
    message_id: str,
    rating: int,
    model: str = "",
    user_prompt: str = "",
    assistant_response: str = "",
    tools_used: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Save or update user rating (+1 like, -1 dislike) in learning.db."""
    now = time.time()
    val = 1 if int(rating) > 0 else -1
    prompt_snip = (user_prompt or "")[:500]
    resp_snip = (assistant_response or "")[:600]
    with _conn() as c:
        existing = c.execute("SELECT id FROM feedback WHERE message_id = ?", (message_id,)).fetchone()
        if existing:
            c.execute(
                """
                UPDATE feedback
                SET rating = ?, note = COALESCE(NULLIF(?, ''), note), updated_at = ?
                WHERE message_id = ?
                """,
                (val, note.strip(), now, message_id),
            )
            fid = existing["id"]
        else:
            fid = uuid.uuid4().hex[:12]
            c.execute(
                """
                INSERT INTO feedback (
                    id, conversation_id, message_id, model, user_prompt,
                    assistant_response, tools_used, rating, note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fid,
                    conversation_id,
                    message_id,
                    model,
                    prompt_snip,
                    resp_snip,
                    tools_used,
                    val,
                    note.strip(),
                    now,
                    now,
                ),
            )
    return {"ok": True, "id": fid, "message_id": message_id, "rating": val, "note": note.strip()}


def get_ratings_for_conversation(conversation_id: str) -> dict[str, dict[str, Any]]:
    with _conn() as c:
        rows = c.execute(
            "SELECT message_id, rating, note FROM feedback WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchall()
        return {r["message_id"]: {"rating": r["rating"], "note": r["note"]} for r in rows}


def save_lesson(topic: str, guidance: str) -> dict[str, Any]:
    lid = uuid.uuid4().hex[:10]
    now = time.time()
    with _conn() as c:
        c.execute(
            "INSERT INTO lessons (id, topic, guidance, created_at) VALUES (?, ?, ?, ?)",
            (lid, topic.strip(), guidance.strip(), now),
        )
    return {"id": lid, "topic": topic.strip(), "guidance": guidance.strip()}


def query_learning(query: str = "", limit: int = 12) -> list[dict[str, Any]]:
    q = f"%{query.strip()}%"
    with _conn() as c:
        if query.strip():
            rows = c.execute(
                """
                SELECT * FROM feedback
                WHERE user_prompt LIKE ? OR assistant_response LIKE ? OR note LIKE ?
                ORDER BY updated_at DESC LIMIT ?
                """,
                (q, q, q, limit),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM feedback ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_stats() -> dict[str, int]:
    with _conn() as c:
        likes = c.execute("SELECT COUNT(*) FROM feedback WHERE rating > 0").fetchone()[0]
        dislikes = c.execute("SELECT COUNT(*) FROM feedback WHERE rating < 0").fetchone()[0]
        lessons = c.execute("SELECT COUNT(*) FROM lessons").fetchone()[0]
        checkpoints = c.execute("SELECT COUNT(*) FROM conversation_checkpoints").fetchone()[0]
        behaviors = c.execute("SELECT COUNT(*) FROM behaviors").fetchone()[0]
        comp_row = c.execute(
            "SELECT COALESCE(SUM(raw_bytes), 0), COALESCE(SUM(compressed_bytes), 0) FROM conversation_checkpoints"
        ).fetchone()
        return {
            "likes": likes,
            "dislikes": dislikes,
            "lessons": lessons,
            "checkpoints": checkpoints,
            "behaviors": behaviors,
            "context_raw_bytes": int(comp_row[0] or 0),
            "context_compressed_bytes": int(comp_row[1] or 0),
        }


# ---------------------------------------------------------------------------
# Ultra-Compact Conversation Context Checkpoints (zlib-compressed in learning.db)
# ---------------------------------------------------------------------------

def _compress_text(text: str) -> bytes:
    return zlib.compress((text or "").encode("utf-8"), level=9)


def _decompress_text(blob: bytes | None) -> str:
    if not blob:
        return ""
    try:
        return zlib.decompress(blob).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _condense_text(text: str, max_len: int) -> str:
    """Strip bulky code fences/markdown noise and keep high-signal semantic text."""
    s = str(text or "")
    s = re.sub(r"```[\s\S]*?```", " [bloco_codigo] ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        return s[: max_len - 3].rstrip() + "..."
    return s


def _extract_touched_files(tool_calls: list[dict[str, Any]] | None) -> list[str]:
    files: list[str] = []
    for tc in tool_calls or []:
        if not isinstance(tc, dict):
            continue
        tname = str(tc.get("name") or "")
        args = tc.get("arguments") or {}
        if not isinstance(args, dict):
            continue
        if tname in ("write_file", "edit_file", "read_file", "download_file", "delete_path", "move_or_copy"):
            for key in ("path", "destination", "src", "dst"):
                val = str(args.get(key) or "").strip()
                if val and val not in files:
                    files.append(val)
        saved_p = str(tc.get("saved_path") or "").strip()
        if saved_p and saved_p not in files:
            files.append(saved_p)
    return files


def _format_turn_digest(
    turn_index: int,
    user_prompt: str,
    assistant_response: str,
    tool_calls: list[dict[str, Any]] | None = None,
) -> str:
    u = _condense_text(user_prompt, 150)
    a = _condense_text(assistant_response, 210)
    tools_used: list[str] = []
    for tc in tool_calls or []:
        if isinstance(tc, dict) and tc.get("name"):
            nm = str(tc["name"])
            if nm not in tools_used:
                tools_used.append(nm)
    t_part = f" | Acoes: {','.join(tools_used[:5])}" if tools_used else ""
    return f"T{turn_index}: Pedido={u}{t_part} | Feito={a}"


def _build_rolling_summary(
    digests: list[str],
    files_touched: list[str],
    workspace: str,
    last_model: str,
) -> str:
    """Assemble an ultra-compact checkpoint (<1500 chars) guaranteeing goal + last completed point are never cut."""
    header_lines: list[str] = []
    if workspace:
        header_lines.append(f"Workspace: {workspace}")
    if files_touched:
        short_files = []
        for f in files_touched[-12:]:
            norm = f.replace("\\", "/")
            parts = norm.split("/")
            short_files.append("/".join(parts[-2:]) if len(parts) > 2 else norm)
        header_lines.append("Arquivos tocados: " + ", ".join(short_files))
    if digests:
        header_lines.append(f"Objetivo inicial: {digests[0]}")

    tail_lines: list[str] = []
    if len(digests) >= 2:
        tail_lines.append(f"Ultimo ponto concluido: {digests[-1]}")

    # Reserve exact space for header + tail, then fit as many recent middle steps as budget allows
    max_chars = 1500
    base_len = len("\n".join(header_lines + tail_lines))
    budget = max_chars - base_len - 22  # room for "Etapas anteriores:\n"

    mid_selected: list[str] = []
    if len(digests) > 2 and budget > 60:
        candidates = digests[max(1, len(digests) - 5) : -1]
        used = 0
        for d in reversed(candidates):
            item = "- " + d
            if used + len(item) + 1 <= budget:
                mid_selected.append(item)
                used += len(item) + 1
            else:
                break
        mid_selected.reverse()

    lines = list(header_lines)
    if mid_selected:
        lines.append("Etapas anteriores:")
        lines.extend(mid_selected)
    lines.extend(tail_lines)
    return "\n".join(lines).strip()


def record_turn_checkpoint(
    conversation_id: str,
    user_prompt: str,
    assistant_response: str,
    tool_calls: list[dict[str, Any]] | None = None,
    workspace: str = "",
    model: str = "",
    message_id: str = "",
) -> dict[str, Any]:
    """Compress and persist the latest conversation turn into learning.db for minimal-space continuity."""
    if not conversation_id:
        return {"ok": False}
    now = time.time()
    new_files = _extract_touched_files(tool_calls)

    with _conn() as c:
        row = c.execute(
            "SELECT turn_count, files_touched FROM conversation_checkpoints WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        turn_index = int(row["turn_count"]) + 1 if row else 1
        merged_files: list[str] = []
        if row:
            try:
                merged_files = list(json.loads(row["files_touched"] or "[]"))
            except Exception:
                merged_files = []
        for f in new_files:
            if f in merged_files:
                merged_files.remove(f)
            merged_files.append(f)
        merged_files = merged_files[-24:]

        digest_txt = _format_turn_digest(turn_index, user_prompt, assistant_response, tool_calls)
        digest_z = _compress_text(digest_txt)

        c.execute(
            """
            INSERT INTO conversation_turn_digests (conversation_id, turn_index, message_id, digest_z, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (conversation_id, turn_index, message_id, digest_z, now),
        )
        # Retain at most 40 compact digests per conversation (keep turn 1 + last 39)
        c.execute(
            """
            DELETE FROM conversation_turn_digests
            WHERE conversation_id = ?
              AND turn_index > 1
              AND id NOT IN (
                  SELECT id FROM conversation_turn_digests
                  WHERE conversation_id = ?
                  ORDER BY turn_index DESC LIMIT 39
              )
            """,
            (conversation_id, conversation_id),
        )

        # Fetch Turn 1 + last 6 digests to roll up the compact checkpoint summary
        d_rows = c.execute(
            """
            SELECT turn_index, digest_z FROM conversation_turn_digests
            WHERE conversation_id = ?
            ORDER BY turn_index ASC
            """,
            (conversation_id,),
        ).fetchall()
        all_digests = [_decompress_text(r["digest_z"]) for r in d_rows]
        if len(all_digests) > 7:
            selected_digests = [all_digests[0]] + all_digests[-6:]
        else:
            selected_digests = all_digests

        summary_txt = _build_rolling_summary(selected_digests, merged_files, workspace, model)
        raw_bytes = len(summary_txt.encode("utf-8"))
        summary_z = _compress_text(summary_txt)
        comp_bytes = len(summary_z)

        c.execute(
            """
            INSERT INTO conversation_checkpoints (
                conversation_id, workspace, last_model, turn_count, last_message_id,
                summary_z, files_touched, raw_bytes, compressed_bytes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                workspace = excluded.workspace,
                last_model = excluded.last_model,
                turn_count = excluded.turn_count,
                last_message_id = excluded.last_message_id,
                summary_z = excluded.summary_z,
                files_touched = excluded.files_touched,
                raw_bytes = excluded.raw_bytes,
                compressed_bytes = excluded.compressed_bytes,
                updated_at = excluded.updated_at
            """,
            (
                conversation_id,
                workspace,
                model,
                turn_index,
                message_id,
                summary_z,
                json.dumps(merged_files, ensure_ascii=False),
                raw_bytes,
                comp_bytes,
                now,
            ),
        )

    return {
        "ok": True,
        "turn_count": turn_index,
        "raw_bytes": raw_bytes,
        "compressed_bytes": comp_bytes,
    }


def get_conversation_checkpoint(conversation_id: str) -> dict[str, Any] | None:
    if not conversation_id:
        return None
    with _conn() as c:
        row = c.execute(
            "SELECT * FROM conversation_checkpoints WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if not row:
            return None
        try:
            files = json.loads(row["files_touched"] or "[]")
        except Exception:
            files = []
        return {
            "conversation_id": row["conversation_id"],
            "workspace": row["workspace"],
            "last_model": row["last_model"],
            "turn_count": int(row["turn_count"]),
            "last_message_id": row["last_message_id"],
            "summary": _decompress_text(row["summary_z"]),
            "files_touched": files,
            "raw_bytes": int(row["raw_bytes"]),
            "compressed_bytes": int(row["compressed_bytes"]),
            "updated_at": row["updated_at"],
        }


def delete_conversation_checkpoint(conversation_id: str) -> None:
    if not conversation_id:
        return
    with _conn() as c:
        c.execute("DELETE FROM conversation_turn_digests WHERE conversation_id = ?", (conversation_id,))
        c.execute("DELETE FROM conversation_checkpoints WHERE conversation_id = ?", (conversation_id,))


def rebuild_checkpoint_from_messages(
    conversation_id: str,
    messages: list[dict[str, Any]],
    workspace: str = "",
    model: str = "",
) -> dict[str, Any] | None:
    """Rebuild compact checkpoint in learning.db from existing messages (used after rewind or legacy conversations)."""
    delete_conversation_checkpoint(conversation_id)
    pending_user = ""
    built: dict[str, Any] | None = None
    for m in messages:
        role = m.get("role")
        if role == "user":
            pending_user = str(m.get("content") or "")
        elif role == "assistant":
            built = record_turn_checkpoint(
                conversation_id=conversation_id,
                user_prompt=pending_user,
                assistant_response=str(m.get("content") or ""),
                tool_calls=m.get("tool_calls") or [],
                workspace=workspace,
                model=model,
                message_id=str(m.get("id") or ""),
            )
            pending_user = ""
    return built


def build_conversation_context_block(conversation_id: str) -> str:
    """Return a concise memory header from learning.db so the model resumes without reading full history."""
    cp = get_conversation_checkpoint(conversation_id)
    if not cp or not cp.get("summary"):
        return ""
    return (
        f"## Memoria Compacta desta Conversa ({cp['turn_count']} turnos anteriores, checkpoint em learning.db)\n"
        "Use este resumo como parametro do que ja foi feito e continue exatamente do ultimo ponto sem repetir etapas concluidas:\n"
        f"{cp['summary']}"
    )


# ---------------------------------------------------------------------------
# Behavior Profiles & Distilled Traits (stored compressed in learning.db)
# ---------------------------------------------------------------------------

def _slugify_behavior_id(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (name or "").strip().lower()).strip("-")
    return s[:48] or f"comp-{uuid.uuid4().hex[:8]}"


def save_behavior(
    name: str,
    instructions: str,
    description: str = "",
    traits: list[dict[str, Any]] | None = None,
    source_file: str = "",
    source_chars: int = 0,
    chunks_processed: int = 0,
    enabled: bool = True,
) -> dict[str, Any]:
    """Create or update a named behavior profile and its distilled traits in learning.db."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Informe um nome para o comportamento.")
    clean_instr = (instructions or "").strip()
    clean_desc = (description or "").strip() or _condense_text(clean_instr, 140)
    instr_z = _compress_text(clean_instr)
    now = time.time()

    with _conn() as c:
        existing = c.execute(
            "SELECT id FROM behaviors WHERE LOWER(name) = LOWER(?)",
            (clean_name,),
        ).fetchone()
        if existing:
            bid = existing["id"]
            c.execute(
                """
                UPDATE behaviors
                SET name = ?, description = ?, instructions_z = ?, source_file = ?,
                    source_chars = ?, chunks_processed = ?, enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_name,
                    clean_desc,
                    instr_z,
                    source_file,
                    int(source_chars or 0),
                    int(chunks_processed or 0),
                    1 if enabled else 0,
                    now,
                    bid,
                ),
            )
            c.execute("DELETE FROM behavior_traits WHERE behavior_id = ?", (bid,))
        else:
            bid = _slugify_behavior_id(clean_name)
            if c.execute("SELECT 1 FROM behaviors WHERE id = ?", (bid,)).fetchone():
                bid = f"{bid}-{uuid.uuid4().hex[:4]}"
            c.execute(
                """
                INSERT INTO behaviors (
                    id, name, description, instructions_z, source_file,
                    source_chars, chunks_processed, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid,
                    clean_name,
                    clean_desc,
                    instr_z,
                    source_file,
                    int(source_chars or 0),
                    int(chunks_processed or 0),
                    1 if enabled else 0,
                    now,
                    now,
                ),
            )

        for t in traits or []:
            if not isinstance(t, dict):
                continue
            tt = str(t.get("trait_text") or t.get("text") or "").strip()
            if not tt:
                continue
            cat = str(t.get("category") or "padrao").strip().lower()[:32]
            w = int(t.get("weight") or 1)
            c.execute(
                """
                INSERT INTO behavior_traits (behavior_id, category, trait_text, weight, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (bid, cat, tt[:400], max(1, w), now),
            )

    return get_behavior(bid) or {"id": bid, "name": clean_name}


def list_behaviors() -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute(
            """
            SELECT b.*,
                   (SELECT COUNT(*) FROM behavior_traits bt WHERE bt.behavior_id = b.id) AS traits_count
            FROM behaviors b
            ORDER BY b.updated_at DESC
            """
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            instr = _decompress_text(r["instructions_z"])
            out.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "description": r["description"],
                    "instructions": instr,
                    "source_file": r["source_file"],
                    "source_chars": int(r["source_chars"] or 0),
                    "chunks_processed": int(r["chunks_processed"] or 0),
                    "traits_count": int(r["traits_count"] or 0),
                    "compressed_bytes": len(r["instructions_z"] or b""),
                    "enabled": bool(r["enabled"]),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
            )
        return out


def get_behavior(bid_or_name: str) -> dict[str, Any] | None:
    key = (bid_or_name or "").strip()
    if not key:
        return None
    with _conn() as c:
        row = c.execute(
            "SELECT * FROM behaviors WHERE id = ? OR LOWER(name) = LOWER(?)",
            (key, key),
        ).fetchone()
        if not row:
            return None
        t_rows = c.execute(
            "SELECT id, category, trait_text, weight FROM behavior_traits WHERE behavior_id = ? ORDER BY weight DESC, id ASC",
            (row["id"],),
        ).fetchall()
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "instructions": _decompress_text(row["instructions_z"]),
            "source_file": row["source_file"],
            "source_chars": int(row["source_chars"] or 0),
            "chunks_processed": int(row["chunks_processed"] or 0),
            "compressed_bytes": len(row["instructions_z"] or b""),
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "traits": [dict(t) for t in t_rows],
        }


def update_behavior(
    bid: str,
    name: str | None = None,
    description: str | None = None,
    instructions: str | None = None,
    enabled: bool | None = None,
) -> dict[str, Any] | None:
    cur = get_behavior(bid)
    if not cur:
        return None
    new_name = (name if name is not None else cur["name"]).strip() or cur["name"]
    new_desc = (description if description is not None else cur["description"]).strip()
    new_instr = (instructions if instructions is not None else cur["instructions"]).strip()
    new_en = cur["enabled"] if enabled is None else bool(enabled)
    with _conn() as c:
        clash = c.execute(
            "SELECT id FROM behaviors WHERE LOWER(name) = LOWER(?) AND id != ?",
            (new_name, cur["id"]),
        ).fetchone()
        if clash:
            raise ValueError(f"Ja existe outro comportamento com o nome '{new_name}'.")
        c.execute(
            """
            UPDATE behaviors
            SET name = ?, description = ?, instructions_z = ?, enabled = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_name, new_desc, _compress_text(new_instr), 1 if new_en else 0, time.time(), cur["id"]),
        )
    return get_behavior(cur["id"])


def delete_behavior(bid: str) -> bool:
    cur = get_behavior(bid)
    if not cur:
        return False
    with _conn() as c:
        c.execute("DELETE FROM behavior_traits WHERE behavior_id = ?", (cur["id"],))
        c.execute("DELETE FROM behaviors WHERE id = ?", (cur["id"],))
    return True


def build_behavior_prompt_section(bid_or_name: str) -> str:
    """Build high-priority system-prompt instructions to fully embody the active learned behavior."""
    b = get_behavior(bid_or_name)
    if not b or not b.get("enabled"):
        return ""
    lines = [
        f"## PRIORIDADE MAXIMA — COMPORTAMENTO ATIVO: {b['name']}",
        "REGRA OBRIGATORIA DE IDENTIDADE E FALA:",
        "- Responda SEMPRE 100% no padrao, jeito de falar, personalidade, ritmo, vocabulario, expressoes, pontuacao e girias (quando fizerem parte do perfil) deste comportamento — totalmente igual a como esse comportamento responderia na pratica.",
        "- NUNCA volte para o tom formal, neutro, institucional ou robotico de assistente padrao.",
        "- Se o perfil usar linguagem informal, girias, abreviacoes, humor, sarcasmo ou respostas curtas/longas especificas, reproduza isso fielmente em TODAS as falas.",
        "- Ao cumprir tarefas ou usar ferramentas, execute o trabalho com precisao, mas redija TODA a resposta final com a voz exata deste comportamento.",
        "",
        "### Perfil do Comportamento:",
        b["instructions"],
    ]
    traits = b.get("traits") or []
    if traits:
        lines.append("\n### Tracos, Girias e Padroes Obrigatorios:")
        for t in traits[:18]:
            lines.append(f"- [{t['category']}]: {t['trait_text']}")
    return "\n".join(lines)


def build_learning_prompt_section() -> str:
    """Summarize recent likes/dislikes and lessons from learning.db to guide model behavior."""
    with _conn() as c:
        liked = c.execute(
            "SELECT user_prompt, tools_used, note FROM feedback WHERE rating > 0 ORDER BY updated_at DESC LIMIT 4"
        ).fetchall()
        disliked = c.execute(
            "SELECT user_prompt, tools_used, note FROM feedback WHERE rating < 0 ORDER BY updated_at DESC LIMIT 4"
        ).fetchall()
        lessons = c.execute(
            "SELECT topic, guidance FROM lessons ORDER BY created_at DESC LIMIT 6"
        ).fetchall()

    if not liked and not disliked and not lessons:
        return ""

    lines = ["## Aprendizado e Preferencias do Usuario (consultado em learning.db):"]
    if lessons:
        lines.append("Regras aprendidas:")
        for ls in lessons:
            lines.append(f"- [{ls['topic']}]: {ls['guidance']}")
    if liked:
        lines.append("Exemplos que o usuario APROVOU (mantenha esse padrao):")
        for r in liked:
            extra = f" | Nota: {r['note']}" if r["note"] else ""
            tools_s = f" | Ferramentas: {r['tools_used']}" if r["tools_used"] else ""
            lines.append(f"- Pedido: \"{r['user_prompt'][:120]}\"{tools_s}{extra}")
    if disliked:
        lines.append("Exemplos que o usuario NAO APROVOU (evite repetir esses erros):")
        for r in disliked:
            extra = f" | Motivo: {r['note']}" if r["note"] else ""
            tools_s = f" | Ferramentas: {r['tools_used']}" if r["tools_used"] else ""
            lines.append(f"- Pedido: \"{r['user_prompt'][:120]}\"{tools_s}{extra}")
    return "\n".join(lines)
