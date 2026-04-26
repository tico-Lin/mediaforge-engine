"""
Example: Integrating legacy UI with MediaForge Core API

This demonstrates how the existing Tkinter UI can gradually migrate to using
the Core API while maintaining backward compatibility with the legacy FFmpegEngine.
"""

import os
import sys


def example_with_bridge():
    """Show how to use the UI bridge for transparent integration."""
    from media_engine.ui_bridge import init_bridge, get_bridge

    # Initialize bridge - can auto-start Core or connect to running instance
    core_binary = r"D:\tico.lin\Desktop\自動化小工具\影片轉檔\mediaforge-core\target\release\mediaforge-core.exe"
    
    if init_bridge(use_core=True, core_binary=core_binary):
        print("✓ Core API available - using orchestrator mode")
        bridge = get_bridge()
        
        # Get hardware info
        hw = bridge.get_hardware_info()
        if hw:
            print(f"  CPU threads: {hw['cpu_threads']}")
            print(f"  FFmpeg encoders: {hw['ffmpeg']['encoders']}")
        
        # Submit a job
        pipeline = {
            "nodes": [
                {"id": "encode", "kind": "ffmpeg", "config": {}}
            ],
            "edges": []
        }
        job_id = bridge.submit_job(pipeline, priority="batch")
        print(f"  Job submitted: {job_id}")
        
        # Check job status
        if job_id:
            status = bridge.get_job_status(job_id)
            print(f"  Job status: {status['state'] if status else 'unknown'}")
        
        bridge.shutdown()
    else:
        print("✗ Core API not available - falling back to legacy engine")
        print("  Using direct FFmpegEngine...")


def example_ui_integration_pattern():
    """
    Show the pattern for integrating Core API into existing UI code.
    
    This is how the existing ui.py should be modified:
    """
    code = '''
    # In media_engine/ui.py
    
    from media_engine.ui_bridge import init_bridge, get_bridge
    from media_engine.engine import FFmpegEngine
    from media_engine.controller import ProcessingController, DirectoryWatchdog
    
    class MediaEngineProUI:
        def __init__(self, root):
            # Try to initialize Core API
            core_binary = os.getenv("MEDIAFORGE_CORE_BIN", "")
            self.using_core = init_bridge(
                use_core=True, 
                core_binary=core_binary if os.path.exists(core_binary) else None
            )
            
            if self.using_core:
                print("Using Core API orchestrator")
                self.bridge = get_bridge()
                # Skip legacy engine initialization
                self.engine = None
            else:
                print("Using legacy FFmpeg engine")
                self.bridge = None
                self.engine = FFmpegEngine()
            
            # Initialize controller and watchdog as before
            self.processing_controller = ProcessingController(
                factory=self._create_job if self.engine else None,
                max_workers=8
            )
            self.watchdog = DirectoryWatchdog()
        
        def start_processing(self, input_path: str, output_path: str, config: dict):
            """Start a new job - works with either Core or legacy engine."""
            if self.using_core:
                # Submit to Core API
                pipeline = self._config_to_pipeline(input_path, output_path, config)
                job_id = self.bridge.submit_job(pipeline)
                if job_id:
                    # Poll job status instead of tracking process
                    self._poll_job_status(job_id)
            else:
                # Use legacy engine
                self.engine.run_pipeline(input_path, output_path, config)
        
        def _config_to_pipeline(self, input_path: str, output_path: str, config: dict):
            """Convert UI config to pipeline definition for Core API."""
            return {
                "nodes": [
                    {
                        "id": "encode",
                        "kind": "ffmpeg",
                        "config": {
                            "input": input_path,
                            "output": output_path,
                            "codec": config.get("codec", "libx264"),
                            "crf": config.get("quality", 23),
                        }
                    }
                ],
                "edges": []
            }
        
        def _poll_job_status(self, job_id: str):
            """Poll Core API for job status."""
            import time
            while True:
                status = self.bridge.get_job_status(job_id)
                if status:
                    progress = status.get("progress_percent", 0)
                    state = status["state"]
                    # Update UI progress bar
                    self.progress_var.set(progress)
                    if state in ("Done", "Failed", "Cancelled"):
                        break
                time.sleep(1)
    '''
    
    print("\nIntegration Pattern for UI:")
    print(code)


def example_environment_config():
    """Show environment variable configuration."""
    config = """
    # Environment variables for UI integration
    
    # Enable Core API usage (set to "true" to use Core)
    MEDIAFORGE_USE_CORE=true
    
    # Path to mediaforge-core binary
    MEDIAFORGE_CORE_BIN=D:\\tico.lin\\Desktop\\自動化小工具\\影片轉檔\\mediaforge-core\\target\\release\\mediaforge-core.exe
    
    # Core API URL (if already running externally)
    MEDIAFORGE_CORE_URL=http://127.0.0.1:17890
    """
    
    print("\nEnvironment Configuration:")
    print(config)


def main():
    print("=== MediaForge Core API Integration Examples ===\n")
    
    print("1. Bridge Usage Example")
    print("-" * 50)
    example_with_bridge()
    
    print("\n2. UI Integration Pattern")
    print("-" * 50)
    example_ui_integration_pattern()
    
    print("\n3. Environment Configuration")
    print("-" * 50)
    example_environment_config()
    
    print("\n✓ Examples complete")


if __name__ == "__main__":
    main()
