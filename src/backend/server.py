from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, behavior_engine, cluster, database, debug_log, hardware, learning_db, multi_model, skills_manager, tools
from .config import get_frontend_dir, load_config, save_config

app = FastAPI(title="LocalGravity API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _log_requests(request: Request, call_next):
    path = request.url.path
    if path == "/api/debug/log":
        return await call_next(request)
    t0 = time.perf_counter()
    try:
        resp = await call_next(request)
        ms = int((time.perf_counter() - t0) * 1000)
        if not path.startswith("/assets") or ms > 200:
            debug_log.log_event("HTTP", f"{request.method} {path} -> {resp.status_code} ({ms}ms)")
        return resp
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        debug_log.log_event("HTTP", f"{request.method} {path} -> EXCEPTION ({ms}ms): {exc}")
        raise


class DebugLogReq(BaseModel):
    source: str = "FRONTEND"
    message: str


@app.post("/api/debug/log")
def write_frontend_log(req: DebugLogReq) -> dict[str, Any]:
    debug_log.log_event(req.source, req.message)
    return {"ok": True}

database.init_db()
learning_db.init_learning_db()


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class CreateConversationReq(BaseModel):
    title: str = "Nova Conversa"
    model: str = ""
    workspace: str = ""


class ChatReq(BaseModel):
    conversation_id: str
    message: str
    model: str
    workspace: str
    images: list[str] = []
    attachments: list[dict[str, Any]] = []
    execution_mode: str | None = None
    prompt_mode: str | None = None
    behavior_id: str | None = None


class BehaviorCreateReq(BaseModel):
    name: str
    file_path: str = ""
    instructions: str = ""
    description: str = ""
    workspace: str = ""
    model: str = ""


class BehaviorUpdateReq(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    enabled: bool | None = None


class ApprovalReq(BaseModel):
    approval_id: str
    approved: bool


class FileWriteReq(BaseModel):
    path: str
    content: str


class TerminalReq(BaseModel):
    command: str
    cwd: str


class SkillToggleReq(BaseModel):
    enabled: bool


class SkillCreateReq(BaseModel):
    skill_id: str
    name: str
    description: str
    instructions: str


class PullModelReq(BaseModel):
    model: str


class UnloadModelReq(BaseModel):
    model: str | None = None


class OpenUrlReq(BaseModel):
    url: str


class FeedbackReq(BaseModel):
    conversation_id: str
    message_id: str
    rating: int  # 1 or -1
    model: str = ""
    user_prompt: str = ""
    assistant_response: str = ""
    tools_used: str = ""
    note: str = ""


class RewindReq(BaseModel):
    message_id: str
    include_target: bool = True


class ServerUpsertReq(BaseModel):
    id: str = ""
    name: str = ""
    url: str
    enabled: bool = True
    specs: dict[str, Any] = {}


class ServerTestReq(BaseModel):
    url: str


class ClusterParallelReq(BaseModel):
    enabled: bool


# ---------------------------------------------------------------------------
# Health, Hardware, Cluster Servers & Ollama
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    snap = hardware.get_hardware_snapshot()
    return {"ok": True, "ollama_running": bool(snap.get("ollama_running"))}


@app.get("/api/hardware")
def get_hw(local_only: bool = False) -> dict[str, Any]:
    return hardware.get_hardware_snapshot(local_only=local_only)


@app.get("/api/servers")
async def get_servers() -> dict[str, Any]:
    local_hw = await asyncio.to_thread(hardware.get_hardware_snapshot, False, True)
    return await asyncio.to_thread(cluster.get_cluster_snapshot, None, local_hw, True)


@app.post("/api/servers")
async def upsert_server(req: ServerUpsertReq) -> dict[str, Any]:
    try:
        saved_srv, _ = cluster.add_or_update_server(req.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    snap = await asyncio.to_thread(hardware.get_hardware_snapshot, True, False)
    c_snap = snap.get("cluster") or await asyncio.to_thread(cluster.get_cluster_snapshot, None, snap, True)
    probed = next((s for s in c_snap.get("servers", []) if s["id"] == saved_srv["id"]), saved_srv)
    return {"ok": True, "server": probed, "cluster": c_snap}


@app.post("/api/servers/test")
async def test_server(req: ServerTestReq) -> dict[str, Any]:
    url = cluster.normalize_server_url(req.url)
    local_hw = await asyncio.to_thread(hardware.get_hardware_snapshot, False, True)
    res = await asyncio.to_thread(
        cluster.probe_server,
        {"id": "test", "name": url, "url": url, "enabled": True, "is_local": cluster.is_local_url(url), "specs": {}},
        local_hw,
    )
    return {"ok": bool(res.get("online")), "server": res}


@app.post("/api/servers/parallel")
async def set_cluster_parallel(req: ClusterParallelReq) -> dict[str, Any]:
    cfg = save_config({"cluster_parallel_enabled": bool(req.enabled)})
    cluster.invalidate_cluster_cache()
    snap = await asyncio.to_thread(hardware.get_hardware_snapshot, True, False)
    plan = await asyncio.to_thread(multi_model.compute_multi_model_plan, cfg)
    return {"ok": True, "parallel_enabled": bool(req.enabled), "cluster": snap.get("cluster"), "plan": plan}


@app.delete("/api/servers/{server_id}")
async def delete_server(server_id: str) -> dict[str, Any]:
    try:
        cluster.remove_server(server_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    snap = await asyncio.to_thread(hardware.get_hardware_snapshot, True, False)
    return {"ok": True, "cluster": snap.get("cluster")}


@app.post("/api/ollama/start")
async def start_ollama() -> dict[str, Any]:
    res = await asyncio.to_thread(hardware.start_ollama_optimized)
    cluster.invalidate_cluster_cache()
    return res


@app.post("/api/ollama/stop")
async def stop_ollama() -> dict[str, Any]:
    res = await asyncio.to_thread(hardware.stop_local_ollama)
    cluster.invalidate_cluster_cache()
    return res


@app.get("/api/models")
async def get_models() -> dict[str, Any]:
    c_snap = await asyncio.to_thread(cluster.get_cluster_snapshot, None, None, True)
    models = c_snap.get("all_models") or []
    running = bool(c_snap.get("online_servers", 0) > 0)
    if not running:
        running = hardware.is_ollama_running()
        models = hardware.list_ollama_models() if running else []
    return {
        "ollama_running": running,
        "models": models,
        "online_servers": c_snap.get("online_servers", 0),
    }


@app.post("/api/models/unload")
async def unload_model(req: UnloadModelReq) -> dict[str, Any]:
    hardware.log_ollama_activity(f"Descarregando modelo(s) da VRAM/RAM (alvo={req.model or 'todos'})...")
    res = await asyncio.to_thread(hardware.unload_models, req.model)
    hardware.log_ollama_activity(res.get("message", "Unload finalizado."))
    return res


@app.get("/api/ollama/logs")
def ollama_logs(tail: int = 100) -> dict[str, Any]:
    return hardware.get_ollama_logs(tail=tail)


@app.post("/api/ollama/logs/clear")
def ollama_logs_clear() -> dict[str, Any]:
    hardware.clear_ollama_activity()
    return {"ok": True}


@app.post("/api/open-url")
def open_external_url(req: OpenUrlReq) -> dict[str, Any]:
    import webbrowser

    url = req.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "URL invalida.")
    webbrowser.open(url)
    return {"ok": True, "url": url}


@app.post("/api/models/update-all")
async def update_all_models():
    cfg = load_config()
    base = cfg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    models = hardware.list_ollama_models(base)

    async def gen():
        if not models:
            yield f"data: {json.dumps({'status': 'Nenhum modelo instalado para atualizar.', 'done': True})}\n\n"
            return
        total_m = len(models)
        hardware.log_ollama_activity(f"Iniciando atualizacao de {total_m} modelo(s)...")
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                for idx, m in enumerate(models, 1):
                    mname = m["name"]
                    hardware.log_ollama_activity(f"[{idx}/{total_m}] Verificando atualizacao para {mname}...")
                    yield f"data: {json.dumps({'model': mname, 'index': idx, 'total_models': total_m, 'status': f'[{idx}/{total_m}] Verificando {mname}...'})}\n\n"
                    async with client.stream("POST", f"{base}/api/pull", json={"name": mname, "stream": True}) as r:
                        async for line in r.aiter_lines():
                            if not line.strip():
                                continue
                            try:
                                obj = json.loads(line)
                                obj["model"] = mname
                                obj["index"] = idx
                                obj["total_models"] = total_m
                                yield f"data: {json.dumps(obj)}\n\n"
                            except Exception:
                                pass
                    hardware.log_ollama_activity(f"[{idx}/{total_m}] {mname} atualizado.")
            yield f"data: {json.dumps({'status': f'Todos os {total_m} modelos verificados e atualizados.', 'done': True})}\n\n"
        except Exception as e:
            hardware.log_ollama_activity(f"Erro ao atualizar modelos: {e}")
            yield f"data: {json.dumps({'error': str(e), 'done': True})}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/models/pull")
async def pull_model(req: PullModelReq):
    cfg = load_config()
    base = cfg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    target_model = req.model.strip()

    async def gen():
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream("POST", f"{base}/api/pull", json={"name": target_model, "stream": True}) as r:
                    async for line in r.aiter_lines():
                        if line.strip():
                            yield f"data: {line}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/models/recommendations")
async def get_model_recommendations(force: bool = False) -> dict[str, Any]:
    return await asyncio.to_thread(hardware.fetch_ollama_recommendations, force)


@app.get("/api/models/search")
async def search_ollama_models(q: str = "", category: str = "all") -> dict[str, Any]:
    return await asyncio.to_thread(hardware.search_ollama_library, q, category)


@app.post("/api/models/delete")
async def delete_ollama_model(req: PullModelReq) -> dict[str, Any]:
    res = await asyncio.to_thread(hardware.delete_ollama_model, req.model)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Falha ao excluir modelo."))
    return res


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return load_config()


@app.post("/api/settings")
def update_settings(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = save_config(updates)
    if "ollama_url" in updates or "ollama_servers" in updates or "cluster_parallel_enabled" in updates:
        if "ollama_url" in updates and "ollama_servers" not in updates:
            # Keep primary server route synchronized with ollama_url
            servers = cluster.get_configured_servers(cfg)
            new_u = cluster.normalize_server_url(str(updates["ollama_url"]))
            if servers:
                servers[0]["url"] = new_u
                servers[0]["is_local"] = cluster.is_local_url(new_u)
                if servers[0]["is_local"]:
                    servers[0]["name"] = "Local (Este PC)"
                cfg = cluster.save_servers_list(servers)
        cluster.invalidate_cluster_cache()
    return cfg


@app.get("/api/multi-model/plan")
async def get_multi_model_plan() -> dict[str, Any]:
    return await asyncio.to_thread(multi_model.compute_multi_model_plan)


@app.post("/api/multi-model/apply")
async def apply_multi_model_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Save Multi-Model settings and cleanly restart local Ollama if slot policy changed."""
    old_cfg = load_config()
    old_plan = await asyncio.to_thread(multi_model.compute_multi_model_plan, old_cfg)
    new_cfg = save_config(updates)
    new_plan = await asyncio.to_thread(multi_model.compute_multi_model_plan, new_cfg)

    restarted = False
    restart_msg = ""
    need_restart = (
        old_plan.get("max_active_models") != new_plan.get("max_active_models")
        or bool(old_cfg.get("multi_model_enabled")) != bool(new_cfg.get("multi_model_enabled"))
    )
    if need_restart and hardware._is_local_ollama_url(new_cfg.get("ollama_url", "http://127.0.0.1:11434")):
        r = await asyncio.to_thread(hardware.start_ollama_optimized, True)
        restarted = bool(r.get("ok"))
        restart_msg = str(r.get("message") or "")

    return {
        "ok": True,
        "settings": new_cfg,
        "plan": new_plan,
        "ollama_restarted": restarted,
        "message": restart_msg or new_plan.get("mode_label", "Multi-Modelo salvo."),
    }


# ---------------------------------------------------------------------------
# Conversations & Agent Chat
# ---------------------------------------------------------------------------

@app.get("/api/conversations")
def list_convs() -> list[dict[str, Any]]:
    return database.list_conversations()


@app.post("/api/conversations")
def create_conv(req: CreateConversationReq) -> dict[str, Any]:
    cfg = load_config()
    return database.create_conversation(
        title=req.title,
        model=req.model or cfg.get("default_model", ""),
        workspace=req.workspace or cfg.get("workspace", str(Path.home() / "Desktop")),
    )


@app.get("/api/conversations/{cid}/messages")
def get_conv_messages(cid: str) -> list[dict[str, Any]]:
    msgs = database.get_messages(cid)
    ratings = learning_db.get_ratings_for_conversation(cid)
    for m in msgs:
        fb = ratings.get(m["id"])
        m["rating"] = fb["rating"] if fb else 0
        m["feedback_note"] = fb["note"] if fb else ""
    return msgs


@app.post("/api/conversations/{cid}/rewind")
def rewind_conv(cid: str, req: RewindReq) -> dict[str, Any]:
    res = database.rewind_from_message(cid, req.message_id, include_target=req.include_target)
    if res.get("ok"):
        conv = database.get_conversation(cid) or {}
        learning_db.rebuild_checkpoint_from_messages(
            cid,
            database.get_messages(cid),
            workspace=str(conv.get("workspace") or ""),
            model=str(conv.get("model") or ""),
        )
    return res


@app.get("/api/conversations/{cid}/checkpoint")
def get_conv_checkpoint(cid: str) -> dict[str, Any]:
    cp = learning_db.get_conversation_checkpoint(cid)
    return {"ok": bool(cp), "checkpoint": cp}


@app.post("/api/feedback")
def post_feedback(req: FeedbackReq) -> dict[str, Any]:
    return learning_db.save_feedback(
        conversation_id=req.conversation_id,
        message_id=req.message_id,
        rating=req.rating,
        model=req.model,
        user_prompt=req.user_prompt,
        assistant_response=req.assistant_response,
        tools_used=req.tools_used,
        note=req.note,
    )


@app.get("/api/learning/stats")
def learning_stats() -> dict[str, int]:
    return learning_db.get_stats()


# ---------------------------------------------------------------------------
# Behavior Profiles (learning.db)
# ---------------------------------------------------------------------------

@app.get("/api/behaviors")
def list_behaviors_api() -> dict[str, Any]:
    return {"behaviors": learning_db.list_behaviors()}


@app.get("/api/behaviors/{bid}")
def get_behavior_api(bid: str) -> dict[str, Any]:
    b = learning_db.get_behavior(bid)
    if not b:
        raise HTTPException(404, "Comportamento nao encontrado.")
    return b


@app.post("/api/behaviors/create")
async def create_behavior_api(req: BehaviorCreateReq):
    """Create a behavior from a local file of unlimited size or instructions, streaming live SSE progress."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def _cb(msg: str) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, {"status": msg})

    async def _worker() -> None:
        try:
            res = await asyncio.to_thread(
                behavior_engine.create_behavior_from_source,
                req.name,
                req.file_path,
                req.instructions,
                req.description,
                req.workspace or load_config().get("workspace", ""),
                req.model,
                _cb,
            )
            await queue.put({"done": True, **res})
        except Exception as e:
            await queue.put({"done": True, "ok": False, "error": str(e)})
        finally:
            await queue.put(None)

    asyncio.create_task(_worker())

    async def gen():
        while True:
            ev = await queue.get()
            if ev is None:
                break
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.put("/api/behaviors/{bid}")
def update_behavior_api(bid: str, req: BehaviorUpdateReq) -> dict[str, Any]:
    try:
        updated = learning_db.update_behavior(
            bid,
            name=req.name,
            description=req.description,
            instructions=req.instructions,
            enabled=req.enabled,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not updated:
        raise HTTPException(404, "Comportamento nao encontrado.")
    return updated


@app.delete("/api/behaviors/{bid}")
def delete_behavior_api(bid: str) -> dict[str, Any]:
    ok = learning_db.delete_behavior(bid)
    if not ok:
        raise HTTPException(404, "Comportamento nao encontrado.")
    cfg = load_config()
    if cfg.get("active_behavior_id") == bid:
        save_config({"active_behavior_id": ""})
    return {"ok": True}


@app.delete("/api/conversations/{cid}")
def del_conv(cid: str) -> dict[str, Any]:
    database.delete_conversation(cid)
    learning_db.delete_conversation_checkpoint(cid)
    return {"ok": True}


@app.post("/api/attachments/extract")
async def extract_attachment(file: UploadFile = File(...)) -> dict[str, Any]:
    """Extract text/content from uploaded files (PDF, DOCX, XLSX, CSV, code, text, audio metadata) for LLM context."""
    import io

    raw = await file.read()
    fname = file.filename or "arquivo"
    ext = Path(fname).suffix.lower()
    size = len(raw)

    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            pages = [f"--- Pagina {i} ---\n{p.extract_text() or ''}" for i, p in enumerate(reader.pages[:80], 1)]
            text = "\n\n".join(pages)
            return {"ok": True, "name": fname, "kind": "file", "size": size, "text": text[:48000]}

        if ext == ".docx":
            from docx import Document

            doc = Document(io.BytesIO(raw))
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables[:40]:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            return {"ok": True, "name": fname, "kind": "file", "size": size, "text": "\n".join(parts)[:48000]}

        if ext in (".xlsx", ".xlsm"):
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
            out = []
            for sh in wb.sheetnames[:12]:
                ws = wb[sh]
                out.append(f"=== Planilha: {sh} ===")
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= 400:
                        out.append("... [limite 400 linhas]")
                        break
                    out.append("\t".join("" if v is None else str(v) for v in row))
            return {"ok": True, "name": fname, "kind": "file", "size": size, "text": "\n".join(out)[:48000]}

        if ext in (".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"):
            # Save uploaded audio to data/uploads so tools/scripts can also process it
            from .config import DATA_DIR

            up_dir = DATA_DIR / "uploads"
            up_dir.mkdir(parents=True, exist_ok=True)
            dst = up_dir / fname
            dst.write_bytes(raw)
            return {
                "ok": True,
                "name": fname,
                "kind": "audio",
                "size": size,
                "saved_path": str(dst),
                "text": f"[Arquivo de audio anexado: {fname} ({round(size/1024,1)} KB) salvo em {dst}]",
            }

        # Default: text / code / csv / json / xml / md / log
        text = raw.decode("utf-8", errors="replace")
        return {"ok": True, "name": fname, "kind": "file", "size": size, "text": text[:48000]}
    except Exception as e:
        raise HTTPException(400, f"Erro ao processar anexo {fname}: {e}")


@app.post("/api/chat/stream")
async def chat_stream(req: ChatReq):
    return StreamingResponse(
        agent.run_agent_stream(
            conversation_id=req.conversation_id,
            user_message=req.message,
            model=req.model,
            workspace=req.workspace,
            images_b64=req.images,
            attachments=req.attachments,
            execution_mode=req.execution_mode,
            prompt_mode=req.prompt_mode,
            behavior_id=req.behavior_id,
        ),
        media_type="text/event-stream",
    )


@app.post("/api/chat/cancel/{run_id}")
def cancel_chat(run_id: str) -> dict[str, Any]:
    return {"ok": agent.cancel_run(run_id)}


@app.post("/api/chat/approve")
def approve_tool(req: ApprovalReq) -> dict[str, Any]:
    return {"ok": agent.resolve_approval(req.approval_id, req.approved)}


# ---------------------------------------------------------------------------
# Workspace Files & Editor
# ---------------------------------------------------------------------------

@app.get("/api/files/tree")
def file_tree(path: str) -> dict[str, Any]:
    root = Path(path)
    if not root.exists() or not root.is_dir():
        raise HTTPException(404, "Diretório não encontrado.")
    ignore = {".git", "__pycache__", "node_modules", ".venv", "venv"}
    items = []
    try:
        for entry in sorted(root.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if entry.name in ignore:
                continue
            items.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "is_dir": entry.is_dir(),
                    "size": entry.stat().st_size if entry.is_file() else 0,
                }
            )
    except PermissionError:
        pass
    return {"path": str(root), "parent": str(root.parent), "items": items[:300]}


@app.get("/api/files/read")
def file_read(path: str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "Arquivo não encontrado.")
    if p.stat().st_size > 2_000_000:
        raise HTTPException(400, "Arquivo muito grande para o editor (>2MB).")
    return {"path": str(p), "name": p.name, "content": p.read_text(encoding="utf-8", errors="replace")}


@app.get("/api/files/media")
def file_media(path: str):
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "Arquivo de midia nao encontrado.")
    if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".wav", ".mp3", ".ogg"):
        raise HTTPException(400, "Extensao de midia nao suportada para preview.")
    return FileResponse(str(p))


@app.post("/api/files/write")
def file_write(req: FileWriteReq) -> dict[str, Any]:
    p = Path(req.path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(req.content, encoding="utf-8", newline="\n")
    return {"ok": True, "path": str(p)}


# ---------------------------------------------------------------------------
# Quick Terminal
# ---------------------------------------------------------------------------

@app.post("/api/terminal/run")
async def run_term(req: TerminalReq) -> dict[str, Any]:
    return await asyncio.to_thread(tools.tool_run_command, {"command": req.command, "cwd": req.cwd}, req.cwd)


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------

@app.get("/api/skills")
def get_skills() -> list[dict[str, Any]]:
    return skills_manager.list_skills()


@app.post("/api/skills/{skill_id}/toggle")
def toggle_skill(skill_id: str, req: SkillToggleReq) -> list[dict[str, Any]]:
    return skills_manager.toggle_skill(skill_id, req.enabled)


@app.post("/api/skills")
def create_skill(req: SkillCreateReq) -> dict[str, Any]:
    return skills_manager.create_skill(req.skill_id, req.name, req.description, req.instructions)


# ---------------------------------------------------------------------------
# Static Frontend
# ---------------------------------------------------------------------------

FRONTEND_DIR = get_frontend_dir()
if FRONTEND_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR)), name="assets")


@app.get("/")
def serve_index():
    idx = FRONTEND_DIR / "index.html"
    if not idx.exists():
        raise HTTPException(404, f"index.html não encontrado em {FRONTEND_DIR}")
    return FileResponse(str(idx))
