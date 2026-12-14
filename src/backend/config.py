from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def get_app_root() -> Path:
    """Return the root folder containing LocalGravity.exe, skills/, data/."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # src/backend/config.py -> LocalGravity/
    return Path(__file__).resolve().parent.parent.parent


def get_frontend_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        cand = base / "frontend"
        if cand.exists():
            return cand
    return get_app_root() / "src" / "frontend"


APP_ROOT = get_app_root()
DATA_DIR = APP_ROOT / "data"
SKILLS_DIR = APP_ROOT / "skills"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
CONFIG_FILE = DATA_DIR / "config.json"
DB_FILE = DATA_DIR / "localgravity.db"

for _d in (DATA_DIR, SKILLS_DIR, SCREENSHOTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _recommended_cpu_threads() -> int:
    """Target physical core count (optimal for llama.cpp on Ryzen SMT) while process runs at BELOW_NORMAL priority."""
    try:
        import psutil
        phys = psutil.cpu_count(logical=False) or (os.cpu_count() or 8) // 2
    except Exception:
        phys = max(2, (os.cpu_count() or 8) // 2)
    return max(2, phys)


DEFAULT_CONFIG: dict[str, Any] = {
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_servers": [
        {
            "id": "local",
            "name": "Local (Este PC)",
            "url": "http://127.0.0.1:11434",
            "enabled": True,
            "is_local": True,
            "specs": {
                "vram_gb": 0,
                "gpu_count": 0,
                "gpu_vendor": "",
                "ram_gb": 0,
                "cpu_threads": 0,
            },
        }
    ],
    "cluster_parallel_enabled": True,
    "default_model": "",
    "workspace": str(Path.home() / "Desktop"),
    "execution_mode": "auto",  # "auto" | "confirm" | "chat_only"
    "prompt_mode": "standard",  # "standard" | "photo" | "raw"
    "active_behavior_id": "",
    "max_steps": 20,
    "temperature": 0.3,
    "num_ctx": 16384,
    "num_gpu": -1,
    "num_thread": _recommended_cpu_threads(),
    "keep_alive": "15m",
    "flash_attention": True,
    "kv_cache_type": "q8_0",
    "auto_start_ollama": True,
    "multi_model_enabled": True,
    "multi_model_strategy": "auto",  # "auto" | "sequential" | "concurrent"
    "max_loaded_models": 0,  # 0 = Auto (computed from VRAM) | 1 | 2 | 3
    "max_subtasks": 3,
    "coder_model": "qwen2.5-coder:14b",
    "vision_model": "gemma4:12b",
    "research_model": "qwen3.5:9b",
    "planner_model": "",
    "image_gen_model": "",
    "video_gen_model": "",
    "audio_gen_model": "",
    "enabled_skills": [],  # empty means all enabled
    "system_prompt_extra": "",
}


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def save_config(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
    cfg.update(updates)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    return cfg
