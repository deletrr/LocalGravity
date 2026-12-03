from __future__ import annotations

import sqlite3
import time
import uuid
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
        return {"likes": likes, "dislikes": dislikes, "lessons": lessons}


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
