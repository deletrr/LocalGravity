from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx

from .config import load_config, save_config

_CLUSTER_LOCK = threading.Lock()
_CLUSTER_CACHE: dict[str, Any] | None = None
_CLUSTER_CACHE_TS = 0.0

_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT: dict[str, int] = {}


def is_local_url(url: str) -> bool:
    low = (url or "").strip().lower()
    return any(h in low for h in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]"))


def normalize_server_url(raw: str) -> str:
    u = str(raw or "").strip()
    if not u:
        return "http://127.0.0.1:11434"
    had_scheme = u.lower().startswith(("http://", "https://"))
    if not had_scheme:
        u = "http://" + u
    try:
        parsed = urlparse(u)
        scheme = parsed.scheme or "http"
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port
        if port is None and not had_scheme:
            port = 11434
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"{scheme}://{host}:{port}" if port else f"{scheme}://{host}"
    except Exception:
        return u.rstrip("/")


def _clean_specs(raw: Any) -> dict[str, Any]:
    s = raw if isinstance(raw, dict) else {}
    return {
        "vram_gb": round(max(0.0, float(s.get("vram_gb") or 0.0)), 1),
        "gpu_count": max(0, int(s.get("gpu_count") or 0)),
        "gpu_vendor": str(s.get("gpu_vendor") or "").strip()[:32],
        "ram_gb": round(max(0.0, float(s.get("ram_gb") or 0.0)), 1),
        "cpu_threads": max(0, int(s.get("cpu_threads") or 0)),
    }


def get_configured_servers(cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return normalized list of configured Ollama servers (always includes primary route)."""
    cfg = cfg or load_config()
    primary_url = normalize_server_url(str(cfg.get("ollama_url") or "http://127.0.0.1:11434"))
    raw_list = cfg.get("ollama_servers")
    servers: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    if isinstance(raw_list, list):
        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                continue
            url = normalize_server_url(str(item.get("url") or ""))
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            sid = str(item.get("id") or f"srv_{idx + 1}").strip() or f"srv_{idx + 1}"
            local_flag = bool(item.get("is_local")) or is_local_url(url)
            name = str(item.get("name") or ("Local (Este PC)" if local_flag else url)).strip()
            servers.append(
                {
                    "id": sid,
                    "name": name,
                    "url": url,
                    "enabled": item.get("enabled", True) is not False,
                    "is_local": local_flag,
                    "specs": _clean_specs(item.get("specs")),
                }
            )

    if not servers:
        local_flag = is_local_url(primary_url)
        servers.append(
            {
                "id": "local" if local_flag else "primary",
                "name": "Local (Este PC)" if local_flag else f"Servidor ({primary_url})",
                "url": primary_url,
                "enabled": True,
                "is_local": local_flag,
                "specs": _clean_specs({}),
            }
        )
    elif primary_url not in seen_urls:
        local_flag = is_local_url(primary_url)
        servers.insert(
            0,
            {
                "id": "local" if local_flag else "primary",
                "name": "Local (Este PC)" if local_flag else f"Servidor ({primary_url})",
                "url": primary_url,
                "enabled": True,
                "is_local": local_flag,
                "specs": _clean_specs({}),
            },
        )

    return servers


def invalidate_cluster_cache() -> None:
    global _CLUSTER_CACHE_TS
    with _CLUSTER_LOCK:
        _CLUSTER_CACHE_TS = 0.0


def _probe_remote_localgravity_hw(url: str) -> dict[str, Any] | None:
    """If the remote host is also running LocalGravity on port 8765, pull its live hardware specs automatically."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        if not host or is_local_url(url):
            return None
        probe_url = f"http://{host}:8765/api/hardware?local_only=1"
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(1.8, connect=1.0)) as client:
            r = client.get(probe_url)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict) and ("ram_total_gb" in data or "total_vram_gb" in data):
                    return data
    except Exception:
        pass
    return None


