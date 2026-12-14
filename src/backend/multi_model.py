from __future__ import annotations

import base64
import io
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from . import cluster, hardware
from .config import load_config

VALID_ROLES = ("coder", "vision", "research", "planner")


def _resolve_specialist_model(role: str, cfg: dict[str, Any]) -> str:
    role_key = {
        "coder": "coder_model",
        "vision": "vision_model",
        "research": "research_model",
        "planner": "planner_model",
    }.get(role, "default_model")
    chosen = str(cfg.get(role_key) or "").strip()
    installed_objs = cluster.list_cluster_models(cfg)
    if not installed_objs:
        installed_objs = hardware.list_ollama_models(cfg.get("ollama_url"))
    installed = [m["name"] for m in installed_objs]
    if chosen and (not installed or chosen in installed):
        return chosen
    # Smart auto-pick from installed models
    if role == "coder":
        for m in installed:
            if "coder" in m.lower() or "code" in m.lower():
                return m
    if role == "vision":
        for m in installed:
            if any(k in m.lower() for k in ("qwen4", "qwen3.5", "qwen3.8", "gemma4", "medgemma", "llava", "vl", "vision")):
                return m
    if role in ("research", "planner") and installed_objs:
        # Prefer the lightest/fastest model for rapid planning & web research subtasks
        lightest = min(installed_objs, key=lambda x: float(x.get("size_gb") or 999.0))
        return lightest["name"]
    if installed:
        return installed[0]
    return chosen or str(cfg.get("default_model") or "")


