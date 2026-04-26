import json
import os
import subprocess
import sys
import time
from typing import Dict, Any, Optional
import requests


class CoreAPIAdapter:
    """Adapter for communicating with Rust MediaForge Core via REST API."""

    def __init__(self, core_url: str = "http://127.0.0.1:17890"):
        self.core_url = core_url
        self._core_process: Optional[subprocess.Popen] = None
        self._core_available = False

    def probe_core(self, timeout: float = 2.0) -> bool:
        """Check if Core API is available."""
        try:
            resp = requests.get(f"{self.core_url}/v1/health", timeout=timeout)
            self._core_available = resp.status_code == 200
            return self._core_available
        except Exception:
            self._core_available = False
            return False

    def start_core_if_needed(self, core_binary_path: str) -> bool:
        """Start the Core process if available."""
        if self._core_available:
            return True

        if not os.path.exists(core_binary_path):
            return False

        try:
            self._core_process = subprocess.Popen(
                [core_binary_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
            )
            time.sleep(0.5)
            return self.probe_core()
        except Exception as exc:
            print(f"Failed to start Core: {exc}")
            return False

    def stop_core(self) -> None:
        """Stop the Core process."""
        if self._core_process:
            try:
                self._core_process.terminate()
                self._core_process.wait(timeout=2)
            except Exception:
                try:
                    self._core_process.kill()
                except Exception:
                    pass
            self._core_process = None
            self._core_available = False

    def create_job(self, pipeline: Dict[str, Any], priority: str = "batch") -> Optional[str]:
        """Create a job in Core."""
        if not self._core_available:
            return None

        try:
            resp = requests.post(
                f"{self.core_url}/v1/jobs",
                json={"pipeline": pipeline, "priority": priority},
                timeout=5.0,
            )
            if resp.status_code in (200, 202):
                data = resp.json()
                return data.get("job_id")
        except Exception:
            pass
        return None

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Get job details from Core."""
        if not self._core_available:
            return None

        try:
            resp = requests.get(f"{self.core_url}/v1/jobs/{job_id}", timeout=5.0)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    def cancel_job(self, job_id: str) -> bool:
        """Cancel a job in Core."""
        if not self._core_available:
            return False

        try:
            resp = requests.post(f"{self.core_url}/v1/jobs/{job_id}/cancel", timeout=5.0)
            return resp.status_code in (200, 202)
        except Exception:
            pass
        return False

    def list_jobs(self) -> list:
        """List all jobs."""
        if not self._core_available:
            return []

        try:
            resp = requests.get(f"{self.core_url}/v1/jobs", timeout=5.0)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return []

    def get_hardware(self) -> Optional[Dict[str, Any]]:
        """Get hardware capabilities from Core."""
        if not self._core_available:
            return None

        try:
            resp = requests.get(f"{self.core_url}/v1/hardware", timeout=5.0)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None


# Global adapter instance
_adapter: Optional[CoreAPIAdapter] = None


def get_adapter() -> CoreAPIAdapter:
    """Get or create the global adapter instance."""
    global _adapter
    if _adapter is None:
        _adapter = CoreAPIAdapter()
    return _adapter


def init_adapter(core_binary_path: Optional[str] = None) -> bool:
    """Initialize the adapter and optionally start the Core process."""
    adapter = get_adapter()
    
    if core_binary_path:
        return adapter.start_core_if_needed(core_binary_path)
    
    return adapter.probe_core()
