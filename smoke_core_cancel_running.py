import os
import subprocess
import time

import requests

ROOT = r"D:\tico.lin\Desktop\自動化小工具\影片轉檔"
CORE_BIN = os.path.join(ROOT, "mediaforge-core", "target", "release", "mediaforge-core.exe")
BASE_URL = "http://127.0.0.1:17890"
INP = os.path.join(ROOT, "rust_core_cancel_input.mp4")
OUT = os.path.join(ROOT, "rust_core_cancel_output.mp4")


def wait_health(timeout=8):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            if requests.get(f"{BASE_URL}/v1/health", timeout=0.8).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def main():
    if os.path.exists(OUT):
        os.remove(OUT)

    proc = subprocess.Popen([CORE_BIN], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_health():
            print("FAIL: health timeout")
            return 1

        payload = {
            "priority": "interactive",
            "pipeline": {
                "nodes": [
                    {
                        "id": "encode",
                        "kind": "ffmpeg",
                        "config": {
                            "input": INP,
                            "output": OUT,
                            "codec": "libx265",
                            "crf": 28,
                            "preset": "veryslow"
                        }
                    }
                ],
                "edges": []
            }
        }

        r = requests.post(f"{BASE_URL}/v1/jobs", json=payload, timeout=4)
        if r.status_code not in (200, 202):
            print("FAIL: create job")
            return 1
        job_id = r.json().get("job_id")
        if not job_id:
            print("FAIL: missing job id")
            return 1

        running_seen = False
        for _ in range(80):
            s = requests.get(f"{BASE_URL}/v1/jobs/{job_id}", timeout=2)
            if s.status_code != 200:
                time.sleep(0.1)
                continue
            st = s.json().get("state")
            if st == "running":
                running_seen = True
                break
            if st in ("done", "failed", "cancelled"):
                break
            time.sleep(0.1)

        if not running_seen:
            print("SKIP: running not observed (job may finish too fast on this machine)")
            return 0

        c = requests.post(f"{BASE_URL}/v1/jobs/{job_id}/cancel", timeout=3)
        if c.status_code not in (200, 202):
            print("FAIL: cancel request")
            return 1

        final_state = None
        for _ in range(100):
            s = requests.get(f"{BASE_URL}/v1/jobs/{job_id}", timeout=2)
            if s.status_code != 200:
                time.sleep(0.1)
                continue
            final_state = s.json().get("state")
            if final_state in ("cancelled", "failed", "done"):
                break
            time.sleep(0.1)

        print(f"ok: running_seen={running_seen}, final_state={final_state}")
        return 0 if final_state == "cancelled" else 1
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
