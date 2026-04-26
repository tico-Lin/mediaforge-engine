import os
import re
import signal
import subprocess


class CLIValidationError(ValueError):
    """Raised when user-provided CLI fragments are malformed or unsafe."""


def parse_cli_args(cli_text, allow_options_only=False):
    """Parse user CLI fragments with conservative validation."""
    raw = (cli_text or "").strip()
    if not raw:
        return []

    split_posix = os.name != "nt"
    try:
        import shlex
        tokens = shlex.split(raw, posix=split_posix)
    except ValueError as exc:
        raise CLIValidationError(f"CLI parse failed: {exc}") from exc

    blocked_tokens = {";", "&&", "||", "|", "<", ">", ">>", "1>", "2>", "`"}
    prev_was_option = False
    for token in tokens:
        if any(ch in token for ch in ("\x00", "\n", "\r")):
            raise CLIValidationError("CLI contains invalid control characters")
        if token in blocked_tokens:
            raise CLIValidationError(f"CLI token is not allowed: {token}")
        if allow_options_only and not token.startswith("-") and not prev_was_option:
            raise CLIValidationError(f"CLI option fragment must start with '-': {token}")
        prev_was_option = token.startswith("-")
    return tokens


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
        flags = int(kwargs.pop("creationflags", 0))
        flags |= subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        return subprocess.Popen(args, creationflags=flags, **kwargs)
    kwargs.setdefault("start_new_session", True)
    return subprocess.Popen(args, **kwargs)


def terminate_process_tree(proc, graceful_timeout=3):
    """Terminate a process and all of its children across platforms."""
    if proc is None or proc.poll() is not None:
        return

    if os.name == "nt":
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
            proc.wait(timeout=graceful_timeout)
            return
        except Exception:
            pass
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return

    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass

    try:
        proc.wait(timeout=graceful_timeout)
        return
    except Exception:
        pass

    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ============================================================
# FFmpegEngine — 底層編碼引擎
