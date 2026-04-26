import os
import tempfile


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


def run_smoke_test():
    allocator = OutputPathAllocator()
    with tempfile.TemporaryDirectory() as td:
        source = os.path.join(td, "sample.mp4")
        with open(source, "wb") as f:
            f.write(b"dummy")

        cfg = {"format": "[視訊] MP4", "output_dir": td}
        p1 = allocator.build_output_path(source, cfg)

        # Simulate an existing output file to force collision handling.
        with open(p1, "wb") as f:
            f.write(b"out")

        p2 = allocator.build_output_path(source, cfg)

        assert p1 != p2, "output path should avoid collision"
        assert p2.endswith("_processed_1.mp4"), "second path should include numeric suffix"

        print("smoke_output_naming: PASS")
        print("first:", p1)
        print("second:", p2)


if __name__ == "__main__":
    run_smoke_test()
