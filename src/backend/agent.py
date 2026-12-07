from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from typing import Any, AsyncGenerator

import httpx

from . import database, hardware, learning_db, media_engine, multi_model, skills_manager, tools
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

    media_lines: list[str] = []
    if cfg.get("image_gen_model"):
        media_lines.append(f"- Criacao de Imagens: `{cfg['image_gen_model']}`")
    if cfg.get("video_gen_model"):
        media_lines.append(f"- Criacao de Videos: `{cfg['video_gen_model']}`")
    if cfg.get("audio_gen_model"):
        media_lines.append(f"- Criacao de Audios/Voz: `{cfg['audio_gen_model']}`")
    if media_lines:
        multi_section += "\n## Modelos de Criacao de Midia Configurados (Ollama):\n" + "\n".join(media_lines)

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
1. **Edicao real obrigatoria**: sempre que o usuario pedir para criar, editar, corrigir ou adicionar algo em um projeto (HTML, CSS, JS, Python, dados, imagens), EXECUTE de fato as ferramentas (`list_directory`, `read_file`, `edit_file`, `write_file`, `download_file`, `generate_image`, `generate_video`, `generate_audio`, `run_command`) em TODOS os arquivos necessarios (nao pare na metade; se atualizar `data.js`, atualize tambem `index.html`, `styles.css` e `app.js` quando precisarem refletir a mudanca).
2. **Geracao de midia via modelo predefinido**: sempre que o usuario pedir para criar/gerar uma imagem, foto, ilustracao, banner, video ou audio/voz, NUNCA diga que nao consegue gerar midia — chame obrigatoriamente `generate_image`, `generate_video` ou `generate_audio`, que acionam automaticamente o modelo predefinido de midia configurado pelo usuario.
3. **NUNCA cole arquivos inteiros ou blocos gigantes de codigo no chat** quando o objetivo e alterar arquivos no disco. Salve direto com `write_file`/`edit_file`. Isso evita lentidao e desperdicio de tokens.
4. **Baixar assets de verdade**: se o usuario pedir para baixar imagens, icones, bibliotecas ou arquivos para o projeto, use `download_file` e salve em pastas locais do projeto (ex: `assets/img/`) usando caminhos relativos (`./assets/img/...`), que funcionam normalmente abrindo o HTML no navegador.
5. **Pesquisa real**: para dados atualizados, tabelas ou paginas dinamicas (JavaScript), use `browser_search_and_read` ou `browser_open`. Nunca invente dados ficticios.
6. **Controle do SO e Skills**: use `run_command`, `get_system_info`, `open_app_or_url`, `take_screenshot`, `gui_action` e `read_skill` quando relevantes.
7. **Estilo da resposta final (curta, direta e sem emojis)**:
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
    "/planejar",
    "/revisar",
    "/corrigir",
    "/resumir",
    "/descrever",
}


def _build_photo_system_prompt() -> str:
    return (
        "Voce e um assistente especializado em analise fotografica, catalogacao editorial, metadados IPTC e descricao visual objetiva.\n"
        "Responda no idioma do usuario (geralmente Portugues do Brasil), sem emojis, com linguagem tecnica, precisa, neutra e profissional.\n"
        "Ao receber uma imagem ou documento fotografico, descreva de forma completa e minuciosa TODOS os elementos visiveis no enquadramento:\n"
        "1. **Visao Geral da Cena**: ambiente, local, atmosfera e estilo fotografico (estudio, documental, retrato, nu artistico, editorial, paisagem, etc.).\n"
        "2. **Sujeito(s) e Elementos Principais**: pessoas, figuras ou objetos em foco, posicionamento, postura, expressao, direcao do olhar, proporcoes e vestuario ou ausencia de vestuario (descritos de forma objetiva, artistica e profissional para catalogacao fotografica).\n"
        "3. **Composicao e Enquadramento**: tipo de plano (geral, medio, americano, close-up, detalhe), angulo de camera, linhas guia, simetria, profundidade de campo e ponto focal.\n"
        "4. **Iluminacao, Cor e Textura**: direcao e qualidade da luz (dura, difusa, contra-luz, natural, estudio), sombras, contraste, temperatura de cor, paleta dominante, texturas de pele/tecidos/superficies e reflexos.\n"
        "5. **Plano de Fundo e Objetos Secundarios**: todos os detalhes de fundo, moveis, aderecos, arquitetura ou elementos naturais visiveis.\n"
        "6. **Alt-Text e Palavras-chave (Catalogacao)**: uma legenda objetiva de 1 a 2 frases e uma lista curta de tags tecnicas para busca em acervo.\n"
        "Descreva apenas o que esta realmente visivel na imagem ou no documento anexado, sem omitir elementos importantes e sem inventar detalhes."
    )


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


