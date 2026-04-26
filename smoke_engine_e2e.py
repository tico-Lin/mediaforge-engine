import os
import tempfile

from media_engine.constants import State
from media_engine.engine import FFmpegEngine
from media_engine.process_utils import run_process


class CaptureQueue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


def build_source_video(path):
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x180:rate=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:sample_rate=48000",
        "-t",
        "1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        path,
    ]
    result = run_process(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if result.returncode != 0:
        raise RuntimeError(f"source generation failed: {result.stderr[-2000:]}")


def run_test():
    with tempfile.TemporaryDirectory() as td:
        source = os.path.join(td, "in.mp4")
        output = os.path.join(td, "out.mp4")
        build_source_video(source)

        q = CaptureQueue()
        cfg = {
            "format": "[視訊] MP4",
            "video_codec": "H.264 / x264 (CPU)",
            "encoder_preset": "veryfast",
            "encoder_tune": "none",
            "performance_profile": "Balanced",
            "crf": 26,
            "resolution": "Original",
            "deinterlace": False,
            "hdr2sdr": False,
            "video_restore": False,
            "unsharp": 0.0,
            "fps": "Auto",
            "minterpolate": False,
            "keep_metadata": True,
            "bitrate": "128k",
            "sample_rate": "Auto",
            "channels": "Auto",
            "normalize": False,
            "audio_2pass": False,
            "audio_denoise": False,
            "audio_declip": False,
            "audio_interp": False,
            "compressor": False,
            "stereo_widen": False,
            "bass": 0,
            "treble": 0,
            "video_track": "Auto",
            "audio_track": "Auto",
            "hardsub": "",
            "faststart": True,
            "cli_pre_input": "",
            "cli_post_input": "",
            "ffmpeg_threads": "0",
        }

        engine = FFmpegEngine("e2e", source, output, cfg, q)
        engine.run()

        states = [item[1] for item in q.items]
        if State.DONE not in states:
            raise AssertionError(f"engine did not finish as DONE, states={states}")
        if not os.path.exists(output) or os.path.getsize(output) == 0:
            raise AssertionError("output file missing or empty")

        print("smoke_engine_e2e: PASS")
        print("output:", output)
        print("size:", os.path.getsize(output))


if __name__ == "__main__":
    run_test()
