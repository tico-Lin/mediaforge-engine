import os
import re
import subprocess


def detect_ffmpeg_capabilities():
    """Probe ffmpeg runtime capabilities for encoder/hwaccel-aware defaults."""
    caps = {
        "encoders": set(),
        "hwaccels": set(),
        "ok": False,
    }
    try:
        enc_proc = run_process(
            ["ffmpeg", "-hide_banner", "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        for line in enc_proc.stdout.splitlines():
            m = re.match(r"^\s*[VASD\.]{6}\s+([a-zA-Z0-9_]+)", line)
            if m:
                caps["encoders"].add(m.group(1))

        hw_proc = run_process(
            ["ffmpeg", "-hide_banner", "-hwaccels"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        for line in hw_proc.stdout.splitlines():
            item = line.strip().lower()
            if item and item not in {"hardware acceleration methods:", "hwaccels:"}:
                caps["hwaccels"].add(item)

        caps["ok"] = True
    except Exception:
        pass
    return caps


def run_process(args, **kwargs):
    """Windows-safe subprocess.run wrapper with type-checker-friendly kwargs."""
    if os.name == "nt":
        return subprocess.run(args, creationflags=subprocess.CREATE_NO_WINDOW, **kwargs)
    return subprocess.run(args, **kwargs)


def popen_process(args, **kwargs):
    """Windows-safe subprocess.Popen wrapper with type-checker-friendly kwargs."""
    if os.name == "nt":
        return subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW, **kwargs)
    return subprocess.Popen(args, **kwargs)


# ============================================================
# FFmpegEngine — 底層編碼引擎
