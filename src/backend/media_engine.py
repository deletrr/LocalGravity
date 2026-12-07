from __future__ import annotations

import base64
import json
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx

from . import hardware
from .config import load_config


def resolve_media_model(kind: str, cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Resolve the user's configured predefined Ollama media model (image, video, audio)."""
    cfg = cfg or load_config()
    key = {"image": "image_gen_model", "video": "video_gen_model", "audio": "audio_gen_model"}.get(kind, "")
    raw = str(cfg.get(key) or "").strip()
    if raw.lower().startswith("ollama:"):
        raw = raw[7:].strip()
    if raw:
        return {"provider": "ollama", "model_id": raw, "kind": kind}

    # Auto-detect installed Ollama image generation models if kind == "image"
    if kind == "image":
        for om in hardware.list_ollama_models(cfg.get("ollama_url")):
            low = str(om.get("name") or "").lower()
            if any(tok in low for tok in ("z-image", "flux", "sdxl", "stable-diffusion", "image-gen", "qwen-image")):
                return {"provider": "ollama", "model_id": om["name"], "kind": "image"}

    return None


def _output_file_path(workspace: str, kind: str, filename: str = "") -> tuple[Path, str]:
    ext_map = {"image": ".png", "video": ".mp4", "audio": ".wav"}
    default_ext = ext_map.get(kind, ".bin")
    ws = Path(workspace) if workspace and os.path.isdir(workspace) else Path.home() / "Desktop"
    media_dir = ws / "generated_media"
    media_dir.mkdir(parents=True, exist_ok=True)

    clean_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", (filename or "").strip()).strip("._")
    if not clean_name:
        clean_name = f"{kind}_{time.strftime('%Y%m%d_%H%M%S')}{default_ext}"
    elif "." not in clean_name:
        clean_name += default_ext

    out_path = media_dir / clean_name
    try:
        rel = "./" + str(out_path.relative_to(ws)).replace("\\", "/")
    except Exception:
        rel = str(out_path)
    return out_path, rel


def _run_ollama_media_gen(
    model_id: str,
    kind: str,
    prompt: str,
    out_path: Path,
    rel_path: str,
    cfg: dict[str, Any],
    width: int = 1024,
    height: int = 1024,
) -> dict[str, Any]:
    ollama_url = str(cfg.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    local = hardware._is_local_ollama_url(ollama_url)

    # Free VRAM from other chat LLMs before running the media model
    try:
        running = hardware.list_running_models(ollama_url)
        for rm in running:
            if rm.get("name") and rm["name"] != model_id:
                hardware.unload_models(rm["name"], ollama_url)
    except Exception:
        pass

    hardware.log_ollama_activity(f"[MIDIA] Gerando {kind} via Ollama ({model_id})...")
    payload: dict[str, Any] = {
        "model": model_id,
        "prompt": prompt,
        "stream": False,
    }
    if kind == "image":
        payload["width"] = int(width or 1024)
        payload["height"] = int(height or 1024)

    with httpx.Client(trust_env=not local, timeout=httpx.Timeout(300.0, connect=10.0)) as client:
        r = client.post(f"{ollama_url}/api/generate", json=payload)
        if r.status_code >= 400 and kind == "image":
            r = client.post(f"{ollama_url}/api/generate", json={"model": model_id, "prompt": prompt, "stream": False})
        if r.status_code != 200:
            return {
                "ok": False,
                "error": f"Falha ao gerar {kind} com modelo Ollama '{model_id}': HTTP {r.status_code} {r.text[:260]}",
            }
        bin_b64 = ""
        try:
            data = r.json()
            if isinstance(data.get("image"), str) and data["image"]:
                bin_b64 = data["image"]
            elif isinstance(data.get("images"), list) and data["images"]:
                bin_b64 = str(data["images"][0])
        except Exception:
            for line in (r.text or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj.get("image"), str) and obj["image"]:
                        bin_b64 = obj["image"]
                    elif isinstance(obj.get("images"), list) and obj["images"]:
                        bin_b64 = str(obj["images"][0])
                except Exception:
                    continue

    if not bin_b64:
        return {
            "ok": False,
            "error": (
                f"O modelo Ollama '{model_id}' respondeu apenas texto e nao retornou {kind} binario. "
                "Configure um modelo compativel no servidor Ollama na aba Hardware."
            ),
        }

    if "," in bin_b64[:64]:
        bin_b64 = bin_b64.split(",", 1)[1]
    raw_bytes = base64.b64decode(bin_b64)
    out_path.write_bytes(raw_bytes)
    hardware.log_ollama_activity(f"[MIDIA] {kind.upper()} salvo em {out_path} ({len(raw_bytes) // 1024} KB)")
    return {
        "ok": True,
        "kind": kind,
        "model": model_id,
        "saved_path": str(out_path),
        "rel_path": rel_path,
        "preview_b64": bin_b64 if kind == "image" else "",
        "output": f"{kind.capitalize()} gerado com sucesso pelo modelo Ollama '{model_id}' e salvo em: {out_path} (caminho relativo: {rel_path})",
    }


def generate_media(
    kind: str,
    prompt: str,
    workspace: str,
    filename: str = "",
    width: int = 1024,
    height: int = 1024,
    steps: int = 4,
    num_frames: int = 24,
    fps: int = 8,
) -> dict[str, Any]:
    """Unified entry point to trigger the user's predefined Ollama media model."""
    kind = (kind or "image").strip().lower()
    if kind not in ("image", "video", "audio"):
        return {"ok": False, "error": f"Tipo de midia invalido: '{kind}'. Use 'image', 'video' ou 'audio'."}
    if not (prompt or "").strip():
        return {"ok": False, "error": "Informe o prompt descritivo para geracao da midia."}

    cfg = load_config()
    resolved = resolve_media_model(kind, cfg)
    if not resolved:
        labels = {"image": "Criacao de Imagens", "video": "Criacao de Videos", "audio": "Criacao de Audios / Voz"}
        return {
            "ok": False,
            "error": (
                f"Nenhum modelo Ollama predefinido de {labels[kind]} esta configurado. "
                f"Selecione um modelo Ollama na aba Hardware -> Modelos de Criacao de Midia -> '{labels[kind]}'."
            ),
        }

    out_path, rel_path = _output_file_path(workspace, kind, filename)
    return _run_ollama_media_gen(
        resolved["model_id"], kind, prompt, out_path, rel_path, cfg, width=width, height=height
    )
