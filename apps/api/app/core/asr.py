"""本地语音转写（faster-whisper / CTranslate2）。

把录音转成和手工转写同构的片段列表，下游六步流水线不区分来源：
  {idx, speaker, start_ms, end_ms, text, confidence}

设计取舍：
- 模型按需加载并缓存（lru_cache），服务启动不等模型；未安装依赖或模型文件缺失时抛出
  AsrUnavailable，由接口层降级回「粘贴转写稿」路径，不阻塞整个会议模块。
- 模型目录优先本地文件（ASR_MODEL_PATH 或 models/faster-whisper-<size>），内网部署不必访问外网；
  本地目录不存在时才把 model_size 交给 faster-whisper 自行下载。
- 开启 VAD 过滤静音段，减少 whisper 在空白处"编造"文字；关闭 condition_on_previous_text
  避免长音频的重复循环。
- confidence 取 exp(avg_logprob)，仅作界面参考，证据校验仍走 quote 回查原文。
"""

from __future__ import annotations

import importlib.util
import math
import os
import time
from functools import lru_cache
from pathlib import Path

# asr.py -> core -> app -> api -> apps -> 仓库根
ROOT_DIR = Path(__file__).resolve().parents[4]
DEFAULT_MODEL_SIZE = "small"


class AsrUnavailable(RuntimeError):
    """本地转写不可用（缺少依赖或模型文件）。"""


def _model_ref(size: str | None = None) -> str:
    """返回传给 WhisperModel 的路径或模型名。"""
    explicit = os.getenv("ASR_MODEL_PATH", "").strip()
    if explicit and Path(explicit).exists():
        return explicit
    size = (size or os.getenv("ASR_MODEL_SIZE") or DEFAULT_MODEL_SIZE).strip() or DEFAULT_MODEL_SIZE
    local = ROOT_DIR / "models" / f"faster-whisper-{size}"
    if (local / "model.bin").exists():
        return str(local)
    return size


def available() -> bool:
    """依赖已装即可调用（模型可能仍在首次下载）。"""
    return importlib.util.find_spec("faster_whisper") is not None


@lru_cache(maxsize=2)
def _load_model(model_ref: str, device: str, compute_type: str, threads: int):
    from faster_whisper import WhisperModel  # 延迟导入，未装依赖也能正常启动服务

    return WhisperModel(
        model_ref,
        device=device,
        compute_type=compute_type,
        cpu_threads=threads,
        download_root=str(ROOT_DIR / "models" / "hf-cache"),
    )


def transcribe(audio_path: str | Path, language: str | None = "zh", *,
               model_size: str | None = None) -> dict:
    """转写音频文件，返回片段列表与元信息。"""
    if not available():
        raise AsrUnavailable("未安装 faster-whisper，无法进行本地语音转写")
    path = Path(audio_path)
    if not path.exists():
        raise AsrUnavailable(f"音频文件不存在：{path.name}")

    t0 = time.perf_counter()
    device = os.getenv("ASR_DEVICE", "cpu").strip() or "cpu"
    compute_type = os.getenv("ASR_COMPUTE_TYPE", "int8").strip() or "int8"
    threads = int(os.getenv("ASR_CPU_THREADS", "0") or 0) or min(8, os.cpu_count() or 4)
    model_ref = _model_ref(model_size)

    try:
        model = _load_model(model_ref, device, compute_type, threads)
        # 中文场景下 small 模型容易输出繁体，用简体提示词把输出拉回简体与规范标点
        prompt = os.getenv("ASR_INITIAL_PROMPT", "以下是普通话的会议发言，请使用简体中文和规范标点转写。")
        raw_segments, info = model.transcribe(
            str(path),
            language=language or None,
            vad_filter=True,
            beam_size=5,
            condition_on_previous_text=False,
            initial_prompt=prompt if (language or "").startswith("zh") else None,
        )
        segments: list[dict] = []
        last_end = 0.0
        for seg in raw_segments:
            text = (seg.text or "").strip()
            if not text:
                continue
            # exp(avg_logprob) 落在 0..1，avg_logprob 通常 -0.1..-1.0
            conf = math.exp(seg.avg_logprob) if getattr(seg, "avg_logprob", None) is not None else 0.8
            segments.append({
                "idx": len(segments) + 1,
                "speaker": "",
                "start_ms": int(round(seg.start * 1000)),
                "end_ms": int(round(seg.end * 1000)),
                "text": text,
                "confidence": round(max(0.0, min(1.0, conf)), 3),
            })
            last_end = max(last_end, seg.end)
    except Exception as exc:  # noqa: BLE001
        raise AsrUnavailable(f"语音转写失败：{exc}") from exc

    duration_ms = int(round((getattr(info, "duration", 0) or last_end) * 1000))
    return {
        "segments": segments,
        "duration_ms": duration_ms,
        "language": getattr(info, "language", language or ""),
        "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
        "model": f"faster-whisper/{Path(model_ref).name}",
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }
