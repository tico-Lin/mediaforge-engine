import json
import os
import subprocess
import sys
import time

import requests


BASE_URL = "http://127.0.0.1:17890"
ROOT = r"D:\tico.lin\Desktop\自動化小工具\影片轉檔"
CORE_BIN = os.path.join(ROOT, "mediaforge-core", "target", "release", "mediaforge-core.exe")
INPUT_PATH = os.path.join(ROOT, "rust_core_input.mp4")
OUTPUT_PATH = os.path.join(ROOT, "rust_core_output.mp4")


def wait_health(timeout_sec=8.0):
    start = time.monotonic()
    while time.monotonic() - start < timeout_sec:
        try:
            r = requests.get(f"{BASE_URL}/v1/health", timeout=0.8)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def main():
    if not os.path.exists(CORE_BIN):
        print("FAIL: missing core binary")
        return 1
    if not os.path.exists(INPUT_PATH):
        print("FAIL: missing test input video")
        return 1
    if os.path.exists(OUTPUT_PATH):
        os.remove(OUTPUT_PATH)

    env = dict(os.environ)
    env["MEDIAFORGE_PYTHON"] = r"d:/tico.lin/Desktop/自動化小工具/影片轉檔/.venv/Scripts/python.exe"
    proc = subprocess.Popen([CORE_BIN], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    try:
        if not wait_health():
            print("FAIL: core health check timeout")
            return 1

        payload = {
            "priority": "batch",
            "pipeline": {
                "nodes": [
                    {
                        "id": "encode",
                        "kind": "ffmpeg",
                        "config": {
                            "input": INPUT_PATH,
                            "output": OUTPUT_PATH,
                            "codec": "libx264",
                            "crf": 26,
                            "preset": "veryfast"
                        }
                    },
                    {
                        "id": "worker",
                        "kind": "ai_worker",
                        "config": {
                            "task_type": "llm_prompt",
                            "prompt": "summarize execution result",
                            "style": "concise"
                        }
                    },
                ],
                "edges": [{"from": "encode", "to": "worker"}]
            }
        }
        r = requests.post(f"{BASE_URL}/v1/jobs", json=payload, timeout=3)
        if r.status_code not in (200, 202):
            print(f"FAIL: create job status={r.status_code}")
            return 1
        job_id = r.json().get("job_id")
        if not job_id:
            print("FAIL: missing job_id")
            return 1

        deadline = time.monotonic() + 30
        final_state = None
        last_error = None
        while time.monotonic() < deadline:
            j = requests.get(f"{BASE_URL}/v1/jobs/{job_id}", timeout=2)
            if j.status_code != 200:
                time.sleep(0.2)
                continue
            data = j.json()
            final_state = data.get("state")
            last_error = data.get("last_error")
            if final_state in ("done", "failed", "cancelled"):
                break
            time.sleep(0.2)

        if final_state != "done":
            print(f"FAIL: final_state={final_state}, last_error={last_error}")
            return 1
        if not os.path.exists(OUTPUT_PATH):
            print("FAIL: output file not produced")
            return 1

        size = os.path.getsize(OUTPUT_PATH)
        if size <= 0:
            print("FAIL: output file empty")
            return 1

        print(json.dumps({
            "ok": True,
            "job_id": job_id,
            "state": final_state,
            "output": OUTPUT_PATH,
            "size": size,
        }, ensure_ascii=False))
        return 0
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
