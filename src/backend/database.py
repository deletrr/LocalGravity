from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any

from .config import DB_FILE


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT '',
                workspace TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                thinking TEXT NOT NULL DEFAULT '',
                tool_calls TEXT NOT NULL DEFAULT '[]',
                images TEXT NOT NULL DEFAULT '[]',
                metrics TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL
            );
            """
        )
        # Safe migration for existing databases without metrics column
        cols = [r[1] for r in c.execute("PRAGMA table_info(messages)").fetchall()]
        if "metrics" not in cols:
            c.execute("ALTER TABLE messages ADD COLUMN metrics TEXT NOT NULL DEFAULT '{}'")


def create_conversation(title: str = "Nova Conversa", model: str = "", workspace: str = "") -> dict[str, Any]:
    cid = uuid.uuid4().hex[:12]
    now = time.time()
    with _conn() as c:
        c.execute(
            "INSERT INTO conversations (id, title, model, workspace, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (cid, title, model, workspace, now, now),
        )
    return {"id": cid, "title": title, "model": model, "workspace": workspace, "created_at": now, "updated_at": now}


def list_conversations() -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM conversations ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_conversation(cid: str) -> dict[str, Any] | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()
        return dict(row) if row else None


def update_conversation(cid: str, title: str | None = None, model: str | None = None, workspace: str | None = None) -> None:
    now = time.time()
    with _conn() as c:
        if title is not None:
            c.execute("UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?", (title, now, cid))
        if model is not None:
            c.execute("UPDATE conversations SET model = ?, updated_at = ? WHERE id = ?", (model, now, cid))
        if workspace is not None:
            c.execute("UPDATE conversations SET workspace = ?, updated_at = ? WHERE id = ?", (workspace, now, cid))
        if title is None and model is None and workspace is None:
            c.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, cid))


def delete_conversation(cid: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
        c.execute("DELETE FROM conversations WHERE id = ?", (cid,))


def add_message(
    conversation_id: str,
    role: str,
    content: str = "",
    thinking: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    images: list[str] | None = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    mid = uuid.uuid4().hex[:12]
    now = time.time()
    tc_json = json.dumps(tool_calls or [], ensure_ascii=False)
    img_json = json.dumps(images or [], ensure_ascii=False)
    met_json = json.dumps(metrics or {}, ensure_ascii=False)
    with _conn() as c:
        c.execute(
            """
            INSERT INTO messages (id, conversation_id, role, content, thinking, tool_calls, images, metrics, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, conversation_id, role, content, thinking, tc_json, img_json, met_json, now),
        )
        c.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
    return {
        "id": mid,
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "thinking": thinking,
        "tool_calls": tool_calls or [],
        "images": images or [],
        "metrics": metrics or {},
        "created_at": now,
    }


def get_messages(conversation_id: str) -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC",
            (conversation_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["tool_calls"] = json.loads(d.get("tool_calls") or "[]")
            except Exception:
                d["tool_calls"] = []
            try:
                d["images"] = json.loads(d.get("images") or "[]")
            except Exception:
                d["images"] = []
            try:
                d["metrics"] = json.loads(d.get("metrics") or "{}")
            except Exception:
                d["metrics"] = {}
            out.append(d)
        return out


def rewind_from_message(conversation_id: str, message_id: str, include_target: bool = True) -> dict[str, Any]:
    """Delete target message (if include_target) and all subsequent messages in the conversation."""
    with _conn() as c:
        row = c.execute(
            "SELECT id, role, content, created_at FROM messages WHERE conversation_id = ? AND id = ?",
            (conversation_id, message_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Mensagem nao encontrada."}
        ts = row["created_at"]
        if include_target:
            c.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND created_at >= ?",
                (conversation_id, ts),
            )
        else:
            c.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND created_at > ?",
                (conversation_id, ts),
            )
        c.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (time.time(), conversation_id))
        return {"ok": True, "removed_from": message_id, "prompt_text": row["content"]}


def save_memory(key: str, value: str, tags: str = "") -> dict[str, Any]:
    now = time.time()
    with _conn() as c:
        existing = c.execute("SELECT id FROM memories WHERE key = ?", (key,)).fetchone()
        if existing:
            c.execute("UPDATE memories SET value = ?, tags = ?, updated_at = ? WHERE id = ?", (value, tags, now, existing["id"]))
            mid = existing["id"]
        else:
            mid = uuid.uuid4().hex[:10]
            c.execute(
                "INSERT INTO memories (id, key, value, tags, updated_at) VALUES (?, ?, ?, ?, ?)",
                (mid, key, value, tags, now),
            )
    return {"id": mid, "key": key, "value": value, "tags": tags}


def search_memory(query: str = "") -> list[dict[str, Any]]:
    q = f"%{query.strip()}%"
    with _conn() as c:
        if query.strip():
            rows = c.execute(
                "SELECT * FROM memories WHERE key LIKE ? OR value LIKE ? OR tags LIKE ? ORDER BY updated_at DESC LIMIT 30",
                (q, q, q),
            ).fetchall()
        else:
            rows = c.execute("SELECT * FROM memories ORDER BY updated_at DESC LIMIT 30").fetchall()
        return [dict(r) for r in rows]
