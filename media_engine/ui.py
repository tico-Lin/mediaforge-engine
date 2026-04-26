import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .constants import (
    AMF_CODECS,
    CPU_PRESETS,
    ENCODE_TUNES,
    HW_CODECS,
    IDLE_STATES,
    MAX_EFFECTIVE_FFMPEG_THREADS,
    MIN_FFMPEG_MAJOR,
    NVENC_CODECS,
    NVENC_PRESETS,
    PERF_PROFILES,
    QSV_CODECS,
    QSV_PRESETS,
    SVT_PRESETS,
    State,
    VCODEC_DISPLAY,
    VCODEC_MAP,
    VP9_PRESETS,
    WORKFLOW_MODES,
    WORKFLOW_PRESETS,
)
from .controller import DirectoryWatchdog, ProcessingController
from .core_engine import CorePipelineEngine
from .engine import FFmpegEngine
from .i18n import LANG_DICT
from .process_utils import detect_ffmpeg_capabilities, run_process
from .tooltip import HoverTooltip
from .ui_bridge import get_bridge, init_bridge


class MediaEngineProUI:

    def __init__(self, root):
        self.root   = root
        self.lang   = "zh_tw"
        self.user_mode = "guided"
        self.theme_mode = "system"
        self.tab_frames = {}
        self.last_config_snapshot = None
        self.tab_order = [
            "tab_basic", "tab_settings", "tab_spatial", "tab_dsp",
            "tab_mux", "tab_daemon", "tab_cli", "tab_llm"
        ]

        self.root.geometry("1350x920")
        self.root.minsize(1200, 800)
        self.apply_pro_theme()

        self.tasks          = {}
        self.task_counter   = 0
        self.queue          = queue.Queue()
        self.is_running     = False
        self.is_watching    = False
        self.reserved_outputs = set()
        self.processing_controller = ProcessingController(
            tasks=self.tasks,
            event_queue=self.queue,
            build_output_path=self._build_output_path,
            create_engine=self._create_engine,
        )
        self.watchdog = DirectoryWatchdog(enqueue_event=self.queue.put)
        self.speed_history  = [0.0] * 60
        self.hw_caps        = detect_ffmpeg_capabilities()
        self.available_vcodecs = self._get_available_vcodecs()
        self.hw_assessment_text = ""
        self.using_core = False
        self.core_requested = False
        self.core_bridge = None

        use_core = os.getenv("MEDIAFORGE_USE_CORE", "false").strip().lower() == "true"
        self.core_requested = use_core
        core_bin = os.getenv("MEDIAFORGE_CORE_BIN", "").strip()
        if use_core:
            core_path = core_bin if core_bin and os.path.exists(core_bin) else None
            if init_bridge(use_core=True, core_binary=core_path):
                self.using_core = True
                self.core_bridge = get_bridge()

        self.env_ok = self.check_environment()

        self.create_menu()
        self.create_widgets()
        self._bind_shortcuts()
        self._setup_tooltips()
        self.check_queue()
        self.update_ui_texts()
        self._post_hw_probe_notice()
        self._refresh_hw_assessment()
        self._auto_tune_workers()
        self._refresh_mode_ui()
        self._startup_ffmpeg_health_check()

        if not self.env_ok:
            messagebox.showerror(self.t("dlg_error"), self.t("err_env"))
            self.btn_start.config(state=tk.DISABLED)

    def t(self, key: str) -> str:
        table = LANG_DICT.get(self.lang, LANG_DICT["en"])
        value = table.get(key, key)
        return value if isinstance(value, str) else str(value)

    def _perf_to_ui(self, internal_value):
        mapping = {
            "Balanced": self.t("perf_balanced"),
            "Max Throughput": self.t("perf_throughput"),
            "Max Quality": self.t("perf_quality"),
        }
        return mapping.get(internal_value, internal_value)

    def _perf_to_internal(self, ui_value):
        reverse = {
            self.t("perf_balanced"): "Balanced",
            self.t("perf_throughput"): "Max Throughput",
            self.t("perf_quality"): "Max Quality",
            "Balanced": "Balanced",
            "Max Throughput": "Max Throughput",
            "Max Quality": "Max Quality",
        }
        return reverse.get(ui_value, ui_value)

    def _workflow_to_ui(self, internal_value):
        mapping = {
            "Auto Balanced": self.t("workflow_auto_balanced"),
            "Archive Quality": self.t("workflow_archive_quality"),
            "Repair and Enhance": self.t("workflow_repair_enhance"),
            "Realtime Throughput": self.t("workflow_realtime"),
            "Audio Mastering": self.t("workflow_audio_mastering"),
        }
        return mapping.get(internal_value, internal_value)

    def _workflow_to_internal(self, ui_value):
        reverse = {
            self.t("workflow_auto_balanced"): "Auto Balanced",
            self.t("workflow_archive_quality"): "Archive Quality",
            self.t("workflow_repair_enhance"): "Repair and Enhance",
            self.t("workflow_realtime"): "Realtime Throughput",
            self.t("workflow_audio_mastering"): "Audio Mastering",
            "Auto Balanced": "Auto Balanced",
            "Archive Quality": "Archive Quality",
            "Repair and Enhance": "Repair and Enhance",
            "Realtime Throughput": "Realtime Throughput",
            "Audio Mastering": "Audio Mastering",
        }
        return reverse.get(ui_value, ui_value)

    def _lang_to_ui(self, lang_code):
        if lang_code == "zh_tw":
            return self.t("menu_lang_zh")
        return self.t("menu_lang_en")

    def _lang_to_internal(self, ui_value):
        mapping = {
            self.t("menu_lang_zh"): "zh_tw",
            self.t("menu_lang_en"): "en",
            "繁體中文": "zh_tw",
            "Traditional Chinese": "zh_tw",
            "English": "en",
            "en": "en",
            "zh_tw": "zh_tw",
        }
        return mapping.get(ui_value, self.lang)

    def _on_perf_profile_ui_change(self, *_):
        self.var_perf_profile.set(self._perf_to_internal(self.var_perf_profile_ui.get()))
        self._auto_tune_workers()
        self._update_command_preview()

    def _on_workflow_ui_change(self, *_):
        self.var_workflow_mode.set(self._workflow_to_internal(self.var_workflow_mode_ui.get()))

    def _on_language_ui_change(self, *_):
        lang_code = self._lang_to_internal(self.var_language_mode.get())
        if lang_code != self.lang:
            self.switch_language(lang_code)

    def _preset_to_ui(self, internal_value):
        if self.lang != "zh_tw":
            return internal_value
        exact = {
            "ultrafast": "極速",
            "superfast": "超快",
            "veryfast": "非常快",
            "faster": "更快",
            "fast": "快速",
            "medium": "中等",
            "slow": "慢速",
            "slower": "更慢",
            "veryslow": "非常慢",
        }
        if internal_value in exact:
            return exact[internal_value]
        value = str(internal_value)
        replacements = {
            "(fastest)": "(最快)",
            "(balanced)": "(平衡)",
            "(best quality)": "(最佳品質)",
            "(default)": "(預設)",
            "(slowest/best)": "(最慢/最佳)",
            "(fastest/worst)": "(最快/最差)",
            "(slowest)": "(最慢)",
        }
        for old, new in replacements.items():
            value = value.replace(old, new)
        return value

    def _preset_to_internal(self, ui_value):
        all_presets = set(CPU_PRESETS + QSV_PRESETS + NVENC_PRESETS + VP9_PRESETS + SVT_PRESETS)
        for item in all_presets:
            if self._preset_to_ui(item) == ui_value:
                return item
        return ui_value

    def _tune_to_ui(self, internal_value):
        if self.lang != "zh_tw":
            return internal_value
        mapping = {
            "none": "無",
            "film": "電影",
            "animation": "動畫",
            "grain": "保留顆粒",
            "stillimage": "靜態影像",
            "fastdecode": "快速解碼",
            "zerolatency": "低延遲",
        }
        return mapping.get(internal_value, internal_value)

    def _tune_to_internal(self, ui_value):
        for item in ENCODE_TUNES:
            if self._tune_to_ui(item) == ui_value:
                return item
        return ui_value

    def _level_to_ui(self, internal_value):
        if self.lang != "zh_tw":
            return internal_value
        return str(internal_value).replace("Light", "輕度").replace("Medium", "中等").replace("Strong", "強烈")

    def _level_to_internal(self, ui_value):
        reverse = str(ui_value).replace("輕度", "Light").replace("中等", "Medium").replace("強烈", "Strong")
        return reverse

    def _on_preset_ui_change(self, *_):
        self.var_preset.set(self._preset_to_internal(self.var_preset_ui.get()))
        self._update_command_preview()

    def _on_tune_ui_change(self, *_):
        self.var_tune.set(self._tune_to_internal(self.var_tune_ui.get()))
        self._update_command_preview()

    def _on_vrestore_level_ui_change(self, *_):
        self.var_video_restore_level.set(self._level_to_internal(self.var_video_restore_level_ui.get()))

    def _on_audio_denoise_level_ui_change(self, *_):
        self.var_audio_denoise_level.set(self._level_to_internal(self.var_audio_denoise_level_ui.get()))

    def _refresh_dependent_control_states(self, *_):
        is_audio_only = hasattr(self, "var_format") and ("音訊" in self.var_format.get() or "Audio" in self.var_format.get())
        if hasattr(self, "w_vrestore_level") and hasattr(self, "var_video_restore"):
            state = "readonly" if (not is_audio_only and self.var_video_restore.get()) else tk.DISABLED
            self.w_vrestore_level.config(state=state)
        if hasattr(self, "w_audio_denoise_level") and hasattr(self, "var_audio_denoise"):
            self.w_audio_denoise_level.config(state=("readonly" if self.var_audio_denoise.get() else tk.DISABLED))
        if hasattr(self, "w_audio_interp_rate") and hasattr(self, "var_audio_interp"):
            self.w_audio_interp_rate.config(state=("readonly" if self.var_audio_interp.get() else tk.DISABLED))
        if hasattr(self, "w_ai_interp_factor") and hasattr(self, "var_ai_interp") and hasattr(self, "var_ai_enable"):
            self.w_ai_interp_factor.config(state=("readonly" if (self.var_ai_enable.get() and self.var_ai_interp.get()) else tk.DISABLED))
        if hasattr(self, "w_ai_superres_scale") and hasattr(self, "var_ai_superres") and hasattr(self, "var_ai_enable"):
            self.w_ai_superres_scale.config(state=("readonly" if (self.var_ai_enable.get() and self.var_ai_superres.get()) else tk.DISABLED))

    def _get_available_vcodecs(self):
        if not self.hw_caps.get("ok"):
            return VCODEC_DISPLAY
        enc = self.hw_caps.get("encoders", set())
        available = []
        for display in VCODEC_DISPLAY:
            codec = VCODEC_MAP.get(display, "")
            if codec in {"copy", ""} or codec in enc:
                available.append(display)
        return available or ["H.264 / x264 (CPU)"]

    def _post_hw_probe_notice(self):
        if not self.hw_caps.get("ok"):
            return
        if len(self.available_vcodecs) < len(VCODEC_DISPLAY):
            self.lbl_context_warn.config(text=self.t("msg_hw_detect_warn"), foreground="#FFCA28")
            if self.var_vcodec.get() not in self.available_vcodecs:
                self.var_vcodec.set("H.264 / x264 (CPU)")
        else:
            self.lbl_context_warn.config(text=self.t("msg_hw_detect_ok"), foreground="#66BB6A")

    def _auto_tune_workers(self, *_):
        codec = VCODEC_MAP.get(self.var_vcodec.get(), "libx264")
        profile = self.var_perf_profile.get()
        cores = max(2, os.cpu_count() or 4)
        if codec in HW_CODECS:
            target = min(8, max(2, cores // 2)) if profile == "Max Throughput" else min(4, max(2, cores // 3))
        else:
            target = min(cores, max(1, cores // 2)) if profile == "Max Throughput" else max(1, min(4, cores // 3))
            if profile == "Max Quality":
                target = max(1, min(2, cores // 4 or 1))
        target = min(target, MAX_EFFECTIVE_FFMPEG_THREADS)
        target = min(target, int(self.var_limit_workers.get())) if hasattr(self, "var_limit_workers") else target
        self.var_workers.set(target)
        self.lbl_w_disp.config(text=f"{target} {self.t('lbl_workers_unit')}")

    def _pick_available_codec(self, candidates):
        for item in candidates:
            if item in self.available_vcodecs:
                return item
        return "H.264 / x264 (CPU)"

    def _register_tab(self, key, frame):
        self.tab_frames[key] = frame
        self.nb.add(frame)

    def _on_mode_change(self, *_):
        self.user_mode = self.var_user_mode.get()
        self._refresh_mode_ui()

    def _capture_snapshot(self):
        try:
            self.last_config_snapshot = dict(self.get_current_config())
        except Exception:
            self.last_config_snapshot = None

    def _apply_config_to_vars(self, cfg):
        setters = {
            "format": self.var_format,
            "video_codec": self.var_vcodec,
            "encoder_preset": self.var_preset,
            "encoder_tune": self.var_tune,
            "performance_profile": self.var_perf_profile,
            "workflow_mode": self.var_workflow_mode,
            "crf": self.var_crf,
            "bitrate": self.var_bitrate,
            "resolution": self.var_res,
            "fps": self.var_fps,
            "hdr2sdr": self.var_hdr2sdr,
            "video_restore": self.var_video_restore,
            "video_restore_level": self.var_video_restore_level,
            "bass": self.var_bass,
            "treble": self.var_treble,
            "normalize": self.var_norm,
            "compressor": self.var_compressor,
            "audio_2pass": self.var_audio_2pass,
            "audio_denoise": self.var_audio_denoise,
            "audio_denoise_level": self.var_audio_denoise_level,
            "audio_declip": self.var_audio_declip,
            "audio_interp": self.var_audio_interp,
            "audio_interp_rate": self.var_audio_interp_rate,
            "sample_rate": self.var_sample_rate,
            "channels": self.var_channels,
            "ai_enable_pipeline": self.var_ai_enable,
            "ai_frame_interp": self.var_ai_interp,
            "ai_interp_factor": self.var_ai_interp_factor,
            "ai_superres": self.var_ai_superres,
            "ai_superres_scale": self.var_ai_superres_scale,
            "ai_rife_cmd": self.var_ai_rife_cmd,
            "ai_esrgan_cmd": self.var_ai_esrgan_cmd,
            "ai_work_dir": self.var_ai_work_dir,
            "ai_keep_intermediate": self.var_ai_keep_temp,
            "ai_fail_soft": self.var_ai_fail_soft,
            "settings_safe_mode": self.var_safe_mode,
            "settings_max_workers": self.var_limit_workers,
            "settings_max_threads": self.var_limit_threads,
            "settings_max_resolution": self.var_limit_res,
            "settings_max_bitrate": self.var_limit_bitrate,
            "settings_allow_cli": self.var_allow_cli,
            "settings_allow_ai": self.var_allow_ai,
            "output_dir": self.var_outdir,
        }
        for key, var in setters.items():
            if key in cfg:
                if key == "performance_profile":
                    internal = self._perf_to_internal(str(cfg[key]))
                    self.var_perf_profile.set(internal)
                    if hasattr(self, "var_perf_profile_ui"):
                        self.var_perf_profile_ui.set(self._perf_to_ui(internal))
                elif key == "workflow_mode":
                    internal = self._workflow_to_internal(str(cfg[key]))
                    self.var_workflow_mode.set(internal)
                    if hasattr(self, "var_workflow_mode_ui"):
                        self.var_workflow_mode_ui.set(self._workflow_to_ui(internal))
                elif key == "encoder_preset":
                    internal = self._preset_to_internal(str(cfg[key]))
                    self.var_preset.set(internal)
                    if hasattr(self, "var_preset_ui"):
                        self.var_preset_ui.set(self._preset_to_ui(internal))
                elif key == "encoder_tune":
                    internal = self._tune_to_internal(str(cfg[key]))
                    self.var_tune.set(internal)
                    if hasattr(self, "var_tune_ui"):
                        self.var_tune_ui.set(self._tune_to_ui(internal))
                elif key == "video_restore_level":
                    internal = self._level_to_internal(str(cfg[key]))
                    self.var_video_restore_level.set(internal)
                    if hasattr(self, "var_video_restore_level_ui"):
                        self.var_video_restore_level_ui.set(self._level_to_ui(internal))
                elif key == "audio_denoise_level":
                    internal = self._level_to_internal(str(cfg[key]))
                    self.var_audio_denoise_level.set(internal)
                    if hasattr(self, "var_audio_denoise_level_ui"):
                        self.var_audio_denoise_level_ui.set(self._level_to_ui(internal))
                else:
                    var.set(cfg[key])

    def rollback_last_change(self):
        if not self.last_config_snapshot:
            messagebox.showinfo(self.t("dlg_info"), self.t("msg_no_rollback"))
            return
        self._apply_config_to_vars(self.last_config_snapshot)
        self.on_format_change()
        self.on_vcodec_change()
        self._refresh_dependent_control_states()
        self._auto_tune_workers()
        self.lbl_status.config(text=self.t("msg_rollback_done"))

    def run_guided_wizard(self):
        self.apply_smart_recommendation()
        self.var_safe_mode.set(True)
        self.var_allow_cli.set(False)
        self.var_allow_ai.set(False)
        self.lbl_status.config(text=self.t("mode_hint_guided"))

    def _ffmpeg_status(self):
        try:
            r = run_process(["ffmpeg", "-version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
            line = (r.stdout.splitlines()[0] if r.stdout else "").strip()
            m = re.search(r"ffmpeg version\s+([^\s]+)", line, re.IGNORECASE)
            version = m.group(1) if m else "unknown"
            m2 = re.search(r"(\d+)", version)
            major = int(m2.group(1)) if m2 else 0
            return True, version, major < MIN_FFMPEG_MAJOR
        except Exception:
            return False, "N/A", True

    def _ask_ffmpeg_action(self, title, message):
        top = tk.Toplevel(self.root)
        top.title(title)
        top.transient(self.root)
        top.grab_set()
        ttk.Label(top, text=message, wraplength=420, padding=12).pack(fill=tk.X)
        choice = {"value": "skip"}
        row = ttk.Frame(top, padding=(12, 0, 12, 12))
        row.pack(fill=tk.X)

        def pick(v):
            choice["value"] = v
            top.destroy()

        ttk.Button(row, text=self.t("ffmpeg_option_skip"), command=lambda: pick("skip")).pack(side=tk.LEFT)
        ttk.Button(row, text=self.t("ffmpeg_option_install"), command=lambda: pick("install")).pack(side=tk.RIGHT)
        ttk.Button(row, text=self.t("ffmpeg_option_silent"), command=lambda: pick("silent")).pack(side=tk.RIGHT, padx=(0, 8))
        self.root.wait_window(top)
        return choice["value"]

    def _run_ffmpeg_setup(self, action, is_update):
        if action == "skip":
            return
        winget = shutil.which("winget")
        if not winget:
            messagebox.showerror(self.t("dlg_error"), self.t("msg_ffmpeg_no_winget"))
            return
        cmd = [winget]
        if is_update:
            cmd.extend(["upgrade", "--id", "Gyan.FFmpeg", "--accept-package-agreements", "--accept-source-agreements"])
        else:
            cmd.extend(["install", "--id", "Gyan.FFmpeg", "--accept-package-agreements", "--accept-source-agreements"])
        if action == "silent":
            cmd.append("--silent")

        def worker():
            self.root.after(0, lambda: self.lbl_status.config(text=self.t("msg_ffmpeg_running")))
            try:
                run_process(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
            finally:
                self.root.after(0, lambda: self.lbl_status.config(text=self.t("msg_ffmpeg_done")))

        threading.Thread(target=worker, daemon=True).start()

    def check_or_install_ffmpeg(self):
        installed, version, outdated = self._ffmpeg_status()
        if installed and not outdated:
            self.lbl_status.config(text=self.t("msg_ffmpeg_ok").format(version=version))
            message = self.t("msg_ffmpeg_ok").format(version=version)
            action = self._ask_ffmpeg_action(self.t("dlg_ffmpeg_action"), message)
            self._run_ffmpeg_setup(action, is_update=True)
            return

        if installed:
            message = self.t("msg_ffmpeg_outdated").format(version=version)
            action = self._ask_ffmpeg_action(self.t("dlg_ffmpeg_action"), message)
            self._run_ffmpeg_setup(action, is_update=True)
        else:
            message = self.t("msg_ffmpeg_missing")
            action = self._ask_ffmpeg_action(self.t("dlg_ffmpeg_action"), message)
            self._run_ffmpeg_setup(action, is_update=False)

    def _startup_ffmpeg_health_check(self):
        installed, version, outdated = self._ffmpeg_status()
        if installed and not outdated:
            self.lbl_status.config(text=self.t("msg_ffmpeg_ok").format(version=version))
        elif installed:
            self.lbl_status.config(text=self.t("msg_ffmpeg_outdated").format(version=version))
        else:
            self.lbl_status.config(text=self.t("msg_ffmpeg_missing"))

    def _refresh_mode_ui(self):
        guided_tabs = {"tab_basic", "tab_settings", "tab_spatial", "tab_dsp", "tab_mux", "tab_daemon"}
        if self.user_mode == "pro":
            active_tabs = set(self.tab_order)
            self.var_safe_mode.set(self.var_safe_mode.get())
            self.var_allow_cli.set(self.var_allow_cli.get())
            self.var_allow_ai.set(self.var_allow_ai.get())
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.config(text=self.t("mode_hint_pro"), foreground="#66BB6A")
            if hasattr(self, "btn_guided_wizard"):
                self.btn_guided_wizard.config(state=tk.DISABLED)
        else:
            active_tabs = guided_tabs
            # Guided mode prioritizes safety and lower cognitive load.
            self.var_safe_mode.set(True)
            self.var_allow_cli.set(False)
            self.var_allow_ai.set(False)
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.config(text=self.t("mode_hint_guided"), foreground="#FFCA28")
            if hasattr(self, "btn_guided_wizard"):
                self.btn_guided_wizard.config(state=tk.NORMAL)

        if hasattr(self, "nb"):
            for tab_id in self.nb.tabs():
                self.nb.forget(tab_id)
            for key in self.tab_order:
                frame = self.tab_frames.get(key)
                if frame is not None and key in active_tabs:
                    self.nb.add(frame, text=self.t(key))

        self.on_format_change()
        self._update_command_preview()

    def apply_smart_recommendation(self):
        self._capture_snapshot()
        if not self.tasks:
            messagebox.showwarning(self.t("dlg_warning"), self.t("msg_no_files"))
            return

        infos = []
        for tid in self.tasks:
            vals = self.tree.item(tid, "values")
            infos.append(str(vals[2]) if vals and len(vals) > 2 else "")

        audio_only_count = sum(1 for s in infos if "[V]" not in s and "[A]" in s)
        hdr_count = sum(1 for s in infos if ("bt2020" in s.lower() or "hdr" in s.lower()))
        total = max(1, len(infos))

        if audio_only_count / total >= 0.6:
            workflow = "Audio Mastering"
        elif hdr_count > 0:
            workflow = "Archive Quality"
            self.var_hdr2sdr.set(True)
        elif total >= 20:
            workflow = "Realtime Throughput"
        else:
            workflow = "Auto Balanced"

        self.var_workflow_mode.set(workflow)
        if hasattr(self, "var_workflow_mode_ui"):
            self.var_workflow_mode_ui.set(self._workflow_to_ui(workflow))
        self.apply_workflow_preset()
        self.lbl_status.config(text=self.t("msg_smart_applied").format(workflow=self._workflow_to_ui(workflow)))

    def apply_workflow_preset(self):
        self._capture_snapshot()
        mode = self.var_workflow_mode.get()
        preset = WORKFLOW_PRESETS.get(mode)
        if not preset:
            return

        codec_candidates = preset.get("video_codec_candidates", [])
        if codec_candidates:
            self.var_vcodec.set(self._pick_available_codec(codec_candidates))

        mappings = {
            "format": self.var_format,
            "performance_profile": self.var_perf_profile,
            "encoder_preset": self.var_preset,
            "crf": self.var_crf,
            "resolution": self.var_res,
            "fps": self.var_fps,
            "normalize": self.var_norm,
            "audio_2pass": self.var_audio_2pass,
            "video_restore": self.var_video_restore,
            "video_restore_level": self.var_video_restore_level,
            "audio_denoise": self.var_audio_denoise,
            "audio_denoise_level": self.var_audio_denoise_level,
            "audio_declip": self.var_audio_declip,
            "audio_interp": self.var_audio_interp,
            "audio_interp_rate": self.var_audio_interp_rate,
            "sample_rate": self.var_sample_rate,
            "channels": self.var_channels,
            "minterpolate": self.var_minterpolate,
        }

        for key, var in mappings.items():
            if key in preset:
                var.set(preset[key])

        self.on_vcodec_change()
        self.on_format_change()
        self._auto_tune_workers()
        self._update_command_preview()
        messagebox.showinfo(self.t("dlg_workflow"), self.t("msg_workflow_applied"))

    def apply_user_goal(self):
        self._capture_snapshot()
        goal = self.var_user_goal.get()
        if goal == self.t("goal_small_size"):
            self.var_crf.set(29)
            self.var_bitrate.set("128k")
            self.var_norm.set(False)
            self.var_preset.set("fast")
            hint = self.t("goal_hint_small_size")
        elif goal == self.t("goal_better_audio"):
            self.var_crf.set(21)
            self.var_bitrate.set("320k")
            self.var_norm.set(True)
            self.var_audio_2pass.set(True)
            self.var_preset.set("medium")
            hint = self.t("goal_hint_better_audio")
        else:
            self.var_crf.set(24)
            self.var_bitrate.set("256k")
            self.var_norm.set(True)
            self.var_audio_2pass.set(False)
            self.var_preset.set("medium")
            hint = self.t("goal_hint_balanced")

        self.lbl_goal_hint.config(text=hint, foreground="#66BB6A")
        self.on_format_change()
        self.on_vcodec_change()
        self.lbl_status.config(text=self.t("msg_goal_applied").format(goal=goal))

    def _evaluate_codec_recommendation(self, codec_display):
        codec = VCODEC_MAP.get(codec_display, "")
        cores = max(1, os.cpu_count() or 1)
        encoders = self.hw_caps.get("encoders", set())
        if codec == "copy":
            return self.t("hw_recommend")
        if codec and codec not in encoders:
            return self.t("hw_unavailable")
        if codec in HW_CODECS:
            if self.hw_caps.get("ok"):
                return self.t("hw_recommend")
            return self.t("hw_limit")
        if codec in {"libsvtav1", "libx265"} and cores < 8:
            return self.t("hw_not_recommend")
        if codec in {"libvpx-vp9"} and cores < 6:
            return self.t("hw_limit")
        return self.t("hw_recommend")

    def _refresh_hw_assessment(self):
        lines = []
        for display in self.available_vcodecs:
            level = self._evaluate_codec_recommendation(display)
            lines.append(f"{display}: {level}")
        self.hw_assessment_text = "\n".join(lines)
        if hasattr(self, "text_hw_assessment"):
            self.text_hw_assessment.config(state=tk.NORMAL)
            self.text_hw_assessment.delete("1.0", tk.END)
            self.text_hw_assessment.insert("1.0", self.hw_assessment_text)
            self.text_hw_assessment.config(state=tk.DISABLED)

    def _validate_ai_command_template(self, template):
        cmd = (template or "").strip()
        if not cmd:
            return False, "template empty"
        if "{input}" not in cmd or "{output}" not in cmd:
            return False, "missing {input}/{output} placeholder"
        try:
            rendered = cmd.format(input="in.mp4", output="out.mp4", scale="2", factor="2", models="")
            args = shlex.split(rendered, posix=(os.name != "nt"))
        except Exception as exc:
            return False, str(exc)
        if not args:
            return False, "empty command"
        exe = args[0]
        if exe.lower() in {"python", "python3"}:
            if not sys.executable:
                return False, "python not found"
            if len(args) > 1 and args[1].lower().endswith(".py") and not os.path.exists(args[1]):
                return False, f"script not found: {args[1]}"
            return True, ""
        if shutil.which(exe) or os.path.exists(exe):
            return True, ""
        return False, f"executable not found: {exe}"

    def validate_ai_preflight(self):
        if not self.var_ai_enable.get():
            return True
        checks = []
        if self.var_ai_interp.get():
            checks.append(self._validate_ai_command_template(self.var_ai_rife_cmd.get()))
        if self.var_ai_superres.get():
            checks.append(self._validate_ai_command_template(self.var_ai_esrgan_cmd.get()))
        for ok, reason in checks:
            if not ok:
                self.lbl_context_warn.config(
                    text=self.t("msg_ai_preflight_fail").format(reason=reason),
                    foreground="#E53935",
                )
                if self.var_ai_fail_soft.get():
                    self.var_ai_enable.set(False)
                    self.lbl_status.config(text=self.t("msg_ai_preflight_auto_off"))
                    return True
                return False
        return True

    def _build_command_preview(self):
        raw_format = self.var_format.get()
        fmt = raw_format.split("] ")[-1] if "]" in raw_format else raw_format
        is_video = ("視訊" in raw_format or "Video" in raw_format)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-i", "<input>"]
        if is_video:
            cmd.extend(["-c:v", VCODEC_MAP.get(self.var_vcodec.get(), "libx264")])
            cmd.extend(["-crf", str(self.var_crf.get()), "-preset", str(self.var_preset.get() or "medium")])
        else:
            cmd.append("-vn")

        if fmt in ("MP4", "MKV", "AAC", "M4A"):
            cmd.extend(["-c:a", "aac", "-b:a", str(self.var_bitrate.get() or "320k")])
        elif fmt == "FLAC":
            cmd.extend(["-c:a", "flac"])
        elif fmt == "MP3":
            cmd.extend(["-c:a", "libmp3lame", "-b:a", str(self.var_bitrate.get() or "320k")])
        else:
            cmd.extend(["-c:a", "copy"])

        if self.var_norm.get():
            cmd.extend(["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"])
        cmd.append("<output>")
        return " ".join(cmd)

    def _update_command_preview(self):
        if not hasattr(self, "text_cmd_preview"):
            return
        preview = self._build_command_preview()
        self.text_cmd_preview.config(state=tk.NORMAL)
        self.text_cmd_preview.delete("1.0", tk.END)
        self.text_cmd_preview.insert("1.0", preview)
        self.text_cmd_preview.config(state=tk.DISABLED)

    def _setup_tooltips(self):
        self._tooltips = [
            HoverTooltip(self.w_user_goal, lambda: self._build_term_tooltip("user_goal")),
            HoverTooltip(self.w_crf, lambda: self._build_term_tooltip("crf")),
            HoverTooltip(self.w_vcodec, lambda: self._build_term_tooltip("vcodec")),
            HoverTooltip(self.w_preset, lambda: self._build_term_tooltip("preset")),
            HoverTooltip(self.w_tune, lambda: self._build_term_tooltip("tune")),
            HoverTooltip(self.w_perf, lambda: self._build_term_tooltip("perf")),
            HoverTooltip(self.w_workflow, lambda: self._build_term_tooltip("workflow")),
            HoverTooltip(self.w_res, lambda: self._build_term_tooltip("resolution")),
            HoverTooltip(self.w_hdr, lambda: self._build_term_tooltip("hdr2sdr")),
            HoverTooltip(self.w_vrestore, lambda: self._build_term_tooltip("video_restore")),
            HoverTooltip(self.w_vrestore_level, lambda: self._build_term_tooltip("video_restore_level")),
            HoverTooltip(self.w_minter, lambda: self._build_term_tooltip("minterpolate")),
            HoverTooltip(self.w_comp, lambda: self._build_term_tooltip("compressor")),
            HoverTooltip(self.w_stereo, lambda: self._build_term_tooltip("stereo")),
            HoverTooltip(self.w_audio_denoise, lambda: self._build_term_tooltip("audio_denoise")),
            HoverTooltip(self.w_audio_denoise_level, lambda: self._build_term_tooltip("audio_denoise_level")),
            HoverTooltip(self.w_norm, lambda: self._build_term_tooltip("loudnorm")),
            HoverTooltip(self.w_audio_interp, lambda: self._build_term_tooltip("audio_interp")),
            HoverTooltip(self.w_audio_interp_rate, lambda: self._build_term_tooltip("audio_interp_rate")),
            HoverTooltip(self.w_ai_enable, lambda: self._build_term_tooltip("ai_enable")),
            HoverTooltip(self.w_ai_interp, lambda: self._build_term_tooltip("ai_interp")),
            HoverTooltip(self.w_ai_interp_factor, lambda: self._build_term_tooltip("ai_interp_factor")),
            HoverTooltip(self.w_ai_superres, lambda: self._build_term_tooltip("ai_superres")),
            HoverTooltip(self.w_ai_superres_scale, lambda: self._build_term_tooltip("ai_superres_scale")),
            HoverTooltip(self.w_ai_fail_soft, lambda: self._build_term_tooltip("fail_soft")),
            HoverTooltip(self.lbl_ai_rife_cmd, lambda: self._build_term_tooltip("ai_cmd")),
            HoverTooltip(self.w_safe_mode, lambda: self._build_term_tooltip("safe_mode")),
            HoverTooltip(self.w_allow_cli, lambda: self._build_term_tooltip("cli_gate")),
            HoverTooltip(self.w_allow_ai, lambda: self._build_term_tooltip("ai_gate")),
            HoverTooltip(self.w_language_mode, lambda: self._build_term_tooltip("language")),
        ]

    def _build_term_tooltip(self, key):
        zh = self.lang == "zh_tw"
        if key == "user_goal":
            count = len(self.tasks)
            if count == 0:
                return "目前佇列為空。建議先加入檔案，再套用目標。" if zh else "Queue is empty. Add files first, then apply a goal profile."
            audio_only = 0
            for tid in self.tasks:
                vals = self.tree.item(tid, "values")
                info = str(vals[2]) if vals and len(vals) > 2 else ""
                if "[A]" in info and "[V]" not in info:
                    audio_only += 1
            if zh:
                if audio_only / max(1, count) > 0.6:
                    return "建議：音質較好。\n開啟後會提高音訊位元率與標準化，體積可能上升。\n不開啟則維持一般平衡。"
                return "建議：平衡妥協。\n體積與音質都不會極端，適合多數批次轉檔。\n若只求小檔案，改用『檔案體積較小』。"
            if audio_only / max(1, count) > 0.6:
                return "Recommended: Better Audio Quality.\nIt raises audio bitrate/normalization and may increase file size."
            return "Recommended: Balanced Compromise.\nGood default for mixed media batches."
        if key == "crf":
            cur = int(self.var_crf.get())
            if zh:
                return f"CRF：控制畫質/體積，越低品質越高。\n目前：{cur}\n建議：一般 18-24；封存 16-20；串流 22-28。"
            return f"CRF controls quality-size tradeoff. Lower means better quality.\nCurrent: {cur}\nSuggested: 18-24 normal, 16-20 archive, 22-28 streaming."
        if key == "preset":
            if zh:
                return "Encoder Preset：速度與壓縮效率取捨。\n建議：GPU 即時 p2-p4；CPU 畫質保存 slow/slower。"
            return "Encoder preset trades speed for compression efficiency.\nSuggested: GPU realtime p2-p4; CPU quality archiving slow/slower."
        if key == "vcodec":
            if zh:
                return "影像編碼器：決定壓縮效率、硬體占用與相容性。\n建議：一般發佈 H.264；封存可 H.265/AV1。"
            return "Video codec defines compression efficiency, hardware load, and compatibility.\nSuggested: H.264 for distribution; H.265/AV1 for archive."
        if key == "tune":
            if zh:
                return "Encoder Tune：針對素材特性調整編碼策略。\n建議：真人素材 film；動畫素材 animation。"
            return "Encoder tune adapts compression behavior to content type.\nSuggested: film for live-action, animation for cartoons."
        if key == "perf":
            mode = self._perf_to_ui(self.var_perf_profile.get())
            if zh:
                return f"效能策略：{mode}\n高速批次建議『最高吞吐』；保存品質建議『最高品質』。"
            return f"Performance profile: {mode}\nUse throughput for speed, quality for archive fidelity."
        if key == "workflow":
            mode = self._workflow_to_ui(self.var_workflow_mode.get())
            if zh:
                return f"工作流策略：{mode}\n這是整組參數模板，會一次調整編碼器、濾鏡與音訊流程。"
            return f"Workflow strategy: {mode}\nIt applies a bundled profile across codec, filters, and audio chain."
        if key == "language":
            if zh:
                return "介面語言切換。\n變更後會即時刷新所有標籤與提示內容。"
            return "Switch app language.\nLabels and helper hints refresh immediately."
        if key == "resolution":
            if zh:
                return "解析度縮放：控制輸出尺寸與耗時。\n建議：來源已是 1080p 以下時避免放大。"
            return "Resolution scale controls output size and processing cost.\nAvoid upscaling low-quality sources unless necessary."
        if key == "hdr2sdr":
            if zh:
                return "HDR→SDR：將 HDR 內容映射到一般螢幕。\n建議：來源為 HDR 才開啟。"
            return "HDR-to-SDR maps HDR content to standard displays.\nEnable only for HDR sources."
        if key == "video_restore":
            if zh:
                return "影片修復：時空去噪。\n建議：一般素材用 Medium；老片或高雜訊才用 Strong。"
            return "Video restore applies spatial-temporal denoise.\nUse Medium by default; Strong for severely noisy footage."
        if key == "video_restore_level":
            if zh:
                return "影片修復強度只在『影片修復』勾選後生效。\n未勾選時此選項會鎖定。"
            return "Video restore strength applies only when video restore is enabled."
        if key == "minterpolate":
            if zh:
                return "Minterpolate：光流補幀。\n建議：輸出到 60fps 即可，多數素材不建議超過 60fps。"
            return "Minterpolate is optical-flow frame interpolation.\nRecommended target is 60fps for most sources."
        if key == "compressor":
            if zh:
                return "動態壓縮器：壓低大音量、抬升小音量。\n建議：語音內容開啟；音樂母帶謹慎使用。"
            return "Dynamic compressor reduces peaks and raises low-level parts.\nGood for speech; use carefully for music mastering."
        if key == "stereo":
            if zh:
                return "立體聲拓寬：增加聲像寬度。\n建議：輕度使用，過強可能相位問題。"
            return "Stereo widening broadens image width.\nUse mildly to avoid phase artifacts."
        if key == "audio_denoise":
            if zh:
                return "音訊去噪（afftdn）：降低背景雜訊。\n建議：先用中等強度，避免過度抹除語音細節。"
            return "Audio denoise (afftdn) suppresses background noise.\nStart with medium strength to avoid speech artifacts."
        if key == "audio_denoise_level":
            if zh:
                return "音訊去噪強度僅在『音訊去噪』勾選時可調整。"
            return "Denoise strength is editable only when audio denoise is enabled."
        if key == "audio_interp":
            if zh:
                return "音訊補樣插值：提升取樣率並改善高頻平滑度。\n建議：輸出 96kHz 作為平衡點。"
            return "Audio interpolation upsamples and smooths high-frequency reconstruction.\n96kHz is a practical default."
        if key == "audio_interp_rate":
            if zh:
                return "補樣目標取樣率僅在『音訊補樣插值』勾選時啟用。"
            return "Interpolation target rate is enabled only when audio interpolation is checked."
        if key == "loudnorm":
            if zh:
                return "EBU R128 Loudnorm：統一響度。\n建議：發佈內容開啟；高精度可再開 2-pass。"
            return "EBU R128 loudnorm normalizes perceived loudness.\nEnable for publishing; add 2-pass for precision."
        if key == "ai_enable":
            if zh:
                return "外部 AI 管線：在 FFmpeg 前先跑插幀/超解析。\n建議：先測小片段再批次。"
            return "External AI pipeline runs interpolation/super-resolution before FFmpeg.\nTest short clips before large batches."
        if key == "ai_interp":
            if zh:
                return "AI 插幀（RIFE）：提升動態流暢度。\n建議：倍率 2x，素材品質差時先去噪再插幀。"
            return "AI interpolation (RIFE) improves motion smoothness.\nRecommended factor is 2x; denoise first on noisy footage."
        if key == "ai_interp_factor":
            if zh:
                return "插幀倍率僅在『啟用外部 AI 管線 + AI 插幀』同時勾選時可調。"
            return "Interpolation factor is active only when AI pipeline and AI interpolation are enabled."
        if key == "ai_superres":
            if zh:
                return "AI 超解析（Real-ESRGAN）：放大並補細節。\n建議：2x 作為主力，4x 僅在高品質來源使用。"
            return "AI super-resolution (Real-ESRGAN) upscales and restores details.\nUse 2x as default; 4x for high-quality sources only."
        if key == "ai_superres_scale":
            if zh:
                return "超解析倍率僅在『啟用外部 AI 管線 + AI 超解析』同時勾選時可調。"
            return "Super-resolution scale is active only when AI pipeline and super-resolution are enabled."
        if key == "safe_mode":
            if zh:
                return "安全模式：套用全域上限限制，避免過度參數造成失敗。\n建議：長期開啟。"
            return "Safe mode enforces global limits to prevent unstable configurations.\nRecommended to keep enabled."
        if key == "cli_gate":
            if zh:
                return "CLI Gate：是否允許原始 CLI 參數穿透。\n關閉可大幅降低誤用風險。"
            return "CLI gate controls raw argument passthrough.\nDisable to reduce misconfiguration risk."
        if key == "ai_gate":
            if zh:
                return "AI Gate：全域允許/禁止外部 AI 管線。\n關閉可保證純 FFmpeg 路徑。"
            return "AI gate globally enables/disables external AI pipeline.\nDisable for pure FFmpeg workflows."
        if key == "fail_soft":
            if zh:
                return "失敗軟降級：AI 階段失敗時回退原始輸入繼續轉檔。\n批次流程建議開啟。"
            return "Fail-soft falls back to original input when AI stage fails.\nRecommended ON for large unattended batches."
        if key == "ai_cmd":
            if zh:
                return "指令模板可用變數：{input} {output} {factor} {scale} {models}\n請確保模型與推論腳本可執行。"
            return "Command templates support: {input} {output} {factor} {scale} {models}\nEnsure model files and inference scripts are callable."
        return ""

    # ------------------------------------------------------------------
    # Theme
    # ------------------------------------------------------------------
    def _resolve_system_theme(self):
        if os.name != "nt":
            return "light"
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) == 1 else "dark"
        except Exception:
            return "light"

    def apply_pro_theme(self):
        resolved = self._resolve_system_theme() if self.theme_mode == "system" else self.theme_mode
        style   = ttk.Style()
        style.theme_use("clam")
        if resolved == "light":
            BG, FG, AC = "#F4F6F8", "#101010", "#0B63CE"
            panel = "#FFFFFF"
            input_bg = "#FFFFFF"
            tree_bg = "#FFFFFF"
            menu_bg = "#F5F5F5"
        else:
            BG, FG, AC = "#2E2E2E", "#FFFFFF", "#007ACC"
            panel = "#3E3E42"
            input_bg = "#3E3E42"
            tree_bg = "#1E1E1E"
            menu_bg = "#E8E8E8"

        self.root.configure(bg=BG)
        style.configure("TFrame",           background=BG)
        style.configure("TLabelframe",      background=BG, foreground=AC, font=("Segoe UI", 10, "bold"))
        style.configure("TLabelframe.Label",background=BG, foreground=AC)
        style.configure("TLabel",           background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("TButton",          background=panel, foreground=FG, borderwidth=1, font=("Segoe UI", 9))
        style.map("TButton",       background=[("active", AC)])
        style.configure("TCheckbutton",     background=BG, foreground=FG)
        style.map("TCheckbutton",  background=[("active", BG)])
        style.configure("TCombobox",        fieldbackground=input_bg, foreground="#000000", background=input_bg)
        style.configure("Treeview",         background=tree_bg, foreground=FG,
                        fieldbackground=tree_bg, borderwidth=0, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", background=panel, foreground=FG, font=("Segoe UI", 9, "bold"))
        style.map("Treeview",      background=[("selected", AC)])

        # User requested stronger contrast for menu text.
        self.root.option_add("*Menu.background", menu_bg)
        self.root.option_add("*Menu.foreground", "#000000")
        self.root.option_add("*Menu.activeForeground", "#000000")
        self.root.option_add("*Menu.activeBackground", "#CFE5FF")

    def on_theme_change(self, *_):
        ui_val = self.var_theme_mode.get()
        self.theme_mode = self._theme_ui_to_value(ui_val)
        self.apply_pro_theme()

    def _theme_ui_to_value(self, ui_text):
        mapping = {
            self.t("theme_system"): "system",
            self.t("theme_dark"): "dark",
            self.t("theme_light"): "light",
            "system": "system",
            "dark": "dark",
            "light": "light",
        }
        return mapping.get(ui_text, "system")

    def _theme_value_to_ui(self, value):
        mapping = {
            "system": self.t("theme_system"),
            "dark": self.t("theme_dark"),
            "light": self.t("theme_light"),
        }
        return mapping.get(value, self.t("theme_system"))

    # ------------------------------------------------------------------
    # Environment check
    # ------------------------------------------------------------------
    def check_environment(self):
        return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

    # ------------------------------------------------------------------
    # Language
    # ------------------------------------------------------------------
    def switch_language(self, lang_code):
        self.lang = lang_code
        if hasattr(self, "var_language_mode"):
            self.var_language_mode.set(self._lang_to_ui(lang_code))
        self.create_menu()
        self.update_ui_texts()

    def update_ui_texts(self):
        self.root.title(self.t("app_title"))
        self.tree.heading("id",       text=self.t("tree_id"))
        self.tree.heading("filename", text=self.t("tree_file"))
        self.tree.heading("info",     text=self.t("tree_probe"))
        self.tree.heading("status",   text=self.t("tree_status"))
        self.tree.heading("progress", text=self.t("tree_prog"))

        self.lbl_mode_title.config(text=self.t("lbl_mode_title"))
        self.rb_mode_guided.config(text=self.t("mode_guided"))
        self.rb_mode_pro.config(text=self.t("mode_pro"))
        self.btn_smart_recommend.config(text=self.t("btn_smart_recommend"))
        self.btn_guided_wizard.config(text=self.t("btn_guided_wizard"))
        self.btn_rollback.config(text=self.t("btn_rollback"))

        self.btn_add.config(text=self.t("btn_add_files"))
        self.btn_rem.config(text=self.t("btn_remove"))
        self.btn_clr.config(text=self.t("btn_clear"))
        if not self.is_running:
            self.btn_start.config(text=self.t("btn_start"))
        if not self.is_watching:
            self.btn_watch.config(text=self.t("btn_daemon_start"))

        for key in self.tab_order:
            frame = self.tab_frames.get(key)
            if frame is not None:
                try:
                    self.nb.tab(frame, text=self.t(key))
                except tk.TclError:
                    pass

        self.lbl_format.config(text=self.t("lbl_container"))
        self.lbl_user_goal.config(text=self.t("lbl_user_goal"))
        goal_values = [self.t("goal_balanced"), self.t("goal_small_size"), self.t("goal_better_audio")]
        self.w_user_goal.config(values=goal_values)
        if self.var_user_goal.get() not in goal_values:
            self.var_user_goal.set(self.t("goal_balanced"))
        self.btn_apply_goal.config(text=self.t("btn_apply_goal"))
        self.lbl_vcodec.config(text=self.t("lbl_vcodec"))
        self.lbl_preset.config(text=self.t("lbl_preset"))
        self.lbl_tune.config(text=self.t("lbl_tune"))
        self.lbl_perf.config(text=self.t("lbl_perf"))
        perf_values = [
            self.t("perf_balanced"),
            self.t("perf_throughput"),
            self.t("perf_quality"),
        ]
        self.w_perf.config(values=perf_values)
        self.var_perf_profile_ui.set(self._perf_to_ui(self.var_perf_profile.get()))
        self.lbl_workflow.config(text=self.t("lbl_workflow"))
        wf_values = [
            self.t("workflow_auto_balanced"),
            self.t("workflow_archive_quality"),
            self.t("workflow_repair_enhance"),
            self.t("workflow_realtime"),
            self.t("workflow_audio_mastering"),
        ]
        self.w_workflow.config(values=wf_values)
        self.var_workflow_mode_ui.set(self._workflow_to_ui(self.var_workflow_mode.get()))
        self.btn_workflow_apply.config(text=self.t("btn_workflow_apply"))
        self.lf_crf.config(text=self.t("lbl_crf"))
        self.lbl_abitrate.config(text=self.t("lbl_abitrate"))
        self.lbl_res.config(text=self.t("lbl_res"))
        active_presets = getattr(self, "_active_preset_options", CPU_PRESETS)
        self.w_preset.config(values=[self._preset_to_ui(v) for v in active_presets])
        self.var_preset_ui.set(self._preset_to_ui(self.var_preset.get()))
        self.w_deint.config(text=self.t("lbl_deinterlace"))
        self.w_tune.config(values=[self._tune_to_ui(v) for v in ENCODE_TUNES])
        self.var_tune_ui.set(self._tune_to_ui(self.var_tune.get()))
        self.w_hdr.config(text=self.t("lbl_hdr2sdr"))
        self.w_vrestore.config(text=self.t("lbl_vrestore"))
        self.w_vrestore_level.config(values=[self._level_to_ui(v) for v in ["1 - Light", "2 - Medium", "3 - Strong"]])
        self.var_video_restore_level_ui.set(self._level_to_ui(self.var_video_restore_level.get()))
        self.lbl_vrestore_level.config(text=self.t("lbl_vrestore_level"))
        self.lf_unsharp.config(text=self.t("lbl_unsharp"))
        self.w_audio_denoise_level.config(values=[self._level_to_ui(v) for v in ["1 - Light", "2 - Medium", "3 - Strong"]])
        self.var_audio_denoise_level_ui.set(self._level_to_ui(self.var_audio_denoise_level.get()))
        self.lbl_fps.config(text=self.t("lbl_fps"))
        self.w_minter.config(text=self.t("lbl_minterpolate"))
        self.w_comp.config(text=self.t("lbl_compressor"))
        self.w_stereo.config(text=self.t("lbl_stereo"))
        self.w_norm.config(text=self.t("lbl_norm"))
        self.w_2pass.config(text=self.t("lbl_2pass"))
        self.w_audio_denoise.config(text=self.t("lbl_audio_denoise"))
        self.lbl_audio_denoise_level.config(text=self.t("lbl_audio_denoise_level"))
        self.w_audio_declip.config(text=self.t("lbl_audio_declip"))
        self.w_audio_interp.config(text=self.t("lbl_audio_interp"))
        self.lbl_audio_interp_rate.config(text=self.t("lbl_audio_interp_rate"))
        self.lbl_bass.config(text=self.t("lbl_bass"))
        self.lbl_treble.config(text=self.t("lbl_treble"))
        self.lbl_sample_rate.config(text=self.t("lbl_sample_rate"))
        self.lbl_channels.config(text=self.t("lbl_channels"))
        self.lbl_vtrack.config(text=self.t("lbl_vtrack"))
        self.lbl_atrack.config(text=self.t("lbl_atrack"))
        self.lbl_hsub.config(text=self.t("lbl_hardsub"))
        self.w_fast.config(text=self.t("lbl_faststart"))
        self.w_meta.config(text=self.t("lbl_meta"))
        self.lbl_outdir.config(text=self.t("lbl_outdir"))
        self.lbl_wdir.config(text=self.t("lbl_watch_dir"))
        self.btn_watch_browse.config(text=self.t("btn_browse"))
        self.lbl_threads.config(text=self.t("lbl_threads"))
        self.frame_sys.config(text=self.t("lbl_parallel_workers_title"))
        self.lbl_w_disp.config(text=f"{self.var_workers.get()} {self.t('lbl_workers_unit')}")
        self.lbl_prei.config(text=self.t("lbl_pre_input"))
        self.lbl_posti.config(text=self.t("lbl_post_input"))
        self.lbl_warncli.config(text=self.t("lbl_warning_cli"))
        self.w_ai_enable.config(text=self.t("lbl_ai_enable"))
        self.w_ai_interp.config(text=self.t("lbl_ai_interp"))
        self.lbl_ai_interp_factor.config(text=self.t("lbl_ai_interp_factor"))
        self.w_ai_superres.config(text=self.t("lbl_ai_superres"))
        self.lbl_ai_superres_scale.config(text=self.t("lbl_ai_superres_scale"))
        self.lbl_ai_rife_cmd.config(text=self.t("lbl_ai_rife_cmd"))
        self.lbl_ai_esrgan_cmd.config(text=self.t("lbl_ai_esrgan_cmd"))
        self.lbl_ai_workdir.config(text=self.t("lbl_ai_workdir"))
        self.w_ai_keep_temp.config(text=self.t("lbl_ai_keep_temp"))
        self.w_ai_fail_soft.config(text=self.t("lbl_ai_fail_soft"))
        self.lbl_settings_title.config(text=self.t("lbl_settings_title"))
        self.lbl_language_mode.config(text=self.t("lbl_language_mode"))
        self.w_language_mode.config(values=[self.t("menu_lang_zh"), self.t("menu_lang_en")])
        self.var_language_mode.set(self._lang_to_ui(self.lang))
        self.lbl_theme_mode.config(text=self.t("lbl_theme_mode"))
        self.w_theme_mode.config(values=[self.t("theme_system"), self.t("theme_dark"), self.t("theme_light")])
        self.var_theme_mode.set(self._theme_value_to_ui(self.theme_mode))
        self.w_safe_mode.config(text=self.t("lbl_safe_mode"))
        self.lbl_limit_workers.config(text=self.t("lbl_limit_workers"))
        self.lbl_limit_threads.config(text=self.t("lbl_limit_threads"))
        self.lbl_limit_res.config(text=self.t("lbl_limit_res"))
        self.lbl_limit_bitrate.config(text=self.t("lbl_limit_bitrate"))
        self.w_allow_cli.config(text=self.t("lbl_allow_cli"))
        self.w_allow_ai.config(text=self.t("lbl_allow_ai"))
        self.btn_apply_settings.config(text=self.t("btn_apply_settings"))
        self.btn_ffmpeg_check.config(text=self.t("btn_ffmpeg_check"))
        self.lbl_hw_assessment.config(text=self.t("lbl_hw_assessment"))
        self.btn_hw_refresh.config(text=self.t("btn_hw_refresh"))
        self.lbl_status.config(text=self.t("lbl_status_bar"))
        self.lbl_cmd_preview.config(text=self.t("lbl_cmd_preview"))
        self.lbl_llm1.config(text=self.t("llm_step1"))
        self.lbl_llm1d.config(text=self.t("llm_step1_desc"))
        self.btn_llm_gen.config(text=self.t("btn_llm_gen"))
        self.lbl_llm2.config(text=self.t("llm_step2"))
        self.lbl_llm2d.config(text=self.t("llm_step2_desc"))
        self.btn_llm_apply.config(text=self.t("btn_llm_apply"))

        if self.user_mode == "pro":
            self.lbl_mode_hint.config(text=self.t("mode_hint_pro"), foreground="#66BB6A")
        else:
            self.lbl_mode_hint.config(text=self.t("mode_hint_guided"), foreground="#FFCA28")

        self.on_vcodec_change()
        self.on_format_change()
        self._refresh_mode_ui()
        self._update_command_preview()
        self._refresh_hw_assessment()
        self._update_queue_summary()

    # ------------------------------------------------------------------
    # Menu
    # ------------------------------------------------------------------
    def create_menu(self):
        menubar  = tk.Menu(self.root)
        filemenu = tk.Menu(menubar, tearoff=0)
        filemenu.add_command(label=self.t("menu_load_preset"), command=self.load_preset)
        filemenu.add_command(label=self.t("menu_save_preset"), command=self.save_preset)
        filemenu.add_separator()
        filemenu.add_command(label=self.t("menu_exit"), command=self.root.quit)

        langmenu = tk.Menu(menubar, tearoff=0)
        langmenu.add_command(label=self.t("menu_lang_zh"), command=lambda: self.switch_language("zh_tw"))
        langmenu.add_command(label=self.t("menu_lang_en"),  command=lambda: self.switch_language("en"))

        menubar.add_cascade(label=self.t("menu_file_combo"), menu=filemenu)
        menubar.add_cascade(label=self.t("menu_lang_combo"), menu=langmenu)
        self.root.config(menu=menubar)

    # ------------------------------------------------------------------
    # Widget layout
    # ------------------------------------------------------------------
    def create_widgets(self):
        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        left  = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left,  weight=5)
        paned.add(right, weight=3)
        self.setup_left_panel(left)
        self.setup_right_panel(right)

    def _bind_shortcuts(self):
        self.root.bind_all("<Control-o>", lambda _e: self.add_files())
        self.root.bind_all("<Delete>", self._shortcut_remove_selected)
        self.root.bind_all("<Control-l>", lambda _e: self.clear_files())
        self.root.bind_all("<Control-Return>", lambda _e: self.start_processing())
        self.root.bind_all("<Escape>", lambda _e: self.stop_processing())

    def _shortcut_remove_selected(self, _event=None):
        focus_widget = self.root.focus_get()
        if focus_widget is self.tree or str(focus_widget).startswith(str(self.tree)):
            self.remove_selected()

    def _queue_summary_text(self):
        pending = sum(1 for d in self.tasks.values() if d.get("status") in IDLE_STATES)
        running = sum(1 for d in self.tasks.values() if d.get("status") == State.PROCESSING)
        done = sum(1 for d in self.tasks.values() if d.get("status") == State.DONE)
        failed = sum(1 for d in self.tasks.values() if d.get("status") == State.ERROR)
        if self.lang == "zh_tw":
            return f"佇列：待處理 {pending} / 執行中 {running} / 完成 {done} / 失敗 {failed}"
        return f"Queue: pending {pending} / running {running} / done {done} / failed {failed}"

    def _update_queue_summary(self):
        if hasattr(self, "lbl_queue_summary"):
            self.lbl_queue_summary.config(text=self._queue_summary_text())

    def _ux_text(self, key):
        zh = self.lang == "zh_tw"
        table = {
            "busy_remove": "轉檔進行中，暫時不能移除項目。" if zh else "Cannot remove items while processing is running.",
            "busy_clear": "轉檔進行中，暫時不能清空佇列。" if zh else "Cannot clear queue while processing is running.",
            "no_selection": "請先選擇要移除的項目。" if zh else "Select items to remove first.",
            "confirm_clear": "確定要清空整個佇列嗎？" if zh else "Clear the whole queue?",
            "confirm_stop": "確定要停止所有進行中的工作嗎？" if zh else "Stop all running jobs now?",
            "core_on": "Core 已啟用" if zh else "Core enabled",
            "core_off": "Core 關閉" if zh else "Core off",
            "core_fallback": "Core fallback" if zh else "Core fallback",
            "core_job_none": "目前 job_id: -" if zh else "Current job_id: -",
            "core_job_prefix": "目前 job_id" if zh else "Current job_id",
        }
        return table[key]

    def _resolve_core_badge_state(self):
        if self.using_core and self.core_bridge and self.core_bridge.is_core_available:
            return self._ux_text("core_on"), "#2E7D32", "#FFFFFF"
        if self.core_requested:
            return self._ux_text("core_fallback"), "#EF6C00", "#FFFFFF"
        return self._ux_text("core_off"), "#616161", "#FFFFFF"

    def _get_current_core_job_id(self):
        for task in self.tasks.values():
            if task.get("status") != State.PROCESSING:
                continue
            engine = task.get("engine")
            if engine is None:
                continue
            core_job_id = getattr(engine, "core_job_id", None)
            if core_job_id:
                return core_job_id
        return None

    def _refresh_core_status_ui(self):
        if not hasattr(self, "lbl_core_badge") or not hasattr(self, "lbl_core_job_id"):
            return
        text, bg, fg = self._resolve_core_badge_state()
        self.lbl_core_badge.config(text=text, bg=bg, fg=fg)
        current_job_id = self._get_current_core_job_id()
        if current_job_id:
            self.lbl_core_job_id.config(text=f"{self._ux_text('core_job_prefix')}: {current_job_id}")
        else:
            self.lbl_core_job_id.config(text=self._ux_text("core_job_none"))

    # ---- Left panel: queue tree + speed graph ----
    def setup_left_panel(self, parent):
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill=tk.X, pady=(0, 8))
        self.btn_add = ttk.Button(toolbar, command=self.add_files)
        self.btn_add.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_rem = ttk.Button(toolbar, command=self.remove_selected)
        self.btn_rem.pack(side=tk.LEFT, padx=4)
        self.btn_clr = ttk.Button(toolbar, command=self.clear_files)
        self.btn_clr.pack(side=tk.LEFT, padx=4)
        self.lbl_queue_summary = ttk.Label(toolbar, text="", anchor=tk.E)
        self.lbl_queue_summary.pack(side=tk.RIGHT)

        cols = ("id", "filename", "info", "status", "progress")
        self.tree = ttk.Treeview(parent, columns=cols, show="headings", selectmode="extended")
        self.tree.column("id",       width=40,  anchor=tk.CENTER)
        self.tree.column("filename", width=220, anchor=tk.W)
        self.tree.column("info",     width=340, anchor=tk.W)
        self.tree.column("status",   width=150, anchor=tk.CENTER)
        self.tree.column("progress", width=90,  anchor=tk.CENTER)
        sb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        viz = ttk.Labelframe(parent, text=self.t("lbl_speed_graph"), padding=5)
        viz.pack(fill=tk.X, pady=(10, 0))
        self.viz_canvas = tk.Canvas(viz, height=80, bg="#1E1E1E", highlightthickness=0)
        self.viz_canvas.pack(fill=tk.BOTH, expand=True)
        self.draw_graph()

    # ---- Right panel: notebook + controls ----
    def setup_right_panel(self, parent):
        self.lbl_context_warn = ttk.Label(
            parent, text="", foreground="#FFCA28", font=("Segoe UI", 9, "bold")
        )
        self.lbl_context_warn.pack(fill=tk.X, pady=(0, 4))

        mode_bar = ttk.Frame(parent)
        mode_bar.pack(fill=tk.X, pady=(0, 6))
        self.lbl_mode_title = ttk.Label(mode_bar, text="")
        self.lbl_mode_title.pack(side=tk.LEFT)
        self.var_user_mode = tk.StringVar(value=self.user_mode)
        self.rb_mode_guided = ttk.Radiobutton(mode_bar, text="", variable=self.var_user_mode, value="guided")
        self.rb_mode_guided.pack(side=tk.LEFT, padx=(8, 4))
        self.rb_mode_pro = ttk.Radiobutton(mode_bar, text="", variable=self.var_user_mode, value="pro")
        self.rb_mode_pro.pack(side=tk.LEFT, padx=4)
        self.btn_smart_recommend = ttk.Button(mode_bar, text="", command=self.apply_smart_recommendation)
        self.btn_smart_recommend.pack(side=tk.RIGHT)
        self.btn_guided_wizard = ttk.Button(mode_bar, text="", command=self.run_guided_wizard)
        self.btn_guided_wizard.pack(side=tk.RIGHT, padx=(0, 6))
        self.btn_rollback = ttk.Button(mode_bar, text="", command=self.rollback_last_change)
        self.btn_rollback.pack(side=tk.RIGHT, padx=(0, 6))
        self.var_user_mode.trace_add("write", self._on_mode_change)

        self.lbl_mode_hint = ttk.Label(parent, text="", wraplength=420, foreground="#FFCA28")
        self.lbl_mode_hint.pack(fill=tk.X, pady=(0, 6))

        self.nb = ttk.Notebook(parent)
        self.nb.pack(fill=tk.BOTH, expand=True)

        self._build_tab_export(self.nb)
        self._build_tab_spatial(self.nb)
        self._build_tab_dsp(self.nb)
        self._build_tab_mux(self.nb)
        self._build_tab_daemon(self.nb)
        self._build_tab_settings(self.nb)
        self._build_tab_hardcore(self.nb)
        self._build_tab_llm(self.nb)

        # ---- Worker count ----
        self.frame_sys = ttk.Labelframe(parent, text="", padding=8)
        self.frame_sys.pack(fill=tk.X, pady=8)
        self.lbl_threads = ttk.Label(self.frame_sys, text="")
        self.lbl_threads.pack(anchor=tk.W)
        self.var_workers = tk.IntVar(value=min(4, os.cpu_count() or 2))
        ttk.Scale(
            self.frame_sys, from_=1, to=os.cpu_count() or 8,
            orient=tk.HORIZONTAL, variable=self.var_workers,
            command=lambda v: self.lbl_w_disp.config(text=f"{int(float(v))} {self.t('lbl_workers_unit')}")
        ).pack(fill=tk.X, pady=(4, 0))
        self.lbl_w_disp = ttk.Label(self.frame_sys, text="")
        self.lbl_w_disp.pack(anchor=tk.E)

        # ---- Start / Stop buttons ----
        btn_row = ttk.Frame(parent)
        btn_row.pack(fill=tk.X, pady=(0, 4))
        self.btn_start = tk.Button(
            btn_row, font=("Segoe UI", 11, "bold"),
            bg="#007ACC", fg="white", height=2, command=self.start_processing
        )
        self.btn_start.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.btn_stop_ui = tk.Button(
            btn_row, font=("Segoe UI", 11, "bold"),
            bg="#E53935", fg="white", height=2, command=self.stop_processing,
            state=tk.DISABLED
        )
        self.btn_stop_ui.pack(side=tk.LEFT, fill=tk.X, expand=True)

        core_row = ttk.Frame(parent)
        core_row.pack(fill=tk.X, pady=(4, 0))
        self.lbl_core_badge = tk.Label(
            core_row,
            text="",
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=3,
            bd=0,
            relief=tk.FLAT,
        )
        self.lbl_core_badge.pack(side=tk.LEFT)
        self.lbl_core_job_id = ttk.Label(core_row, text="", anchor=tk.W)
        self.lbl_core_job_id.pack(side=tk.LEFT, padx=(8, 0), fill=tk.X, expand=True)

        self.lbl_status = ttk.Label(parent, text="", anchor=tk.W)
        self.lbl_status.pack(fill=tk.X, pady=(4, 0))
        self._refresh_core_status_ui()

        # Trace format changes
        self.var_format.trace_add("write", self.on_format_change)
        self.var_vcodec.trace_add("write", self.on_vcodec_change)
        self.var_perf_profile.trace_add("write", self._auto_tune_workers)
        for v in (
            self.var_video_restore,
            self.var_audio_denoise,
            self.var_audio_interp,
            self.var_ai_enable,
            self.var_ai_interp,
            self.var_ai_superres,
        ):
            v.trace_add("write", self._refresh_dependent_control_states)
        self._refresh_dependent_control_states()

    # ------------------------------------------------------------------
    # Codec/Format context awareness
    # ------------------------------------------------------------------
    def on_format_change(self, *_):
        fmt            = self.var_format.get()
        is_audio_only  = ("音訊" in fmt or "Audio" in fmt)
        vs             = "readonly" if not is_audio_only else tk.DISABLED
        ns             = tk.NORMAL  if not is_audio_only else tk.DISABLED

        for w in (self.w_vcodec, self.w_res, self.w_fps, self.w_vtrack):
            w.config(state=vs)
        for w in (self.w_crf, self.w_deint, self.w_hdr, self.w_unsharp,
                  self.w_minter, self.w_hardsub, self.w_vrestore):
            w.config(state=ns)
        self.w_vrestore_level.config(state=vs)
        self.w_ai_interp.config(state=ns)
        self.w_ai_superres.config(state=ns)

        self.lbl_context_warn.config(
            text=self.t("lbl_context_audio") if is_audio_only else ""
        )
        self._refresh_dependent_control_states()
        self._update_command_preview()

    def on_vcodec_change(self, *_):
        if self.var_vcodec.get() not in self.available_vcodecs:
            self.var_vcodec.set("H.264 / x264 (CPU)")
            return
        codec = VCODEC_MAP.get(self.var_vcodec.get(), "libx264")
        if codec in NVENC_CODECS:
            presets = NVENC_PRESETS
        elif codec in QSV_CODECS:
            presets = QSV_PRESETS
        elif codec == "libvpx-vp9":
            presets = VP9_PRESETS
        elif codec == "libsvtav1":
            presets = SVT_PRESETS
        else:
            presets = CPU_PRESETS
        self._active_preset_options = presets
        ui_values = [self._preset_to_ui(v) for v in presets]
        self.w_preset.config(values=ui_values)
        default = "p4 (balanced)" if codec in NVENC_CODECS else \
                  "8 (balanced)"  if codec == "libsvtav1" else \
                  "4 (default)"   if codec == "libvpx-vp9" else "medium"
        if self.var_preset.get() not in presets:
            self.var_preset.set(default)
        self.var_preset_ui.set(self._preset_to_ui(self.var_preset.get()))

        # Tune only relevant for libx264/libx265
        tune_state = "readonly" if codec in {"libx264", "libx265"} else tk.DISABLED
        self.w_tune.config(state=tune_state)
        self.var_tune_ui.set(self._tune_to_ui(self.var_tune.get()))
        self._auto_tune_workers()
        self._refresh_dependent_control_states()
        self._update_command_preview()

    # ------------------------------------------------------------------
    # Tab builders
    # ------------------------------------------------------------------
    def _build_tab_export(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_basic", frame)

        self.lbl_format = ttk.Label(frame, text="")
        self.lbl_format.pack(anchor=tk.W)

        self.lbl_user_goal = ttk.Label(frame, text="")
        self.lbl_user_goal.pack(anchor=tk.W)
        self.var_user_goal = tk.StringVar(value=self.t("goal_balanced"))
        self.w_user_goal = ttk.Combobox(
            frame,
            textvariable=self.var_user_goal,
            state="readonly",
            values=[self.t("goal_balanced"), self.t("goal_small_size"), self.t("goal_better_audio")],
        )
        self.w_user_goal.pack(fill=tk.X, pady=(0, 4))
        self.btn_apply_goal = ttk.Button(frame, text="", command=self.apply_user_goal)
        self.btn_apply_goal.pack(fill=tk.X, pady=(0, 4))
        self.lbl_goal_hint = ttk.Label(frame, text="", wraplength=420, foreground="#66BB6A")
        self.lbl_goal_hint.pack(anchor=tk.W, pady=(0, 8))

        self.var_format = tk.StringVar(value="[視訊] MP4")
        ttk.Combobox(
            frame, textvariable=self.var_format, state="readonly",
            values=["[視訊] MP4", "[視訊] MKV", "[視訊] WEBM",
                    "[無損音訊] FLAC", "[無損音訊] WAV", "[無損音訊] ALAC",
                    "[失真音訊] MP3", "[失真音訊] AAC", "[失真音訊] OGG"]
        ).pack(fill=tk.X, pady=(0, 8))

        self.lbl_vcodec = ttk.Label(frame, text="")
        self.lbl_vcodec.pack(anchor=tk.W)
        self.var_vcodec = tk.StringVar(value="H.264 / x264 (CPU)")
        self.w_vcodec = ttk.Combobox(
            frame, textvariable=self.var_vcodec, state="readonly",
            values=self.available_vcodecs
        )
        self.w_vcodec.pack(fill=tk.X, pady=(0, 8))

        self.lbl_preset = ttk.Label(frame, text="")
        self.lbl_preset.pack(anchor=tk.W)
        self.var_preset = tk.StringVar(value="medium")
        self.var_preset_ui = tk.StringVar(value=self._preset_to_ui("medium"))
        self.w_preset = ttk.Combobox(
            frame, textvariable=self.var_preset_ui, state="readonly",
            values=[self._preset_to_ui(v) for v in CPU_PRESETS]
        )
        self.w_preset.pack(fill=tk.X, pady=(0, 8))
        self.w_preset.bind("<<ComboboxSelected>>", self._on_preset_ui_change)

        self.lbl_tune = ttk.Label(frame, text="")
        self.lbl_tune.pack(anchor=tk.W)
        self.var_tune = tk.StringVar(value="none")
        self.var_tune_ui = tk.StringVar(value=self._tune_to_ui("none"))
        self.w_tune = ttk.Combobox(
            frame, textvariable=self.var_tune_ui, state="readonly",
            values=[self._tune_to_ui(v) for v in ENCODE_TUNES]
        )
        self.w_tune.pack(fill=tk.X, pady=(0, 8))
        self.w_tune.bind("<<ComboboxSelected>>", self._on_tune_ui_change)

        self.lbl_perf = ttk.Label(frame, text="")
        self.lbl_perf.pack(anchor=tk.W)
        self.var_perf_profile = tk.StringVar(value="Balanced")
        self.var_perf_profile_ui = tk.StringVar(value=self._perf_to_ui("Balanced"))
        self.w_perf = ttk.Combobox(
            frame, textvariable=self.var_perf_profile_ui, state="readonly",
            values=[self._perf_to_ui(v) for v in PERF_PROFILES]
        )
        self.w_perf.pack(fill=tk.X, pady=(0, 8))
        self.w_perf.bind("<<ComboboxSelected>>", self._on_perf_profile_ui_change)

        self.lbl_workflow = ttk.Label(frame, text="")
        self.lbl_workflow.pack(anchor=tk.W)
        self.var_workflow_mode = tk.StringVar(value="Auto Balanced")
        self.var_workflow_mode_ui = tk.StringVar(value=self._workflow_to_ui("Auto Balanced"))
        self.w_workflow = ttk.Combobox(
            frame, textvariable=self.var_workflow_mode_ui, state="readonly",
            values=[self._workflow_to_ui(v) for v in WORKFLOW_MODES]
        )
        self.w_workflow.pack(fill=tk.X, pady=(0, 4))
        self.w_workflow.bind("<<ComboboxSelected>>", self._on_workflow_ui_change)
        self.btn_workflow_apply = ttk.Button(frame, text="", command=self.apply_workflow_preset)
        self.btn_workflow_apply.pack(fill=tk.X, pady=(0, 8))

        self.var_crf = tk.IntVar(value=23)
        self.lf_crf = ttk.Labelframe(frame, text="CRF", padding=8)
        self.lf_crf.pack(fill=tk.X, pady=(0, 8))
        self.w_crf = ttk.Scale(
            self.lf_crf, from_=0, to=63, orient=tk.HORIZONTAL,
            variable=self.var_crf,
            command=lambda v: self.lbl_crf_val.config(text=str(int(float(v))))
        )
        self.w_crf.pack(fill=tk.X)
        self.lbl_crf_val = ttk.Label(self.lf_crf, text="23")
        self.lbl_crf_val.pack(anchor=tk.E)

        self.lbl_abitrate = ttk.Label(frame, text="")
        self.lbl_abitrate.pack(anchor=tk.W)
        self.var_bitrate = tk.StringVar(value="320k")
        ttk.Combobox(
            frame, textvariable=self.var_bitrate, state="readonly",
            values=["64k", "96k", "128k", "192k", "256k", "320k", "512k"]
        ).pack(fill=tk.X, pady=(0, 8))

        self.lbl_outdir = ttk.Label(frame, text="")
        self.lbl_outdir.pack(anchor=tk.W)
        self.var_outdir = tk.StringVar(value="")
        outdir_row = ttk.Frame(frame)
        outdir_row.pack(fill=tk.X)
        ttk.Entry(outdir_row, textvariable=self.var_outdir).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(outdir_row, text="…", width=3, command=self._select_outdir).pack(side=tk.LEFT, padx=(4, 0))

    def _select_outdir(self):
        d = filedialog.askdirectory()
        if d:
            self.var_outdir.set(d)

    def _build_tab_spatial(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_spatial", frame)

        self.lbl_res = ttk.Label(frame, text="")
        self.lbl_res.pack(anchor=tk.W)
        self.var_res = tk.StringVar(value="Original")
        self.w_res = ttk.Combobox(
            frame, textvariable=self.var_res, state="readonly",
            values=["Original", "4K (2160p)", "FHD (1080p)", "HD (720p)", "SD (480p)"]
        )
        self.w_res.pack(fill=tk.X, pady=(0, 6))

        self.var_deinterlace = tk.BooleanVar(value=False)
        self.w_deint = ttk.Checkbutton(frame, text="", variable=self.var_deinterlace)
        self.w_deint.pack(anchor=tk.W, pady=2)

        self.var_hdr2sdr = tk.BooleanVar(value=False)
        self.w_hdr = ttk.Checkbutton(frame, text="", variable=self.var_hdr2sdr)
        self.w_hdr.pack(anchor=tk.W, pady=2)

        self.var_video_restore = tk.BooleanVar(value=False)
        self.w_vrestore = ttk.Checkbutton(frame, text="", variable=self.var_video_restore)
        self.w_vrestore.pack(anchor=tk.W, pady=2)

        self.lbl_vrestore_level = ttk.Label(frame, text="")
        self.lbl_vrestore_level.pack(anchor=tk.W)
        self.var_video_restore_level = tk.StringVar(value="2 - Medium")
        self.var_video_restore_level_ui = tk.StringVar(value=self._level_to_ui("2 - Medium"))
        self.w_vrestore_level = ttk.Combobox(
            frame, textvariable=self.var_video_restore_level_ui, state="readonly",
            values=[self._level_to_ui(v) for v in ["1 - Light", "2 - Medium", "3 - Strong"]]
        )
        self.w_vrestore_level.pack(fill=tk.X, pady=(0, 6))
        self.w_vrestore_level.bind("<<ComboboxSelected>>", self._on_vrestore_level_ui_change)

        self.var_unsharp = tk.DoubleVar(value=0.0)
        self.lf_unsharp = ttk.Labelframe(frame, text="Unsharp", padding=8)
        self.lf_unsharp.pack(fill=tk.X, pady=8)
        self.w_unsharp = ttk.Scale(
            self.lf_unsharp, from_=0.0, to=3.0, orient=tk.HORIZONTAL, variable=self.var_unsharp
        )
        self.w_unsharp.pack(fill=tk.X)

        self.lbl_fps = ttk.Label(frame, text="")
        self.lbl_fps.pack(anchor=tk.W)
        self.var_fps = tk.StringVar(value="Auto")
        self.w_fps = ttk.Combobox(
            frame, textvariable=self.var_fps, state="readonly",
            values=["Auto", "24 fps", "25 fps", "30 fps", "50 fps", "60 fps", "120 fps"]
        )
        self.w_fps.pack(fill=tk.X, pady=(0, 6))

        self.var_minterpolate = tk.BooleanVar(value=False)
        self.w_minter = ttk.Checkbutton(frame, text="", variable=self.var_minterpolate)
        self.w_minter.pack(anchor=tk.W)

    def _build_tab_dsp(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_dsp", frame)

        self.var_compressor  = tk.BooleanVar(value=False)
        self.w_comp          = ttk.Checkbutton(frame, text="", variable=self.var_compressor)
        self.w_comp.pack(anchor=tk.W, pady=2)

        self.var_stereo_widen = tk.BooleanVar(value=False)
        self.w_stereo         = ttk.Checkbutton(frame, text="", variable=self.var_stereo_widen)
        self.w_stereo.pack(anchor=tk.W, pady=2)

        self.var_norm          = tk.BooleanVar(value=True)
        self.w_norm            = ttk.Checkbutton(frame, text="", variable=self.var_norm)
        self.w_norm.pack(anchor=tk.W, pady=2)

        self.var_audio_2pass   = tk.BooleanVar(value=False)
        self.w_2pass           = ttk.Checkbutton(frame, text="", variable=self.var_audio_2pass)
        self.w_2pass.pack(anchor=tk.W, pady=2)

        self.var_audio_denoise = tk.BooleanVar(value=False)
        self.w_audio_denoise   = ttk.Checkbutton(frame, text="", variable=self.var_audio_denoise)
        self.w_audio_denoise.pack(anchor=tk.W, pady=2)

        self.lbl_audio_denoise_level = ttk.Label(frame, text="")
        self.lbl_audio_denoise_level.pack(anchor=tk.W)
        self.var_audio_denoise_level = tk.StringVar(value="2 - Medium")
        self.var_audio_denoise_level_ui = tk.StringVar(value=self._level_to_ui("2 - Medium"))
        self.w_audio_denoise_level = ttk.Combobox(
            frame, textvariable=self.var_audio_denoise_level_ui, state="readonly",
            values=[self._level_to_ui(v) for v in ["1 - Light", "2 - Medium", "3 - Strong"]]
        )
        self.w_audio_denoise_level.pack(fill=tk.X, pady=(0, 6))
        self.w_audio_denoise_level.bind("<<ComboboxSelected>>", self._on_audio_denoise_level_ui_change)

        self.var_audio_declip = tk.BooleanVar(value=False)
        self.w_audio_declip   = ttk.Checkbutton(frame, text="", variable=self.var_audio_declip)
        self.w_audio_declip.pack(anchor=tk.W, pady=2)

        self.var_audio_interp = tk.BooleanVar(value=False)
        self.w_audio_interp   = ttk.Checkbutton(frame, text="", variable=self.var_audio_interp)
        self.w_audio_interp.pack(anchor=tk.W, pady=2)

        self.lbl_audio_interp_rate = ttk.Label(frame, text="")
        self.lbl_audio_interp_rate.pack(anchor=tk.W)
        self.var_audio_interp_rate = tk.StringVar(value="96000 Hz")
        self.w_audio_interp_rate = ttk.Combobox(
            frame, textvariable=self.var_audio_interp_rate, state="readonly",
            values=["48000 Hz", "96000 Hz", "192000 Hz"]
        )
        self.w_audio_interp_rate.pack(fill=tk.X, pady=(0, 6))

        self.lbl_bass = ttk.Label(frame, text="")
        self.lbl_bass.pack(anchor=tk.W, pady=(10, 0))
        self.var_bass = tk.IntVar(value=0)
        ttk.Scale(frame, from_=-15, to=15, orient=tk.HORIZONTAL, variable=self.var_bass).pack(fill=tk.X)

        self.lbl_treble = ttk.Label(frame, text="")
        self.lbl_treble.pack(anchor=tk.W, pady=(6, 0))
        self.var_treble = tk.IntVar(value=0)
        ttk.Scale(frame, from_=-15, to=15, orient=tk.HORIZONTAL, variable=self.var_treble).pack(fill=tk.X)

        self.lbl_sample_rate = ttk.Label(frame, text="")
        self.lbl_sample_rate.pack(anchor=tk.W, pady=(10, 0))
        self.var_sample_rate = tk.StringVar(value="Auto")
        ttk.Combobox(
            frame, textvariable=self.var_sample_rate, state="readonly",
            values=["Auto", "22050 Hz", "44100 Hz", "48000 Hz", "88200 Hz", "96000 Hz", "192000 Hz"]
        ).pack(fill=tk.X)

        self.lbl_channels = ttk.Label(frame, text="")
        self.lbl_channels.pack(anchor=tk.W, pady=(6, 0))
        self.var_channels = tk.StringVar(value="Auto")
        ttk.Combobox(
            frame, textvariable=self.var_channels, state="readonly",
            values=["Auto", "Mono (1ch)", "Stereo (2ch)", "5.1 Surround"]
        ).pack(fill=tk.X)

    def _build_tab_mux(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_mux", frame)

        self.var_vtrack    = tk.StringVar(value="Auto")
        self.var_atrack    = tk.StringVar(value="Auto")
        self.var_hardsub   = tk.StringVar(value="")
        self.var_faststart = tk.BooleanVar(value=True)
        self.var_metadata  = tk.BooleanVar(value=True)

        self.lbl_vtrack = ttk.Label(frame, text="")
        self.lbl_vtrack.pack(anchor=tk.W)
        self.w_vtrack = ttk.Combobox(
            frame, textvariable=self.var_vtrack, state="readonly",
            values=["Auto", "Track 1", "Track 2", "Track 3"]
        )
        self.w_vtrack.pack(fill=tk.X)

        self.lbl_atrack = ttk.Label(frame, text="")
        self.lbl_atrack.pack(anchor=tk.W, pady=(6, 0))
        ttk.Combobox(
            frame, textvariable=self.var_atrack, state="readonly",
            values=["Auto", "Track 1", "Track 2", "Track 3", "Track 4"]
        ).pack(fill=tk.X, pady=(0, 8))

        self.lbl_hsub = ttk.Label(frame, text="")
        self.lbl_hsub.pack(anchor=tk.W)
        hsub_row = ttk.Frame(frame)
        hsub_row.pack(fill=tk.X)
        self.w_hardsub = ttk.Entry(hsub_row, textvariable=self.var_hardsub)
        self.w_hardsub.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(hsub_row, text="…", width=3,
                   command=lambda: self.var_hardsub.set(
                       filedialog.askopenfilename(
                           filetypes=[("Subtitle", "*.srt *.ass *.ssa"), ("All", "*.*")]
                       ) or self.var_hardsub.get()
                   )).pack(side=tk.LEFT, padx=(4, 0))

        self.w_fast = ttk.Checkbutton(frame, text="", variable=self.var_faststart)
        self.w_fast.pack(anchor=tk.W, pady=8)
        self.w_meta = ttk.Checkbutton(frame, text="", variable=self.var_metadata)
        self.w_meta.pack(anchor=tk.W)

    def _build_tab_daemon(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_daemon", frame)

        self.lbl_wdir = ttk.Label(frame, text="")
        self.lbl_wdir.pack(anchor=tk.W, pady=(0, 4))
        self.var_watch_path = tk.StringVar()
        ttk.Entry(frame, textvariable=self.var_watch_path).pack(fill=tk.X, pady=(0, 4))
        self.btn_watch_browse = ttk.Button(frame, text=self.t("btn_browse"), command=self.select_watch_folder)
        self.btn_watch_browse.pack(anchor=tk.E)
        self.btn_watch = tk.Button(frame, bg="#4CAF50", fg="white", height=2, command=self.toggle_watch)
        self.btn_watch.pack(fill=tk.X, pady=10)

    def _build_tab_settings(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_settings", frame)

        self.lbl_settings_title = ttk.Label(frame, text="", font=("Segoe UI", 10, "bold"))
        self.lbl_settings_title.pack(anchor=tk.W, pady=(0, 8))

        top_row = ttk.Frame(frame)
        top_row.pack(fill=tk.X, pady=(0, 6))

        left = ttk.Frame(top_row)
        left.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.lbl_language_mode = ttk.Label(left, text="")
        self.lbl_language_mode.pack(anchor=tk.W)
        self.var_language_mode = tk.StringVar(value=self._lang_to_ui(self.lang))
        self.w_language_mode = ttk.Combobox(
            left,
            textvariable=self.var_language_mode,
            state="readonly",
            values=[self.t("menu_lang_zh"), self.t("menu_lang_en")],
        )
        self.w_language_mode.pack(fill=tk.X)
        self.w_language_mode.bind("<<ComboboxSelected>>", self._on_language_ui_change)

        right = ttk.Frame(top_row)
        right.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
        self.lbl_theme_mode = ttk.Label(right, text="")
        self.lbl_theme_mode.pack(anchor=tk.W)
        self.var_theme_mode = tk.StringVar(value=self.theme_mode)
        self.w_theme_mode = ttk.Combobox(
            right,
            textvariable=self.var_theme_mode,
            state="readonly",
            values=["system", "dark", "light"],
        )
        self.w_theme_mode.pack(fill=tk.X)
        self.var_theme_mode.trace_add("write", self.on_theme_change)

        self.var_safe_mode = tk.BooleanVar(value=True)
        self.w_safe_mode = ttk.Checkbutton(frame, text="", variable=self.var_safe_mode)
        self.w_safe_mode.pack(anchor=tk.W, pady=2)

        self.lbl_limit_workers = ttk.Label(frame, text="")
        self.lbl_limit_workers.pack(anchor=tk.W)
        self.var_limit_workers = tk.IntVar(value=min(8, os.cpu_count() or 8))
        ttk.Combobox(
            frame, textvariable=self.var_limit_workers, state="readonly",
            values=["1", "2", "3", "4", "6", "8", "12", "16"]
        ).pack(fill=tk.X, pady=(0, 6))

        self.lbl_limit_threads = ttk.Label(frame, text="")
        self.lbl_limit_threads.pack(anchor=tk.W)
        self.var_limit_threads = tk.IntVar(value=min(16, os.cpu_count() or 16))
        ttk.Combobox(
            frame, textvariable=self.var_limit_threads, state="readonly",
            values=["2", "4", "6", "8", "12", "16", "24", "32"]
        ).pack(fill=tk.X, pady=(0, 6))

        self.lbl_limit_res = ttk.Label(frame, text="")
        self.lbl_limit_res.pack(anchor=tk.W)
        self.var_limit_res = tk.StringVar(value="4K (2160p)")
        ttk.Combobox(
            frame, textvariable=self.var_limit_res, state="readonly",
            values=["8K (4320p)", "4K (2160p)", "FHD (1080p)", "HD (720p)"]
        ).pack(fill=tk.X, pady=(0, 6))

        self.lbl_limit_bitrate = ttk.Label(frame, text="")
        self.lbl_limit_bitrate.pack(anchor=tk.W)
        self.var_limit_bitrate = tk.StringVar(value="512k")
        ttk.Combobox(
            frame, textvariable=self.var_limit_bitrate, state="readonly",
            values=["128k", "192k", "256k", "320k", "512k", "768k", "1024k"]
        ).pack(fill=tk.X, pady=(0, 6))

        self.var_allow_cli = tk.BooleanVar(value=False)
        self.w_allow_cli = ttk.Checkbutton(frame, text="", variable=self.var_allow_cli)
        self.w_allow_cli.pack(anchor=tk.W, pady=2)

        self.var_allow_ai = tk.BooleanVar(value=True)
        self.w_allow_ai = ttk.Checkbutton(frame, text="", variable=self.var_allow_ai)
        self.w_allow_ai.pack(anchor=tk.W, pady=2)

        self.btn_apply_settings = ttk.Button(frame, text="", command=self.apply_global_settings)
        self.btn_apply_settings.pack(fill=tk.X, pady=(8, 0))

        self.btn_ffmpeg_check = ttk.Button(frame, text="", command=self.check_or_install_ffmpeg)
        self.btn_ffmpeg_check.pack(fill=tk.X, pady=(8, 0))

        self.lbl_hw_assessment = ttk.Label(frame, text="")
        self.lbl_hw_assessment.pack(anchor=tk.W, pady=(8, 2))
        self.text_hw_assessment = tk.Text(
            frame, height=6, bg="#1E1E1E", fg="#E8E8E8", insertbackground="white", font=("Consolas", 9)
        )
        self.text_hw_assessment.pack(fill=tk.BOTH, expand=False)
        self.text_hw_assessment.config(state=tk.DISABLED)
        self.btn_hw_refresh = ttk.Button(frame, text="", command=self._refresh_hw_assessment)
        self.btn_hw_refresh.pack(fill=tk.X, pady=(6, 0))

    def apply_global_settings(self):
        self._capture_snapshot()
        self.processing_controller.max_workers = int(self.var_limit_workers.get())
        self.var_workers.set(min(int(self.var_workers.get()), int(self.var_limit_workers.get())))
        self.lbl_w_disp.config(text=f"{self.var_workers.get()} {self.t('lbl_workers_unit')}")
        self.lbl_status.config(text=self.t("msg_settings_applied"))
        messagebox.showinfo(self.t("dlg_success"), self.t("msg_settings_applied"))

    def _build_tab_hardcore(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_cli", frame)

        self.lbl_cmd_preview = ttk.Label(frame, text="", foreground="#66BB6A")
        self.lbl_cmd_preview.pack(anchor=tk.W, pady=(0, 4))
        self.text_cmd_preview = tk.Text(
            frame, height=4, bg="#101010", fg="#D0F0D0", insertbackground="white", font=("Consolas", 9)
        )
        self.text_cmd_preview.pack(fill=tk.X, pady=(0, 10))
        self.text_cmd_preview.config(state=tk.DISABLED)

        self.lbl_warncli = ttk.Label(frame, text="", foreground="#E53935", wraplength=420)
        self.lbl_warncli.pack(anchor=tk.W, pady=(0, 12))

        self.lbl_prei = ttk.Label(frame, text="")
        self.lbl_prei.pack(anchor=tk.W)
        self.var_cli_pre = tk.StringVar(value="")
        ttk.Entry(frame, textvariable=self.var_cli_pre).pack(fill=tk.X, pady=(0, 10))

        self.lbl_posti = ttk.Label(frame, text="")
        self.lbl_posti.pack(anchor=tk.W)
        self.var_cli_post = tk.StringVar(value="")
        ttk.Entry(frame, textvariable=self.var_cli_post).pack(fill=tk.X)

        sep = ttk.Separator(frame, orient=tk.HORIZONTAL)
        sep.pack(fill=tk.X, pady=10)

        self.var_ai_enable = tk.BooleanVar(value=False)
        self.w_ai_enable = ttk.Checkbutton(frame, text="", variable=self.var_ai_enable)
        self.w_ai_enable.pack(anchor=tk.W, pady=2)

        self.var_ai_interp = tk.BooleanVar(value=False)
        self.w_ai_interp = ttk.Checkbutton(frame, text="", variable=self.var_ai_interp)
        self.w_ai_interp.pack(anchor=tk.W, pady=2)

        self.lbl_ai_interp_factor = ttk.Label(frame, text="")
        self.lbl_ai_interp_factor.pack(anchor=tk.W)
        self.var_ai_interp_factor = tk.StringVar(value="2")
        self.w_ai_interp_factor = ttk.Combobox(
            frame, textvariable=self.var_ai_interp_factor, state="readonly",
            values=["2", "4"]
        )
        self.w_ai_interp_factor.pack(fill=tk.X, pady=(0, 6))

        self.var_ai_superres = tk.BooleanVar(value=False)
        self.w_ai_superres = ttk.Checkbutton(frame, text="", variable=self.var_ai_superres)
        self.w_ai_superres.pack(anchor=tk.W, pady=2)

        self.lbl_ai_superres_scale = ttk.Label(frame, text="")
        self.lbl_ai_superres_scale.pack(anchor=tk.W)
        self.var_ai_superres_scale = tk.StringVar(value="2")
        self.w_ai_superres_scale = ttk.Combobox(
            frame, textvariable=self.var_ai_superres_scale, state="readonly",
            values=["2", "4"]
        )
        self.w_ai_superres_scale.pack(fill=tk.X, pady=(0, 6))

        self.lbl_ai_rife_cmd = ttk.Label(frame, text="")
        self.lbl_ai_rife_cmd.pack(anchor=tk.W)
        self.var_ai_rife_cmd = tk.StringVar(
            value='python rife_infer.py --input "{input}" --output "{output}" --factor {factor}'
        )
        ttk.Entry(frame, textvariable=self.var_ai_rife_cmd).pack(fill=tk.X, pady=(0, 6))

        self.lbl_ai_esrgan_cmd = ttk.Label(frame, text="")
        self.lbl_ai_esrgan_cmd.pack(anchor=tk.W)
        self.var_ai_esrgan_cmd = tk.StringVar(
            value='python realesrgan_infer.py --input "{input}" --output "{output}" --scale {scale}'
        )
        ttk.Entry(frame, textvariable=self.var_ai_esrgan_cmd).pack(fill=tk.X, pady=(0, 6))

        self.lbl_ai_workdir = ttk.Label(frame, text="")
        self.lbl_ai_workdir.pack(anchor=tk.W)
        self.var_ai_work_dir = tk.StringVar(value="")
        ai_work_row = ttk.Frame(frame)
        ai_work_row.pack(fill=tk.X)
        ttk.Entry(ai_work_row, textvariable=self.var_ai_work_dir).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(
            ai_work_row,
            text="…",
            width=3,
            command=lambda: self.var_ai_work_dir.set(filedialog.askdirectory() or self.var_ai_work_dir.get())
        ).pack(side=tk.LEFT, padx=(4, 0))

        self.var_ai_keep_temp = tk.BooleanVar(value=False)
        self.w_ai_keep_temp = ttk.Checkbutton(frame, text="", variable=self.var_ai_keep_temp)
        self.w_ai_keep_temp.pack(anchor=tk.W, pady=2)

        self.var_ai_fail_soft = tk.BooleanVar(value=True)
        self.w_ai_fail_soft = ttk.Checkbutton(frame, text="", variable=self.var_ai_fail_soft)
        self.w_ai_fail_soft.pack(anchor=tk.W, pady=2)

    def _build_tab_llm(self, nb):
        frame = ttk.Frame(nb, padding=10)
        self._register_tab("tab_llm", frame)

        self.lbl_llm1  = ttk.Label(frame, text="", font=("Segoe UI", 10, "bold"), foreground="#007ACC")
        self.lbl_llm1.pack(anchor=tk.W, pady=(0, 2))
        self.lbl_llm1d = ttk.Label(frame, text="", wraplength=420)
        self.lbl_llm1d.pack(anchor=tk.W)
        self.btn_llm_gen = tk.Button(frame, bg="#3E3E42", fg="white", command=self.generate_llm_prompt)
        self.btn_llm_gen.pack(fill=tk.X, pady=(4, 12))

        self.lbl_llm2  = ttk.Label(frame, text="", font=("Segoe UI", 10, "bold"), foreground="#007ACC")
        self.lbl_llm2.pack(anchor=tk.W, pady=(0, 2))
        self.lbl_llm2d = ttk.Label(frame, text="", wraplength=420)
        self.lbl_llm2d.pack(anchor=tk.W)
        self.text_llm_json = tk.Text(
            frame, height=10, bg="#1E1E1E", fg="#FFFFFF",
            insertbackground="white", font=("Consolas", 9)
        )
        self.text_llm_json.pack(fill=tk.BOTH, expand=True, pady=(4, 8))
        self.btn_llm_apply = tk.Button(
            frame, bg="#007ACC", fg="white", font=("Segoe UI", 10, "bold"),
            command=self.apply_llm_json
        )
        self.btn_llm_apply.pack(fill=tk.X)

    # ------------------------------------------------------------------
    # LLM helpers
    # ------------------------------------------------------------------
    def _llm_goal_focus(self):
        goal = self.var_user_goal.get()
        workflow = self._workflow_to_ui(self.var_workflow_mode.get())
        perf = self._perf_to_ui(self.var_perf_profile.get())
        if self.lang == "zh_tw":
            if goal == self.t("goal_small_size"):
                focus = "以體積優先：可提高 CRF、降低音訊位元率，避免過重濾鏡。"
            elif goal == self.t("goal_better_audio"):
                focus = "以音質優先：提高音訊位元率，建議保留標準化與必要修復。"
            else:
                focus = "平衡體積與品質：避免極端參數，保留泛用相容性。"
            return f"目前目標：{goal}\n目前工作流：{workflow}\n目前效能策略：{perf}\n建議方向：{focus}"

        if goal == self.t("goal_small_size"):
            focus = "Prioritize compact size: allow higher CRF and lower audio bitrate; avoid heavy filters."
        elif goal == self.t("goal_better_audio"):
            focus = "Prioritize audio quality: raise audio bitrate and keep normalization/repair when needed."
        else:
            focus = "Balance quality and size; avoid extreme settings and keep broad compatibility."
        return f"Current goal: {goal}\nCurrent workflow: {workflow}\nCurrent performance profile: {perf}\nDirection: {focus}"

    def generate_llm_prompt(self):
        if not self.tasks:
            messagebox.showwarning(self.t("dlg_warning"), self.t("msg_no_files"))
            return
        file_infos = {}
        for tid, data in self.tasks.items():
            fname = os.path.basename(data["path"])
            vals  = self.tree.item(tid, "values")
            file_infos[fname] = {"stream_topology": vals[2] if vals else "unknown"}

        prompt = self.t("llm_prompt_template").format(
            file_data=json.dumps(file_infos, indent=2, ensure_ascii=False)
        )
        prompt += "\n\n[User Goal Context]\n" + self._llm_goal_focus()
        self.root.clipboard_clear()
        self.root.clipboard_append(prompt)
        messagebox.showinfo(self.t("dlg_success"), self.t("msg_prompt_copied"))

    def apply_llm_json(self):
        raw = self.text_llm_json.get("1.0", tk.END).strip()
        if not raw:
            return
        # Strip markdown code fences (```json ... ``` or ``` ... ```)
        raw = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\n?```$",        "", raw)
        raw = raw.strip()
        try:
            llm_cfg = json.loads(raw)
            allowed = {"format","video_codec","crf","resolution","normalize",
                       "compressor","bass","treble","bitrate","hdr2sdr"}
            applied = 0
            lowered_map = {str(k).lower(): v for k, v in llm_cfg.items()} if isinstance(llm_cfg, dict) else {}
            for tid, data in self.tasks.items():
                fname = os.path.basename(data["path"])
                key = fname if isinstance(llm_cfg, dict) and fname in llm_cfg else fname.lower()
                item = llm_cfg.get(key) if isinstance(llm_cfg, dict) and key in llm_cfg else lowered_map.get(fname.lower())
                if isinstance(item, dict):
                    safe = {k: v for k, v in item.items() if k in allowed}
                    self.tasks[tid]["llm_override"] = safe
                    cur = [str(v) for v in self.tree.item(tid, "values")]
                    cur[3] = self.t("status_wait_ai")
                    self.tree.item(tid, values=cur)
                    applied += 1
            if applied == 0:
                messagebox.showwarning(self.t("dlg_warning"), self.t("msg_llm_empty"))
                return
            messagebox.showinfo(self.t("dlg_success"), self.t("msg_llm_partial").format(count=applied))
        except Exception as exc:
            messagebox.showerror(self.t("dlg_error"), f"{self.t('err_json')}\n{exc}")

    # ------------------------------------------------------------------
    # Config snapshot
    # ------------------------------------------------------------------
    def get_current_config(self):
        ff_threads = self._derive_ffmpeg_threads()
        cfg = {
            "format":          self.var_format.get(),
            "video_codec":     self.var_vcodec.get(),
            "encoder_preset":  self.var_preset.get(),
            "encoder_tune":    self.var_tune.get(),
            "performance_profile": self.var_perf_profile.get(),
            "workflow_mode":   self.var_workflow_mode.get(),
            "crf":             self.var_crf.get(),
            "resolution":      self.var_res.get(),
            "deinterlace":     self.var_deinterlace.get(),
            "hdr2sdr":         self.var_hdr2sdr.get(),
            "video_restore":   self.var_video_restore.get(),
            "video_restore_level": self.var_video_restore_level.get(),
            "unsharp":         self.var_unsharp.get(),
            "fps":             self.var_fps.get(),
            "minterpolate":    self.var_minterpolate.get(),
            "keep_metadata":   self.var_metadata.get(),
            "bitrate":         self.var_bitrate.get(),
            "sample_rate":     self.var_sample_rate.get(),
            "channels":        self.var_channels.get(),
            "normalize":       self.var_norm.get(),
            "audio_2pass":     self.var_audio_2pass.get(),
            "audio_denoise":   self.var_audio_denoise.get(),
            "audio_denoise_level": self.var_audio_denoise_level.get(),
            "audio_declip":    self.var_audio_declip.get(),
            "audio_interp":    self.var_audio_interp.get(),
            "audio_interp_rate": self.var_audio_interp_rate.get(),
            "compressor":      self.var_compressor.get(),
            "stereo_widen":    self.var_stereo_widen.get(),
            "bass":            self.var_bass.get(),
            "treble":          self.var_treble.get(),
            "video_track":     self.var_vtrack.get(),
            "audio_track":     self.var_atrack.get(),
            "hardsub":         self.var_hardsub.get(),
            "faststart":       self.var_faststart.get(),
            "cli_pre_input":   self.var_cli_pre.get(),
            "cli_post_input":  self.var_cli_post.get(),
            "ai_enable_pipeline": self.var_ai_enable.get(),
            "ai_frame_interp": self.var_ai_interp.get(),
            "ai_interp_factor": self.var_ai_interp_factor.get(),
            "ai_superres": self.var_ai_superres.get(),
            "ai_superres_scale": self.var_ai_superres_scale.get(),
            "ai_rife_cmd": self.var_ai_rife_cmd.get(),
            "ai_esrgan_cmd": self.var_ai_esrgan_cmd.get(),
            "ai_work_dir": self.var_ai_work_dir.get().strip(),
            "ai_keep_intermediate": self.var_ai_keep_temp.get(),
            "ai_fail_soft": self.var_ai_fail_soft.get(),
            "msg_ai_stage_hint": self.t("msg_ai_stage"),
            "msg_ai_failed_hint": self.t("msg_ai_failed"),
            "msg_pass1_start": self.t("msg_pass1_start"),
            "msg_pass1_progress": self.t("msg_pass1_progress"),
            "msg_stopped": self.t("msg_stopped"),
            "msg_failed_generic": self.t("msg_failed_generic"),
            "msg_hw_fallback_short": self.t("msg_hw_fallback_short"),
            "msg_duration_read_fail": self.t("msg_duration_read_fail"),
            "msg_ai_cmd_parse_error": self.t("msg_ai_cmd_parse_error"),
            "msg_err_hint_path": self.t("msg_err_hint_path"),
            "msg_err_hint_perm": self.t("msg_err_hint_perm"),
            "msg_err_hint_encoder": self.t("msg_err_hint_encoder"),
            "msg_err_hint_format": self.t("msg_err_hint_format"),
            "msg_err_hint_unknown": self.t("msg_err_hint_unknown"),
            "ffmpeg_threads":  str(ff_threads),
            "output_dir":      self.var_outdir.get().strip(),
            "settings_safe_mode": self.var_safe_mode.get(),
            "settings_max_workers": int(self.var_limit_workers.get()),
            "settings_max_threads": int(self.var_limit_threads.get()),
            "settings_max_resolution": self.var_limit_res.get(),
            "settings_max_bitrate": self.var_limit_bitrate.get(),
            "settings_allow_cli": self.var_allow_cli.get(),
            "settings_allow_ai": self.var_allow_ai.get(),
        }
        return self._apply_config_limits(cfg)

    def _apply_config_limits(self, cfg):
        if not cfg.get("settings_safe_mode", True):
            return cfg

        clip_flag = False
        # Enforce thread cap
        max_threads = max(1, int(cfg.get("settings_max_threads", 16)))
        cur_threads = max(1, int(cfg.get("ffmpeg_threads", 1)))
        if cur_threads > max_threads:
            cfg["ffmpeg_threads"] = str(max_threads)
            clip_flag = True

        # Enforce bitrate cap
        def _k_to_int(v):
            try:
                return int(str(v).lower().replace("k", "").strip())
            except ValueError:
                return 320

        max_br = _k_to_int(cfg.get("settings_max_bitrate", "512k"))
        cur_br = _k_to_int(cfg.get("bitrate", "320k"))
        if cur_br > max_br:
            cfg["bitrate"] = f"{max_br}k"
            clip_flag = True

        # Enforce resolution ceiling
        rank = {"HD (720p)": 1, "FHD (1080p)": 2, "4K (2160p)": 3, "8K (4320p)": 4, "Original": 5}
        max_res = cfg.get("settings_max_resolution", "4K (2160p)")
        cur_res = cfg.get("resolution", "Original")
        if rank.get(cur_res, 5) > rank.get(max_res, 3):
            cfg["resolution"] = max_res
            clip_flag = True

        # Feature gates
        if not cfg.get("settings_allow_cli", False):
            if cfg.get("cli_pre_input") or cfg.get("cli_post_input"):
                clip_flag = True
            cfg["cli_pre_input"] = ""
            cfg["cli_post_input"] = ""
        if not cfg.get("settings_allow_ai", True):
            if cfg.get("ai_enable_pipeline", False):
                clip_flag = True
            cfg["ai_enable_pipeline"] = False

        if clip_flag:
            self.lbl_status.config(text=self.t("msg_clip_applied"))
        return cfg

    def _derive_ffmpeg_threads(self):
        cores = max(2, os.cpu_count() or 4)
        workers = max(1, int(self.var_workers.get() or 1))
        codec = VCODEC_MAP.get(self.var_vcodec.get(), "libx264")
        profile = self.var_perf_profile.get()

        max_threads = int(self.var_limit_threads.get()) if hasattr(self, "var_limit_threads") else cores
        max_threads = min(max_threads, MAX_EFFECTIVE_FFMPEG_THREADS)

        if codec in HW_CODECS:
            # HW encode is less CPU-bound; keep enough CPU for demux/filter/audio.
            return min(max_threads, max(2, cores // max(1, workers)))

        if profile == "Max Throughput":
            return min(max_threads, max(1, cores // workers))
        if profile == "Max Quality":
            return min(max_threads, max(2, min(cores, (cores // max(1, workers // 2 or 1)))))
        return min(max_threads, max(1, cores // workers))

    # ------------------------------------------------------------------
    # Preset save / load
    # ------------------------------------------------------------------
    def save_preset(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON Preset", "*.json")]
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(self.get_current_config(), f, indent=4, ensure_ascii=False)
                messagebox.showinfo(self.t("dlg_success"), self.t("msg_preset_saved"))
            except Exception as exc:
                messagebox.showerror(self.t("dlg_error"), str(exc))

    def load_preset(self):
        path = filedialog.askopenfilename(filetypes=[("JSON Preset", "*.json")])
        if path:
            try:
                self._capture_snapshot()
                with open(path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                self._apply_config_to_vars(cfg)
                self.on_format_change()
                self.on_vcodec_change()
                self._update_command_preview()
                messagebox.showinfo(self.t("dlg_success"), self.t("msg_preset_loaded"))
            except Exception as exc:
                messagebox.showerror(self.t("dlg_error"), str(exc))

    # ------------------------------------------------------------------
    # Watch daemon
    # ------------------------------------------------------------------
    def select_watch_folder(self):
        d = filedialog.askdirectory()
        if d:
            self.var_watch_path.set(d)

    def toggle_watch(self):
        if not self.watchdog.is_watching:
            if not self.watchdog.start(self.var_watch_path.get()):
                return
            self.is_watching = True
            self.btn_watch.config(text=self.t("btn_daemon_stop"), bg="#E53935")
        else:
            self.watchdog.stop()
            self.is_watching = False
            self.btn_watch.config(text=self.t("btn_daemon_start"), bg="#4CAF50")

    # ------------------------------------------------------------------
    # ffprobe
    # ------------------------------------------------------------------
    def probe_media_info(self, task_id, filepath):
        try:
            cmd = [
                "ffprobe", "-v", "quiet",
                "-print_format", "json",
                "-show_format", "-show_streams",
                "-show_entries",
                "stream=codec_type,codec_name,width,height,pix_fmt,"
                "color_space,color_transfer,r_frame_rate,"
                "sample_rate,channels,channel_layout,bit_rate",
                filepath
            ]
            result = run_process(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="ignore"
            )
            data   = json.loads(result.stdout)
            v_info = a_info = ""
            for s in data.get("streams", []):
                if s["codec_type"] == "video" and not v_info:
                    codec  = s.get("codec_name", "?").upper()
                    w, h   = s.get("width", "?"), s.get("height", "?")
                    fps_r  = s.get("r_frame_rate", "0/1").split("/")
                    fps    = round(int(fps_r[0]) / max(int(fps_r[1]), 1), 2)
                    color  = s.get("color_space", "sdr")
                    pix    = s.get("pix_fmt", "?")
                    v_info = f"[V] {codec} {w}×{h}@{fps}fps {pix} {color}"
                elif s["codec_type"] == "audio" and not a_info:
                    codec  = s.get("codec_name", "?").upper()
                    layout = s.get("channel_layout", f"{s.get('channels','?')}ch")
                    sr     = s.get("sample_rate", "?")
                    a_info = f"[A] {codec} {layout} {sr}Hz"
            info = " | ".join(filter(None, [v_info, a_info])) or self.t("msg_unknown")
            self.queue.put((task_id, "PROBE_DONE", info, 0))
        except Exception:
            self.queue.put((task_id, "PROBE_DONE", self.t("msg_probe_failed"), 0))

    # ------------------------------------------------------------------
    # File management
    # ------------------------------------------------------------------
    def add_single_file(self, filepath):
        tid = f"task_{self.task_counter}"
        self.task_counter += 1
        self.tasks[tid] = {
            "path": filepath, "status": State.WAIT,
            "engine": None, "llm_override": {}
        }
        self.tree.insert(
            "", tk.END, iid=tid,
            values=(tid.split("_")[1], os.path.basename(filepath),
                    self.t("status_probe"), self.t("status_wait"), "0%")
        )
        self.tree.selection_set(tid)
        self.tree.see(tid)
        self._update_queue_summary()
        threading.Thread(target=self.probe_media_info, args=(tid, filepath), daemon=True).start()
        if not self.processing_controller.is_running and self.watchdog.is_watching:
            self.start_processing()

    def add_files(self):
        files = filedialog.askopenfilenames(
            filetypes=(
                ("Media", "*.mp4 *.mkv *.webm *.avi *.mov *.flv "
                          "*.mp3 *.aac *.flac *.wav *.ogg *.m4a *.opus"),
                ("All files", "*.*")
            )
        )
        for f in files:
            self.add_single_file(f)

    def remove_selected(self):
        if self.is_running:
            self.lbl_status.config(text=self._ux_text("busy_remove"))
            return
        selected = list(self.tree.selection())
        if not selected:
            self.lbl_status.config(text=self._ux_text("no_selection"))
            return
        for item in selected:
            self.tree.delete(item)
            self.tasks.pop(item, None)
        self._update_queue_summary()

    def clear_files(self):
        if self.is_running:
            self.lbl_status.config(text=self._ux_text("busy_clear"))
            return
        if self.tasks and not messagebox.askyesno(self.t("dlg_warning"), self._ux_text("confirm_clear")):
            return
        self.tree.delete(*self.tree.get_children())
        self.tasks.clear()
        self.task_counter = 0
        self._update_queue_summary()

    # ------------------------------------------------------------------
    # Processing control
    # ------------------------------------------------------------------
    def _build_output_path(self, input_path, task_config):
        raw_fmt = task_config.get("format", "[視訊] MP4")
        fmt_name = raw_fmt.split("] ")[-1] if "]" in raw_fmt else raw_fmt
        ext_map = {
            "ALAC": ".m4a",
        }
        ext = ext_map.get(fmt_name.upper(), "." + fmt_name.lower())
        stem    = os.path.splitext(os.path.basename(input_path))[0] + "_processed"
        outdir  = task_config.get("output_dir", "").strip()
        if not outdir:
            outdir = os.path.dirname(input_path)
        os.makedirs(outdir, exist_ok=True)

        candidate = os.path.join(outdir, stem + ext)
        seq = 1
        while candidate in self.reserved_outputs or os.path.exists(candidate):
            candidate = os.path.join(outdir, f"{stem}_{seq}{ext}")
            seq += 1
        self.reserved_outputs.add(candidate)
        return candidate

    def _create_engine(self, task_id, input_path, output_path, cfg):
        if self.using_core and self.core_bridge and self.core_bridge.is_core_available:
            return CorePipelineEngine(task_id, input_path, output_path, cfg, self.queue, self.core_bridge)
        return FFmpegEngine(task_id, input_path, output_path, cfg, self.queue)

    def start_processing(self):
        if not self.validate_ai_preflight():
            messagebox.showerror(self.t("dlg_error"), self.t("msg_ai_preflight_fail").format(reason="configuration"))
            return
        pending = [
            tid for tid, d in self.tasks.items()
            if d["status"] in IDLE_STATES
        ]
        if not pending:
            messagebox.showinfo(self.t("dlg_info"), self.t("msg_no_pending"))
            return
        self.is_running = True
        self.btn_start.config(state=tk.DISABLED, text=self.t("status_render"))
        self.btn_stop_ui.config(state=tk.NORMAL)
        max_workers = min(int(self.var_workers.get()), int(self.var_limit_workers.get()))
        config_snapshot = self.get_current_config()
        self.reserved_outputs.clear()
        self._update_queue_summary()
        started = self.processing_controller.start(
            pending_ids=pending,
            config_snapshot=config_snapshot,
            max_workers=max_workers,
        )
        if not started:
            self.is_running = False
            self.btn_start.config(state=tk.NORMAL, text=self.t("btn_start"))
            self.btn_stop_ui.config(state=tk.DISABLED)

    def stop_processing(self):
        """Cancel all running engines."""
        if not self.processing_controller.is_running:
            return
        if not messagebox.askyesno(self.t("dlg_warning"), self._ux_text("confirm_stop")):
            return
        self.processing_controller.stop()
        self.processing_controller.stop_all_running()
        self.is_running = False
        self.lbl_context_warn.config(text=self.t("msg_stop_all"), foreground="#FFCA28")
        self.btn_start.config(state=tk.NORMAL, text=self.t("btn_start"))
        self.btn_stop_ui.config(state=tk.DISABLED)
        self._update_queue_summary()

    # ------------------------------------------------------------------
    # Queue consumer (runs on the GUI thread via after())
    # ------------------------------------------------------------------
    def check_queue(self):
        for tid, code, msg, progress in self.processing_controller.drain_queue():

            if tid == "DAEMON":
                if code == "NEW_FILE":
                    self.add_single_file(msg)
                continue

            if tid not in self.tree.get_children():
                continue       # item was removed while processing

            cur = [str(v) for v in self.tree.item(tid, "values")]

            if code == "PROBE_DONE":
                cur[2] = msg

            elif code == "SPEED":
                self.update_graph(msg)

            elif code == State.FALLBACK:
                self.lbl_context_warn.config(
                    text=self.t("msg_fallback"), foreground="#E53935"
                )
                cur[3] = self.t("msg_fallback_cpu")

            else:
                # Map internal codes → i18n display text
                if code == State.DONE:
                    cur[3] = self.t("status_done")
                    cur[4] = "100%"
                elif code == State.ERROR:
                    cur[3] = self.t("status_fail")
                    cur[4] = self.t("msg_error_short")
                    self.lbl_context_warn.config(text=str(msg), foreground="#E53935")
                elif code == State.CANCELLED:
                    cur[3] = self.t("msg_cancelled")
                    cur[4] = "—"
                else:  # PROCESSING
                    if progress > 0:
                        filled  = int(progress / 10)
                        cur[3]  = "█" * filled + "░" * (10 - filled)
                        cur[4]  = f"{progress}%"
                    else:
                        cur[3] = msg

                if code in (State.DONE, State.ERROR, State.CANCELLED):
                    out_path = self.tasks[tid].get("output_path")
                    if out_path:
                        self.reserved_outputs.discard(out_path)
                    self.processing_controller.release_worker()
                    self.tasks[tid]["status"] = code

                    remaining_active = sum(
                        1 for d in self.tasks.values()
                        if d["status"] in (State.PROCESSING, State.WAIT)
                    )
                    if remaining_active == 0:
                        self.processing_controller.mark_idle()
                        self.is_running = False
                        self.btn_start.config(state=tk.NORMAL, text=self.t("btn_start"))
                        self.btn_stop_ui.config(state=tk.DISABLED)
                        self.speed_history = [0.0] * 60
                        self.draw_graph()
                        if not self.watchdog.is_watching:
                            statuses = [d.get("status") for d in self.tasks.values()]
                            has_error = any(s == State.ERROR for s in statuses)
                            has_cancel = any(s == State.CANCELLED for s in statuses)
                            all_done = bool(statuses) and all(s == State.DONE for s in statuses)
                            if all_done:
                                messagebox.showinfo(self.t("dlg_done"), self.t("msg_all_done"))
                            elif has_error:
                                messagebox.showwarning(self.t("dlg_warning"), self.t("msg_done_with_issues"))
                            elif has_cancel:
                                messagebox.showinfo(self.t("dlg_info"), self.t("msg_done_cancelled"))
                        self.on_format_change()

            self.tree.item(tid, values=cur)
            self._update_queue_summary()

        self._refresh_core_status_ui()
        self.root.after(80, self.check_queue)

    # ------------------------------------------------------------------
    # Speed graph
    # ------------------------------------------------------------------
    def update_graph(self, speed):
        self.speed_history.pop(0)
        self.speed_history.append(speed)
        self.draw_graph()

    def draw_graph(self):
        self.viz_canvas.delete("all")
        w = max(self.viz_canvas.winfo_width(),  600)
        h = max(self.viz_canvas.winfo_height(), 80)
        peak     = max(max(self.speed_history), 1.0) * 1.2
        dx       = w / max(1, len(self.speed_history) - 1)
        pts      = []
        for i, spd in enumerate(self.speed_history):
            pts.extend([i * dx, h - (spd / peak) * (h - 4)])
        if len(pts) >= 4:
            self.viz_canvas.create_line(pts, fill="#007ACC", width=2, smooth=True)
        self.viz_canvas.create_text(
            4, 4, text=f"peak {peak:.1f}×", fill="#888", anchor=tk.NW, font=("Segoe UI", 7)
        )
        self.viz_canvas.create_text(
            4, h - 4, text=f"{self.speed_history[-1]:.1f}×",
            fill="#007ACC", anchor=tk.SW, font=("Segoe UI", 9, "bold")
        )


# ============================================================
# Entry point
# ============================================================