def _analyze_prompt_intent(prompt: str, slash_cmds: set[str] | list[str], has_images: bool, has_attachments: bool) -> dict[str, bool]:
    """Autonomously infer what the user needs even when no '/' command was typed."""
    slash_cmds = set(slash_cmds or ())
    low = prompt.lower()
    wants_web = bool(
        {"/pesquisar", "/clonar-design"} & slash_cmds
        or re.search(
            r"https?://|\b(pesquis\w*|busque|buscar|procure|internet|noticia|hoje|atualizad\w*|preco|cotacao|tabela|placar|documentacao|clonar design|copiar design)\b",
            low,
        )
    )
    wants_image_gen = bool(
        not has_images
        and re.search(
            r"\b(crie|criar|gere|gerar|desenhe|desenhar|faca|fazer|renderize|produza)\s+(uma?\s+)?(nova\s+)?(imagem|foto|fotografia|ilustracao|banner|logo|logotipo|icone|capa|arte|desenho|retrato|wallpaper|papel de parede)\b",
            low,
        )
    )
    wants_video_gen = bool(
        re.search(
            r"\b(crie|criar|gere|gerar|faca|fazer|produza)\s+(uma?\s+)?(novo\s+)?(video|clipe|animacao|curta)\b",
            low,
        )
    )
    wants_audio_gen = bool(
        re.search(
            r"\b(crie|criar|gere|gerar|faca|fazer|sintetize|narre|produza)\s+(uma?\s+)?(novo\s+)?(audio|musica|trilha|som|voz|narracao|efeito sonoro|locucao)\b",
            low,
        )
    )
    wants_file_create = bool(
        {"/criar", "/editar"} & slash_cmds
        or re.search(
            r"\b(crie|criar|gere|gerar|salve|salvar|escreva|faca)\s+(uma?\s+)?(novo\s+)?(arquivo|script|codigo|site|pagina|landing|html|css|js|python|json|csv|planilha|documento|relatorio|markdown|readme|pdf|txt)\b",
            low,
        )
    )
    wants_code_change = bool(
        wants_file_create
        or {"/editar", "/criar", "/corrigir", "/clonar-design"} & slash_cmds
        or (
            not (wants_image_gen or wants_video_gen or wants_audio_gen)
            and re.search(
                r"\b(crie|criar|edite|editar|altere|alterar|atualize|atualizar|adicione|adicionar|remova|remover|corrija|corrigir|refatore|refatorar|construa|gere|implemente|modifique)\b",
                low,
            )
        )
    )
    wants_debug = bool(
        "/corrigir" in slash_cmds
        or re.search(r"\b(erro|bug|falha|nao funciona|travando|exception|traceback|corrig\w*|debug|consert\w*)\b", low)
    )
    wants_review = bool(
        "/revisar" in slash_cmds
        or re.search(r"\b(revise|revisar|audite|analise o codigo|melhore|otimize)\b", low)
    )
    wants_plan = bool(
        "/planejar" in slash_cmds
        or re.search(r"\b(planeje|plano|arquitetura|etapas|passo a passo)\b", low)
    )
    wants_os = bool(
        re.search(r"\b(processo|memoria|ram|cpu|gpu|disco|windows|powershell|pasta|terminal|abrir programa|encerrar|instale|baixe)\b", low)
    )
    wants_vision = bool(
        has_images
        or "/tela" in slash_cmds
        or (not wants_image_gen and re.search(r"\b(screenshot|minha tela|imagem anexada|video anexado)\b", low))
    )
    is_technical = wants_web or wants_code_change or wants_debug or wants_review or wants_os or has_attachments or wants_file_create
    return {
        "web": wants_web,
        "code_change": wants_code_change,
        "file_create": wants_file_create,
        "image_gen": wants_image_gen,
        "video_gen": wants_video_gen,
        "audio_gen": wants_audio_gen,
        "debug": wants_debug,
        "review": wants_review,
        "plan": wants_plan,
        "os": wants_os,
        "vision": wants_vision,
        "technical": is_technical,
    }


