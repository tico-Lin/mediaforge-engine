"""
UI Bridge: Compatibility layer between legacy UI and MediaForge Core API.

This module provides a transparent bridge that allows the existing UI to work
with either the legacy FFmpegEngine or the new Core API, selected via environment
variable or configuration.
"""

import os
from typing import Optional, Dict, Any
from media_engine.core_adapter import get_adapter, init_adapter


class UIBridge:
    """
    Bridges between UI and backend orchestrator (Core API or legacy engine).
    
    Usage:
        bridge = UIBridge(use_core=True)
        if bridge.is_core_available:
            job_id = bridge.submit_job(pipeline)
        else:
            # Fall back to legacy engine
            pass
    """

    def __init__(self, use_core: bool = None, core_binary: Optional[str] = None):
        """
        Initialize the bridge.
        
        Args:
            use_core: If True, use Core API. If None, auto-detect from MEDIAFORGE_USE_CORE env var.
            core_binary: Path to the mediaforge-core binary. If provided, will start it.
        """
        if use_core is None:
            use_core = os.getenv("MEDIAFORGE_USE_CORE", "false").lower() == "true"

        self.use_core = use_core
        self.is_core_available = False
        self.adapter = None

        if self.use_core:
            self.adapter = get_adapter()
            if core_binary:
                self.is_core_available = self.adapter.start_core_if_needed(core_binary)
            else:
                self.is_core_available = self.adapter.probe_core()

    def submit_job(self, pipeline: Dict[str, Any], priority: str = "batch") -> Optional[str]:
        """
        Submit a job to the orchestrator.
        
        Args:
            pipeline: Pipeline definition (nodes, edges, etc.)
            priority: Priority level (batch, normal, high)
            
        Returns:
            Job ID if successful, None otherwise.
        """
        if not self.is_core_available:
            return None

        return self.adapter.create_job(pipeline, priority)

    def get_job_status(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Get job status and progress."""
        if not self.is_core_available:
            return None

        return self.adapter.get_job(job_id)

    def cancel_job(self, job_id: str) -> bool:
        """Cancel a running job."""
        if not self.is_core_available:
            return False

        return self.adapter.cancel_job(job_id)

    def list_active_jobs(self) -> list:
        """List all active jobs."""
        if not self.is_core_available:
            return []

        return self.adapter.list_jobs()

    def get_hardware_info(self) -> Optional[Dict[str, Any]]:
        """Get hardware capabilities."""
        if not self.is_core_available:
            return None

        return self.adapter.get_hardware()

    def shutdown(self) -> None:
        """Clean shutdown of Core if started."""
        if self.adapter:
            self.adapter.stop_core()


# Global bridge instance
_bridge: Optional[UIBridge] = None


def get_bridge() -> UIBridge:
    """Get or create the global UI bridge instance."""
    global _bridge
    if _bridge is None:
        _bridge = UIBridge()
    return _bridge


def init_bridge(use_core: bool = True, core_binary: Optional[str] = None) -> bool:
    """Initialize the UI bridge."""
    global _bridge
    _bridge = UIBridge(use_core=use_core, core_binary=core_binary)
    return _bridge.is_core_available
