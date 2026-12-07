from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, AsyncGenerator

import httpx
from bs4 import BeautifulSoup

from .config import DATA_DIR, load_config

HF_MODELS_DIR = DATA_DIR / "hf_models"
HF_MODELS_DIR.mkdir(parents=True, exist_ok=True)

_RECS_LOCK = threading.Lock()
_RECS_CACHE_TS = 0.0
_RECS_CACHE_DATA: dict[str, Any] | None = None
_RECS_TTL = 900.0  # 15 minutes


# Curated fallback recommendations in case the PC is offline or rate-limited
FALLBACK_RECS: dict[str, list[dict[str, Any]]] = {
    "image": [
        {
            "id": "black-forest-labs/FLUX.1-schnell",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "image",
            "note": "Geracao rapida de imagens de alta qualidade (1-4 passos, Apache 2.0).",
        },
        {
            "id": "stabilityai/sdxl-turbo",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "image",
            "note": "SDXL Turbo leve e veloz para GPUs de 8 GB VRAM.",
        },
        {
            "id": "Tongyi-MAI/Z-Image-Turbo",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "image",
            "note": "Modelo moderno leve de geracao fotorrealista e texto em imagem.",
        },
        {
            "id": "Qwen/Qwen-Image",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "image",
            "note": "Modelo da familia Qwen focado em composicao e fidelidade textual.",
        },
    ],
    "video": [
        {
            "id": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "video",
            "note": "Texto-para-video compacto (1.3B) viavel em GPUs domesticas (~8 GB VRAM).",
        },
        {
            "id": "Lightricks/LTX-Video",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "video",
            "note": "Geracao rapida de clipes de video em tempo quase real.",
        },
        {
            "id": "THUDM/CogVideoX-2b",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "video",
            "note": "Modelo texto-para-video 2B com boa coerencia temporal.",
        },
    ],
    "audio": [
        {
            "id": "hexgrad/Kokoro-82M",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "audio",
            "note": "Sintese de voz (TTS) ultra-leve (82M) e muito rapida.",
        },
        {
            "id": "facebook/musicgen-small",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "audio",
            "note": "Criacao de trilhas musicais e efeitos sonoros a partir de texto.",
        },
        {
            "id": "suno/bark-small",
            "source": "huggingface",
            "install_mode": "hf_local",
            "category": "audio",
            "note": "Voz expressiva, efeitos sonoros e narracao multilingue.",
        },
    ],
    "ollama": [
        {
            "id": "qwen3.5:9b",
            "source": "ollama",
            "install_mode": "ollama",
            "category": "llm",
            "note": "Modelo equilibrado rapido com ferramentas e visao para GPUs 8-16 GB.",
        },
        {
            "id": "qwen2.5-coder:14b",
            "source": "ollama",
            "install_mode": "ollama",
            "category": "llm",
            "note": "Especialista em programacao, edicao de projetos e refatoracao.",
        },
        {
            "id": "gemma4:12b",
            "source": "ollama",
            "install_mode": "ollama",
            "category": "llm",
            "note": "Multimodal (visao + texto) com excelente compreensao visual.",
        },
        {
            "id": "deepseek-r1:14b",
            "source": "ollama",
            "install_mode": "ollama",
            "category": "llm",
            "note": "Raciocinio avancado para problemas complexos e logica.",
        },
    ],
    "hf_gguf": [
        {
            "id": "hf.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M",
            "source": "huggingface_ollama",
            "install_mode": "ollama_hf",
            "category": "llm",
            "note": "Exemplo GGUF do Hugging Face instalado direto no Ollama.",
        },
        {
            "id": "hf.co/unsloth/gemma-3-12b-it-GGUF:Q4_K_M",
            "source": "huggingface_ollama",
            "install_mode": "ollama_hf",
            "category": "llm",
            "note": "Gemma 3 quantizado Unsloth pronto para rodar via Ollama.",
        },
    ],
}


