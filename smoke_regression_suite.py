import os
import tempfile

from media_engine.constants import State
from media_engine.engine import FFmpegEngine
import media_engine.engine as engine_mod


class CaptureQueue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class FakeProc:
    def __init__(self, lines, rc):
        self._lines = list(lines)
        self.stderr = iter(self._lines)
        self.returncode = rc

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return None

    def terminate(self):
        return None

    def kill(self):
        return None

    def communicate(self, timeout=None):
        return ("", "\n".join(self._lines))


class OutputPathAllocator:
    def __init__(self):
        self.reserved_outputs = set()

    def build_output_path(self, input_path, task_config):
        raw_fmt = task_config.get("format", "[視訊] MP4")
        fmt_name = raw_fmt.split("] ")[-1] if "]" in raw_fmt else raw_fmt
        ext_map = {
            "ALAC": ".m4a",
        }
        ext = ext_map.get(fmt_name.upper(), "." + fmt_name.lower())
        stem = os.path.splitext(os.path.basename(input_path))[0] + "_processed"
        outdir = task_config.get("output_dir", "").strip() or os.path.dirname(input_path)
        os.makedirs(outdir, exist_ok=True)

        candidate = os.path.join(outdir, stem + ext)
        seq = 1
        while candidate in self.reserved_outputs or os.path.exists(candidate):
            candidate = os.path.join(outdir, f"{stem}_{seq}{ext}")
            seq += 1
        self.reserved_outputs.add(candidate)
        return candidate


def test_output_naming_collision():
    allocator = OutputPathAllocator()
    with tempfile.TemporaryDirectory() as td:
        source = os.path.join(td, "sample.mp4")
        with open(source, "wb") as f:
            f.write(b"dummy")

        cfg = {"format": "[視訊] MP4", "output_dir": td}
        p1 = allocator.build_output_path(source, cfg)
        with open(p1, "wb") as f:
            f.write(b"out")
        p2 = allocator.build_output_path(source, cfg)

        assert p1 != p2
        assert p2.endswith("_processed_1.mp4")


def test_engine_hw_fallback_non_recursive_loop():
    q = CaptureQueue()
    config = {
        "format": "[視訊] MP4",
        "video_codec": "NVENC H.264 (NVIDIA GPU)",
        "encoder_preset": "p4 (balanced)",
        "encoder_tune": "none",
        "crf": 23,
        "bitrate": "320k",
        "fps": "Auto",
        "sample_rate": "Auto",
        "channels": "Auto",
    }
    engine = FFmpegEngine("t1", "in.mp4", "out.mp4", config, q)

    ai_calls = {"count": 0}

    def fake_ai_pipeline():
        ai_calls["count"] += 1
        return "in.mp4"

    engine._run_external_ai_pipeline = fake_ai_pipeline
    engine.get_duration = lambda _src=None: 10.0

    procs = [
        FakeProc(["time=00:00:01.00 speed=1.2x", "Error while processing"], 1),
        FakeProc(["time=00:00:10.00 speed=1.1x"], 0),
    ]

    original_popen = engine_mod.popen_process

    def fake_popen_process(*args, **kwargs):
        if not procs:
            raise RuntimeError("Unexpected extra invocation")
        return procs.pop(0)

    engine_mod.popen_process = fake_popen_process
    try:
        engine.run()
    finally:
        engine_mod.popen_process = original_popen

    states = [item[1] for item in q.items]
    assert State.FALLBACK in states
    assert State.DONE in states
    assert ai_calls["count"] == 1
    assert engine.retry_count == 1
    assert engine.config["video_codec"] == "H.264 / x264 (CPU)"


def test_module_imports():
    from media_engine.ui import MediaEngineProUI  # noqa: F401
    from media_engine.process_utils import detect_ffmpeg_capabilities  # noqa: F401


def run_all():
    tests = [
        ("output_naming_collision", test_output_naming_collision),
        ("engine_hw_fallback_non_recursive_loop", test_engine_hw_fallback_non_recursive_loop),
        ("module_imports", test_module_imports),
    ]

    passed = 0
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
        passed += 1

    print(f"ALL PASS: {passed}/{len(tests)}")


if __name__ == "__main__":
    run_all()
