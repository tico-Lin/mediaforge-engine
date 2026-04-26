import json
import logging
import os
import re
import subprocess
import time

from .constants import (
    AMF_CODECS,
    HDR_TONEMAP_FILTER,
    HW_CODECS,
    NVENC_CODECS,
    QSV_CODECS,
    State,
    VCODEC_MAP,
)
from .process_utils import (
    CLIValidationError,
    parse_cli_args,
    popen_process,
    run_process,
    terminate_process_tree,
)


class FFmpegEngine:
    """
    Handles a single transcode task.  All public state mutation happens via
    progress_queue so it is safe to call from a background thread.
    """

    def __init__(self, task_id, input_path, output_path, config, progress_queue, retry_count=0):
        self.task_id        = task_id
        self.input_path     = input_path
        self.output_path    = output_path
        self.config         = config
        self.progress_queue = progress_queue
        self.process        = None
        self.is_cancelled   = False
        self.retry_count    = retry_count
        self.ai_outputs     = []
        self._cached_source_input = ""
        self._live_processes = set()

    def _track_process(self, proc):
        self.process = proc
        self._live_processes.add(proc)

    def _untrack_process(self, proc):
        self._live_processes.discard(proc)
        if self.process is proc:
            self.process = None

    def terminate_running_processes(self):
        for proc in list(self._live_processes):
            terminate_process_tree(proc)
            self._untrack_process(proc)

    # ------------------------------------------------------------------
    # Duration — use ffprobe (reliable, no side-effects)
    # ------------------------------------------------------------------
    def get_duration(self, target_path=None):
        src = target_path or self.input_path
        cmd = [
            "ffprobe", "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            src
        ]
        try:
            result = run_process(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="ignore"
            )
            return float(result.stdout.strip())
        except (ValueError, FileNotFoundError):
            return 0.0

    # ------------------------------------------------------------------
    # 2-Pass loudnorm — Pass 1: measure, return tuned filter string
    # ------------------------------------------------------------------
    def run_audio_pass1(self, total_duration, source_path):
        self.progress_queue.put((self.task_id, "PROCESSING", self.config.get("msg_pass1_start", "Loudnorm Pass 1..."), 0))
        cmd = [
            "ffmpeg", "-y", "-i", source_path,
            "-vn",
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
            "-f", "null", "-"
        ]
        proc = popen_process(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="ignore"
        )
        self._track_process(proc)

        stderr_stream = proc.stderr
        if stderr_stream is None:
            return "loudnorm=I=-16:TP=-1.5:LRA=11"

        time_re   = re.compile(r"time=(\d{2}):(\d{2}):(\d{2}\.\d{2})")
        stderr_lines = []

        for line in stderr_stream:
            if self.is_cancelled:
                terminate_process_tree(proc)
                self._untrack_process(proc)
                return None
            stderr_lines.append(line)
            m = time_re.search(line)
            if m and total_duration > 0:
                h, mi, s = m.groups()
                t = int(h) * 3600 + int(mi) * 60 + float(s)
                pct = min(30, int(t / total_duration * 30))
                self.progress_queue.put((self.task_id, "PROCESSING", self.config.get("msg_pass1_progress", "Pass 1... {pct}%").format(pct=pct), pct))
        proc.wait()
        self._untrack_process(proc)

        # loudnorm JSON is printed near the end of stderr — find the JSON block
        full_stderr = "".join(stderr_lines)
        json_match  = re.search(r"\{.*?\}", full_stderr, re.DOTALL)
        if json_match:
            try:
                stats = json.loads(json_match.group(0))
                return (
                    f"loudnorm=I=-16:TP=-1.5:LRA=11"
                    f":measured_I={stats['input_i']}"
                    f":measured_LRA={stats['input_lra']}"
                    f":measured_TP={stats['input_tp']}"
                    f":measured_thresh={stats['input_thresh']}"
                    f":offset={stats['target_offset']}"
                    f":linear=true"
                )
            except (KeyError, json.JSONDecodeError):
                pass
        return "loudnorm=I=-16:TP=-1.5:LRA=11"

    def _build_external_stage_args(self, template, input_path, output_path, scale, factor):
        raw_tokens = parse_cli_args(template, allow_options_only=False)
        replacements = {
            "{input}": input_path,
            "{output}": output_path,
            "{scale}": str(scale),
            "{factor}": str(factor),
            "{models}": self.config.get("ai_models_dir", ""),
        }
        mapped = []
        for token in raw_tokens:
            value = token
            for key, replacement in replacements.items():
                value = value.replace(key, replacement)
            mapped.append(value)
        return mapped

    def _run_external_stage(self, stage_name, template, input_path, output_path, scale, factor):
        if not template.strip():
            return False
        try:
            args = self._build_external_stage_args(template, input_path, output_path, scale, factor)
        except CLIValidationError:
            hint = self.config.get("msg_ai_cmd_parse_error", "AI command parse error")
            self.progress_queue.put((self.task_id, State.ERROR, f"{stage_name}: {hint}", 0))
            return False

        self.progress_queue.put((self.task_id, "PROCESSING", f"{self.config.get('msg_ai_stage_hint', 'AI')} {stage_name}…", 0))
        proc = popen_process(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        self._track_process(proc)
        stderr = ""
        started_at = time.monotonic()
        last_pct = -1
        while True:
            try:
                _, stderr = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                elapsed = time.monotonic() - started_at
                pct = min(95, max(1, int(elapsed * 3)))
                if pct != last_pct:
                    last_pct = pct
                    self.progress_queue.put((
                        self.task_id,
                        "PROCESSING",
                        f"{self.config.get('msg_ai_stage_hint', 'AI')} {stage_name} {pct}%",
                        pct,
                    ))
                if self.is_cancelled:
                    terminate_process_tree(proc)
                    self._untrack_process(proc)
                    return False
                time.sleep(0.05)
        self._untrack_process(proc)
        if self.is_cancelled:
            return False
        if proc.returncode != 0:
            logging.error("Task %s: AI stage %s failed. stderr=%s", self.task_id, stage_name, stderr[-2000:])
            return False
        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            logging.error("Task %s: AI stage %s generated invalid output", self.task_id, stage_name)
            return False
        self.ai_outputs.append(output_path)
        return True

    def _run_external_ai_pipeline(self):
        if not self.config.get("ai_enable_pipeline", False):
            return self.input_path

        do_interp = self.config.get("ai_frame_interp", False)
        do_sr = self.config.get("ai_superres", False)
        if not do_interp and not do_sr:
            return self.input_path

        workdir = self.config.get("ai_work_dir", "").strip()
        if not workdir:
            workdir = os.path.join(os.path.dirname(self.output_path), "_ai_tmp")
        os.makedirs(workdir, exist_ok=True)

        cur = self.input_path
        base = os.path.splitext(os.path.basename(self.input_path))[0]
        ext = os.path.splitext(self.input_path)[1] or ".mp4"

        if do_interp:
            interp_out = os.path.join(workdir, f"{base}_ai_interp{ext}")
            ok = self._run_external_stage(
                "RIFE",
                self.config.get("ai_rife_cmd", ""),
                cur,
                interp_out,
                self.config.get("ai_superres_scale", "2"),
                self.config.get("ai_interp_factor", "2"),
            )
            if ok:
                cur = interp_out
            elif not self.config.get("ai_fail_soft", True):
                return None

        if do_sr:
            sr_out = os.path.join(workdir, f"{base}_ai_sr{ext}")
            ok = self._run_external_stage(
                "Real-ESRGAN",
                self.config.get("ai_esrgan_cmd", ""),
                cur,
                sr_out,
                self.config.get("ai_superres_scale", "2"),
                self.config.get("ai_interp_factor", "2"),
            )
            if ok:
                cur = sr_out
            elif not self.config.get("ai_fail_soft", True):
                return None

        return cur

    def _cleanup_ai_outputs(self):
        if self.config.get("ai_keep_intermediate", False):
            return
        for p in self.ai_outputs:
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_level(value, default=2):
        try:
            return int(str(value).split()[0])
        except (ValueError, TypeError, AttributeError):
            return default

    def _build_video_restore_filter(self):
        level = self._extract_level(self.config.get("video_restore_level", "2 - Medium"), default=2)
        if level <= 1:
            return "hqdn3d=0.8:0.8:3.0:3.0"
        if level == 2:
            return "hqdn3d=1.6:1.6:6.0:6.0"
        return "hqdn3d=3.0:3.0:9.0:9.0"

    def _build_audio_denoise_filter(self):
        level = self._extract_level(self.config.get("audio_denoise_level", "2 - Medium"), default=2)
        if level <= 1:
            return "afftdn=nr=8:nf=-30"
        if level == 2:
            return "afftdn=nr=12:nf=-26"
        return "afftdn=nr=18:nf=-22"

    def _classify_ffmpeg_hint(self, errors_text):
        t = (errors_text or "").lower()
        if "permission denied" in t or "access is denied" in t:
            return self.config.get("msg_err_hint_perm", "Permission denied. Close players/editors and try again.")
        if "no such file or directory" in t or "file not found" in t:
            return self.config.get("msg_err_hint_path", "Input/output path error. Check file path and permissions.")
        if "unknown encoder" in t or "encoder not found" in t:
            return self.config.get("msg_err_hint_encoder", "Encoder unavailable in your FFmpeg build.")
        if "error initializing the muxer" in t or "unable to choose an output format" in t:
            return self.config.get("msg_err_hint_format", "Container/codec combination is not supported.")
        return self.config.get("msg_err_hint_unknown", "Unknown FFmpeg failure. Check full log for details.")

    def _apply_perf_profile(self, command, codec_name):
        profile = self.config.get("performance_profile", "Balanced")
        if profile == "Max Throughput":
            command.extend(["-max_muxing_queue_size", "4096", "-fps_mode", "passthrough"])
            if codec_name in NVENC_CODECS:
                command.extend(["-multipass", "disabled", "-extra_hw_frames", "16"])
            elif codec_name in QSV_CODECS:
                command.extend(["-look_ahead", "0", "-async_depth", "4"])
            elif codec_name in AMF_CODECS:
                command.extend(["-quality", "speed", "-preanalysis", "0"])
            elif codec_name in {"libx264", "libx265"}:
                command.extend(["-x264-params", "rc-lookahead=20:me=hex:subme=3"] if codec_name == "libx264" else ["-x265-params", "pools=none:frame-threads=0"])
        elif profile == "Max Quality":
            command.extend(["-max_muxing_queue_size", "8192"])
            if codec_name in NVENC_CODECS:
                command.extend(["-multipass", "fullres", "-extra_hw_frames", "8"])
            elif codec_name in QSV_CODECS:
                command.extend(["-look_ahead", "1", "-async_depth", "2"])
            elif codec_name in AMF_CODECS:
                command.extend(["-quality", "quality", "-preanalysis", "1"])
            elif codec_name in {"libx264", "libx265"}:
                command.extend(["-x264-params", "aq-mode=3:aq-strength=1.1:deblock=-1,-1"] if codec_name == "libx264" else ["-x265-params", "aq-mode=3:aq-strength=1.1:deblock=-1,-1"])

    # ------------------------------------------------------------------
    # Build & run the FFmpeg command
    # ------------------------------------------------------------------
    def run(self):
        try:
            source_input = self._cached_source_input or self._run_external_ai_pipeline()
            if source_input is None:
                self.progress_queue.put((self.task_id, State.ERROR, self.config.get("msg_ai_failed_hint", "AI failed"), 0))
                return
            self._cached_source_input = source_input

            total_duration = self.get_duration(source_input)
            if total_duration <= 0:
                self.progress_queue.put((self.task_id, State.ERROR, self.config.get("msg_duration_read_fail", "Cannot read duration"), 0))
                return

            raw_format = self.config.get("format", "[視訊] MP4")
            is_video = ("視訊" in raw_format or "Video" in raw_format)
            fmt = raw_format.split("] ")[-1] if "]" in raw_format else raw_format

            loudnorm_filter = "loudnorm=I=-16:TP=-1.5:LRA=11"
            is_2pass_audio = self.config.get("audio_2pass", False) and self.config.get("normalize", False)
            if is_2pass_audio:
                measured = self.run_audio_pass1(total_duration, source_input)
                if measured:
                    loudnorm_filter = measured
                if self.is_cancelled:
                    return

            while True:
                command = ["ffmpeg", "-y", "-hide_banner", "-nostdin"]

                pre_cli = self.config.get("cli_pre_input", "").strip()
                if pre_cli:
                    try:
                        command.extend(parse_cli_args(pre_cli, allow_options_only=True))
                    except CLIValidationError as exc:
                        self.progress_queue.put((self.task_id, State.ERROR, f"Pre-CLI invalid: {exc}", 0))
                        return

                v_codec_name = self._resolve_vcodec()
                if v_codec_name in NVENC_CODECS:
                    command.extend(["-hwaccel", "cuda"])
                elif v_codec_name in QSV_CODECS:
                    command.extend(["-hwaccel", "qsv"])
                elif v_codec_name in AMF_CODECS:
                    command.extend(["-hwaccel", "d3d11va"])

                threads = str(self.config.get("ffmpeg_threads", "0"))
                if threads == "Auto":
                    threads = "0"
                command.extend(["-thread_queue_size", "2048", "-i", source_input])
                command.extend(["-threads", threads, "-filter_threads", threads, "-filter_complex_threads", threads])

                if not is_video:
                    command.append("-vn")
                else:
                    command.extend(["-c:v", v_codec_name])
                    if v_codec_name != "copy":
                        crf = str(self.config.get("crf", 23))
                        preset_s = self.config.get("encoder_preset", "")
                        tune_s = self.config.get("encoder_tune", "none")

                        if v_codec_name in NVENC_CODECS:
                            p_num = preset_s.split()[0] if preset_s else "p4"
                            command.extend([
                                "-rc:v", "vbr",
                                "-cq:v", crf,
                                "-b:v", "0",
                                "-maxrate:v", "50M",
                                "-bufsize:v", "100M",
                                "-preset", p_num,
                                "-tune:v", "hq",
                                "-spatial-aq", "1",
                                "-temporal-aq", "1",
                                "-rc-lookahead", "32",
                                "-bf", "3" if v_codec_name != "av1_nvenc" else "0",
                            ])
                        elif v_codec_name in QSV_CODECS:
                            p = preset_s.split()[0] if preset_s else "medium"
                            command.extend(["-global_quality", crf, "-preset", p])
                        elif v_codec_name in AMF_CODECS:
                            command.extend(["-rc", "cqp", "-qp_i", crf, "-qp_p", crf, "-qp_b", crf])
                        elif v_codec_name == "libvpx-vp9":
                            speed = preset_s.split()[0] if preset_s else "4"
                            command.extend(["-crf", crf, "-b:v", "0", "-cpu-used", speed,
                                            "-row-mt", "1", "-tile-columns", "2", "-frame-parallel", "1"])
                        elif v_codec_name == "libsvtav1":
                            p_num = preset_s.split()[0] if preset_s else "8"
                            command.extend(["-crf", crf, "-preset", p_num])
                        else:
                            p = preset_s if preset_s else "medium"
                            command.extend(["-crf", crf, "-preset", p])
                            if tune_s and tune_s != "none":
                                command.extend(["-tune", tune_s])

                        self._apply_perf_profile(command, v_codec_name)

                        v_filters = []
                        if self.config.get("deinterlace", False):
                            v_filters.append("yadif=mode=0:parity=-1:deint=0")
                        if self.config.get("hdr2sdr", False):
                            v_filters.append(HDR_TONEMAP_FILTER)
                        if self.config.get("video_restore", False):
                            v_filters.append(self._build_video_restore_filter())

                        res = self.config.get("resolution", "Original")
                        if "4K" in res or "2160" in res:
                            v_filters.append("scale=-2:2160:flags=lanczos")
                        elif "1080" in res:
                            v_filters.append("scale=-2:1080:flags=lanczos")
                        elif "720" in res:
                            v_filters.append("scale=-2:720:flags=lanczos")

                        unsharp = float(self.config.get("unsharp", 0.0))
                        if unsharp > 0.0:
                            v_filters.append(f"unsharp=lx=5:ly=5:la={unsharp:.2f}:cx=5:cy=5:ca=0.0")

                        if self.config.get("minterpolate", False):
                            fps_s = self.config.get("fps", "Auto")
                            target_fps = 60 if fps_s == "Auto" else int(fps_s.replace(" fps", ""))
                            v_filters.append(
                                f"minterpolate=fps={target_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
                            )

                        sub_file = self.config.get("hardsub", "").strip()
                        if sub_file:
                            escaped = sub_file.replace("\\", "/").replace(":", "\\:")
                            v_filters.append(f"subtitles='{escaped}'")

                        if v_filters:
                            command.extend(["-vf", ",".join(v_filters)])

                        if not self.config.get("minterpolate", False):
                            fps_s = self.config.get("fps", "Auto")
                            if fps_s != "Auto":
                                command.extend(["-r", fps_s.replace(" fps", "")])

                if fmt in ("FLAC",):
                    command.extend(["-c:a", "flac", "-compression_level", "8"])
                elif fmt == "ALAC":
                    command.extend(["-c:a", "alac"])
                elif fmt == "WAV":
                    command.extend(["-c:a", "pcm_s16le"])
                elif fmt in ("MP4", "MKV", "AAC", "M4A"):
                    command.extend(["-c:a", "aac", "-b:a", self.config.get("bitrate", "320k")])
                elif fmt == "MP3":
                    command.extend(["-c:a", "libmp3lame", "-q:a", "0", "-b:a", self.config.get("bitrate", "320k")])
                elif fmt in ("OGG", "OPUS"):
                    command.extend(["-c:a", "libopus", "-b:a", self.config.get("bitrate", "320k")])
                elif fmt == "WEBM":
                    command.extend(["-c:a", "libopus", "-b:a", self.config.get("bitrate", "320k")])

                sr = self.config.get("sample_rate", "Auto")
                if self.config.get("audio_interp", False) and sr in ("Auto", ""):
                    sr = self.config.get("audio_interp_rate", "96000 Hz")
                if sr not in ("Auto", ""):
                    command.extend(["-ar", sr.replace(" Hz", "")])

                ch = self.config.get("channels", "Auto")
                if "Stereo" in ch or ch == "2":
                    command.extend(["-ac", "2"])
                elif "Mono" in ch or ch == "1":
                    command.extend(["-ac", "1"])
                elif "5.1" in ch:
                    command.extend(["-ac", "6"])

                a_filters = []
                bass = float(self.config.get("bass", 0))
                if bass != 0:
                    a_filters.append(f"bass=g={bass:.1f}")
                treble = float(self.config.get("treble", 0))
                if treble != 0:
                    a_filters.append(f"treble=g={treble:.1f}")
                if self.config.get("compressor", False):
                    a_filters.append("acompressor=threshold=-20dB:ratio=4:attack=5:release=50:makeup=3:knee=2.5dB")
                if self.config.get("stereo_widen", False):
                    a_filters.append("extrastereo=m=1.5")
                if self.config.get("normalize", False):
                    a_filters.append(loudnorm_filter)
                if self.config.get("audio_denoise", False):
                    a_filters.append(self._build_audio_denoise_filter())
                if self.config.get("audio_declip", False):
                    a_filters.append("adeclip")
                if self.config.get("audio_interp", False):
                    interp_sr = self.config.get("audio_interp_rate", "96000 Hz").replace(" Hz", "")
                    a_filters.append(f"aresample=resampler=soxr:osr={interp_sr}:precision=28")

                if a_filters:
                    command.extend(["-af", ",".join(a_filters)])

                if self.config.get("keep_metadata", True):
                    command.extend(["-map_metadata", "0"])
                    if not is_video:
                        command.extend(["-id3v2_version", "3"])

                v_track = self.config.get("video_track", "Auto")
                a_track = self.config.get("audio_track", "Auto")
                if is_video:
                    if v_track != "Auto":
                        idx = int(v_track.split()[-1]) - 1
                        command.extend(["-map", f"0:v:{idx}?"])
                    else:
                        command.extend(["-map", "0:v?"])
                if a_track != "Auto":
                    idx = int(a_track.split()[-1]) - 1
                    command.extend(["-map", f"0:a:{idx}?"])
                else:
                    command.extend(["-map", "0:a?"])

                if self.config.get("faststart", True) and fmt == "MP4":
                    command.extend(["-movflags", "+faststart"])

                post_cli = self.config.get("cli_post_input", "").strip()
                if post_cli:
                    try:
                        command.extend(parse_cli_args(post_cli, allow_options_only=True))
                    except CLIValidationError as exc:
                        self.progress_queue.put((self.task_id, State.ERROR, f"Post-CLI invalid: {exc}", 0))
                        return

                command.append(self.output_path)

                proc = popen_process(
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    bufsize=1,
                    universal_newlines=True,
                )
                self._track_process(proc)

                stderr_stream = proc.stderr
                if stderr_stream is None:
                    self.progress_queue.put((self.task_id, State.ERROR, self.config.get("msg_failed_generic", "FAILED"), 0))
                    self._untrack_process(proc)
                    return

                time_re = re.compile(r"time=(\d{2}):(\d{2}):(\d{2}\.\d{2})")
                speed_re = re.compile(r"speed=\s*([\d.]+)x")
                error_log = []

                for line in stderr_stream:
                    if self.is_cancelled:
                        terminate_process_tree(proc)
                        self._untrack_process(proc)
                        self.progress_queue.put((self.task_id, State.CANCELLED, self.config.get("msg_stopped", "Stopped"), 0))
                        return

                    if re.search(r"\b(Error|error|failed|Invalid|invalid)\b", line):
                        error_log.append(line.strip())

                    m = time_re.search(line)
                    if m:
                        h, mi, s = m.groups()
                        elapsed = int(h) * 3600 + int(mi) * 60 + float(s)
                        if is_2pass_audio:
                            pct = min(100, 30 + int(elapsed / total_duration * 70))
                        else:
                            pct = min(100, int(elapsed / total_duration * 100))
                        self.progress_queue.put((self.task_id, "PROCESSING", f"{pct}%", pct))

                    sm = speed_re.search(line)
                    if sm:
                        try:
                            self.progress_queue.put((self.task_id, "SPEED", float(sm.group(1)), 0))
                        except ValueError:
                            pass

                proc.wait()
                rc = proc.returncode
                self._untrack_process(proc)

                if rc == 0:
                    self.progress_queue.put((self.task_id, State.DONE, "DONE", 100))
                    return

                if self.is_cancelled:
                    self.progress_queue.put((self.task_id, State.CANCELLED, self.config.get("msg_stopped", "Stopped"), 0))
                    return

                if v_codec_name in HW_CODECS and self.retry_count == 0:
                    logging.warning("Task %s: HW accel failed, falling back to CPU", self.task_id)
                    self.progress_queue.put((self.task_id, State.FALLBACK, self.config.get("msg_hw_fallback_short", "HW Fallback"), 0))
                    self.config["video_codec"] = "H.264 / x264 (CPU)"
                    self.retry_count += 1
                    continue

                logging.error("Task %s failed.\nCommand: %s\nErrors: %s",
                              self.task_id, " ".join(command), " | ".join(error_log))
                hint = self._classify_ffmpeg_hint(" | ".join(error_log))
                self.progress_queue.put((self.task_id, State.ERROR, f"{self.config.get('msg_failed_generic', 'FAILED')}: {hint}", 0))
                return

        except Exception as exc:
            self.progress_queue.put((self.task_id, State.ERROR, str(exc), 0))
        finally:
            self.terminate_running_processes()
            self._cleanup_ai_outputs()

    # ------------------------------------------------------------------
    def _resolve_vcodec(self):
        raw = self.config.get("video_codec", "H.264 / x264 (CPU)")
        return VCODEC_MAP.get(raw, "libx264")

