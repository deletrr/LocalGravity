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
        comp_row = c.execute(
            "SELECT COALESCE(SUM(raw_bytes), 0), COALESCE(SUM(compressed_bytes), 0) FROM conversation_checkpoints"
        ).fetchone()
        return {
            "likes": likes,
            "dislikes": dislikes,
            "lessons": lessons,
            "checkpoints": checkpoints,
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
