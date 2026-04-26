import time

from .constants import State, VCODEC_MAP


class CorePipelineEngine:
    """Engine adapter that executes tasks through Rust Core API."""

    def __init__(self, task_id, input_path, output_path, cfg, progress_queue, bridge):
        self.task_id = task_id
        self.input_path = input_path
        self.output_path = output_path
        self.config = cfg
        self.progress_queue = progress_queue
        self.bridge = bridge
        self.is_cancelled = False
        self.core_job_id = None

    def terminate_running_processes(self):
        if self.core_job_id:
            self.bridge.cancel_job(self.core_job_id)

    def _build_pipeline(self):
        video_codec_name = self.config.get("video_codec", "H.264 / x264 (CPU)")
        codec = VCODEC_MAP.get(video_codec_name, "libx264")
        preset = str(self.config.get("encoder_preset", "medium") or "medium")
        crf = int(self.config.get("crf", 23))

        extra_args = []
        if bool(self.config.get("faststart", False)):
            extra_args.extend(["-movflags", "+faststart"])

        return {
            "nodes": [
                {
                    "id": "encode",
                    "kind": "ffmpeg",
                    "config": {
                        "input": self.input_path,
                        "output": self.output_path,
                        "codec": codec,
                        "crf": crf,
                        "preset": preset,
                        "extra_args": extra_args,
                    },
                }
            ],
            "edges": [],
        }

    def run(self):
        if not self.bridge or not self.bridge.is_core_available:
            self.progress_queue.put((self.task_id, State.ERROR, "Core API unavailable", 0))
            return

        self.progress_queue.put((self.task_id, State.PROCESSING, "Core submit", 1))
        pipeline = self._build_pipeline()
        self.core_job_id = self.bridge.submit_job(pipeline, priority="batch")

        if not self.core_job_id:
            self.progress_queue.put((self.task_id, State.ERROR, "Core create_job failed", 0))
            return

        last_progress = -1
        last_state = ""
        deadline = time.monotonic() + 6 * 3600

        while time.monotonic() < deadline:
            if self.is_cancelled:
                self.bridge.cancel_job(self.core_job_id)
                self.progress_queue.put((self.task_id, State.CANCELLED, "Stopped", 0))
                return

            status = self.bridge.get_job_status(self.core_job_id)
            if not status:
                time.sleep(0.25)
                continue

            state = str(status.get("state", "")).strip().lower()
            progress = int(status.get("progress_percent", 0) or 0)
            msg = str(status.get("last_error") or "")

            if progress != last_progress or state != last_state:
                self.progress_queue.put((self.task_id, State.PROCESSING, state or "processing", progress))
                last_progress = progress
                last_state = state

            if state == "done":
                self.progress_queue.put((self.task_id, State.DONE, "DONE", 100))
                return
            if state == "failed":
                self.progress_queue.put((self.task_id, State.ERROR, msg or "Core job failed", progress))
                return
            if state == "cancelled":
                self.progress_queue.put((self.task_id, State.CANCELLED, "Stopped", progress))
                return

            time.sleep(0.25)

        self.progress_queue.put((self.task_id, State.ERROR, "Core job timeout", last_progress if last_progress > 0 else 0))