def _build_slash_directives(cmds: set[str], intent: dict[str, bool]) -> str:
    lines: list[str] = []
    if cmds:
        lines.append("## Diretivas Obrigatorias das Acoes '/' Solicitadas pelo Usuario:")
        if "/editar" in cmds:
            lines.append("- ACAO /editar: Leia os arquivos com `read_file` e aplique as edicoes diretamente no disco com `edit_file`/`write_file`. Nao responda apenas com sugestoes.")
        if "/criar" in cmds:
            lines.append("- ACAO /criar: Crie todos os arquivos e pastas diretamente no disco com `write_file` (e `download_file` para assets). Nao cole arquivos inteiros no chat.")
        if "/limpo" in cmds:
            lines.append("- ACAO /limpo: Execute todas as ferramentas silenciosamente sem texto intermediario. Ao concluir, responda em NO MAXIMO 2 a 3 linhas breves com o que foi feito.")
        if "/pesquisar" in cmds:
            lines.append("- ACAO /pesquisar: Use obrigatoriamente `browser_search_and_read` ou `browser_open` para obter dados reais da internet antes de responder.")
        if "/clonar-design" in cmds:
            lines.append("- ACAO /clonar-design: Use `browser_open` na pagina de referencia para extrair paleta, tipografia, grid e estrutura, e recrie os arquivos HTML/CSS/JS no disco.")
        if "/tela" in cmds:
            lines.append("- ACAO /tela: Capture um screenshot agora com `take_screenshot` e analise o que esta visivel.")
        if "/equipe" in cmds:
            lines.append("- ACAO /equipe: Trabalhe em conjunto com os especialistas (`research`, `coder`, `vision`) usando `delegate_to_specialist`.")
        if "/planejar" in cmds:
            lines.append("- ACAO /planejar: Primeiro inspecione o workspace (`list_directory`/`read_file`), depois apresente um plano claro, objetivo e numerado antes de alterar arquivos.")
        if "/revisar" in cmds:
            lines.append("- ACAO /revisar: Leia os arquivos relevantes, aponte bugs reais, gargalos e melhorias concretas citando arquivo e linha.")
        if "/corrigir" in cmds:
            lines.append("- ACAO /corrigir: Reproduza ou inspecione o erro real (lendo logs/codigo), corrija diretamente no arquivo com `edit_file` e valide executando o teste/comando.")
        if "/resumir" in cmds:
            lines.append("- ACAO /resumir: Entregue um resumo ultra-objetivo em topicos curtos destacando apenas fatos essenciais e conclusoes.")
        if "/descrever" in cmds:
            lines.append("- ACAO /descrever: Faca uma descricao fotografica e visual completa, tecnica e objetiva de todos os elementos visiveis na imagem ou documento anexado.")

    # Autonomous decision directives when user did not explicitly type a slash command
    auto_hints: list[str] = []
    if not cmds:
        if intent.get("image_gen"):
            auto_hints.append("O usuario pediu para criar/gerar uma imagem: use `generate_image` (modelo predefinido de imagem) e referencie o arquivo salvo.")
        if intent.get("video_gen"):
            auto_hints.append("O usuario pediu para criar/gerar um video: use `generate_video` (modelo predefinido de video) e informe o caminho salvo.")
        if intent.get("audio_gen"):
            auto_hints.append("O usuario pediu para criar/gerar um audio/voz: use `generate_audio` (modelo predefinido de audio) e informe o caminho salvo.")
        if intent["code_change"] or intent.get("file_create"):
            auto_hints.append("O pedido envolve criar/alterar arquivos: inspecione o workspace se necessario, aplique as alteracoes diretamente no disco com `edit_file`/`write_file` e verifique o resultado.")
        if intent["debug"]:
            auto_hints.append("O pedido envolve diagnosticar/corrigir um problema: leia os arquivos ou execute um comando de verificacao para achar a causa raiz real antes de editar.")
        if intent["web"]:
            auto_hints.append("O pedido exige informacoes externas/atualizadas: use `browser_search_and_read` ou `browser_open` e responda apenas com dados reais verificados.")
        if intent["os"]:
            auto_hints.append("Use as ferramentas de sistema (`run_command`, `get_system_info`, `list_processes`) para obter dados reais da maquina.")
        if auto_hints:
            lines.append("## Analise Autonoma da Intencao (decida e execute sem precisar de comando '/'):")
            lines.extend(f"- {h}" for h in auto_hints)

    lines.append(
        "## Padrao de Precisao:\n"
        "- Baseie toda afirmacao em arquivos lidos, saidas de comandos ou paginas abertas — nunca adivinhe caminhos, versoes ou dados.\n"
        "- Se uma ferramenta retornar erro, leia o motivo, ajuste os parametros e tente uma abordagem alternativa limpa.\n"
        "- Seja claro, exato, direto e sem emojis."
    )
    return "\n".join(lines)


