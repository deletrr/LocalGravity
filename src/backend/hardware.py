from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import httpx
import psutil

from .config import load_config

# In-memory ring buffer of live Ollama & multi-model activity logs
_OLLAMA_LOG_LOCK = threading.Lock()
_OLLAMA_ACTIVITY: deque[str] = deque(maxlen=300)


def log_ollama_activity(message: str) -> None:
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    with _OLLAMA_LOG_LOCK:
        _OLLAMA_ACTIVITY.append(f"[{ts}] {message}")


def get_ollama_logs(tail: int = 120) -> dict[str, Any]:
    """Return live Ollama server.log tail + LocalGravity live model activity + active VRAM models."""
    server_lines: list[str] = []
    log_path = Path(os.path.expandvars(r"%LOCALAPPDATA%\Ollama\server.log"))
    if log_path.exists():
        try:
            with open(log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 24576))
                chunk = f.read().decode("utf-8", errors="replace")
            server_lines = chunk.splitlines()[-tail:]
        except Exception:
            pass

    with _OLLAMA_LOG_LOCK:
        activity = list(_OLLAMA_ACTIVITY)[-tail:]

    snap = get_hardware_snapshot()
    running = snap.get("running_models", [])
    return {
        "ollama_running": snap.get("ollama_running", False),
        "running_models": running,
        "activity_lines": activity,
        "server_log_lines": server_lines,
        "server_log_path": str(log_path) if log_path.exists() else "",
    }


def clear_ollama_activity() -> None:
    with _OLLAMA_LOG_LOCK:
        _OLLAMA_ACTIVITY.clear()


def stop_local_ollama() -> dict[str, Any]:
    """Terminate all running local Ollama processes (ollama.exe, ollama app.exe, runners)."""
    targets = {"ollama.exe", "ollama app.exe", "ollama_llama_server.exe"}
    stopped: list[str] = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if pname in targets:
                proc.terminate()
                stopped.append(f"{proc.info['name']} (PID {proc.info['pid']})")
        except Exception:
            continue

    if stopped:
        deadline = time.time() + 3.0
        while time.time() < deadline:
            still = False
            for proc in psutil.process_iter(["name"]):
                try:
                    if (proc.info.get("name") or "").lower() in targets:
                        still = True
                        break
                except Exception:
                    continue
            if not still:
                break
            time.sleep(0.15)
        for proc in psutil.process_iter(["name"]):
            try:
                if (proc.info.get("name") or "").lower() in targets:
                    proc.kill()
            except Exception:
                continue
        time.sleep(0.3)

    get_hardware_snapshot(force=True)
    if stopped:
        msg = f"Processos do Ollama encerrados: {', '.join(stopped)}"
        log_ollama_activity(msg)
        return {"ok": True, "stopped": stopped, "message": msg}
    msg = "Nenhum processo do Ollama estava em execucao."
    log_ollama_activity(msg)
    return {"ok": True, "stopped": [], "message": msg}

# Cached hardware snapshot updated by a single background daemon thread
_HW_LOCK = threading.Lock()
_HW_CACHE: dict[str, Any] | None = None
_MONITOR_STARTED = False


def _hidden_startupinfo() -> Any:
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        return si
    return None


def _is_local_ollama_url(url: str) -> bool:
    low = url.lower()
    return any(h in low for h in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]"))


def _http_get(url: str, timeout: float = 1.5) -> httpx.Response:
    # Thread-safe client with short connect timeout so unreachable hosts never freeze the app
    local = _is_local_ollama_url(url)
    t = httpx.Timeout(timeout, connect=0.6 if local else 1.5)
    with httpx.Client(trust_env=not local, timeout=t) as client:
        return client.get(url)


