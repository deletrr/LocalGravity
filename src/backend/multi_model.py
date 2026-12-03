from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

from . import hardware
from .config import load_config


def _resolve_specialist_model(role: str, cfg: dict[str, Any]) -> str:
    role_key = {
        "coder": "coder_model",
        "vision": "vision_model",
        "research": "research_model",
    }.get(role, "default_model")
    chosen = str(cfg.get(role_key) or "").strip()
    installed = [m["name"] for m in hardware.list_ollama_models(cfg.get("ollama_url"))]
    if chosen and (not installed or chosen in installed):
        return chosen
    # Smart auto-pick from installed models
    if role == "coder":
        for m in installed:
            if "coder" in m.lower() or "code" in m.lower():
                return m
    if role == "vision":
        for m in installed:
            if any(k in m.lower() for k in ("gemma4", "llava", "vl", "vision")):
                return m
    if installed:
        return installed[0]
    return chosen or str(cfg.get("default_model") or "")


def run_specialist_subagent(
    role: str,
    task: str,
    workspace: str,
    image_path: str | None = None,
    max_steps: int = 8,
) -> dict[str, Any]:
    """Run a focused specialist LLM subagent (coder, vision, or research) with role-scoped tools."""
    from . import tools

    cfg = load_config()
    ollama_url = str(cfg.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    model = _resolve_specialist_model(role, cfg)
    if not model:
        return {"ok": False, "error": f"Nenhum modelo configurado ou disponivel para o especialista '{role}'."}

    hardware.log_ollama_activity(f"[MULTI-MODELO] Acionando especialista '{role}' com modelo {model}...")

    role_tool_names: dict[str, list[str]] = {
        "coder": ["list_directory", "read_file", "write_file", "edit_file", "search_files", "find_files", "download_file", "run_command"],
        "research": ["browser_search_and_read", "browser_open", "web_search", "fetch_webpage", "download_file"],
        "vision": ["read_file", "take_screenshot"],
    }
    allowed_names = set(role_tool_names.get(role, []))
    scoped_schemas = [s for s in tools.OLLAMA_TOOL_SCHEMAS if s["function"]["name"] in allowed_names]

    role_prompts = {
        "coder": (
            f"Voce e o Especialista em Codigo do LocalGravity (workspace: {workspace}). "
            "Sua missao e ler, criar e editar os arquivos solicitados diretamente no disco usando "
            "`read_file`, `write_file`, `edit_file` e `download_file`. "
            "Nunca apenas cole codigo no texto; aplique todas as alteracoes nos arquivos reais e responda "
            "com um resumo curto e objetivo dos arquivos alterados (sem emojis)."
        ),
        "research": (
            f"Voce e o Especialista em Pesquisa Web do LocalGravity (workspace: {workspace}). "
            "Use `browser_search_and_read`, `browser_open` e `web_search` para coletar dados reais e atualizados "
            "da internet. Nunca invente dados. Retorne um resumo objetivo com os fatos reais e URLs consultadas."
        ),
        "vision": (
            f"Voce e o Especialista em Visao Computacional do LocalGravity (workspace: {workspace}). "
            "Analise a imagem fornecida com precisao tecnica e responda de forma direta e estruturada."
        ),
    }

    messages: list[dict[str, Any]] = [{"role": "system", "content": role_prompts.get(role, role_prompts["coder"])}]
    user_msg: dict[str, Any] = {"role": "user", "content": task}

    if image_path:
        p = Path(os.path.expandvars(os.path.expanduser(image_path)))
        if not p.is_absolute():
            p = Path(workspace) / p
        if p.exists() and p.is_file():
            user_msg["images"] = [base64.b64encode(p.read_bytes()).decode("ascii")]

    messages.append(user_msg)

    options: dict[str, Any] = {
        "temperature": 0.2 if role == "coder" else float(cfg.get("temperature", 0.3)),
        "num_ctx": int(cfg.get("num_ctx", 16384)),
        "num_batch": 1024,
        "num_thread": int(cfg.get("num_thread", 8)),
    }
    raw_num_gpu = int(cfg.get("num_gpu", -1))
    if 0 <= raw_num_gpu < 999:
        options["num_gpu"] = raw_num_gpu

    executed_actions: list[str] = []
    final_text = ""

    local = hardware._is_local_ollama_url(ollama_url)
    with httpx.Client(trust_env=not local, timeout=httpx.Timeout(240.0, connect=8.0)) as client:
        for _ in range(max_steps):
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": False,
                "keep_alive": cfg.get("keep_alive", "15m"),
                "options": options,
            }
            if scoped_schemas and role != "vision":
                payload["tools"] = scoped_schemas

            r = client.post(f"{ollama_url}/api/chat", json=payload)
            if r.status_code != 200 and "does not support tools" in r.text.lower() and "tools" in payload:
                payload.pop("tools", None)
                r = client.post(f"{ollama_url}/api/chat", json=payload)
            if r.status_code != 200:
                return {"ok": False, "error": f"Erro no especialista {role} ({model}): HTTP {r.status_code} {r.text[:300]}"}

            data = r.json()
            msg = data.get("message", {}) or {}
            content = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.DOTALL).strip()
            tcalls = msg.get("tool_calls") or []

            if not tcalls:
                final_text = content
                break

            messages.append({"role": "assistant", "content": content, "tool_calls": tcalls})
            for tc in tcalls:
                fn = tc.get("function", {})
                tname = fn.get("name", "")
                targs = fn.get("arguments", {})
                if isinstance(targs, str):
                    try:
                        targs = json.loads(targs)
                    except Exception:
                        targs = {}
                if tname not in allowed_names:
                    res = {"ok": False, "error": f"Ferramenta '{tname}' nao permitida para especialista '{role}'."}
                else:
                    res = tools.execute_tool(tname, targs, workspace)
                out_str = res.get("output") if res.get("ok") else f"ERRO: {res.get('error')}"
                executed_actions.append(f"{tname}({'ok' if res.get('ok') else 'erro'})")
                hardware.log_ollama_activity(f"[MULTI-MODELO:{role}/{model}] {tname} -> {'OK' if res.get('ok') else 'ERRO'}")
                messages.append({"role": "tool", "name": tname, "content": str(out_str)})

    hardware.log_ollama_activity(f"[MULTI-MODELO] Especialista '{role}' ({model}) concluiu ({len(executed_actions)} acoes).")
    header = f"[Especialista {role} | Modelo: {model}]"
    if executed_actions:
        header += f"\nAcoes executadas: {', '.join(executed_actions)}"
    return {
        "ok": True,
        "specialist_role": role,
        "specialist_model": model,
        "actions": executed_actions,
        "output": f"{header}\n\n{final_text or 'Tarefa concluida pelo especialista.'}",
    }
