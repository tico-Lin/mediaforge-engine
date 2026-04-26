import logging


class State:
    WAIT      = "WAIT"
    PROBE     = "PROBE"
    PROCESSING = "PROCESSING"
    DONE      = "DONE"
    ERROR     = "ERROR"
    CANCELLED = "CANCELLED"
    FALLBACK  = "FALLBACK"

IDLE_STATES = {State.WAIT}

# ============================================================
# 日誌系統
# ============================================================
logging.basicConfig(
    filename='media_engine.log',
    level=logging.WARNING,
    format='%(asctime)s — %(levelname)s — %(message)s'
)

# ============================================================
# Codec 對照表（集中管理，UI 與引擎共用）
# ============================================================
VCODEC_MAP = {
    # CPU
    "H.264 / x264 (CPU)":        "libx264",
    "H.265 / x265 (CPU)":        "libx265",
    "VP9 (CPU — Web/YouTube)":   "libvpx-vp9",
    "AV1 / SVT-AV1 (CPU)":       "libsvtav1",
    # NVIDIA NVENC
    "NVENC H.264 (NVIDIA GPU)":  "h264_nvenc",
    "NVENC H.265 (NVIDIA GPU)":  "hevc_nvenc",
    "NVENC AV1  (NVIDIA GPU)":   "av1_nvenc",
    # Intel QSV
    "QSV H.264 (Intel Quick Sync)": "h264_qsv",
    "QSV H.265 (Intel Quick Sync)": "hevc_qsv",
    # AMD AMF
    "AMF H.264 (AMD GPU)":       "h264_amf",
    "AMF H.265 (AMD GPU)":       "hevc_amf",
    # Stream copy
    "Passthrough / Copy":        "copy",
}
VCODEC_DISPLAY = list(VCODEC_MAP.keys())

# Codec families for logic branching
NVENC_CODECS = {"h264_nvenc", "hevc_nvenc", "av1_nvenc"}
QSV_CODECS   = {"h264_qsv",   "hevc_qsv"}
AMF_CODECS   = {"h264_amf",   "hevc_amf"}
HW_CODECS    = NVENC_CODECS | QSV_CODECS | AMF_CODECS
CPU_CODECS   = {"libx264", "libx265", "libvpx-vp9", "libsvtav1"}

# Encoder presets
NVENC_PRESETS  = ["p1 (fastest)", "p2", "p3", "p4 (balanced)", "p5", "p6", "p7 (best quality)"]
CPU_PRESETS    = ["ultrafast", "superfast", "veryfast", "faster", "fast",
                  "medium", "slow", "slower", "veryslow"]
QSV_PRESETS    = ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"]
VP9_PRESETS    = ["0 (slowest/best)", "1", "2", "3", "4 (default)", "5", "6 (fastest/worst)"]
SVT_PRESETS    = ["0 (slowest)", "2", "4", "6", "8 (balanced)", "10", "12", "13 (fastest)"]
ENCODE_TUNES   = ["none", "film", "animation", "grain", "stillimage", "fastdecode", "zerolatency"]
PERF_PROFILES  = ["Balanced", "Max Throughput", "Max Quality"]
MAX_EFFECTIVE_FFMPEG_THREADS = 16
MIN_FFMPEG_MAJOR = 6
WORKFLOW_MODES = [
    "Auto Balanced",
    "Archive Quality",
    "Repair and Enhance",
    "Realtime Throughput",
    "Audio Mastering",
]

WORKFLOW_PRESETS = {
    "Auto Balanced": {
        "performance_profile": "Balanced",
        "encoder_preset": "medium",
        "video_codec_candidates": ["H.264 / x264 (CPU)", "NVENC H.264 (NVIDIA GPU)"],
        "normalize": True,
        "audio_2pass": False,
        "video_restore": False,
        "audio_denoise": False,
        "audio_declip": False,
        "minterpolate": False,
    },
    "Archive Quality": {
        "performance_profile": "Max Quality",
        "encoder_preset": "slow",
        "video_codec_candidates": ["H.265 / x265 (CPU)", "NVENC H.265 (NVIDIA GPU)", "QSV H.265 (Intel Quick Sync)"],
        "crf": 18,
        "resolution": "Original",
        "normalize": True,
        "audio_2pass": True,
        "video_restore": False,
        "minterpolate": False,
    },
    "Repair and Enhance": {
        "performance_profile": "Balanced",
        "encoder_preset": "slow",
        "video_codec_candidates": ["H.264 / x264 (CPU)", "NVENC H.264 (NVIDIA GPU)"],
        "crf": 20,
        "video_restore": True,
        "video_restore_level": "3 - Strong",
        "audio_denoise": True,
        "audio_denoise_level": "2 - Medium",
        "audio_declip": True,
        "normalize": True,
        "audio_2pass": True,
        "minterpolate": True,
        "fps": "60 fps",
    },
    "Realtime Throughput": {
        "performance_profile": "Max Throughput",
        "encoder_preset": "p2",
        "video_codec_candidates": ["NVENC H.264 (NVIDIA GPU)", "QSV H.264 (Intel Quick Sync)", "AMF H.264 (AMD GPU)", "H.264 / x264 (CPU)"],
        "crf": 24,
        "normalize": False,
        "audio_2pass": False,
        "video_restore": False,
        "audio_denoise": False,
        "minterpolate": False,
    },
    "Audio Mastering": {
        "format": "[無損音訊] FLAC",
        "performance_profile": "Max Quality",
        "normalize": True,
        "audio_2pass": True,
        "audio_denoise": True,
        "audio_denoise_level": "2 - Medium",
        "audio_declip": True,
        "audio_interp": True,
        "audio_interp_rate": "96000 Hz",
        "sample_rate": "96000 Hz",
        "channels": "Stereo (2ch)",
    },
}

# HDR tone-map filter chain (modern zscale pipeline)
HDR_TONEMAP_FILTER = (
    "zscale=t=linear:npl=100,"
    "format=gbrpf32le,"
    "zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,"
    "zscale=t=bt709:m=bt709:r=tv,"
    "format=yuv420p"
)


