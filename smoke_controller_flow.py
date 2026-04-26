import queue
import tempfile
import threading
import time

from media_engine.constants import State
from media_engine.controller import ProcessingController
from media_engine.process_utils import CLIValidationError, parse_cli_args


class FakeEngine:
    def __init__(self, task_id, event_queue):
        self.task_id = task_id
        self._event_queue = event_queue
        self.is_cancelled = False
        self.terminated = False

    def run(self):
        time.sleep(0.05)
        if self.is_cancelled:
            self._event_queue.put((self.task_id, State.CANCELLED, "cancelled", 0))
        else:
            self._event_queue.put((self.task_id, State.DONE, "done", 100))

    def terminate_running_processes(self):
        self.terminated = True


def run_controller_smoke():
    event_queue = queue.Queue()
    tasks = {
        "task_0": {"path": "a.mp4", "status": State.WAIT, "engine": None, "llm_override": {}},
        "task_1": {"path": "b.mp4", "status": State.WAIT, "engine": None, "llm_override": {}},
    }

    allocated = []

    def build_output_path(input_path, _cfg):
        out = f"{input_path}.out"
        allocated.append(out)
        return out

    def create_engine(task_id, _input_path, _output_path, _cfg):
        return FakeEngine(task_id, event_queue)

    controller = ProcessingController(tasks, event_queue, build_output_path, create_engine)
    started = controller.start(["task_0", "task_1"], {}, max_workers=2)
    assert started, "controller should start"

    done = set()
    timeout = time.time() + 3
    while len(done) < 2 and time.time() < timeout:
        for tid, code, _msg, _progress in controller.drain_queue():
            if code in (State.DONE, State.ERROR, State.CANCELLED):
                tasks[tid]["status"] = code
                done.add(tid)
                controller.release_worker()
        time.sleep(0.02)

    assert done == {"task_0", "task_1"}, f"unexpected done set: {done}"
    assert len(allocated) == 2, f"unexpected output allocation count: {len(allocated)}"
    controller.mark_idle()


def run_cli_parse_smoke():
    ok = parse_cli_args("-movflags +faststart -max_muxing_queue_size 4096", allow_options_only=True)
    assert ok[0] == "-movflags"

    blocked = False
    try:
        parse_cli_args("-movflags +faststart ; rm -rf /", allow_options_only=True)
    except CLIValidationError:
        blocked = True
    assert blocked, "dangerous CLI token should be rejected"


def run_smoke_test():
    run_controller_smoke()
    run_cli_parse_smoke()
    print("smoke_controller_flow: PASS")


if __name__ == "__main__":
    run_smoke_test()
