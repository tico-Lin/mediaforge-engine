#!/usr/bin/env python3
"""
Integration test for MediaForge Core API.
Tests health check, hardware probing, job creation, and cancellation.
"""

import subprocess
import time
import requests
import json
import sys
import os
import signal

def run_core(core_binary_path: str):
    """Start the Core process."""
    try:
        proc = subprocess.Popen(
            [core_binary_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        time.sleep(1)  # Give server time to start
        return proc
    except Exception as exc:
        print(f"Failed to start Core: {exc}")
        return None

def stop_core(proc):
    """Stop the Core process."""
    if proc:
        try:
            if sys.platform == "win32":
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            else:
                proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

def test_health(base_url: str) -> bool:
    """Test GET /v1/health endpoint."""
    try:
        resp = requests.get(f"{base_url}/v1/health", timeout=5)
        if resp.status_code != 200:
            print(f"❌ Health check failed: {resp.status_code}")
            return False
        data = resp.json()
        if data.get("status") != "ok":
            print(f"❌ Health check returned non-ok status: {data}")
            return False
        print(f"✓ Health check passed: {data}")
        return True
    except Exception as exc:
        print(f"❌ Health check error: {exc}")
        return False

def test_hardware(base_url: str) -> bool:
    """Test GET /v1/hardware endpoint."""
    try:
        resp = requests.get(f"{base_url}/v1/hardware", timeout=5)
        if resp.status_code != 200:
            print(f"❌ Hardware probe failed: {resp.status_code}")
            return False
        data = resp.json()
        if not ("cpu_threads" in data and "gpus" in data and "ffmpeg" in data):
            print(f"❌ Hardware response missing expected fields: {data}")
            return False
        print(f"✓ Hardware probe passed: {data['cpu_threads']} CPU threads, FFmpeg: {data['ffmpeg']}")
        return True
    except Exception as exc:
        print(f"❌ Hardware probe error: {exc}")
        return False

def test_create_job(base_url: str) -> bool:
    """Test POST /v1/jobs endpoint."""
    try:
        payload = {
            "priority": "batch",
            "pipeline": {
                "nodes": [
                    {"id": "stage1", "kind": "ffmpeg", "config": {"input": "/test/input.mp4"}}
                ],
                "edges": [],
            }
        }
        resp = requests.post(f"{base_url}/v1/jobs", json=payload, timeout=5)
        if resp.status_code not in (200, 202):
            print(f"❌ Job creation failed: {resp.status_code}")
            return False
        data = resp.json()
        if not ("job_id" in data and "state" in data):
            print(f"❌ Job response missing expected fields: {data}")
            return False
        print(f"✓ Job creation passed: job_id={data['job_id']}, state={data['state']}")
        return data.get("job_id")  # Return job_id for further tests
    except Exception as exc:
        print(f"❌ Job creation error: {exc}")
        return False

def test_list_jobs(base_url: str) -> bool:
    """Test GET /v1/jobs endpoint."""
    try:
        resp = requests.get(f"{base_url}/v1/jobs", timeout=5)
        if resp.status_code != 200:
            print(f"❌ List jobs failed: {resp.status_code}")
            return False
        data = resp.json()
        print(f"✓ List jobs passed: {len(data)} job(s)")
        return True
    except Exception as exc:
        print(f"❌ List jobs error: {exc}")
        return False

def test_get_job(base_url: str, job_id: str) -> bool:
    """Test GET /v1/jobs/{job_id} endpoint."""
    try:
        resp = requests.get(f"{base_url}/v1/jobs/{job_id}", timeout=5)
        if resp.status_code not in (200, 202):
            print(f"❌ Get job failed: {resp.status_code}")
            return False
        data = resp.json()
        print(f"✓ Get job passed: state={data['state']}, progress={data.get('progress_percent', 0)}%")
        return True
    except Exception as exc:
        print(f"❌ Get job error: {exc}")
        return False

def test_cancel_job(base_url: str, job_id: str) -> bool:
    """Test POST /v1/jobs/{job_id}/cancel endpoint."""
    try:
        resp = requests.post(f"{base_url}/v1/jobs/{job_id}/cancel", timeout=5)
        if resp.status_code not in (200, 202):
            print(f"❌ Cancel job failed: {resp.status_code}")
            return False
        print(f"✓ Cancel job passed")
        return True
    except Exception as exc:
        print(f"❌ Cancel job error: {exc}")
        return False

def main():
    # Find the Core binary
    core_binary = r"D:\tico.lin\Desktop\自動化小工具\影片轉檔\mediaforge-core\target\release\mediaforge-core.exe"
    if not os.path.exists(core_binary):
        print(f"❌ Core binary not found at {core_binary}")
        return False

    base_url = "http://127.0.0.1:17890"
    proc = None

    try:
        print("Starting MediaForge Core...")
        proc = run_core(core_binary)
        if not proc:
            print("Failed to start Core")
            return False

        print("\n=== Running Integration Tests ===\n")

        # Run tests
        if not test_health(base_url):
            return False

        if not test_hardware(base_url):
            return False

        job_id = test_create_job(base_url)
        if not job_id:
            return False

        if not test_list_jobs(base_url):
            return False

        if not test_get_job(base_url, job_id):
            return False

        if not test_cancel_job(base_url, job_id):
            return False

        print("\n✅ All tests passed!")
        return True

    finally:
        if proc:
            print("\nStopping Core...")
            stop_core(proc)

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