def normalize_hf_repo_id(raw: str) -> tuple[str, str]:
    """Parse user input like URL, hf.co/org/repo:Q4_K_M or org/repo -> (repo_id, tag)."""
    s = (raw or "").strip()
    s = re.sub(r"^https?://(www\.)?(huggingface\.co|hf\.co)/", "", s, flags=re.I)
    s = re.sub(r"^hf\.co/", "", s, flags=re.I)
    s = s.strip("/")
    tag = ""
    if ":" in s:
        s, tag = s.split(":", 1)
    parts = [p for p in s.split("/") if p]
    if len(parts) >= 2:
        repo_id = f"{parts[0]}/{parts[1]}"
    else:
        repo_id = s
    return repo_id, tag.strip()


def _infer_category(pipeline_tag: str, tags: list[str] | None = None, repo_id: str = "") -> str:
    pt = (pipeline_tag or "").lower()
    low_id = (repo_id or "").lower()
    all_tags = " ".join(t.lower() for t in (tags or []))
    if pt in ("text-to-image", "image-to-image", "unconditional-image-generation") or any(
        k in low_id for k in ("flux", "sdxl", "stable-diffusion", "z-image", "qwen-image", "kolors", "pixart")
    ):
        return "image"
    if pt in ("text-to-video", "image-to-video", "video-to-video") or any(
        k in low_id for k in ("wan2", "ltx-video", "cogvideo", "hunyuanvideo", "mochi", "animatediff", "t2v", "i2v")
    ):
        return "video"
    if pt in ("text-to-audio", "text-to-speech", "audio-to-audio") or any(
        k in low_id for k in ("musicgen", "bark", "kokoro", "tts", "audiogen", "chatterbox", "f5-tts", "xtts", "ace-step")
    ):
        return "audio"
    if "diffusers" in all_tags:
        return "image"
    return "llm"


def _slugify_repo(repo_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "__", repo_id.replace("/", "__")).strip("_")