def compute_multi_model_plan(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Calculate the optimal active-model count, VRAM handoff policy, and subtask parallelism across all servers."""
    cfg = cfg or load_config()
    url = cfg.get("ollama_url")
    snap = hardware.get_hardware_snapshot()
    local_vram = float(snap.get("total_vram_gb") or 0.0)
    if local_vram <= 0.0 and not snap.get("gpus"):
        snap = hardware.get_hardware_snapshot(force=True)
        local_vram = float(snap.get("total_vram_gb") or 0.0)

    c_snap = cluster.get_cluster_snapshot(cfg=cfg, local_hw=snap)
    online_servers = int(c_snap.get("online_servers") or 0)
    cluster_parallel = bool(c_snap.get("parallel_active"))
    total_vram = float(c_snap.get("total_vram_gb") or local_vram)
    gpu_count = int(c_snap.get("total_gpus") or len(snap.get("gpus") or []))

    enabled = bool(cfg.get("multi_model_enabled", False))
    strategy = str(cfg.get("multi_model_strategy") or "auto").strip().lower()
    if strategy not in ("auto", "sequential", "concurrent"):
        strategy = "auto"
    cfg_max_loaded = int(cfg.get("max_loaded_models") or 0)  # 0 = Auto
    max_subtasks = max(1, min(6, int(cfg.get("max_subtasks") or 3)))

    cluster_models = {m["name"]: float(m.get("size_gb") or 0.0) for m in (c_snap.get("all_models") or [])}
    roles_info: dict[str, dict[str, Any]] = {}
    distinct_sizes: dict[str, float] = {}
    for role in VALID_ROLES:
        m = _resolve_specialist_model(role, cfg)
        gb = cluster_models.get(m, hardware.get_model_size_gb(m, url) if m else 0.0)
        roles_info[role] = {"model": m, "size_gb": round(gb, 2)}
        if m:
            distinct_sizes[m] = gb

    sorted_sizes = sorted(distinct_sizes.values())
    heaviest_gb = max(sorted_sizes) if sorted_sizes else 0.0
    two_smallest_gb = sum(sorted_sizes[:2]) if len(sorted_sizes) >= 2 else heaviest_gb
    # Need ~2.2 GB headroom for Windows display + KV cache + compute graph on single host
    fits_two_in_vram = local_vram > 0 and len(sorted_sizes) >= 2 and (two_smallest_gb + 2.2) <= local_vram

    if not enabled:
        max_active = max(1, online_servers) if cluster_parallel else 1
        parallel_subtasks = cluster_parallel
        unload_on_switch = True
        mode_label = (
            f"Cluster Paralelo ({online_servers} servidores, Multi-Modelo desativado)"
            if cluster_parallel
            else "Modelo Unico (Multi-Modelo desativado)"
        )
        rec_text = (
            f"{online_servers} servidores online ({total_vram:.1f} GB VRAM somados): requisicoes distribuidas automaticamente em paralelo."
            if cluster_parallel
            else "Multi-Modelo desativado: 100% da VRAM dedicada ao modelo principal selecionado."
        )
    elif cluster_parallel and not (strategy == "sequential" and cfg_max_loaded == 1):
        # Multiple physical servers online with parallel cluster enabled: each machine has independent VRAM!
        per_host_slots = 2 if (strategy == "concurrent" or fits_two_in_vram) else 1
        max_active = max(online_servers, min(online_servers * per_host_slots, 6))
        if cfg_max_loaded >= 2:
            max_active = max(online_servers, min(cfg_max_loaded * online_servers, 6))
        parallel_subtasks = True
        unload_on_switch = not fits_two_in_vram
        mode_label = f"Cluster Paralelo: {online_servers} servidores ({max_active} slots ativos)"
        rec_text = (
            f"{online_servers} maquinas online somando {total_vram:.1f} GB VRAM ({gpu_count}x GPU), "
            f"{c_snap.get('total_ram_gb', 0):.0f} GB RAM e {c_snap.get('total_cpu_threads', 0)}T CPU: "
            "subtarefas e especialistas sao distribuidos em paralelo entre os servidores automaticamente."
        )
    elif strategy == "sequential" or cfg_max_loaded == 1:
        max_active = 1
        parallel_subtasks = False
        unload_on_switch = True
        mode_label = "Sequencial (1 modelo ativo por vez)"
        rec_text = (
            f"Economia maxima de VRAM ({total_vram:.0f} GB): descarrega o especialista anterior antes de carregar o proximo, "
            "ideal para modelos grandes (14B-56B)."
        )
    elif strategy == "concurrent":
        max_active = cfg_max_loaded if cfg_max_loaded >= 2 else 2
        max_active = min(max_active, 3)
        parallel_subtasks = True
        unload_on_switch = not fits_two_in_vram
        mode_label = f"Simultaneo (ate {max_active} modelos ativos na VRAM)"
        rec_text = (
            f"Mantem ate {max_active} especialistas quentes na VRAM ({total_vram:.0f} GB) para troca instantanea e subtarefas paralelas."
            if fits_two_in_vram
            else f"Modo simultaneo forcado ({max_active} modelos), mas os 2 menores modelos somam {two_smallest_gb:.1f} GB em {total_vram:.0f} GB VRAM — havera offload parcial para RAM."
        )
    else:
        # Auto (Intelligent VRAM-aware decision)
        if cfg_max_loaded >= 2:
            max_active = min(cfg_max_loaded, 3)
            parallel_subtasks = fits_two_in_vram
            unload_on_switch = not fits_two_in_vram
        elif fits_two_in_vram:
            max_active = 2
            parallel_subtasks = True
            unload_on_switch = False
        else:
            max_active = 1
            parallel_subtasks = False
            unload_on_switch = True

        if max_active >= 2:
            mode_label = f"Auto: {max_active} modelos simultaneos na VRAM"
            rec_text = (
                f"Os 2 especialistas mais leves somam {two_smallest_gb:.1f} GB e cabem com folga nos {total_vram:.0f} GB VRAM "
                f"({gpu_count}x GPU): troca instantanea e subtarefas independentes em paralelo."
            )
        else:
            mode_label = "Auto: 1 modelo ativo por vez (Handoff seguro)"
            rec_text = (
                f"O modelo mais pesado ({heaviest_gb:.1f} GB) ocupa quase toda a VRAM ({total_vram:.0f} GB): "
                "o gerenciador executa especialistas em fila sequencial com descarga automatica entre trocas para evitar OOM."
            )

    return {
        "enabled": enabled,
        "strategy": strategy,
        "max_active_models": max_active,
        "parallel_subtasks": parallel_subtasks,
        "unload_on_switch": unload_on_switch,
        "max_subtasks": max_subtasks,
        "total_vram_gb": round(total_vram, 1),
        "gpu_count": gpu_count,
        "online_servers": online_servers,
        "cluster_parallel": cluster_parallel,
        "cluster_ram_gb": round(float(c_snap.get("total_ram_gb") or 0.0), 1),
        "cluster_cpu_threads": int(c_snap.get("total_cpu_threads") or 0),
        "heaviest_model_gb": round(heaviest_gb, 2),
        "two_smallest_gb": round(two_smallest_gb, 2),
        "fits_two_in_vram": fits_two_in_vram,
        "mode_label": mode_label,
        "recommendation": rec_text,
        "roles": roles_info,
    }


def prepare_model_slot(
    target_model: str,
    cfg: dict[str, Any] | None = None,
    target_url: str | None = None,
) -> dict[str, Any]:
    """Ensure target_model fits cleanly in GPU VRAM on the target server; unload conflicting models when needed."""
    cfg = cfg or load_config()
    if target_url:
        url = cluster.normalize_server_url(target_url)
    else:
        picked = cluster.pick_server_for_model(target_model, cfg)
        url = picked["url"]
    plan = compute_multi_model_plan(cfg)
    running = hardware.list_running_models(url)
    if not running:
        return {"ok": True, "unloaded": [], "reused": False, "server_url": url}

    already_loaded = any(rm.get("name") == target_model for rm in running)
    if already_loaded:
        return {"ok": True, "unloaded": [], "reused": True, "server_url": url}

    target_gb = hardware.get_model_size_gb(target_model, url)
    running_vram = sum(float(rm.get("size_vram_gb") or 0.0) for rm in running)
    # Check per-host VRAM capacity so we don't mistakenly use summed cluster VRAM for a single machine
    c_snap = cluster.get_cluster_snapshot(cfg=cfg)
    srv_info = next((s for s in c_snap.get("servers", []) if s.get("url") == url), None)
    host_vram = float((srv_info or {}).get("vram_gb") or 0.0)
    would_overflow = host_vram > 0 and (running_vram + target_gb + 1.8) > host_vram
    per_host_cap = 2 if plan.get("fits_two_in_vram") else 1
    exceeds_slot_cap = len(running) >= per_host_cap

    unloaded: list[str] = []
    if plan.get("unload_on_switch") or would_overflow or exceeds_slot_cap:
        for rm in running:
            rname = rm.get("name")
            if rname and rname != target_model:
                res = hardware.unload_models(rname, url)
                if res.get("ok"):
                    unloaded.append(rname)
        if unloaded:
            hardware.log_ollama_activity(
                f"[MULTI-MODELO VRAM @ {url}] Liberado {', '.join(unloaded)} antes de carregar {target_model} ({target_gb:.1f}GB)"
            )
    return {"ok": True, "unloaded": unloaded, "reused": False, "server_url": url}


def _load_resized_image_b64(image_path: str, workspace: str, max_edge: int = 1024) -> str | None:
    p = Path(os.path.expandvars(os.path.expanduser(image_path)))
    if not p.is_absolute():
        p = Path(workspace) / p
    if not p.exists() or not p.is_file():
        return None
    try:
        from PIL import Image, ImageOps

        img = Image.open(p)
        img = ImageOps.exif_transpose(img)
        w, h = img.size
        if max(w, h) > max_edge:
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            scale = max_edge / float(max(w, h))
            img = img.resize((max(64, int(w * scale)), max(64, int(h * scale))), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=86, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        pass
    return base64.b64encode(p.read_bytes()).decode("ascii")


def run_specialist_subagent(
    role: str,
    task: str,
    workspace: str,
    image_path: str | None = None,
    max_steps: int = 8,
    target_server: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a focused specialist LLM subagent (coder, vision, research, or planner) with cluster parallel routing."""
    from . import tools

    cfg = load_config()
    model = _resolve_specialist_model(role, cfg)
    if not model:
        return {"ok": False, "error": f"Nenhum modelo configurado ou disponivel para o especialista '{role}'."}

    srv = target_server or cluster.pick_server_for_model(model, cfg)
    ollama_url = str(srv.get("url") or cfg.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    server_name = str(srv.get("name") or ollama_url)

    prepare_model_slot(model, cfg, target_url=ollama_url)
    hardware.log_ollama_activity(f"[MULTI-MODELO @ {server_name}] Acionando especialista '{role}' com modelo {model}...")

    role_tool_names: dict[str, list[str]] = {
        "coder": [
            "list_directory", "read_file", "write_file", "edit_file", "create_pdf", "search_files", "find_files",
            "download_file", "run_command", "generate_image", "generate_video", "generate_audio",
        ],
        "research": ["browser_search_and_read", "browser_open", "web_search", "fetch_webpage", "download_file"],
        "vision": ["read_file", "take_screenshot"],
        "planner": ["list_directory", "read_file", "search_files", "find_files"],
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
        "planner": (
            f"Voce e o Especialista em Planejamento e Revisao do LocalGravity (workspace: {workspace}). "
            "Inspecione a estrutura do projeto quando necessario e entregue um plano tecnico enxuto, "
            "numerado e objetivo com os arquivos exatos a alterar ou bugs encontrados (sem emojis)."
        ),
    }

    messages: list[dict[str, Any]] = [{"role": "system", "content": role_prompts.get(role, role_prompts["coder"])}]
    user_msg: dict[str, Any] = {"role": "user", "content": task}

    has_img = False
    if image_path:
        model_gb = hardware.get_model_size_gb(model, ollama_url)
        img_b64 = _load_resized_image_b64(image_path, workspace, max_edge=1024 if model_gb > 12.0 else 1536)
        if img_b64:
            user_msg["images"] = [img_b64]
            has_img = True

    messages.append(user_msg)

    options, _ = hardware.compute_optimal_options(
        model,
        cfg,
        precise=(role in ("coder", "research", "planner")),
        has_images=has_img,
    )

    executed_actions: list[str] = []
    final_text = ""

    local = hardware._is_local_ollama_url(ollama_url)
    with cluster.server_lease(ollama_url):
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
                    return {"ok": False, "error": f"Erro no especialista {role} ({model} @ {server_name}): HTTP {r.status_code} {r.text[:300]}"}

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
                    hardware.log_ollama_activity(f"[MULTI-MODELO:{role}/{model} @ {server_name}] {tname} -> {'OK' if res.get('ok') else 'ERRO'}")
                    messages.append({"role": "tool", "name": tname, "content": str(out_str)})

    hardware.log_ollama_activity(f"[MULTI-MODELO @ {server_name}] Especialista '{role}' ({model}) concluiu ({len(executed_actions)} acoes).")
    header = f"[Especialista {role} | Modelo: {model} | Servidor: {server_name}]"
    if executed_actions:
        header += f"\nAcoes executadas: {', '.join(executed_actions)}"
    return {
        "ok": True,
        "specialist_role": role,
        "specialist_model": model,
        "server_name": server_name,
        "server_url": ollama_url,
        "actions": executed_actions,
        "output": f"{header}\n\n{final_text or 'Tarefa concluida pelo especialista.'}",
    }


def run_subtasks_batch(
    subtasks: list[dict[str, Any]],
    workspace: str,
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run multiple specialist subtasks in parallel across cluster servers or local VRAM, or sequentially with safe handoff."""
    cfg = cfg or load_config()
    plan = compute_multi_model_plan(cfg)
    capped = list(subtasks[: int(plan.get("max_subtasks") or 3)])
    if not capped:
        return []

    read_only_roles = {"research", "vision", "planner"}
    cluster_parallel = bool(plan.get("cluster_parallel"))
    can_parallel = (
        len(capped) > 1
        and (bool(plan.get("parallel_subtasks")) or cluster_parallel)
        and all(str(st.get("role") or "").lower() in read_only_roles for st in capped)
    )

    if can_parallel:
        workers = min(len(capped), max(2, int(plan.get("max_active_models") or 2)))
        # Pre-assign distinct servers so parallel subtasks spread across physical machines!
        assigned_servers: list[dict[str, Any]] = []
        used_urls: set[str] = set()
        for st in capped:
            st_role = str(st.get("role", "research")).lower()
            st_model = str(st.get("model") or _resolve_specialist_model(st_role, cfg))
            picked = cluster.pick_server_for_model(st_model, cfg, exclude_urls=used_urls if cluster_parallel else None)
            assigned_servers.append(picked)
            used_urls.add(picked["url"])

        srv_labels = ", ".join(f"{st.get('role')}->{s['name']}" for st, s in zip(capped, assigned_servers))
        hardware.log_ollama_activity(
            f"[CLUSTER PARALELO] Executando {len(capped)} subtarefas simultaneamente ({srv_labels})..."
        )
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [
                ex.submit(
                    run_specialist_subagent,
                    str(st.get("role", "research")).lower(),
                    str(st.get("task", "")),
                    workspace,
                    st.get("image_path"),
                    8,
                    srv,
                )
                for st, srv in zip(capped, assigned_servers)
            ]
            return [f.result() for f in futs]

    results: list[dict[str, Any]] = []
    for st in capped:
        results.append(
            run_specialist_subagent(
                str(st.get("role", "coder")).lower(),
                str(st.get("task", "")),
                workspace,
                st.get("image_path"),
            )
        )
    return results
