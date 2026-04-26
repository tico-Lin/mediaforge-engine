import os
import queue
import threading
import time

from .constants import IDLE_STATES, State


class DirectoryWatchdog:
    """Watches a directory and emits stable-file events via callback."""

    def __init__(self, enqueue_event):
        self._enqueue_event = enqueue_event
        self._is_watching = False
        self._watch_path = ""
        self._watched_files = {}
        self._thread = None

    @property
    def is_watching(self):
        return self._is_watching

    def start(self, watch_path):
        if self._is_watching:
            return False
        if not watch_path or not os.path.isdir(watch_path):
            return False
        self._is_watching = True
        self._watch_path = watch_path
        self._watched_files.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._is_watching = False

    def _worker(self):
        valid_exts = {
            ".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv",
            ".mp3", ".aac", ".flac", ".wav", ".ogg", ".m4a", ".opus",
        }
        while self._is_watching:
            try:
                current = {}
                for name in os.listdir(self._watch_path):
                    if os.path.splitext(name)[1].lower() not in valid_exts:
                        continue
                    path = os.path.join(self._watch_path, name)
                    try:
                        stat = os.stat(path)
                    except OSError:
                        continue

                    current[name] = (stat.st_mtime_ns, stat.st_size)
                    if self._watched_files.get(name) == current[name]:
                        continue

                    first_size = stat.st_size
                    time.sleep(1.0)
                    try:
                        stat2 = os.stat(path)
                    except OSError:
                        continue
                    second_size = stat2.st_size

                    if first_size == second_size > 0:
                        self._watched_files[name] = (stat2.st_mtime_ns, stat2.st_size)
                        self._enqueue_event(("DAEMON", "NEW_FILE", path, 0))

                removed = set(self._watched_files) - set(current)
                for stale_name in removed:
                    self._watched_files.pop(stale_name, None)
            except OSError:
                pass
            time.sleep(3)


class ProcessingController:
    """Owns scheduling/worker accounting and queue draining."""

    def __init__(self, tasks, event_queue, build_output_path, create_engine):
        self.tasks = tasks
        self.queue = event_queue
        self._build_output_path = build_output_path
        self._create_engine = create_engine
        self._workers_lock = threading.Lock()
        self.active_workers = 0
        self.max_workers = max(1, os.cpu_count() or 4)
        self.is_running = False

    def start(self, pending_ids, config_snapshot, max_workers):
        if self.is_running:
            return False
        self.is_running = True
        self.max_workers = max(1, int(max_workers))
        threading.Thread(
            target=self._task_scheduler,
            args=(list(pending_ids), dict(config_snapshot)),
            daemon=True,
        ).start()
        return True

    def stop(self):
        self.is_running = False

    def stop_all_running(self):
        for data in self.tasks.values():
            eng = data.get("engine")
            if eng:
                eng.is_cancelled = True
                eng.terminate_running_processes()

    def release_worker(self):
        with self._workers_lock:
            self.active_workers = max(0, self.active_workers - 1)

    def mark_idle(self):
        self.is_running = False

    def drain_queue(self):
        events = []
        try:
            while True:
                events.append(self.queue.get_nowait())
        except queue.Empty:
            pass
        return events

    def _task_scheduler(self, pending_ids, config_snapshot):
        for task_id in pending_ids:
            if not self.is_running:
                return
            if self.tasks[task_id]["status"] not in IDLE_STATES:
                continue

            while True:
                if not self.is_running:
                    return
                with self._workers_lock:
                    if self.active_workers < self.max_workers:
                        self.active_workers += 1
                        break
                time.sleep(0.25)

            self.tasks[task_id]["status"] = State.PROCESSING
            task_cfg = dict(config_snapshot)
            task_cfg.update(self.tasks[task_id].get("llm_override", {}))
            output_path = self._build_output_path(self.tasks[task_id]["path"], task_cfg)
            self.tasks[task_id]["output_path"] = output_path
            engine = self._create_engine(task_id, self.tasks[task_id]["path"], output_path, task_cfg)
            self.tasks[task_id]["engine"] = engine
            threading.Thread(target=engine.run, daemon=True).start()
