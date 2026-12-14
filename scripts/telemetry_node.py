#!/usr/bin/env python3
"""LocalGravity Remote Telemetry Node (read-only HTTP server on port 8765).

Exposes GET /api/hardware returning live GPU, VRAM, RAM and CPU telemetry
for LocalGravity multi-server cluster aggregation. Zero external dependencies.
"""
from __future__ import annotations

import glob
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Any

_CACHE_LOCK = threading.Lock()
_CACHE_JSON: bytes = b"{}"


def _get_nvidia_gpus() -> list[dict[str, Any]]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return []
    try:
        out = subprocess.check_output(
            [
                smi,
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3.0,
        )
        gpus: list[dict[str, Any]] = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 6:
                def _f(v: str) -> float:
                    try:
                        return float(v)
                    except Exception:
                        return 0.0
                gpus.append(
                    {
                        "index": int(_f(parts[0])),
                        "name": parts[1],
                        "utilization_pct": _f(parts[2]),
                        "vram_used_mb": _f(parts[3]),
                        "vram_total_mb": _f(parts[4]),
                        "temp_c": _f(parts[5]),
                    }
                )
        return gpus
    except Exception:
        return []


def _get_ram_gb() -> tuple[float, float, float]:
    try:
        import psutil  # type: ignore

        m = psutil.virtual_memory()
        return round(m.total / (1024**3), 2), round(m.used / (1024**3), 2), float(m.percent)
    except Exception:
        pass
    if os.path.exists("/proc/meminfo"):
        try:
            info: dict[str, int] = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if ":" not in line:
                        continue
                    k, v = line.split(":", 1)
                    info[k.strip()] = int(v.strip().split()[0])
            tot_kb = info.get("MemTotal", 0)
            avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
            used_kb = max(0, tot_kb - avail_kb)
            pct = round((used_kb / tot_kb) * 100.0, 1) if tot_kb > 0 else 0.0
            return round(tot_kb / (1024**2), 2), round(used_kb / (1024**2), 2), pct
        except Exception:
            pass
    return 0.0, 0.0, 0.0


def _get_cpu_percent() -> float:
    try:
        import psutil  # type: ignore

        return float(psutil.cpu_percent(interval=0.1))
    except Exception:
        pass
    if os.path.exists("/proc/stat"):
        try:
            def _read() -> tuple[int, int]:
                with open("/proc/stat", "r", encoding="utf-8") as f:
                    parts = [int(x) for x in f.readline().split()[1:9]]
                idle = parts[3] + parts[4]
                total = sum(parts)
                return idle, total

            i1, t1 = _read()
            time.sleep(0.1)
            i2, t2 = _read()
            dt = max(1, t2 - t1)
            di = max(0, i2 - i1)
            return round((1.0 - di / dt) * 100.0, 1)
        except Exception:
            pass
    return 0.0


def _get_amd_gpus_sysfs() -> list[dict[str, Any]]:
    """Read AMD GPU VRAM, utilization and temperature natively from Linux sysfs (zero dependencies)."""
    gpus: list[dict[str, Any]] = []
    seen_real: set[str] = set()
    for card_dir in sorted(glob.glob("/sys/class/drm/card*")):
        base_name = os.path.basename(card_dir)
        if not re.fullmatch(r"card\d+", base_name):
            continue
        dev_dir = os.path.join(card_dir, "device")
        if not os.path.isdir(dev_dir):
            continue
        real_dev = os.path.realpath(dev_dir)
        if real_dev in seen_real:
            continue
        try:
            vendor_path = os.path.join(dev_dir, "vendor")
            if not os.path.isfile(vendor_path):
                continue
            vendor = open(vendor_path, "r", encoding="utf-8").read().strip().lower()
            if vendor != "0x1002":
                continue
            vram_tot_p = os.path.join(dev_dir, "mem_info_vram_total")
            vram_used_p = os.path.join(dev_dir, "mem_info_vram_used")
            if not os.path.isfile(vram_tot_p):
                continue
            vram_total_mb = round(int(open(vram_tot_p).read().strip()) / (1024 * 1024), 1)
            vram_used_mb = round(int(open(vram_used_p).read().strip()) / (1024 * 1024), 1) if os.path.isfile(vram_used_p) else 0.0
            busy_p = os.path.join(dev_dir, "gpu_busy_percent")
            util_pct = 0.0
            if os.path.isfile(busy_p):
                try:
                    util_pct = float(open(busy_p).read().strip())
                except Exception:
                    util_pct = 0.0
            temp_c = 0.0
            for tp in sorted(glob.glob(os.path.join(dev_dir, "hwmon", "hwmon*", "temp1_input"))):
                try:
                    temp_c = round(int(open(tp).read().strip()) / 1000.0, 1)
                    break
                except Exception:
                    continue
            seen_real.add(real_dev)
            gpus.append(
                {
                    "index": len(gpus),
                    "name": "AMD Radeon GPU",
                    "utilization_pct": util_pct,
                    "vram_used_mb": vram_used_mb,
                    "vram_total_mb": vram_total_mb,
                    "temp_c": temp_c,
                }
            )
        except Exception:
            continue
    return gpus


def collect_snapshot() -> dict[str, Any]:
    gpus = _get_nvidia_gpus() + _get_amd_gpus_sysfs()
    for idx, g in enumerate(gpus):
        g["index"] = idx
    total_vram_gb = round(sum(g["vram_total_mb"] for g in gpus) / 1024.0, 2) if gpus else 0.0
    used_vram_gb = round(sum(g["vram_used_mb"] for g in gpus) / 1024.0, 2) if gpus else 0.0
    ram_total, ram_used, ram_pct = _get_ram_gb()
    logical = os.cpu_count() or 1
    return {
        "cpu_percent": _get_cpu_percent(),
        "cpu_cores_physical": max(1, logical // 2),
        "cpu_cores_logical": logical,
        "ram_total_gb": ram_total,
        "ram_used_gb": ram_used,
        "ram_percent": ram_pct,
        "gpus": gpus,
        "total_vram_gb": total_vram_gb,
        "used_vram_gb": used_vram_gb,
        "telemetry_node": True,
    }


def _refresh_loop() -> None:
    global _CACHE_JSON
    while True:
        try:
            body = json.dumps(collect_snapshot(), ensure_ascii=False).encode("utf-8")
            with _CACHE_LOCK:
                _CACHE_JSON = body
        except Exception:
            pass
        time.sleep(3.0)


class TelemetryHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/api/hardware") or self.path in ("/", "/health"):
            with _CACHE_LOCK:
                body = _CACHE_JSON
            if body == b"{}":
                body = json.dumps(collect_snapshot(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> None:
    global _CACHE_JSON
    _CACHE_JSON = json.dumps(collect_snapshot(), ensure_ascii=False).encode("utf-8")
    threading.Thread(target=_refresh_loop, daemon=True).start()
    port = int(os.environ.get("LOCALGRAVITY_TELEMETRY_PORT", "8765"))
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), TelemetryHandler)
    print(f"LocalGravity Telemetry Node listening on 0.0.0.0:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