def get_gpu_stats() -> list[dict[str, Any]]:
    """Query NVIDIA GPUs via nvidia-smi."""
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return []
    try:
        out = subprocess.check_output(
            [
                nvidia_smi,
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=2.5,
            startupinfo=_hidden_startupinfo(),
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ).decode("utf-8", errors="replace")
        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 6:
                gpus.append(
                    {
                        "index": int(parts[0]),
                        "name": parts[1],
                        "utilization_pct": float(parts[2]) if parts[2].replace(".", "", 1).isdigit() else 0.0,
                        "vram_used_mb": float(parts[3]) if parts[3].replace(".", "", 1).isdigit() else 0.0,
                        "vram_total_mb": float(parts[4]) if parts[4].replace(".", "", 1).isdigit() else 0.0,
                        "temp_c": float(parts[5]) if parts[5].replace(".", "", 1).isdigit() else 0.0,
                    }
                )
        return gpus
    except Exception:
        return []


def _collect_hardware_now(include_cluster: bool = True) -> dict[str, Any]:
    mem = psutil.virtual_memory()
    gpus = get_gpu_stats()
    total_vram_gb = round(sum(g["vram_total_mb"] for g in gpus) / 1024.0, 2) if gpus else 0.0
    used_vram_gb = round(sum(g["vram_used_mb"] for g in gpus) / 1024.0, 2) if gpus else 0.0
    disk = psutil.disk_usage(os.path.splitdrive(os.getcwd())[0] + "\\" if os.name == "nt" else "/")
    running = is_ollama_running()
    local_running_models = list_running_models() if running else []
    snap: dict[str, Any] = {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "cpu_cores_physical": psutil.cpu_count(logical=False) or 1,
        "cpu_cores_logical": psutil.cpu_count(logical=True) or 1,
        "ram_used_gb": round(mem.used / (1024**3), 2),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_percent": mem.percent,
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "gpus": gpus,
        "total_vram_gb": total_vram_gb,
        "used_vram_gb": used_vram_gb,
        "ollama_running": running,
        "running_models": local_running_models,
    }
    if include_cluster:
        try:
            from . import cluster

            c_snap = cluster.get_cluster_snapshot(local_hw=snap, force=True)
            snap["cluster"] = {k: v for k, v in c_snap.items() if k != "all_models"}
            if c_snap.get("online_servers", 0) > 0:
                snap["ollama_running"] = True
            if c_snap.get("running_models"):
                snap["running_models"] = c_snap["running_models"]
        except Exception:
            pass
    return snap


def _monitor_loop() -> None:
    global _HW_CACHE
    psutil.cpu_percent(interval=None)  # prime counter
    time.sleep(1.0)  # let UI finish opening before first nvidia-smi call
    while True:
        try:
            snap = _collect_hardware_now()
            with _HW_LOCK:
                _HW_CACHE = snap
        except Exception:
            pass
        time.sleep(5.0)


def start_background_monitor() -> None:
    global _MONITOR_STARTED
    if _MONITOR_STARTED:
        return
    _MONITOR_STARTED = True
    threading.Thread(target=_monitor_loop, daemon=True, name="hw-monitor").start()


def get_hardware_snapshot(force: bool = False, local_only: bool = False) -> dict[str, Any]:
    """Return cached hardware snapshot instantly so UI never freezes."""
    global _HW_CACHE
    start_background_monitor()
    if local_only:
        with _HW_LOCK:
            if _HW_CACHE is not None and not force:
                return {k: v for k, v in _HW_CACHE.items() if k != "cluster"}
        return _collect_hardware_now(include_cluster=False)
    if not force:
        with _HW_LOCK:
            if _HW_CACHE is not None:
                return dict(_HW_CACHE)
        # Return fast CPU/RAM-only placeholder on very first millisecond before monitor fills GPU data
        mem = psutil.virtual_memory()
        return {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "cpu_cores_physical": psutil.cpu_count(logical=False) or 1,
            "cpu_cores_logical": psutil.cpu_count(logical=True) or 1,
            "ram_used_gb": round(mem.used / (1024**3), 2),
            "ram_total_gb": round(mem.total / (1024**3), 2),
            "ram_percent": mem.percent,
            "disk_free_gb": 0.0,
            "disk_total_gb": 0.0,
            "gpus": [],
            "total_vram_gb": 0.0,
            "used_vram_gb": 0.0,
            "ollama_running": False,
            "running_models": [],
        }
    snap = _collect_hardware_now(include_cluster=True)
    with _HW_LOCK:
        _HW_CACHE = snap
    return dict(snap)


def is_ollama_running(url: str | None = None) -> bool:
    base = (url or load_config().get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    try:
        r = _http_get(f"{base}/api/version", timeout=1.2)
        return r.status_code == 200
    except Exception:
        return False


def find_ollama_executable() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
        r"C:\Program Files\Ollama\ollama.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def start_ollama_optimized(force_restart: bool = False) -> dict[str, Any]:
    """Start (or cleanly restart) local Ollama server tuned for full PC hardware capacity without port conflicts."""
    cfg = load_config()
    url = str(cfg.get("ollama_url", "http://127.0.0.1:11434")).strip() or "http://127.0.0.1:11434"

    if not _is_local_ollama_url(url):
        if is_ollama_running(url):
            return {"ok": True, "already_running": True, "message": f"Servidor Ollama conectado em {url}."}
        return {
            "ok": False,
            "message": f"Nao foi possivel conectar ao servidor remoto {url}. Verifique o IP, porta e firewall.",
        }

    if force_restart:
        stop_local_ollama()
        # Wait until port 11434 is completely released so there is never a bind loop
        import socket as _sock
        for _ in range(25):
            with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", 11434)) != 0:
                    break
            time.sleep(0.15)
    elif is_ollama_running(url):
        return {"ok": True, "already_running": True, "message": f"Servidor Ollama conectado em {url}."}

    exe = find_ollama_executable()
    if not exe:
        return {"ok": False, "message": "Executavel do Ollama nao encontrado no PATH ou em AppData."}

    env = os.environ.copy()
    if cfg.get("flash_attention", True):
        env["OLLAMA_FLASH_ATTENTION"] = "1"
    kv = cfg.get("kv_cache_type", "q8_0")
    if kv:
        env["OLLAMA_KV_CACHE_TYPE"] = kv
    # Maximize VRAM available for the active model so layers stay on GPUs instead of spilling to CPU:
    # - NUM_PARALLEL=1 avoids doubling KV cache reservation in VRAM
    # - MAX_LOADED_MODELS=1 frees VRAM immediately when switching models
    # - SCHED_SPREAD=1 spreads layers evenly across multiple GPUs (e.g. 2x 8GB = 16GB VRAM)
    # Dynamic Multi-Model slot policy:
    # - Single model or heavy sequential mode -> MAX_LOADED_MODELS=1, NUM_PARALLEL=1 (max VRAM per model)
    # - Multi-Model concurrent/auto fitting 2 models -> MAX_LOADED_MODELS=2..3, NUM_PARALLEL=2 (instant handoff & parallel subtasks)
    max_loaded_env = 1
    num_parallel_env = 1
    if cfg.get("multi_model_enabled", False):
        strat = str(cfg.get("multi_model_strategy") or "auto").lower()
        cfg_ml = int(cfg.get("max_loaded_models") or 0)
        if strat == "concurrent":
            max_loaded_env = max(2, min(cfg_ml or 2, 3))
            num_parallel_env = 2
        elif strat == "auto" and cfg_ml != 1:
            if cfg_ml >= 2:
                max_loaded_env = min(cfg_ml, 3)
                num_parallel_env = 2
            else:
                # Allow 2 loaded models only when total VRAM >= 14 GB so light/medium specialists stay hot
                snap_gpus = get_gpu_stats()
                tot_vram_gb = sum(g.get("vram_total_mb", 0) for g in snap_gpus) / 1024.0
                if tot_vram_gb >= 14.0:
                    max_loaded_env = 2
                    num_parallel_env = 2
    env["OLLAMA_NUM_PARALLEL"] = str(num_parallel_env)
    env["OLLAMA_MAX_LOADED_MODELS"] = str(max_loaded_env)
    env["OLLAMA_KEEP_ALIVE"] = str(cfg.get("keep_alive", "15m"))
    # Reserve 640 MiB overhead per GPU so multimodal vision encoders (mtmd) never hit cudaMalloc OOM on GPU 0
    env["OLLAMA_GPU_OVERHEAD"] = "671088640"

    gpus = get_gpu_stats()
    if len(gpus) > 1:
        env["OLLAMA_SCHED_SPREAD"] = "1"
        # Asymmetric per-GPU fit target: GPU 0 drives Windows display (~540 MiB) + mtmd vision encoder (~500-800 MiB),
        # so give GPU 0 1850 MiB headroom and secondary GPUs 512 MiB to prevent CUDA0 OOM/GGML_ASSERT crashes!
        targets = ["1850"] + ["512"] * (len(gpus) - 1)
        env["LLAMA_ARG_FIT_TARGET"] = ",".join(targets)
    else:
        env["LLAMA_ARG_FIT_TARGET"] = "1536"
    # Let Ollama auto-discover all GPUs natively without CUDA_VISIBLE_DEVICES override warning
    env.pop("CUDA_VISIBLE_DEVICES", None)

    # Write clean live output to server.log so Ollama Log shows this clean session without stale bind errors
    log_path = Path(os.path.expandvars(r"%LOCALAPPDATA%\Ollama\server.log"))
    log_handle: Any = subprocess.DEVNULL
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except Exception:
        log_handle = subprocess.DEVNULL

    try:
        # IMPORTANT on Windows: NEVER combine CREATE_NO_WINDOW with DETACHED_PROCESS.
        # BELOW_NORMAL_PRIORITY_CLASS keeps Windows & user work smooth even during heavy hybrid offload.
        creationflags = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == "nt" else 0
        subprocess.Popen(
            [exe, "serve"],
            env=env,
            stdout=log_handle,
            stderr=log_handle,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            startupinfo=_hidden_startupinfo(),
        )
    except Exception as e:
        return {"ok": False, "message": f"Erro ao iniciar Ollama: {e}"}

    for _ in range(30):
        if is_ollama_running(url):
            get_hardware_snapshot(force=True)
            msg = f"Ollama iniciado limpo ({len(gpus)} GPU(s), Flash Attention, KV {kv})."
            log_ollama_activity(msg)
            return {"ok": True, "already_running": False, "message": msg}
        time.sleep(0.35)

    return {"ok": False, "message": "Ollama foi iniciado mas ainda nao respondeu na porta 11434."}


def list_ollama_models(url: str | None = None) -> list[dict[str, Any]]:
    base = (url or load_config().get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    try:
        r = _http_get(f"{base}/api/tags", timeout=2.5)
        r.raise_for_status()
        data = r.json()
        models = []
        for m in data.get("models", []):
            size_gb = round(m.get("size", 0) / (1024**3), 2)
            details = m.get("details", {}) or {}
            models.append(
                {
                    "name": m.get("name", ""),
                    "size_gb": size_gb,
                    "family": details.get("family", ""),
                    "parameter_size": details.get("parameter_size", ""),
                    "quantization": details.get("quantization_level", ""),
                    "modified_at": m.get("modified_at", ""),
                }
            )
        return models
    except Exception:
        return []


_MODELS_CACHE_LOCK = threading.Lock()
_MODELS_CACHE_TS = 0.0
_MODELS_CACHE_DATA: list[dict[str, Any]] = []


def get_model_size_gb(model_name: str, url: str | None = None) -> float:
    """Return cached model size in GB (fast lookup for dynamic inference tuning)."""
    global _MODELS_CACHE_TS, _MODELS_CACHE_DATA
    now = time.time()
    with _MODELS_CACHE_LOCK:
        stale = (now - _MODELS_CACHE_TS) > 45.0 or not _MODELS_CACHE_DATA
    if stale:
        fresh = list_ollama_models(url)
        if fresh:
            with _MODELS_CACHE_LOCK:
                _MODELS_CACHE_DATA = fresh
                _MODELS_CACHE_TS = now
    norm = model_name.strip().lower()
    with _MODELS_CACHE_LOCK:
        for m in _MODELS_CACHE_DATA:
            mname = str(m.get("name") or "").strip().lower()
            if mname == norm or mname == f"{norm}:latest" or f"{mname}:latest" == norm:
                return float(m.get("size_gb") or 0.0)
    return 0.0


def compute_optimal_options(
    model_name: str,
    cfg: dict[str, Any],
    precise: bool = False,
    has_images: bool = False,
) -> tuple[dict[str, Any], str]:
    """Dynamically tune num_ctx, num_batch, num_thread and sampling for small, medium, heavy, and ultra-heavy models."""
    snap = get_hardware_snapshot()
    total_vram = float(snap.get("total_vram_gb") or 0.0)
    if total_vram <= 0.0 and not snap.get("gpus"):
        snap = get_hardware_snapshot(force=True)
        total_vram = float(snap.get("total_vram_gb") or 0.0)
    phys_cores = int(snap.get("cpu_cores_physical") or 4)
    logical_cores = int(snap.get("cpu_cores_logical") or phys_cores)
    model_gb = get_model_size_gb(model_name, cfg.get("ollama_url"))

    cfg_ctx = int(cfg.get("num_ctx", 16384))
    cfg_temp = float(cfg.get("temperature", 0.3))
    cfg_thread = int(cfg.get("num_thread", phys_cores))
    raw_num_gpu = int(cfg.get("num_gpu", -1))

    is_ultra_heavy = total_vram > 0 and model_gb > (total_vram * 1.5)
    is_heavy = total_vram > 0 and model_gb > (total_vram * 0.78)
    is_small = model_gb > 0 and model_gb <= 6.5

    if is_ultra_heavy:
        # Ultra-heavy hybrid GPU+RAM model (e.g. 50B+ / 34GB on 16GB VRAM): lean KV cache + 256 batch + safe VRAM headroom for mtmd
        num_ctx = min(cfg_ctx, 4096 if has_images else 6144)
        num_batch = 256
        eff_thread = min(cfg_thread, max(phys_cores, 8))
        profile = f"ultra-pesado ({model_gb:.1f}GB, ctx={num_ctx}, batch={num_batch})"
    elif is_heavy:
        # Heavy hybrid GPU+RAM model (e.g. 24B-32B on 16GB VRAM): keep KV lean so max layers & vision projector fit in VRAM
        num_ctx = min(cfg_ctx, 6144 if has_images else 8192)
        num_batch = 384
        eff_thread = min(cfg_thread, max(phys_cores + 2, 10))
        profile = f"pesado ({model_gb:.1f}GB, ctx={num_ctx}, batch={num_batch})"
    elif is_small:
        # Fast compact model (<=6.5GB): full context + aggressive batch prefill on GPU
        num_ctx = cfg_ctx
        num_batch = 1536
        eff_thread = min(cfg_thread, max(phys_cores, logical_cores - 2))
        profile = f"leve ({model_gb:.1f}GB, ctx={num_ctx}, batch={num_batch})"
    else:
        # Medium model fitting 100% in multi-GPU VRAM (7B-14B)
        num_ctx = cfg_ctx
        num_batch = 1024
        eff_thread = min(cfg_thread, max(phys_cores, logical_cores - 2))
        profile = f"padrao ({model_gb:.1f}GB, ctx={num_ctx}, batch={num_batch})"

    temp = min(cfg_temp, 0.2) if precise else cfg_temp
    options: dict[str, Any] = {
        "temperature": temp,
        "top_p": 0.85 if precise else 0.9,
        "top_k": 40,
        "repeat_penalty": 1.05,
        "num_ctx": num_ctx,
        "num_batch": num_batch,
        "num_thread": max(2, eff_thread),
    }
    if 0 <= raw_num_gpu < 999:
        options["num_gpu"] = raw_num_gpu

    return options, profile


def list_running_models(url: str | None = None) -> list[dict[str, Any]]:
    base = (url or load_config().get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    try:
        r = _http_get(f"{base}/api/ps", timeout=1.5)
        r.raise_for_status()
        out = []
        for m in r.json().get("models", []):
            out.append(
                {
                    "name": m.get("name", ""),
                    "size_vram_gb": round(m.get("size_vram", 0) / (1024**3), 2),
                    "size_gb": round(m.get("size", 0) / (1024**3), 2),
                }
            )
        return out
    except Exception:
        return []


def unload_models(model_name: str | None = None, url: str | None = None) -> dict[str, Any]:
    """Unload running model(s) from GPU VRAM and RAM using Ollama keep_alive=0."""
    target_urls: list[str] = []
    if url:
        target_urls = [url.rstrip("/")]
    else:
        try:
            from . import cluster

            c_snap = cluster.get_cluster_snapshot()
            target_urls = [s["url"] for s in c_snap.get("servers", []) if s.get("enabled") and s.get("online")]
        except Exception:
            pass
        if not target_urls:
            target_urls = [str(load_config().get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")]

    unloaded: list[str] = []
    errors: list[str] = []
    for base in target_urls:
        running = list_running_models(base)
        targets = [m["name"] for m in running if m.get("name")]
        if model_name:
            if model_name in targets:
                targets = [model_name]
            elif len(target_urls) == 1:
                targets = [model_name]
            else:
                continue
        if not targets:
            continue
        local = _is_local_ollama_url(base)
        t = httpx.Timeout(10.0, connect=1.5)
        with httpx.Client(trust_env=not local, timeout=t) as client:
            for name in targets:
                try:
                    r = client.post(f"{base}/api/generate", json={"model": name, "prompt": "", "keep_alive": 0})
                    if r.status_code == 200:
                        unloaded.append(name if len(target_urls) == 1 else f"{name}@{base}")
                    else:
                        errors.append(f"{name}: HTTP {r.status_code}")
                except Exception as e:
                    errors.append(f"{name}: {e}")

    if not unloaded and not errors:
        get_hardware_snapshot(force=True)
        return {"ok": True, "unloaded": [], "message": "Nenhum modelo carregado na memoria."}

    # Refresh hardware snapshot so VRAM drop shows immediately in the UI
    time.sleep(0.4)
    get_hardware_snapshot(force=True)

    if errors and not unloaded:
        return {"ok": False, "unloaded": [], "message": "Erro ao descarregar: " + "; ".join(errors)}
    return {
        "ok": True,
        "unloaded": unloaded,
        "message": f"Modelo(s) descarregado(s) da memoria: {', '.join(unloaded)}",
    }


def delete_ollama_model(model_name: str, url: str | None = None) -> dict[str, Any]:
    """Delete an installed model from the Ollama server via DELETE /api/delete."""
    global _MODELS_CACHE_TS
    name = (model_name or "").strip()
    if not name:
        return {"ok": False, "error": "Informe o nome do modelo para excluir."}
    base = (url or load_config().get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    local = _is_local_ollama_url(base)

    # Unload from VRAM first if currently running
    try:
        running = list_running_models(base)
        if any(rm.get("name") == name for rm in running):
            unload_models(name, base)
    except Exception:
        pass

    try:
        with httpx.Client(trust_env=not local, timeout=httpx.Timeout(30.0, connect=4.0)) as client:
            r = client.request("DELETE", f"{base}/api/delete", json={"model": name, "name": name})
            if r.status_code not in (200, 204):
                return {"ok": False, "error": f"Erro ao excluir '{name}': HTTP {r.status_code} {r.text[:220]}"}
    except Exception as e:
        return {"ok": False, "error": f"Falha ao comunicar com Ollama para excluir '{name}': {e}"}

    with _MODELS_CACHE_LOCK:
        _MODELS_CACHE_TS = 0.0
    log_ollama_activity(f"[MODELO] Modelo excluido do Ollama: {name}")
    get_hardware_snapshot(force=True)
    return {"ok": True, "deleted": name, "message": f"Modelo '{name}' excluido com sucesso."}


_OLLAMA_RECS_LOCK = threading.Lock()
_OLLAMA_RECS_TS = 0.0
_OLLAMA_RECS_DATA: dict[str, Any] | None = None

_OLLAMA_CURATED_RECS: dict[str, list[dict[str, str]]] = {
    "popular": [
        {"id": "qwen3.5:9b", "note": "Equilibrado e rapido com ferramentas e visao para 8-16 GB VRAM."},
        {"id": "gemma4:12b", "note": "Multimodal (visao + texto) com excelente qualidade geral."},
        {"id": "llama3.3", "note": "Modelo de uso geral da Meta muito forte em dialogo e instrucoes."},
        {"id": "dolphin3", "note": "Modelo aberto da familia Dolphin para instrucoes diretas."},
    ],
    "image_gen": [
        {"id": "x/z-image-turbo", "note": "Geracao de imagens rapida no Ollama (Z-Image Turbo, tag image)."},
        {"id": "x/flux2-klein:4b", "note": "FLUX.2 Klein 4B — geracao de imagens compacta no Ollama."},
        {"id": "x/flux2-klein", "note": "FLUX.2 Klein — familia de geracao de imagens da Black Forest Labs no Ollama."},
    ],
    "code": [
        {"id": "qwen2.5-coder:14b", "note": "Especialista em programacao, refatoracao e criacao de projetos."},
        {"id": "qwen2.5-coder:7b", "note": "Versao compacta e ultra-rapida para codigo em 8 GB VRAM."},
        {"id": "deepseek-coder-v2", "note": "Excelente em multiplas linguagens e depuracao de codigo."},
        {"id": "codellama:13b", "note": "Especialista classico em geracao e analise de codigo."},
    ],
    "vision": [
        {"id": "gemma4:12b", "note": "Alta precisao na leitura e descricao detalhada de imagens."},
        {"id": "qwen3.5:9b", "note": "Visao + texto + ferramentas em um unico modelo rapido."},
        {"id": "llava:13b", "note": "Modelo visual consolidado para analise de fotos e telas."},
        {"id": "minicpm-v", "note": "Modelo visual compacto de alta fidelidade para OCR e imagens."},
    ],
    "reasoning": [
        {"id": "deepseek-r1:14b", "note": "Raciocinio passo a passo para problemas complexos e logica."},
        {"id": "deepseek-r1:8b", "note": "Versao leve de raciocinio profundo que cabe em 8 GB VRAM."},
        {"id": "qwq", "note": "Modelo de raciocinio analitico avancado da familia Qwen."},
        {"id": "phi4", "note": "Modelo compacto da Microsoft muito forte em matematica e logica."},
    ],
}


def _parse_ollama_cards(html: str, only_image_gen: bool = False, limit: int = 12) -> list[dict[str, str]]:
    import re
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for a in soup.select('a[href^="/library/"], a[href^="/x/"]'):
        href = str(a.get("href") or "").strip()
        if href.startswith("/library/"):
            name = href[len("/library/") :].strip("/")
            if "/" in name:
                continue
        elif href.startswith("/x/"):
            rest = href[len("/x/") :].strip("/")
            if not rest or "/" in rest:
                continue
            name = f"x/{rest}"
        else:
            continue
        if not name or name in seen:
            continue

        full_text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        p = a.find("p")
        desc = re.sub(r"\s+", " ", p.get_text(" ", strip=True)) if p else full_text
        if only_image_gen:
            low = (name + " " + full_text).lower()
            is_img = (
                "image-generation" in low
                or "image generation" in low
                or "text-to-image" in low
                or any(k in name.lower() for k in ("z-image", "flux", "sdxl", "stable-diffusion"))
                or (name.startswith("x/") and re.search(r"\bimage\b", low))
            )
            if not is_img:
                continue
        seen.add(name)
        out.append({"id": name, "note": (desc or "Modelo na biblioteca oficial Ollama.")[:135]})
        if len(out) >= limit:
            break
    return out


def search_ollama_library(query: str = "", category: str = "all") -> dict[str, Any]:
    """Search ollama.com live with optional filter for image generation models."""
    q = (query or "").strip()
    cat = (category or "all").strip().lower()
    results: list[dict[str, str]] = []
    seen: set[str] = set()

    try:
        with httpx.Client(headers={"User-Agent": "LocalGravity/1.0"}, timeout=httpx.Timeout(7.0, connect=3.5), follow_redirects=True) as client:
            if cat == "image_gen":
                urls = [("https://ollama.com/search", {"q": f"{q} image generation".strip()}), ("https://ollama.com/x", {})]
                if q:
                    urls.insert(0, ("https://ollama.com/search", {"q": q}))
                for u, params in urls:
                    r = client.get(u, params=params)
                    if r.status_code == 200:
                        for item in _parse_ollama_cards(r.text, only_image_gen=True, limit=12):
                            if q and q.lower() not in (item["id"] + " " + item["note"]).lower():
                                continue
                            if item["id"] not in seen:
                                seen.add(item["id"])
                                results.append(item)
            else:
                params: dict[str, str] = {}
                if q:
                    params["q"] = q
                if cat in ("vision", "tools", "thinking", "embedding"):
                    params["c"] = cat
                elif cat == "code" and not q:
                    params["q"] = "coder"
                elif cat == "reasoning" and not q:
                    params["c"] = "thinking"
                r = client.get("https://ollama.com/search", params=params)
                if r.status_code == 200:
                    for item in _parse_ollama_cards(r.text, only_image_gen=False, limit=12):
                        if item["id"] not in seen:
                            seen.add(item["id"])
                            results.append(item)
    except Exception:
        pass

    if not results and cat in _OLLAMA_CURATED_RECS:
        for item in _OLLAMA_CURATED_RECS[cat]:
            if not q or q.lower() in (item["id"] + " " + item["note"]).lower():
                results.append(dict(item))

    return {"ok": True, "query": q, "category": cat, "models": results}


def fetch_ollama_recommendations(force: bool = False) -> dict[str, Any]:
    """Fetch popular and image-generation Ollama models live from ollama.com (cached 15 min)."""
    global _OLLAMA_RECS_TS, _OLLAMA_RECS_DATA
    now = time.time()
    if not force:
        with _OLLAMA_RECS_LOCK:
            if _OLLAMA_RECS_DATA is not None and (now - _OLLAMA_RECS_TS) < 900.0:
                return dict(_OLLAMA_RECS_DATA)

    live_popular: list[dict[str, str]] = []
    live_image_gen: list[dict[str, str]] = []
    try:
        with httpx.Client(headers={"User-Agent": "LocalGravity/1.0"}, timeout=httpx.Timeout(6.5, connect=3.0), follow_redirects=True) as client:
            r = client.get("https://ollama.com/library", params={"sort": "popular"})
            if r.status_code == 200:
                live_popular = _parse_ollama_cards(r.text, only_image_gen=False, limit=6)

            seen_img: set[str] = set()
            for u, params in (("https://ollama.com/search", {"q": "image generation"}), ("https://ollama.com/x", {})):
                ri = client.get(u, params=params)
                if ri.status_code == 200:
                    for item in _parse_ollama_cards(ri.text, only_image_gen=True, limit=8):
                        if item["id"] not in seen_img:
                            seen_img.add(item["id"])
                            live_image_gen.append(item)
    except Exception:
        pass

    cats = {k: list(v) for k, v in _OLLAMA_CURATED_RECS.items()}
    if live_popular:
        cats["popular"] = live_popular
    if live_image_gen:
        cats["image_gen"] = live_image_gen

    payload = {
        "ok": True,
        "source_status": "live" if (live_popular or live_image_gen) else "fallback",
        "updated_at": now,
        "categories": cats,
    }
    with _OLLAMA_RECS_LOCK:
        _OLLAMA_RECS_DATA = payload
        _OLLAMA_RECS_TS = now
    return dict(payload)