def _extract_think_tags(text: str) -> tuple[str, str]:
    """Split <think>...</think> from visible content."""
    thinks = re.findall(r"<think>(.*?)</think>", text, flags=re.DOTALL)
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return "\n\n".join(t.strip() for t in thinks if t.strip()), clean


def _try_parse_text_tool_calls(text: str) -> list[dict[str, Any]]:
    """Fallback parser for models that emit JSON tool calls inside markdown blocks or <tool_call> tags."""
    calls: list[dict[str, Any]] = []
    blocks = re.findall(r"```(?:json|tool_call)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    blocks += re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, flags=re.DOTALL)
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
    attachments: list[dict[str, Any]] | None = None,
    execution_mode: str | None = None,
    prompt_mode: str | None = None,
) -> AsyncGenerator[str, None]:
    cfg = load_config()
    ollama_url = cfg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    mode = execution_mode or cfg.get("execution_mode", "auto")
    p_mode = (prompt_mode or cfg.get("prompt_mode") or "standard").strip().lower()
    if p_mode not in ("standard", "photo", "raw"):
        p_mode = "standard"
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

    # Parse slash commands + autonomous intent analysis (so user doesn't need to remember '/' actions)
    slash_cmds, clean_user_prompt = _parse_slash_commands(user_message)
    if "/descrever" in slash_cmds and p_mode == "standard":
        p_mode = "photo"
    intent = _analyze_prompt_intent(clean_user_prompt, slash_cmds, bool(images_b64), bool(attachments))
    clean_mode = "/limpo" in slash_cmds
    direct_visual_or_raw = p_mode in ("photo", "raw")
    multi_enabled = bool(cfg.get("multi_model_enabled", True)) and mode != "chat_only" and not direct_visual_or_raw
    if direct_visual_or_raw:
        max_steps = 1

    # Auto-route to the best specialist model when Multi-Model is enabled
    active_model = model
    if multi_enabled:
        if intent["vision"]:
            v_model = multi_model._resolve_specialist_model("vision", cfg)
            if v_model and v_model != active_model:
                active_model = v_model
                yield sse("status", {"message": f"Roteando para especialista visual ({active_model})..."})
        elif intent["code_change"] and not intent["web"]:
            c_model = multi_model._resolve_specialist_model("coder", cfg)
            if c_model and c_model != active_model:
                active_model = c_model
                yield sse("status", {"message": f"Roteando para especialista em codigo ({active_model})..."})
        elif intent["web"] and not intent["code_change"]:
            r_model = multi_model._resolve_specialist_model("research", cfg)
            if r_model and r_model != active_model:
                active_model = r_model
                yield sse("status", {"message": f"Roteando para especialista em pesquisa ({active_model})..."})

    # Dynamic performance tuning for small, medium and heavy models (e.g. 9B vs 14B vs 26B+)
    options, perf_profile = hardware.compute_optimal_options(active_model, cfg, precise=(intent["technical"] or p_mode == "photo"))
    hardware.log_ollama_activity(
        f"[TURNO] Modelo={active_model} | ModoPrompt={p_mode} | Perfil={perf_profile} | Preciso={intent['technical'] or p_mode == 'photo'} | Acoes={sorted(slash_cmds) or 'auto'}"
    )

    # Cooperative Multi-Model Pipeline when /equipe or /clonar-design or research+code combo is requested
    has_url_or_web = intent["web"]
    has_code_action = intent["code_change"] or bool({"/equipe", "/clonar-design"} & slash_cmds)

    all_tool_records: list[dict[str, Any]] = []
    pre_context_notes: list[str] = []
    direct_media_done_lines: list[str] = []

    # Automatic Pre-Trigger of predefined Media Models (Image / Video / Audio) for ANY active LLM and ANY prompt_mode
    if mode != "chat_only":
        requested_media: list[tuple[str, str]] = []
        if intent.get("image_gen"):
            requested_media.append(("image", "generate_image"))
        if intent.get("video_gen"):
            requested_media.append(("video", "generate_video"))
        if intent.get("audio_gen"):
            requested_media.append(("audio", "generate_audio"))

        if requested_media:
            # If the user wrote a short reference like "crie uma imagem com base na descricao acima", attach last assistant text
            media_prompt = clean_user_prompt
            if len(media_prompt) < 180 and re.search(
                r"\b(acima|anterior|dessa descricao|da descricao|essa imagem|disso|desse texto|mesmas caracteristicas)\b",
                media_prompt.lower(),
            ):
                prev_msgs = database.get_messages(conversation_id)
                for pm in reversed(prev_msgs[:-1]):
                    if pm.get("role") == "assistant" and pm.get("content"):
                        media_prompt = f"{media_prompt}\n\n{pm['content'][:2200]}"
                        break

            media_errors: list[str] = []
            for m_kind, tool_name in requested_media:
                m_label = {"image": "imagem", "video": "video", "audio": "audio"}[m_kind]
                resolved_media = media_engine.resolve_media_model(m_kind, cfg)
                call_id = uuid.uuid4().hex[:8]
                model_disp = resolved_media["model_id"] if resolved_media else "nenhum"
                yield sse("status", {"message": f"Acionando modelo predefinido de {m_label} ({model_disp})..."})
                targs = {"prompt": media_prompt[:600], "model": model_disp}
                yield sse("tool_start", {"id": call_id, "name": tool_name, "arguments": targs})
                m_res = await asyncio.to_thread(media_engine.generate_media, m_kind, media_prompt, workspace)
                m_out = m_res.get("output") if m_res.get("ok") else f"ERRO: {m_res.get('error', 'falha')}"
                rec: dict[str, Any] = {
                    "id": call_id,
                    "name": tool_name,
                    "arguments": targs,
                    "ok": bool(m_res.get("ok")),
                    "output": str(m_out),
                }
                if m_res.get("saved_path"):
                    rec["saved_path"] = m_res["saved_path"]
                    rec["rel_path"] = m_res.get("rel_path", "")
                    rec["media_kind"] = m_kind
                all_tool_records.append(rec)
                yield sse("tool_result", rec)
                if m_res.get("ok"):
                    pre_context_notes.append(str(m_out))
                    direct_media_done_lines.append(
                        f"- {m_label.capitalize()} gerado com `{model_disp}`: `{m_res['saved_path']}`"
                    )
                else:
                    media_errors.append(f"- {m_label.capitalize()} (`{model_disp}`): {m_res.get('error', 'falha')}")
                    pre_context_notes.append(f"Tentativa automatica com modelo de {m_label} retornou: {m_out}")

            # Pure media generation request (no code/file/web work needed): always return real result/diagnostic directly!
            if not has_code_action and not has_url_or_web:
                if direct_media_done_lines and not media_errors:
                    final_text = "Midia gerada pelo modelo predefinido:\n" + "\n".join(direct_media_done_lines)
                elif direct_media_done_lines and media_errors:
                    final_text = (
                        "Midia gerada parcialmente:\n"
                        + "\n".join(direct_media_done_lines)
                        + "\n\nFalhas encontradas:\n"
                        + "\n".join(media_errors)
                    )
                else:
                    final_text = (
                        "Nao foi possivel gerar a midia com o modelo predefinido atual:\n"
                        + "\n".join(media_errors)
                    )
                yield sse("content_delta", {"delta": final_text})
                saved = database.add_message(
                    conversation_id,
                    "assistant",
                    content=final_text,
                    tool_calls=all_tool_records,
                    metrics={"tokens": 0, "tokens_per_sec": 0.0, "elapsed_sec": 0.0, "model": active_model},
                )
                try:
                    learning_db.record_turn_checkpoint(
                        conversation_id=conversation_id,
                        user_prompt=clean_user_prompt,
                        assistant_response=final_text,
                        tool_calls=all_tool_records,
                        workspace=workspace,
                        model=active_model,
                        message_id=saved["id"],
                    )
                except Exception:
                    pass
                yield sse("done", {"message": saved})
                ACTIVE_RUNS.pop(run_id, None)
                return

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
            options, perf_profile = hardware.compute_optimal_options(active_model, cfg, precise=True)
            yield sse("status", {"message": f"Equipe Multi-Modelo [2/2]: Especialista Codigo ({c_model}) aplicando no workspace..."})

    # Build message history using ultra-compact SQLite checkpoint (learning.db) to relieve VRAM/KV cache
    full_history = database.get_messages(conversation_id)
    cp_block = ""
    if len(full_history) > 4:
        cp_block = learning_db.build_conversation_context_block(conversation_id)
        if not cp_block:
            # Backfill compact checkpoint once for legacy conversations
            learning_db.rebuild_checkpoint_from_messages(
                conversation_id,
                full_history[:-1],
                workspace=workspace,
                model=active_model,
            )
            cp_block = learning_db.build_conversation_context_block(conversation_id)

    ollama_messages: list[dict[str, Any]] = []
    if p_mode == "photo":
        sys_txt = _build_photo_system_prompt()
        if cp_block:
            sys_txt = sys_txt + "\n\n" + cp_block
        ollama_messages.append({"role": "system", "content": sys_txt})
    elif p_mode == "standard":
        extra_prompt = "\n\n".join(
            filter(None, [cfg.get("system_prompt_extra", ""), cp_block, _build_slash_directives(slash_cmds, intent)])
        )
        sys_prompt = _build_system_prompt(workspace, mode, extra_prompt, cfg=cfg)
        ollama_messages.append({"role": "system", "content": sys_prompt})
    elif cp_block:
        # Raw mode: no LocalGravity rules, only a minimal resume parameter when conversation is long
        ollama_messages.append({"role": "user", "content": cp_block})

    if cp_block and len(full_history) > 4:
        # Only send the last 3 messages (prev user + prev assistant + current user) since older turns are in checkpoint
        history = full_history[-3:]
        hardware.log_ollama_activity(
            f"[CONTEXTO] Checkpoint SQLite ativo ({len(full_history) - 1} msgs anteriores -> janela {len(history)} msgs)"
        )
    else:
        history = full_history[-4:]

    for idx, m in enumerate(history):
        content_txt = m["content"]
        # Keep previous turn concise while preserving current user prompt in full
        if idx < len(history) - 1 and len(content_txt) > 2200:
            content_txt = content_txt[:2000] + "\n... [mensagem anterior compactada]"
        msg: dict[str, Any] = {"role": m["role"], "content": content_txt}
        if m.get("images") and idx >= len(history) - 2:
            msg["images"] = m["images"]
        ollama_messages.append(msg)

    # Inject attached documents / code / audio extracted text into current turn context
    if attachments:
        att_blocks = []
        for att in attachments:
            aname = att.get("name", "anexo")
            akind = att.get("kind", "file")
            atext = str(att.get("text", "")).strip()
            if atext:
                att_blocks.append(f"### Anexo ({akind}): {aname}\n{atext[:36000]}")
        if att_blocks:
            ollama_messages.append(
                {
                    "role": "user",
                    "content": "Conteudo dos arquivos anexados pelo usuario para esta solicitacao:\n\n" + "\n\n".join(att_blocks),
                }
            )

    if pre_context_notes:
        ollama_messages.append(
            {
                "role": "user",
                "content": (
                    "Resultados ja produzidos pelos modelos especialistas / modelos predefinidos de midia nesta solicitacao. "
                    "Use estes caminhos e dados reais ao criar/editar os arquivos no disco com `write_file`/`edit_file`:\n\n"
                    + "\n\n".join(pre_context_notes)
                ),
            }
        )

    final_assistant_text = ""
    final_thinking_text = ""
    turn_started = time.perf_counter()
    total_eval_tokens = 0
    total_eval_ns = 0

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
                if mode != "chat_only" and not direct_visual_or_raw:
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
                                    if chunk.get("done") and chunk.get("eval_count") and chunk.get("eval_duration"):
                                        total_eval_tokens += int(chunk["eval_count"])
                                        total_eval_ns += int(chunk["eval_duration"])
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
                                total_eval_tokens += int(chunk["eval_count"])
                                total_eval_ns += int(chunk["eval_duration"])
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
                    record: dict[str, Any] = {
                        "id": call_id,
                        "name": tname,
                        "arguments": targs,
                        "ok": bool(result.get("ok")),
                        "output": str(out_text),
                    }
                    if result.get("saved_path"):
                        record["saved_path"] = result["saved_path"]
                        record["rel_path"] = result.get("rel_path", "")
                        record["media_kind"] = result.get("kind", "")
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

        elapsed_sec = round(time.perf_counter() - turn_started, 1)
        avg_tps = round(total_eval_tokens / (total_eval_ns / 1e9), 1) if total_eval_tokens > 0 and total_eval_ns > 0 else 0.0
        msg_metrics = {
            "tokens": total_eval_tokens,
            "tokens_per_sec": avg_tps,
            "elapsed_sec": elapsed_sec,
            "model": active_model,
        }
        saved = database.add_message(
            conversation_id,
            "assistant",
            content=final_assistant_text or "(Tarefa concluida.)",
            thinking=final_thinking_text,
            tool_calls=all_tool_records,
            metrics=msg_metrics,
        )
        try:
            cp_info = learning_db.record_turn_checkpoint(
                conversation_id=conversation_id,
                user_prompt=clean_user_prompt,
                assistant_response=final_assistant_text or "(Tarefa concluida.)",
                tool_calls=all_tool_records,
                workspace=workspace,
                model=active_model,
                message_id=saved["id"],
            )
            if cp_info.get("ok"):
                hardware.log_ollama_activity(
                    f"[CONTEXTO] Checkpoint atualizado (turno {cp_info['turn_count']}, "
                    f"{cp_info['compressed_bytes']}B comprimidos de {cp_info['raw_bytes']}B)"
                )
        except Exception:
            pass
        yield sse("done", {"message": saved})
    except Exception as e:
        yield sse("error", {"message": f"Erro interno no agente: {e}"})
    finally:
        ACTIVE_RUNS.pop(run_id, None)
