"""录音导入端到端冒烟脚本。

流程：注册临时账号 → 上传真实录音转写（本地 faster-whisper）→ 按前端格式拼成转写文本
→ 解析回分段 → 建会 → 保存分段 → 同步分析 → 读回纪要。

用法（建议先在 8010 端口起一个指向临时库的后端，避免测试会议写进演示库）：
    python scripts/smoke_audio.py --base http://127.0.0.1:8010 --audio data/asr_test/sample.mp3
"""
from __future__ import annotations

import argparse
import re
import sys
import uuid
from pathlib import Path

import httpx

TIME_RE = re.compile(r"^\[(\d{1,2}):(\d{2})\]\s*(.*)$")
SPEAKER_RE = re.compile(r"^([\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z0-9·\s]{0,11})\s*[:：]\s*(.+)$")


def stamp(ms: int) -> str:
    sec = ms // 1000
    return f"{sec // 60:02d}:{sec % 60:02d}"


def to_lines(segs: list[dict]) -> str:
    return "\n".join(
        f"[{stamp(s['start_ms'])}] {(s.get('speaker') or '').strip() or '说话人'}：{s['text'].strip()}"
        for s in segs
        if s["text"].strip()
    )


def parse_transcript(raw: str, duration_ms: int) -> list[dict]:
    rows: list[dict] = []
    for line in raw.splitlines():
        m = TIME_RE.match(line.strip())
        if not m:
            continue
        start = (int(m.group(1)) * 60 + int(m.group(2))) * 1000
        body = m.group(3)
        sm = SPEAKER_RE.match(body)
        speaker, text = (sm.group(1), sm.group(2)) if sm else ("", body)
        rows.append({
            "idx": len(rows), "speaker": speaker.strip(), "start_ms": start,
            "end_ms": 0, "text": text.strip(),
        })
    for i, row in enumerate(rows):
        row["end_ms"] = rows[i + 1]["start_ms"] if i + 1 < len(rows) else duration_ms
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8010")
    ap.add_argument("--audio", default="data/asr_test/sample.mp3")
    args = ap.parse_args()
    audio = Path(args.audio)
    if not audio.is_file():
        print(f"[fail] 找不到测试音频 {audio}")
        return 1

    c = httpx.Client(base_url=args.base, timeout=900, trust_env=False)

    email = f"e2e-{uuid.uuid4().hex[:8]}@agentdesk.dev"
    r = c.post("/api/auth/register", json={
        "email": email, "password": "Test@123456", "name": "冒烟测试", "workspace_name": "E2E",
    })
    r.raise_for_status()
    h = {"Authorization": f"Bearer {r.json()['token']}"}

    print(f"[1/5] 上传录音 {audio.name} 转写…")
    with audio.open("rb") as f:
        r = c.post("/api/meetings/transcribe", headers=h,
                   files={"file": (audio.name, f, "audio/mpeg")}, data={"language": "zh"})
    if r.status_code != 200:
        print(f"[fail] 转写失败 {r.status_code}: {r.text[:500]}")
        return 1
    asr = r.json()
    segs = asr["segments"]
    print(f"      ok={asr['ok']} 段数={len(segs)} 时长={asr['duration_ms']}ms 转写耗时={asr['elapsed_ms']}ms 模型={asr['model']}")
    for s in segs:
        print(f"      [{stamp(s['start_ms'])}] {s['text']}")

    print("[2/5] 按前端格式回填并解析…")
    raw = to_lines(segs)
    parsed = parse_transcript(raw, asr["duration_ms"])
    print(f"      解析 {len(parsed)} 段\n" + "\n".join("      " + ln for ln in raw.splitlines()))
    if not parsed:
        print("[fail] 解析结果为空")
        return 1

    print("[3/5] 建会并保存分段…")
    r = c.post("/api/meetings", headers=h, json={
        "title": "录音转写冒烟测试", "meeting_date": "2026-12-20",
        "attendees": ["冒烟测试"], "source_type": "audio",
    })
    r.raise_for_status()
    mid = r.json()["id"]
    r = c.post(f"/api/meetings/{mid}/segments", headers=h,
               json={"segments": parsed, "duration_ms": asr["duration_ms"]})
    r.raise_for_status()
    print(f"      meeting_id={mid} saved={r.json()['saved']}")

    print("[4/5] 同步分析（六 Agent 流水线，约 30–120 秒）…")
    r = c.post(f"/api/meetings/{mid}/analyze?sync=true", headers=h)
    if r.status_code != 200:
        print(f"[fail] 分析失败 {r.status_code}: {r.text[:500]}")
        return 1
    detail = r.json()

    print("[5/5] 读回纪要…")
    r = c.get(f"/api/meetings/{mid}", headers=h)
    r.raise_for_status()
    detail = r.json()
    counts = detail["counts"]
    print(f"      status={detail['status']} 决议={counts['decisions']} 待办={counts['actions']} 分段={counts['segments']}")
    print(f"      摘要: {(detail.get('summary') or '')[:160]}")
    for d in detail["decisions"][:5]:
        print(f"      决议[{d['kind']}] grounded={d['grounded']}: {d['text'][:80]}")
    for a in detail["action_items"][:5]:
        print(f"      待办 owner={a['owner_name']} due={a['due_date']}: {a['text'][:80]}")
    if detail["status"] != "ready":
        print("[fail] 会议状态不是 ready")
        return 1
    print("[PASS] 录音 → 转写 → 解析 → 建会 → 分析 → 读回 全链路通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
