import json
import os
import subprocess
import sys
import time
import uuid

from .process_utils import CLIValidationError, parse_cli_args, popen_process, terminate_process_tree


class WorkerNode:
    """Dedicated AI worker node for IPC mode.

    This process is intentionally narrow-scoped:
    - execute AI compute tasks (RIFE / ESRGAN / LLM helper)
    - report progress/state to orchestrator
    - avoid owning global queue or UI concerns
    """

    def __init__(self):
        self._runs = {}

    def handle(self, request):
        action = request.get("action", "")
        if action == "health":
            return {
                "ok": True,
                "status": "ready",
                "capabilities": ["rife", "esrgan", "llm_prompt"],
            }
        if action == "execute":
            return self._execute(request)
        if action == "cancel":
            return self._cancel(request)
        return {"ok": False, "error": f"unsupported action: {action}"}

    def _execute(self, request):
        task_type = request.get("task_type", "")
        run_id = request.get("run_id") or f"run-{uuid.uuid4()}"
        params = request.get("params") or {}

        if task_type in {"rife_interpolate", "esrgan_upscale"}:
            template = params.get("cmd_template", "")
            if not template:
                return {"ok": False, "run_id": run_id, "error": "missing cmd_template"}
            try:
                args = self._build_args(template, params)
            except CLIValidationError as exc:
                return {"ok": False, "run_id": run_id, "error": str(exc)}
            return self._run_external(run_id, args)

        if task_type == "llm_prompt":
            # Keep worker deterministic: no external model call here yet.
            prompt = str(params.get("prompt", "")).strip()
            style = str(params.get("style", "concise")).strip()
            if not prompt:
                return {"ok": False, "run_id": run_id, "error": "empty prompt"}
            generated = self._template_prompt(prompt, style)
            return {
                "ok": True,
                "run_id": run_id,
                "state": "done",
                "result": {"text": generated},
            }

        return {"ok": False, "run_id": run_id, "error": f"unsupported task_type: {task_type}"}

    def _cancel(self, request):
        run_id = request.get("run_id", "")
        proc = self._runs.get(run_id)
        if proc is None:
            return {"ok": False, "run_id": run_id, "error": "run not found"}
        terminate_process_tree(proc)
        self._runs.pop(run_id, None)
        return {"ok": True, "run_id": run_id, "state": "cancelled"}

    def _run_external(self, run_id, args):
        proc = popen_process(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
            bufsize=1,
            universal_newlines=True,
        )
        self._runs[run_id] = proc
        stderr_tail = []
        started = time.monotonic()

        try:
            while True:
                if proc.poll() is not None:
                    break
                line = ""
                if proc.stderr is not None:
                    line = proc.stderr.readline() or ""
                if line:
                    stderr_tail.append(line.strip())
                    if len(stderr_tail) > 40:
                        stderr_tail = stderr_tail[-40:]
                if time.monotonic() - started > 3600:
                    terminate_process_tree(proc)
                    return {
                        "ok": False,
                        "run_id": run_id,
                        "state": "failed",
                        "error": "worker timeout",
                        "stderr_tail": "\n".join(stderr_tail[-10:]),
                    }
                time.sleep(0.02)

            rc = proc.returncode
            if rc == 0:
                return {
                    "ok": True,
                    "run_id": run_id,
                    "state": "done",
                    "stderr_tail": "\n".join(stderr_tail[-10:]),
                }
            return {
                "ok": False,
                "run_id": run_id,
                "state": "failed",
                "error": f"process exited with code {rc}",
                "stderr_tail": "\n".join(stderr_tail[-10:]),
            }
        finally:
            self._runs.pop(run_id, None)

    def _build_args(self, template, params):
        tokens = parse_cli_args(template, allow_options_only=False)
        mapping = {
            "{input}": str(params.get("input", "")),
            "{output}": str(params.get("output", "")),
            "{scale}": str(params.get("scale", "2")),
            "{factor}": str(params.get("factor", "2")),
            "{models}": str(params.get("models", "")),
        }
        out = []
        for token in tokens:
            value = token
            for key, replacement in mapping.items():
                value = value.replace(key, replacement)
            out.append(value)
        return out

    @staticmethod
    def _template_prompt(prompt, style):
        if style == "verbose":
            return f"Please analyze and improve the following prompt for media processing:\n{prompt}\nInclude failure handling and parameter rationale."
        return f"Improve this media processing prompt with explicit constraints: {prompt}"


def run_stdio_worker():
    worker = WorkerNode()
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            sys.stdout.write(json.dumps({"ok": False, "error": f"invalid json: {exc}"}) + "\n")
            sys.stdout.flush()
            continue

        reply = worker.handle(request)
        sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_worker()