def probe_server(server: dict[str, Any], local_hw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Probe a single Ollama server for health, latency, installed models, running models, and hardware specs."""
    url = normalize_server_url(server.get("url", ""))
    sid = str(server.get("id") or "srv")
    name = str(server.get("name") or url)
    enabled = bool(server.get("enabled", True))
    local_flag = bool(server.get("is_local")) or is_local_url(url)
    specs = _clean_specs(server.get("specs"))

    with _INFLIGHT_LOCK:
        inflight = int(_INFLIGHT.get(url, 0))

    base_entry: dict[str, Any] = {
        "id": sid,
        "name": name,
        "url": url,
        "enabled": enabled,
        "is_local": local_flag,
        "online": False,
        "latency_ms": 0,
        "version": "",
        "models": [],
        "models_count": 0,
        "running_models": [],
        "vram_gb": specs["vram_gb"],
        "used_vram_gb": 0.0,
        "gpu_count": specs["gpu_count"],
        "gpu_vendor": specs["gpu_vendor"],
        "ram_gb": specs["ram_gb"],
        "used_ram_gb": 0.0,
        "cpu_threads": specs["cpu_threads"],
        "cpu_percent": 0.0,
        "telemetry_live": False,
        "inflight": inflight,
        "specs": specs,
        "error": "",
    }

    if local_flag and local_hw:
        gpus = local_hw.get("gpus") or []
        base_entry["vram_gb"] = round(float(local_hw.get("total_vram_gb") or 0.0), 2)
        base_entry["used_vram_gb"] = round(float(local_hw.get("used_vram_gb") or 0.0), 2)
        base_entry["gpu_count"] = len(gpus)
        base_entry["ram_gb"] = round(float(local_hw.get("ram_total_gb") or 0.0), 2)
        base_entry["used_ram_gb"] = round(float(local_hw.get("ram_used_gb") or 0.0), 2)
        base_entry["cpu_threads"] = int(local_hw.get("cpu_cores_logical") or 0)
        base_entry["cpu_percent"] = float(local_hw.get("cpu_percent") or 0.0)
        base_entry["telemetry_live"] = True

    if not enabled:
        return base_entry

    t0 = time.perf_counter()
    timeout = httpx.Timeout(2.2, connect=0.65 if local_flag else 1.4)
    try:
        with httpx.Client(trust_env=not local_flag, timeout=timeout) as client:
            rv = client.get(f"{url}/api/version")
            if rv.status_code != 200:
                base_entry["error"] = f"HTTP {rv.status_code}"
                return base_entry
            base_entry["online"] = True
            base_entry["latency_ms"] = max(1, int((time.perf_counter() - t0) * 1000))
            try:
                base_entry["version"] = str(rv.json().get("version") or "")
            except Exception:
                pass

            # Installed models
            try:
                rt = client.get(f"{url}/api/tags")
                if rt.status_code == 200:
                    models: list[dict[str, Any]] = []
                    for m in rt.json().get("models", []):
                        details = m.get("details", {}) or {}
                        models.append(
                            {
                                "name": m.get("name", ""),
                                "size_gb": round(m.get("size", 0) / (1024**3), 2),
                                "family": details.get("family", ""),
                                "parameter_size": details.get("parameter_size", ""),
                                "quantization": details.get("quantization_level", ""),
                                "modified_at": m.get("modified_at", ""),
                                "server_id": sid,
                                "server_name": name,
                                "server_url": url,
                            }
                        )
                    base_entry["models"] = models
                    base_entry["models_count"] = len(models)
            except Exception:
                pass

            # Running models in VRAM
            try:
                rp = client.get(f"{url}/api/ps")
                if rp.status_code == 200:
                    rmods: list[dict[str, Any]] = []
                    vram_sum = 0.0
                    for m in rp.json().get("models", []):
                        sv = round(m.get("size_vram", 0) / (1024**3), 2)
                        vram_sum += sv
                        rmods.append(
                            {
                                "name": m.get("name", ""),
                                "size_vram_gb": sv,
                                "size_gb": round(m.get("size", 0) / (1024**3), 2),
                                "server_id": sid,
                                "server_name": name,
                                "server_url": url,
                            }
                        )
                    base_entry["running_models"] = rmods
                    if not local_flag:
                        base_entry["used_vram_gb"] = round(vram_sum, 2)
                        if base_entry["vram_gb"] <= 0.0 and vram_sum > 0.0:
                            base_entry["vram_gb"] = round(vram_sum, 1)
            except Exception:
                pass
    except Exception as e:
        base_entry["error"] = str(e)[:120]
        return base_entry

    # If remote host also runs LocalGravity, pull real-time GPU/RAM/CPU telemetry automatically
    if not local_flag and base_entry["online"]:
        remote_hw = _probe_remote_localgravity_hw(url)
        if remote_hw:
            rgpus = remote_hw.get("gpus") or []
            base_entry["vram_gb"] = round(float(remote_hw.get("total_vram_gb") or base_entry["vram_gb"]), 2)
            base_entry["used_vram_gb"] = round(float(remote_hw.get("used_vram_gb") or base_entry["used_vram_gb"]), 2)
            base_entry["gpu_count"] = len(rgpus) if rgpus else base_entry["gpu_count"]
            base_entry["ram_gb"] = round(float(remote_hw.get("ram_total_gb") or base_entry["ram_gb"]), 2)
            base_entry["used_ram_gb"] = round(float(remote_hw.get("ram_used_gb") or 0.0), 2)
            base_entry["cpu_threads"] = int(remote_hw.get("cpu_cores_logical") or base_entry["cpu_threads"])
            base_entry["cpu_percent"] = float(remote_hw.get("cpu_percent") or 0.0)
            base_entry["telemetry_live"] = True

    return base_entry


def get_cluster_snapshot(
    cfg: dict[str, Any] | None = None,
    local_hw: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Return aggregated hardware & model snapshot across all configured Ollama servers."""
    global _CLUSTER_CACHE, _CLUSTER_CACHE_TS
    now = time.time()
    if not force:
        with _CLUSTER_LOCK:
            if _CLUSTER_CACHE is not None and (now - _CLUSTER_CACHE_TS) < 4.5:
                return dict(_CLUSTER_CACHE)

    cfg = cfg or load_config()
    servers = get_configured_servers(cfg)
    parallel_enabled = bool(cfg.get("cluster_parallel_enabled", True))

    max_workers = max(1, min(8, len(servers)))
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        probed = list(ex.map(lambda s: probe_server(s, local_hw=local_hw), servers))

    online_list = [s for s in probed if s["enabled"] and s["online"]]
    enabled_list = [s for s in probed if s["enabled"]]

    total_vram = round(sum(float(s.get("vram_gb") or 0.0) for s in online_list), 2)
    used_vram = round(sum(float(s.get("used_vram_gb") or 0.0) for s in online_list), 2)
    total_gpus = sum(int(s.get("gpu_count") or 0) for s in online_list)
    total_ram = round(sum(float(s.get("ram_gb") or 0.0) for s in online_list), 2)
    used_ram = round(sum(float(s.get("used_ram_gb") or 0.0) for s in online_list), 2)
    total_cpu_threads = sum(int(s.get("cpu_threads") or 0) for s in online_list)

    # Merge models across all online servers (deduplicated by model name, tracking which servers host each)
    merged_models: dict[str, dict[str, Any]] = {}
    running_models: list[dict[str, Any]] = []
    for s in online_list:
        running_models.extend(s.get("running_models") or [])
        for m in s.get("models") or []:
            mname = m.get("name", "")
            if not mname:
                continue
            srv_ref = {"id": s["id"], "name": s["name"], "url": s["url"]}
            if mname not in merged_models:
                entry = dict(m)
                entry["servers"] = [srv_ref]
                entry["server_count"] = 1
                merged_models[mname] = entry
            else:
                if not any(x["url"] == s["url"] for x in merged_models[mname]["servers"]):
                    merged_models[mname]["servers"].append(srv_ref)
                    merged_models[mname]["server_count"] = len(merged_models[mname]["servers"])

    # Build compact per-server summaries (omit full model array in snapshot to keep /api/hardware lean)
    server_summaries: list[dict[str, Any]] = []
    for s in probed:
        summary = dict(s)
        summary["model_names"] = [m["name"] for m in s.get("models") or []]
        summary.pop("models", None)
        server_summaries.append(summary)

    snap = {
        "total_servers": len(probed),
        "enabled_servers": len(enabled_list),
        "online_servers": len(online_list),
        "parallel_enabled": parallel_enabled,
        "parallel_active": parallel_enabled and len(online_list) >= 2,
        "total_vram_gb": total_vram,
        "used_vram_gb": used_vram,
        "total_gpus": total_gpus,
        "total_ram_gb": total_ram,
        "used_ram_gb": used_ram,
        "total_cpu_threads": total_cpu_threads,
        "servers": server_summaries,
        "running_models": running_models,
        "all_models": list(merged_models.values()),
    }

    with _CLUSTER_LOCK:
        _CLUSTER_CACHE = snap
        _CLUSTER_CACHE_TS = time.time()
    return dict(snap)


def list_cluster_models(cfg: dict[str, Any] | None = None, force: bool = False) -> list[dict[str, Any]]:
    snap = get_cluster_snapshot(cfg=cfg, force=force)
    return list(snap.get("all_models") or [])


def acquire_server_lease(url: str) -> None:
    u = normalize_server_url(url)
    with _INFLIGHT_LOCK:
        _INFLIGHT[u] = _INFLIGHT.get(u, 0) + 1


def release_server_lease(url: str) -> None:
    u = normalize_server_url(url)
    with _INFLIGHT_LOCK:
        cur = _INFLIGHT.get(u, 0)
        if cur <= 1:
            _INFLIGHT.pop(u, None)
        else:
            _INFLIGHT[u] = cur - 1


@contextmanager
def server_lease(url: str) -> Iterator[str]:
    u = normalize_server_url(url)
    acquire_server_lease(u)
    try:
        yield u
    finally:
        release_server_lease(u)


def _model_matches(installed_name: str, target: str) -> bool:
    a = installed_name.strip().lower()
    b = target.strip().lower()
    return a == b or a == f"{b}:latest" or f"{a}:latest" == b


def pick_server_for_model(
    model_name: str,
    cfg: dict[str, Any] | None = None,
    exclude_urls: set[str] | None = None,
) -> dict[str, Any]:
    """Select the optimal online Ollama server for `model_name`, balancing parallel load across servers."""
    cfg = cfg or load_config()
    snap = get_cluster_snapshot(cfg=cfg)
    online = [s for s in snap.get("servers", []) if s.get("enabled") and s.get("online")]
    fallback_url = normalize_server_url(str(cfg.get("ollama_url") or "http://127.0.0.1:11434"))

    if not online:
        return {
            "id": "fallback",
            "name": "Local (Este PC)" if is_local_url(fallback_url) else fallback_url,
            "url": fallback_url,
            "is_local": is_local_url(fallback_url),
            "reason": "fallback",
        }

    # Filter servers that have `model_name` installed
    matching = [
        s for s in online if any(_model_matches(mn, model_name) for mn in (s.get("model_names") or []))
    ]
    candidates = matching if matching else online

    # When running subtasks in parallel, prefer a server not already occupied by sibling subtasks
    if exclude_urls:
        non_excluded = [s for s in candidates if s["url"] not in exclude_urls]
        if non_excluded:
            candidates = non_excluded

    def _score(srv: dict[str, Any]) -> tuple[int, int, float, int]:
        u = srv["url"]
        with _INFLIGHT_LOCK:
            busy = int(_INFLIGHT.get(u, 0))
        already_hot = any(_model_matches(rm.get("name", ""), model_name) for rm in (srv.get("running_models") or []))
        free_vram = max(0.0, float(srv.get("vram_gb") or 0.0) - float(srv.get("used_vram_gb") or 0.0))
        latency = int(srv.get("latency_ms") or 999)
        # Lower tuple is better:
        # 1) fewer in-flight requests (true parallel load balancing)
        # 2) model already hot in VRAM (0 = hot, 1 = cold)
        # 3) more free VRAM (negative so larger is smaller)
        # 4) lower latency
        return (busy, 0 if already_hot else 1, -free_vram, latency)

    best = min(candidates, key=_score)
    return {
        "id": best["id"],
        "name": best["name"],
        "url": best["url"],
        "is_local": bool(best.get("is_local")),
        "reason": "matched" if matching else "least_loaded",
    }


def save_servers_list(servers: list[dict[str, Any]], parallel_enabled: bool | None = None) -> dict[str, Any]:
    """Persist normalized server list and keep primary ollama_url synchronized."""
    cleaned: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for idx, s in enumerate(servers):
        if not isinstance(s, dict):
            continue
        url = normalize_server_url(str(s.get("url") or ""))
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        local_flag = bool(s.get("is_local")) or is_local_url(url)
        sid = str(s.get("id") or ("local" if local_flag else f"srv_{uuid.uuid4().hex[:6]}")).strip()
        name = str(s.get("name") or ("Local (Este PC)" if local_flag else url)).strip()[:64]
        cleaned.append(
            {
                "id": sid,
                "name": name,
                "url": url,
                "enabled": s.get("enabled", True) is not False,
                "is_local": local_flag,
                "specs": _clean_specs(s.get("specs")),
            }
        )

    if not cleaned:
        cleaned.append(
            {
                "id": "local",
                "name": "Local (Este PC)",
                "url": "http://127.0.0.1:11434",
                "enabled": True,
                "is_local": True,
                "specs": _clean_specs({}),
            }
        )

    primary = next((s["url"] for s in cleaned if s["enabled"]), cleaned[0]["url"])
    updates: dict[str, Any] = {"ollama_servers": cleaned, "ollama_url": primary}
    if parallel_enabled is not None:
        updates["cluster_parallel_enabled"] = bool(parallel_enabled)
    cfg = save_config(updates)
    invalidate_cluster_cache()
    return cfg


def add_or_update_server(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    cfg = load_config()
    servers = get_configured_servers(cfg)
    url = normalize_server_url(str(payload.get("url") or ""))
    if not url:
        raise ValueError("Informe o endereco IP ou URL do servidor Ollama.")
    sid = str(payload.get("id") or "").strip()
    local_flag = bool(payload.get("is_local")) or is_local_url(url)
    name = str(payload.get("name") or ("Local (Este PC)" if local_flag else f"Servidor {len(servers) + 1}")).strip()[:64]
    enabled = payload.get("enabled", True) is not False
    specs = _clean_specs(payload.get("specs"))

    updated_obj: dict[str, Any] | None = None
    for s in servers:
        if (sid and s["id"] == sid) or s["url"] == url:
            s["name"] = name
            s["url"] = url
            s["enabled"] = enabled
            s["is_local"] = local_flag
            s["specs"] = specs
            updated_obj = s
            break

    if updated_obj is None:
        updated_obj = {
            "id": sid or ("local" if local_flag else f"srv_{uuid.uuid4().hex[:6]}"),
            "name": name,
            "url": url,
            "enabled": enabled,
            "is_local": local_flag,
            "specs": specs,
        }
        servers.append(updated_obj)

    new_cfg = save_servers_list(servers)
    return updated_obj, new_cfg


def remove_server(server_id: str) -> dict[str, Any]:
    cfg = load_config()
    servers = get_configured_servers(cfg)
    filtered = [s for s in servers if s["id"] != server_id]
    if not filtered:
        raise ValueError("Mantenha pelo menos um servidor configurado.")
    return save_servers_list(filtered)