def list_installed_hf_models() -> list[dict[str, Any]]:
    """List models downloaded into data/hf_models and detect existing ~/.cache/huggingface/hub repos."""
    items: list[dict[str, Any]] = []
    seen_repos: set[str] = set()

    if HF_MODELS_DIR.exists():
        for entry in sorted(HF_MODELS_DIR.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            manifest = entry / "localgravity_model.json"
            if manifest.exists():
                try:
                    meta = json.loads(manifest.read_text(encoding="utf-8"))
                    repo_id = str(meta.get("repo_id") or entry.name.replace("__", "/"))
                    seen_repos.add(repo_id.lower())
                    items.append(
                        {
                            "slug": entry.name,
                            "repo_id": repo_id,
                            "category": meta.get("category") or "llm",
                            "pipeline_tag": meta.get("pipeline_tag") or "",
                            "size_mb": float(meta.get("size_mb") or 0.0),
                            "files_count": int(meta.get("files_count") or 0),
                            "path": str(entry),
                            "origin": "localgravity",
                            "installed_at": float(meta.get("installed_at") or entry.stat().st_mtime),
                        }
                    )
                    continue
                except Exception:
                    pass
            # Unindexed folder inside data/hf_models
            total_b = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
            repo_id = entry.name.replace("__", "/")
            seen_repos.add(repo_id.lower())
            items.append(
                {
                    "slug": entry.name,
                    "repo_id": repo_id,
                    "category": _infer_category("", [], repo_id),
                    "pipeline_tag": "",
                    "size_mb": round(total_b / (1024 * 1024), 1),
                    "files_count": sum(1 for f in entry.rglob("*") if f.is_file()),
                    "path": str(entry),
                    "origin": "localgravity",
                    "installed_at": entry.stat().st_mtime,
                }
            )

    # Also detect standard Hugging Face Hub local cache (~/.cache/huggingface/hub)
    hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
    if hf_cache.exists():
        try:
            for entry in sorted(hf_cache.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or not entry.name.startswith("models--"):
                    continue
                repo_id = entry.name[len("models--") :].replace("--", "/", 1)
                if repo_id.lower() in seen_repos:
                    continue
                seen_repos.add(repo_id.lower())
                items.append(
                    {
                        "slug": entry.name,
                        "repo_id": repo_id,
                        "category": _infer_category("", [], repo_id),
                        "pipeline_tag": "",
                        "size_mb": 0.0,
                        "files_count": 0,
                        "path": str(entry),
                        "origin": "hf_cache",
                        "installed_at": entry.stat().st_mtime,
                    }
                )
        except Exception:
            pass

    return items


def delete_installed_hf_model(slug: str) -> dict[str, Any]:
    safe_slug = re.sub(r"[^a-zA-Z0-9._-]+", "", slug or "")
    if not safe_slug:
        return {"ok": False, "error": "Identificador invalido."}
    target = (HF_MODELS_DIR / safe_slug).resolve()
    if HF_MODELS_DIR.resolve() not in target.parents or not target.exists():
        return {"ok": False, "error": "Modelo nao encontrado em data/hf_models."}
    shutil.rmtree(target, ignore_errors=False)
    return {"ok": True, "removed": safe_slug}


def _fetch_hf_trending_category(client: httpx.Client, pipeline_tags: list[str], limit: int, category: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    per_tag = max(2, (limit + len(pipeline_tags) - 1) // len(pipeline_tags))
    for ptag in pipeline_tags:
        try:
            r = client.get(
                "https://huggingface.co/api/models",
                params={"pipeline_tag": ptag, "sort": "trendingScore", "direction": "-1", "limit": per_tag + 2},
            )
            if r.status_code != 200:
                continue
            for m in r.json():
                mid = str(m.get("id") or m.get("modelId") or "").strip()
                if not mid or mid in seen or m.get("private"):
                    continue
                seen.add(mid)
                likes = int(m.get("likes") or 0)
                dls = int(m.get("downloads") or 0)
                gated = bool(m.get("gated"))
                note = f"{ptag} | {likes} likes | {dls:,} downloads".replace(",", ".")
                if gated:
                    note += " (requer token HF)"
                results.append(
                    {
                        "id": mid,
                        "source": "huggingface",
                        "install_mode": "hf_local",
                        "category": category,
                        "likes": likes,
                        "downloads": dls,
                        "gated": gated,
                        "note": note,
                    }
                )
                if len(results) >= limit:
                    return results
        except Exception:
            continue
    return results


def _fetch_hf_trending_gguf(client: httpx.Client, limit: int = 5) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        r = client.get(
            "https://huggingface.co/api/models",
            params={"search": "GGUF", "sort": "trendingScore", "direction": "-1", "limit": limit + 4},
        )
        if r.status_code == 200:
            for m in r.json():
                mid = str(m.get("id") or m.get("modelId") or "").strip()
                if not mid or mid in seen or m.get("private") or m.get("gated"):
                    continue
                if "gguf" not in mid.lower():
                    continue
                seen.add(mid)
                likes = int(m.get("likes") or 0)
                dls = int(m.get("downloads") or 0)
                out.append(
                    {
                        "id": f"hf.co/{mid}",
                        "source": "huggingface_ollama",
                        "install_mode": "ollama_hf",
                        "category": "llm",
                        "likes": likes,
                        "downloads": dls,
                        "note": f"GGUF direto no Ollama | {likes} likes | {dls:,} downloads".replace(",", "."),
                    }
                )
                if len(out) >= limit:
                    break
    except Exception:
        pass
    return out


def _fetch_ollama_trending(client: httpx.Client, limit: int = 6) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        r = client.get("https://ollama.com/library", params={"sort": "popular"})
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.select('a[href^="/library/"]'):
                href = str(a.get("href") or "").strip()
                name = href.replace("/library/", "").strip("/")
                if not name or "/" in name or name in seen:
                    continue
                seen.add(name)
                p = a.find("p")
                desc = re.sub(r"\s+", " ", p.get_text(" ", strip=True)) if p else "Modelo popular na biblioteca oficial Ollama."
                out.append(
                    {
                        "id": name,
                        "source": "ollama",
                        "install_mode": "ollama",
                        "category": "llm",
                        "note": desc[:130],
                    }
                )
                if len(out) >= limit:
                    break
    except Exception:
        pass
    return out


def fetch_recommended_models(force: bool = False) -> dict[str, Any]:
    """Fetch live trending model recommendations from Hugging Face and Ollama (cached 15 min)."""
    global _RECS_CACHE_TS, _RECS_CACHE_DATA
    now = time.time()
    if not force:
        with _RECS_LOCK:
            if _RECS_CACHE_DATA is not None and (now - _RECS_CACHE_TS) < _RECS_TTL:
                return dict(_RECS_CACHE_DATA)

    live_hits = 0
    categories: dict[str, list[dict[str, Any]]] = {}
    headers = {"User-Agent": "LocalGravity/1.0"}
    with httpx.Client(headers=headers, timeout=httpx.Timeout(7.0, connect=3.5), follow_redirects=True) as client:
        img = _fetch_hf_trending_category(client, ["text-to-image"], 5, "image")
        vid = _fetch_hf_trending_category(client, ["text-to-video", "image-to-video"], 5, "video")
        aud = _fetch_hf_trending_category(client, ["text-to-speech", "text-to-audio"], 5, "audio")
        gguf = _fetch_hf_trending_gguf(client, 5)
        oll = _fetch_ollama_trending(client, 6)

    for key, live_list in (("image", img), ("video", vid), ("audio", aud), ("ollama", oll), ("hf_gguf", gguf)):
        if live_list:
            categories[key] = live_list
            live_hits += 1
        else:
            categories[key] = list(FALLBACK_RECS[key])

    payload = {
        "ok": True,
        "source_status": "live" if live_hits >= 3 else ("partial" if live_hits > 0 else "fallback"),
        "updated_at": now,
        "categories": categories,
    }
    with _RECS_LOCK:
        _RECS_CACHE_DATA = payload
        _RECS_CACHE_TS = now
    return dict(payload)


def _select_repo_files(siblings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select essential config/tokenizer/weights files, avoiding redundant .bin when .safetensors exists."""
    all_paths = [str(s.get("rfilename") or "") for s in siblings if s.get("rfilename")]
    has_safetensors = any(p.endswith(".safetensors") for p in all_paths)

    selected: list[dict[str, Any]] = []
    skip_exts = (".png", ".jpg", ".jpeg", ".gif", ".mp4", ".webp", ".md", ".pdf", ".ckpt")
    for s in siblings:
        rf = str(s.get("rfilename") or "")
        if not rf or rf.startswith(".") or "/." in rf:
            continue
        low = rf.lower()
        if low.startswith(("images/", "assets/", "samples/", "examples/")):
            continue
        if low.endswith(skip_exts):
            continue
        if has_safetensors and low.endswith(".bin") and ("pytorch_model" in low or "diffusion_pytorch_model" in low):
            continue
        if low.endswith((".h5", ".msgpack", ".ot")):
            continue
        size = int(s.get("size") or (s.get("lfs") or {}).get("size") or 0)
        selected.append({"rfilename": rf, "size": size})
    return selected


async def download_hf_model_stream(
    raw_repo: str,
    category: str = "auto",
    hf_token: str = "",
) -> AsyncGenerator[str, None]:
    """Stream real download of a Hugging Face model repo into data/hf_models/<slug>."""
    repo_id, _ = normalize_hf_repo_id(raw_repo)
    if "/" not in repo_id:
        yield f"data: {json.dumps({'error': 'Informe o repositorio no formato autor/modelo (ex: stabilityai/sdxl-turbo).', 'done': True})}\n\n"
        return

    cfg = load_config()
    token = (hf_token or cfg.get("hf_token") or os.environ.get("HF_TOKEN") or "").strip()
    headers = {"User-Agent": "LocalGravity/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    yield f"data: {json.dumps({'status': f'Consultando Hugging Face API para {repo_id}...'})}\n\n"

    try:
        async with httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(None, connect=15.0), follow_redirects=True) as client:
            meta_r = await client.get(f"https://huggingface.co/api/models/{repo_id}?blobs=true")
            if meta_r.status_code == 401 or meta_r.status_code == 403:
                yield f"data: {json.dumps({'error': f'Repositorio {repo_id} exige autenticacao/aceite de licenca no Hugging Face. Informe seu Token HF no campo opcional.', 'done': True})}\n\n"
                return
            if meta_r.status_code == 404:
                yield f"data: {json.dumps({'error': f'Repositorio {repo_id} nao encontrado no Hugging Face.', 'done': True})}\n\n"
                return
            meta_r.raise_for_status()
            meta = meta_r.json()

            if meta.get("gated") and not token:
                yield f"data: {json.dumps({'error': f'O modelo {repo_id} e restrito (gated) no Hugging Face. Aceite a licenca no site e informe seu Token HF.', 'done': True})}\n\n"
                return

            pipeline_tag = str(meta.get("pipeline_tag") or "")
            tags = meta.get("tags") or []
            resolved_cat = category if category in ("image", "video", "audio", "llm") else _infer_category(pipeline_tag, tags, repo_id)

            siblings = meta.get("siblings") or []
            files = _select_repo_files(siblings)
            if not files:
                yield f"data: {json.dumps({'error': f'Nenhum arquivo de modelo encontrado em {repo_id}.', 'done': True})}\n\n"
                return

            total_bytes = sum(f["size"] for f in files)
            slug = _slugify_repo(repo_id)
            dest_dir = HF_MODELS_DIR / slug
            dest_dir.mkdir(parents=True, exist_ok=True)

            downloaded_bytes = 0
            total_files = len(files)
            yield f"data: {json.dumps({'status': f'Baixando {repo_id} ({total_files} arquivos, {total_bytes / (1024*1024):.1f} MB)...', 'completed': 0, 'total': total_bytes})}\n\n"

            for idx, fobj in enumerate(files, 1):
                rf = fobj["rfilename"]
                fsize = fobj["size"]
                out_path = dest_dir / rf
                out_path.parent.mkdir(parents=True, exist_ok=True)

                # Resume support: skip already downloaded file with matching size
                if out_path.exists() and fsize > 0 and out_path.stat().st_size == fsize:
                    downloaded_bytes += fsize
                    yield f"data: {json.dumps({'status': f'[{idx}/{total_files}] Ja existe: {rf}', 'completed': downloaded_bytes, 'total': total_bytes})}\n\n"
                    continue

                url = f"https://huggingface.co/{repo_id}/resolve/main/{rf}"
                tmp_path = out_path.with_suffix(out_path.suffix + ".part")
                last_emit = time.time()
                async with client.stream("GET", url) as resp:
                    if resp.status_code in (401, 403):
                        yield f"data: {json.dumps({'error': f'Acesso negado ao baixar {rf}. Verifique seu Token HF e aceite a licenca do repositorio.', 'done': True})}\n\n"
                        return
                    resp.raise_for_status()
                    with open(tmp_path, "wb") as fp:
                        async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                            fp.write(chunk)
                            downloaded_bytes += len(chunk)
                            now_t = time.time()
                            if now_t - last_emit >= 0.45:
                                last_emit = now_t
                                yield f"data: {json.dumps({'status': f'[{idx}/{total_files}] {rf}', 'completed': downloaded_bytes, 'total': max(total_bytes, downloaded_bytes)})}\n\n"
                os.replace(tmp_path, out_path)

            actual_mb = round(sum(f.stat().st_size for f in dest_dir.rglob("*") if f.is_file()) / (1024 * 1024), 1)
            manifest_data = {
                "slug": slug,
                "repo_id": repo_id,
                "category": resolved_cat,
                "pipeline_tag": pipeline_tag,
                "size_mb": actual_mb,
                "files_count": total_files,
                "installed_at": time.time(),
            }
            (dest_dir / "localgravity_model.json").write_text(json.dumps(manifest_data, indent=2, ensure_ascii=False), encoding="utf-8")

            yield f"data: {json.dumps({'status': f'Modelo {repo_id} instalado em data/hf_models/{slug} ({actual_mb} MB, categoria: {resolved_cat}).', 'completed': max(total_bytes, downloaded_bytes), 'total': max(total_bytes, downloaded_bytes), 'done': True, 'model': manifest_data})}\n\n"
    except Exception as e:
        yield f"data: {json.dumps({'error': f'Erro ao baixar {repo_id}: {e}', 'done': True})}\n\n"
