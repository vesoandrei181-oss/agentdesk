"""会议录音转写接口：上传音频 → 本地 faster-whisper → 返回与手工转写同构的片段。

音频只作为临时文件落盘，转写完成（无论成功失败）立即删除，不长期保存原始录音。
片段列表交回前端后，由前端调用既有 POST /api/meetings/{id}/segments 保存，
后续仍然走原来的六步流水线，录音来源与文本来源共用同一条证据链。
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from ..config import settings
from ..core import asr
from ..deps import current_workspace
from ..models import Workspace

router = APIRouter(prefix="/api/meetings", tags=["meetings"])

ALLOWED_EXT = {".mp3", ".wav", ".m4a", ".mp4", ".webm", ".ogg", ".flac", ".aac", ".amr", ".opus"}
_CHUNK = 1024 * 1024


def _max_bytes() -> int:
    return int(os.getenv("ASR_MAX_MB", "50") or 50) * 1024 * 1024


def _max_minutes() -> int:
    return int(os.getenv("ASR_MAX_MINUTES", "60") or 60)


def _save_limited(file: UploadFile, dst: Path) -> int:
    """按块写入并限制总大小，避免一次性把大文件读进内存。"""
    limit = _max_bytes()
    size = 0
    file.file.seek(0)
    with dst.open("wb") as out:
        while True:
            chunk = file.file.read(_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise HTTPException(
                    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    f"音频文件超过 {limit // (1024 * 1024)} MB 上限",
                )
            out.write(chunk)
    return size


@router.post("/transcribe")
def transcribe_audio(
    file: UploadFile = File(...),
    language: str = Form("zh"),
    ws: Workspace = Depends(current_workspace),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"不支持的音频格式 {ext or '(无扩展名)'}，支持：{'、'.join(sorted(ALLOWED_EXT))}",
        )
    if not asr.available():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "本服务未安装本地语音转写依赖（faster-whisper），请先粘贴转写文本或联系管理员安装",
        )

    tmp_dir = settings.upload_path / "asr"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dst = tmp_dir / f"{uuid.uuid4().hex}{ext}"
    try:
        size = _save_limited(file, dst)
        if size == 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "上传的音频文件为空")
        try:
            result = asr.transcribe(dst, language=(language or "zh").strip() or "zh")
        except asr.AsrUnavailable as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    finally:
        dst.unlink(missing_ok=True)

    if result["duration_ms"] > _max_minutes() * 60_000:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"音频时长超过 {_max_minutes()} 分钟上限（本段 {result['duration_ms'] // 1000} 秒）",
        )
    return {
        "ok": True,
        "filename": file.filename or "",
        "workspace_id": ws.id,
        **result,
    }
