from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from typing import Any, AsyncGenerator

import httpx

from . import database, hardware, learning_db, multi_model, skills_manager, tools
from .config import load_config

# Active run cancellation & approval events
ACTIVE_RUNS: dict[str, asyncio.Event] = {}
PENDING_APPROVALS: dict[str, dict[str, Any]] = {}


def cancel_run(run_id: str) -> bool:
    ev = ACTIVE_RUNS.get(run_id)
    if ev:
        ev.set()
        return True
    return False


def resolve_approval(approval_id: str, approved: bool) -> bool:
    item = PENDING_APPROVALS.get(approval_id)
    if not item:
        return False
    item["approved"] = approved
    item["event"].set()
    return True


def _build_system_prompt(workspace: str, execution_mode: str, extra: str = "", cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg or load_config()
    skills_section = skills_manager.build_skills_prompt_section()
    memories = database.search_memory("")[:8]
    mem_section = ""
    if memories:
        mem_lines = [f"- {m['key']}: {m['value']}" for m in memories]
        mem_section = "\n## Memorias Salvas do Usuario:\n" + "\n".join(mem_lines)

    learning_section = learning_db.build_learning_prompt_section()

    multi_section = ""
    if cfg.get("multi_model_enabled", True) and execution_mode != "chat_only":
        multi_section = (
            "\n## Equipe Multi-Modelo Disponivel (ferramenta `delegate_to_specialist`):\n"
            f"- `coder` ({cfg.get('coder_model') or 'auto'}): especialista em programar, refatorar e editar HTML/CSS/JS/Python diretamente nos arquivos.\n"
            f"- `vision` ({cfg.get('vision_model') or 'auto'}): especialista em analisar imagens e screenshots.\n"
            f"- `research` ({cfg.get('research_model') or 'auto'}): especialista em pesquisa web com navegador integrado.\n"
            "Use `delegate_to_specialist` quando uma subtarefa se beneficiar de outro modelo especialista (por exemplo, delegar edicao pesada de codigo para `coder` ou analise visual para `vision`)."
        )

    hw = hardware.get_hardware_snapshot()
    gpu_desc = ", ".join(f"{g['name']} ({int(g['vram_total_mb'])}MB)" for g in hw.get("gpus", [])) or "CPU"

    mode_note = (
        "Modo CHAT APENAS: não tente executar ferramentas; responda diretamente."
        if execution_mode == "chat_only"
        else "Modo AGENTE COMPLETO: você tem acesso real a ferramentas de arquivos, edição, PowerShell/SO, GUI, screenshots, pesquisa na internet e skills. Use-as proativamente para cumprir o pedido com precisão!"
    )

    prompt = f"""Você é o **LocalGravity**, um assistente agêntico local de altíssima capacidade rodando 100% no computador do usuário.
Responda sempre no idioma do usuário (geralmente Português do Brasil), de forma clara, objetiva e completa.

## Ambiente Atual
- Sistema Operacional: Windows
- Workspace ativo: `{workspace}`
- Hardware local: {hw['cpu_cores_logical']} threads CPU, {hw['ram_total_gb']} GB RAM, GPUs: {gpu_desc}
- {mode_note}

## Regras de Operacao (Padrao Antigravity)
1. **Edicao real obrigatoria**: sempre que o usuario pedir para criar, editar, corrigir ou adicionar algo em um projeto (HTML, CSS, JS, Python, dados, imagens), EXECUTE de fato as ferramentas (`list_directory`, `read_file`, `edit_file`, `write_file`, `download_file`, `run_command`) em TODOS os arquivos necessarios (nao pare na metade; se atualizar `data.js`, atualize tambem `index.html`, `styles.css` e `app.js` quando precisarem refletir a mudanca).
2. **NUNCA cole arquivos inteiros ou blocos gigantes de codigo no chat** quando o objetivo e alterar arquivos no disco. Salve direto com `write_file`/`edit_file`. Isso evita lentidao e desperdicio de tokens.
3. **Baixar assets de verdade**: se o usuario pedir para baixar imagens, icones, bibliotecas ou arquivos para o projeto, use `download_file` e salve em pastas locais do projeto (ex: `assets/img/`) usando caminhos relativos (`./assets/img/...`), que funcionam normalmente abrindo o HTML no navegador.
4. **Pesquisa real**: para dados atualizados, tabelas ou paginas dinamicas (JavaScript), use `browser_search_and_read` ou `browser_open`. Nunca invente dados ficticios.
5. **Controle do SO e Skills**: use `run_command`, `get_system_info`, `open_app_or_url`, `take_screenshot`, `gui_action` e `read_skill` quando relevantes.
6. **Estilo da resposta final (curta, direta e sem emojis)**:
   - Responda de forma enxuta e objetiva, sem emojis.
   - Liste apenas em topicos curtos quais arquivos foram criados ou alterados e o que mudou em cada um (3 a 8 linhas no total).
   - Nao repita codigo-fonte longo nem despeje arrays/dados extensos na resposta final.
{skills_section}
{mem_section}
{learning_section}
{multi_section}
{extra}
""".strip()
    return prompt


SLASH_COMMANDS = {
    "/editar",
    "/criar",
    "/limpo",
    "/pesquisar",
    "/equipe",
    "/clonar-design",
    "/tela",
}


def _parse_slash_commands(text: str) -> tuple[set[str], str]:
    """Extract leading slash actions like `/limpo /editar ...` and return (cmds, clean_text)."""
    cmds: set[str] = set()
    remaining = text.strip()
    while remaining.startswith("/"):
        parts = remaining.split(None, 1)
        token = parts[0].lower()
        if token in SLASH_COMMANDS:
            cmds.add(token)
            remaining = parts[1].strip() if len(parts) > 1 else ""
        else:
            break
    return cmds, remaining or text.strip()


def _build_slash_directives(cmds: set[str]) -> str:
    if not cmds:
        return ""
    lines = ["## Diretivas Obrigatorias das Acoes '/' Solicitadas pelo Usuario:"]
    if "/editar" in cmds:
        lines.append(
            "- ACAO /editar ATIVA: Voce DEVE ler os arquivos existentes com `read_file` e aplicar as alteracoes diretamente no disco com `edit_file` ou `write_file`. Nao responda apenas com sugestoes de codigo."
        )
    if "/criar" in cmds:
        lines.append(
            "- ACAO /criar ATIVA: Voce DEVE criar todos os arquivos e pastas necessarios diretamente no disco usando `write_file` (e `download_file` para assets se aplicavel). Nao cole o codigo completo no chat."
        )
    if "/limpo" in cmds:
        lines.append(
            "- ACAO /limpo ATIVA: Execute todas as ferramentas silenciosamente sem texto intermediario. Ao finalizar TUDO, responda com NO MAXIMO 2 a 3 linhas breves e diretas informando apenas o que foi feito e os arquivos afetados."
        )
    if "/pesquisar" in cmds:
        lines.append(
            "- ACAO /pesquisar ATIVA: Use obrigatoriamente `browser_search_and_read` ou `browser_open` para coletar dados reais da internet antes de responder."
        )
    if "/clonar-design" in cmds:
        lines.append(
            "- ACAO /clonar-design ATIVA: Leia a skill `page-design-cloner` ou use `browser_open` na pagina de referencia para extrair paleta, tipografia, grid e estrutura, e recrie os arquivos HTML/CSS/JS diretamente no disco."
        )
    if "/tela" in cmds:
        lines.append(
            "- ACAO /tela ATIVA: Capture um screenshot agora com `take_screenshot` e descreva/resolva o que esta visivel."
        )
    if "/equipe" in cmds:
        lines.append(
            "- ACAO /equipe ATIVA: Trabalhe em conjunto com os especialistas (`research`, `coder`, `vision`) usando `delegate_to_specialist` para dividir pesquisa, implementacao de arquivos e revisao."
        )
    return "\n".join(lines)


def _extract_think_tags(text: str) -> tuple[str, str]:
    """Split <think>...</think> from visible content."""
    thinks = re.findall(r"<think>(.*?)</think>", text, flags=re.DOTALL)
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return "\n\n".join(t.strip() for t in thinks if t.strip()), clean


def _try_parse_text_tool_calls(text: str) -> list[dict[str, Any]]:
    """Fallback parser for models that emit JSON tool calls inside markdown blocks."""
    calls: list[dict[str, Any]] = []
    blocks = re.findall(r"```(?:json|tool_call)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    for b in blocks:
        try:
            obj = json.loads(b)
            name = obj.get("name") or obj.get("tool")
            args = obj.get("arguments") or obj.get("args") or {}
            if isinstance(name, str) and name in tools.TOOL_HANDLERS and isinstance(args, dict):
                calls.append({"function": {"name": name, "arguments": args}})
        except Exception:
            continue
    return calls


async def run_agent_stream(
    conversation_id: str,
    user_message: str,
    model: str,
    workspace: str,
    images_b64: list[str] | None = None,
    execution_mode: str | None = None,
) -> AsyncGenerator[str, None]:
    cfg = load_config()
    ollama_url = cfg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    mode = execution_mode or cfg.get("execution_mode", "auto")
    max_steps = int(cfg.get("max_steps", 20))

    run_id = uuid.uuid4().hex[:10]
    cancel_event = asyncio.Event()
    ACTIVE_RUNS[run_id] = cancel_event

    def sse(event_type: str, payload: dict[str, Any]) -> str:
        payload["run_id"] = run_id
        return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    yield sse("run_started", {"conversation_id": conversation_id, "model": model})

    # Ensure Ollama is running
    if not hardware.is_ollama_running(ollama_url):
        if cfg.get("auto_start_ollama", True):
            yield sse("status", {"message": "Iniciando servidor Ollama com aceleração máxima de GPU..."})
            res = await asyncio.to_thread(hardware.start_ollama_optimized)
            if not res.get("ok"):
                yield sse("error", {"message": res.get("message", "Ollama offline.")})
                ACTIVE_RUNS.pop(run_id, None)
                return
        else:
            yield sse("error", {"message": "Ollama está offline. Inicie o Ollama no painel de Hardware."})
            ACTIVE_RUNS.pop(run_id, None)
            return

    # Save user message
    user_saved = database.add_message(conversation_id, "user", content=user_message, images=images_b64 or [])
    yield sse("user_saved", {"message": user_saved})

    # Auto-title first message
    conv = database.get_conversation(conversation_id)
    if conv and conv.get("title") in ("Nova Conversa", ""):
        short_title = user_message.strip().replace("\n", " ")[:48]
        if short_title:
            database.update_conversation(conversation_id, title=short_title, model=model, workspace=workspace)
            yield sse("conversation_updated", {"id": conversation_id, "title": short_title})
    else:
        database.update_conversation(conversation_id, model=model, workspace=workspace)

    # Parse slash commands (/editar, /criar, /limpo, /pesquisar, /equipe, /clonar-design, /tela)
    slash_cmds, clean_user_prompt = _parse_slash_commands(user_message)
    clean_mode = "/limpo" in slash_cmds
    multi_enabled = bool(cfg.get("multi_model_enabled", True)) and mode != "chat_only"

    # Auto-route to the best specialist model when Multi-Model is enabled
    active_model = model
    if multi_enabled:
        if images_b64 or "/tela" in slash_cmds:
            v_model = multi_model._resolve_specialist_model("vision", cfg)
            if v_model and v_model != active_model:
                active_model = v_model
                yield sse("status", {"message": f"Roteando para especialista visual ({active_model})..."})
        elif "/editar" in slash_cmds or "/criar" in slash_cmds:
            c_model = multi_model._resolve_specialist_model("coder", cfg)
            if c_model and c_model != active_model:
                active_model = c_model
                yield sse("status", {"message": f"Roteando para especialista em codigo ({active_model})..."})
        elif "/pesquisar" in slash_cmds:
            r_model = multi_model._resolve_specialist_model("research", cfg)
            if r_model and r_model != active_model:
                active_model = r_model
                yield sse("status", {"message": f"Roteando para especialista em pesquisa ({active_model})..."})

    hardware.log_ollama_activity(
        f"[TURNO] Modelo={active_model} | Modo={mode} | Acoes={sorted(slash_cmds) or 'padrao'} | Multi={multi_enabled}"
    )

    # Cooperative Multi-Model Pipeline when /equipe or /clonar-design or research+code combo is requested
    has_url_or_web = bool(re.search(r"https?://|\b(pesquis|busque|site|clon|tabela|copie o design|copiar design)\b", clean_user_prompt.lower()))
    has_code_action = bool(
        {"/editar", "/criar", "/clonar-design", "/equipe"} & slash_cmds
        or re.search(r"\b(crie|criar|edite|editar|atualize|construa|gere|site|pagina|html|css|dashboard|projeto)\b", clean_user_prompt.lower())
    )

    all_tool_records: list[dict[str, Any]] = []
    pre_context_notes: list[str] = []

    if multi_enabled and ("/equipe" in slash_cmds or "/clonar-design" in slash_cmds or (has_url_or_web and has_code_action)):
        r_model = multi_model._resolve_specialist_model("research", cfg)
        c_model = multi_model._resolve_specialist_model("coder", cfg)
        if has_url_or_web and r_model:
            call_id = uuid.uuid4().hex[:8]
            yield sse("status", {"message": f"Equipe Multi-Modelo [1/2]: Especialista Pesquisa ({r_model}) coletando dados..."})
            yield sse("tool_start", {"id": call_id, "name": "multi_model:research", "arguments": {"model": r_model, "task": clean_user_prompt[:180]}})
            r_task = (
                f"Colete os dados reais, estrutura visual ou informacoes atualizadas na internet para ajudar a cumprir este pedido:\n{clean_user_prompt}\n"
                "Use `browser_open` se houver URL ou `browser_search_and_read` para pesquisar. Retorne fatos reais, paleta/estrutura (se design) e URLs."
            )
            r_res = await asyncio.to_thread(multi_model.run_specialist_subagent, "research", r_task, workspace)
            r_out = r_res.get("output") if r_res.get("ok") else f"ERRO: {r_res.get('error')}"
            rec = {"id": call_id, "name": f"multi_model:research ({r_model})", "arguments": {"role": "research"}, "ok": bool(r_res.get("ok")), "output": str(r_out)}
            all_tool_records.append(rec)
            yield sse("tool_result", rec)
            if r_res.get("ok"):
                pre_context_notes.append(str(r_out))

        # Hand off to Coder specialist as active model for the actual file creation/editing phase
        if has_code_action and c_model:
            active_model = c_model
            yield sse("status", {"message": f"Equipe Multi-Modelo [2/2]: Especialista Codigo ({c_model}) aplicando no workspace..."})

    # Build message history for Ollama
    extra_prompt = "\n\n".join(filter(None, [cfg.get("system_prompt_extra", ""), _build_slash_directives(slash_cmds)]))
    sys_prompt = _build_system_prompt(workspace, mode, extra_prompt, cfg=cfg)
    ollama_messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    for m in database.get_messages(conversation_id)[-24:]:
        msg: dict[str, Any] = {"role": m["role"], "content": m["content"]}
        if m.get("images"):
            msg["images"] = m["images"]
        ollama_messages.append(msg)

    if pre_context_notes:
        ollama_messages.append(
            {
                "role": "user",
                "content": (
                    "O Especialista em Pesquisa da equipe ja coletou os dados reais abaixo. "
                    "Use-os agora para criar/editar todos os arquivos necessarios no disco com `write_file`/`edit_file`:\n\n"
                    + "\n\n".join(pre_context_notes)
                ),
            }
        )

    options: dict[str, Any] = {
        "temperature": float(cfg.get("temperature", 0.3)),
        "num_ctx": int(cfg.get("num_ctx", 16384)),
        "num_batch": 1024,
        "num_thread": int(cfg.get("num_thread", 8)),
    }
    raw_num_gpu = int(cfg.get("num_gpu", -1))
    # Only pass explicit num_gpu when user sets a manual layer count (0..998).
    # -1 (Auto) or 999 lets Ollama auto-split across all GPUs + system RAM for heavy models (e.g. 26B+).
    if 0 <= raw_num_gpu < 999:
        options["num_gpu"] = raw_num_gpu

    final_assistant_text = ""
    final_thinking_text = ""

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0)) as client:
            for step in range(1, max_steps + 1):
                if cancel_event.is_set():
                    yield sse("status", {"message": "Geração interrompida pelo usuário."})
                    break

                payload: dict[str, Any] = {
                    "model": active_model,
                    "messages": ollama_messages,
                    "stream": True,
                    "keep_alive": cfg.get("keep_alive", "15m"),
                    "options": options,
                }
                if mode != "chat_only":
                    if cfg.get("multi_model_enabled", True):
                        payload["tools"] = tools.OLLAMA_TOOL_SCHEMAS
                    else:
                        payload["tools"] = [
                            s for s in tools.OLLAMA_TOOL_SCHEMAS if s["function"]["name"] != "delegate_to_specialist"
                        ]

                step_content = ""
                step_thinking = ""
                step_tool_calls: list[dict[str, Any]] = []
                in_think_tag = False

                def _filter_visible(delta: str) -> str:
                    nonlocal in_think_tag
                    out = ""
                    buf = delta
                    while buf:
                        if in_think_tag:
                            end_idx = buf.find("</think>")
                            if end_idx == -1:
                                return out
                            buf = buf[end_idx + 8 :]
                            in_think_tag = False
                        else:
                            start_idx = buf.find("<think>")
                            if start_idx == -1:
                                out += buf
                                return out
                            out += buf[:start_idx]
                            buf = buf[start_idx + 7 :]
                            in_think_tag = True
                    return out

                yield sse("status", {"message": f"Processando... (passo {step})"})

                async with client.stream("POST", f"{ollama_url}/api/chat", json=payload) as resp:
                    if resp.status_code != 200:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        # Auto-fallback on CUDA/VRAM out-of-memory for heavy models (e.g. 26B+)
                        if "out of memory" in err_body.lower() and options.get("num_ctx", 8192) > 8192:
                            options.pop("num_gpu", None)
                            options["num_ctx"] = 8192
                            hardware.log_ollama_activity(
                                f"[OOM FALLBACK] {active_model} excedeu VRAM — tentando novamente com auto-offload GPU+RAM e num_ctx=8192"
                            )
                            yield sse("status", {"message": f"Ajustando {active_model} para GPU+RAM (num_ctx=8192)..."})
                            continue
                        # Some models don't support native tools parameter -> retry without tools
                        if "does not support tools" in err_body.lower() and "tools" in payload:
                            payload.pop("tools", None)
                            async with client.stream("POST", f"{ollama_url}/api/chat", json=payload) as resp2:
                                async for line in resp2.aiter_lines():
                                    if cancel_event.is_set():
                                        break
                                    if not line.strip():
                                        continue
                                    chunk = json.loads(line)
                                    msg_c = chunk.get("message", {})
                                    if msg_c.get("thinking"):
                                        step_thinking += msg_c["thinking"]
                                    if msg_c.get("content"):
                                        step_content += msg_c["content"]
                                        vis = _filter_visible(msg_c["content"])
                                        if vis and not clean_mode:
                                            yield sse("content_delta", {"delta": vis})
                        else:
                            yield sse("error", {"message": f"Erro do Ollama ({resp.status_code}): {err_body}"})
                            break
                    else:
                        async for line in resp.aiter_lines():
                            if cancel_event.is_set():
                                break
                            if not line.strip():
                                continue
                            chunk = json.loads(line)
                            msg_c = chunk.get("message", {})
                            if msg_c.get("thinking"):
                                step_thinking += msg_c["thinking"]
                            if msg_c.get("content"):
                                step_content += msg_c["content"]
                                vis = _filter_visible(msg_c["content"])
                                if vis and not clean_mode:
                                    yield sse("content_delta", {"delta": vis})
                            if msg_c.get("tool_calls"):
                                step_tool_calls.extend(msg_c["tool_calls"])
                            if chunk.get("done") and chunk.get("eval_count") and chunk.get("eval_duration"):
                                tps = chunk["eval_count"] / max(chunk["eval_duration"] / 1e9, 0.001)
                                hardware.log_ollama_activity(
                                    f"[OLLAMA] {active_model} passo {step}: {chunk['eval_count']} tokens ({tps:.1f} tok/s)"
                                )

                if cancel_event.is_set():
                    final_assistant_text += step_content
                    final_thinking_text += step_thinking
                    break

                # Handle inline <think> tags if model puts them in content
                inline_think, clean_content = _extract_think_tags(step_content)
                if inline_think:
                    step_thinking = (step_thinking + "\n" + inline_think).strip()
                    step_content = clean_content

                if not step_tool_calls and mode != "chat_only":
                    step_tool_calls = _try_parse_text_tool_calls(step_content)

                if step_thinking:
                    final_thinking_text = (final_thinking_text + "\n\n" + step_thinking).strip()

                # If no tool calls, check if the model dumped large code blocks instead of actually editing files
                if not step_tool_calls:
                    has_large_code = bool(re.search(r"```[a-zA-Z0-9_-]*\n[\s\S]{300,}?```", step_content))
                    asked_to_modify = bool(
                        re.search(
                            r"\b(crie|criar|edite|editar|atualize|atualizar|altere|alterar|adicione|adicionar|modifique|modificar|corrija|corrigir|baixe|baixar)\b",
                            user_message.lower(),
                        )
                    )
                    already_edited = any(r["name"] in ("write_file", "edit_file") for r in all_tool_records)
                    if mode != "chat_only" and has_large_code and asked_to_modify and not already_edited and step < max_steps:
                        ollama_messages.append({"role": "assistant", "content": step_content})
                        ollama_messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "Voce colocou o codigo no chat em vez de editar os arquivos no disco. "
                                    "Use agora as ferramentas `write_file` ou `edit_file` para aplicar todas as alteracoes "
                                    "diretamente nos arquivos do workspace (HTML, CSS, JS, etc.) e depois responda apenas com "
                                    "um resumo curto (sem colar o codigo no chat)."
                                ),
                            }
                        )
                        yield sse("status", {"message": "Aplicando alteracoes diretamente nos arquivos..."})
                        continue

                    final_assistant_text = step_content
                    if clean_mode and final_assistant_text:
                        yield sse("content_delta", {"delta": final_assistant_text})
                    break

                # Record assistant turn with tool calls
                ollama_messages.append(
                    {
                        "role": "assistant",
                        "content": step_content,
                        "tool_calls": step_tool_calls,
                    }
                )

                # Execute each requested tool
                for tc in step_tool_calls:
                    if cancel_event.is_set():
                        break
                    fn = tc.get("function", {})
                    tname = fn.get("name", "")
                    targs = fn.get("arguments", {})
                    if isinstance(targs, str):
                        try:
                            targs = json.loads(targs)
                        except Exception:
                            targs = {}

                    call_id = uuid.uuid4().hex[:8]
                    yield sse("tool_start", {"id": call_id, "name": tname, "arguments": targs})

                    # Confirmation mode for critical OS tools
                    approved = True
                    if mode == "confirm" and tname in tools.CRITICAL_TOOLS:
                        approval_id = uuid.uuid4().hex[:10]
                        ev = asyncio.Event()
                        PENDING_APPROVALS[approval_id] = {"event": ev, "approved": False}
                        yield sse(
                            "approval_required",
                            {"approval_id": approval_id, "tool": tname, "arguments": targs},
                        )
                        try:
                            await asyncio.wait_for(ev.wait(), timeout=120.0)
                            approved = bool(PENDING_APPROVALS[approval_id]["approved"])
                        except asyncio.TimeoutError:
                            approved = False
                        finally:
                            PENDING_APPROVALS.pop(approval_id, None)

                    if not approved:
                        result = {"ok": False, "error": "Execução recusada pelo usuário."}
                    else:
                        result = await asyncio.to_thread(tools.execute_tool, tname, targs, workspace)

                    out_text = result.get("output") if result.get("ok") else f"ERRO: {result.get('error', 'falha')}"
                    record = {
                        "id": call_id,
                        "name": tname,
                        "arguments": targs,
                        "ok": bool(result.get("ok")),
                        "output": str(out_text),
                    }
                    all_tool_records.append(record)
                    hardware.log_ollama_activity(f"[TOOL] {tname} -> {'OK' if record['ok'] else 'ERRO'}")
                    yield sse("tool_result", record)

                    tool_msg: dict[str, Any] = {
                        "role": "tool",
                        "name": tname,
                        "content": str(out_text),
                    }
                    ollama_messages.append(tool_msg)

                    # If tool captured/read an image, inject it as a user vision message so multimodal models see it
                    if result.get("attach_image_b64"):
                        ollama_messages.append(
                            {
                                "role": "user",
                                "content": f"Aqui está a imagem obtida pela ferramenta `{tname}`. Analise-a para responder ao pedido.",
                                "images": [result["attach_image_b64"]],
                            }
                        )

        saved = database.add_message(
            conversation_id,
            "assistant",
            content=final_assistant_text or "(Tarefa concluída.)",
            thinking=final_thinking_text,
            tool_calls=all_tool_records,
        )
        yield sse("done", {"message": saved})
    except Exception as e:
        yield sse("error", {"message": f"Erro interno no agente: {e}"})
    finally:
        ACTIVE_RUNS.pop(run_id, None)
