/**
 * 录音导入：选文件 → 本地 faster-whisper 转写 → 校对 → 填入转写文本框。
 *
 * 播放用前端 objectURL；转写时上传到本服务临时目录，转写完成即删除，不长期保存录音。
 * 点每段的时间戳会跳到录音对应秒数，方便边听边改人名和错别字。
 */
import { useEffect, useRef, useState } from 'react';
import { FileUp, Loader2, Mic, Volume2 } from 'lucide-react';
import { api } from '@/lib/api';
import { fmtDuration, fmtStamp } from '@/lib/format';
import type { AsrResult, Segment } from '@/types';

const MAX_MB = 50;
const ALLOWED = ['mp3', 'wav', 'm4a', 'mp4', 'webm', 'ogg', 'flac', 'aac', 'amr', 'opus'];

function toLines(segments: Segment[]): string {
  return segments
    .filter((s) => s.text.trim())
    .map((s) => `[${fmtStamp(s.start_ms)}] ${s.speaker.trim() || '说话人'}：${s.text.trim()}`)
    .join('\n');
}

export function AudioImport({ onApply }: { onApply: (text: string) => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<AsrResult | null>(null);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [applied, setApplied] = useState(false);

  useEffect(() => {
    if (!file) {
      setUrl('');
      return;
    }
    const u = URL.createObjectURL(file);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);

  function pick(f: File | undefined) {
    if (!f) return;
    const ext = f.name.split('.').pop()?.toLowerCase() || '';
    if (!ALLOWED.includes(ext)) {
      setError(`不支持的格式 .${ext}，请选择 ${ALLOWED.slice(0, 5).join(' / ')} 等音频文件`);
      return;
    }
    if (f.size > MAX_MB * 1024 * 1024) {
      setError(`文件 ${(f.size / 1048576).toFixed(1)} MB，超过 ${MAX_MB} MB 上限`);
      return;
    }
    setFile(f);
    setResult(null);
    setSegments([]);
    setError('');
    setApplied(false);
  }

  async function transcribe() {
    if (!file || busy) return;
    setBusy(true);
    setError('');
    setApplied(false);
    try {
      const res = await api.transcribeAudio(file);
      setResult(res);
      setSegments(res.segments);
      if (!res.segments.length) setError('没有识别出文字，请检查录音是否过短或声音是否清晰');
    } catch (e) {
      setError(e instanceof Error ? e.message : '转写失败');
    } finally {
      setBusy(false);
    }
  }

  function seek(ms: number) {
    const el = audioRef.current;
    if (!el) return;
    el.currentTime = ms / 1000;
    void el.play().catch(() => undefined);
  }

  function update(idx: number, patch: Partial<Segment>) {
    setSegments((prev) => prev.map((s) => (s.idx === idx ? { ...s, ...patch } : s)));
    setApplied(false);
  }

  function apply() {
    onApply(toLines(segments));
    setApplied(true);
  }

  return (
    <div className="rounded-lg border border-dashed border-ink-200 bg-ink-50/40 p-3">
      <input
        ref={inputRef}
        type="file"
        accept="audio/*,video/mp4,video/webm,.m4a,.mp3,.wav,.flac,.ogg,.opus,.aac,.amr"
        className="hidden"
        onChange={(e) => {
          pick(e.target.files?.[0]);
          e.target.value = '';
        }}
      />
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn-outline btn-sm" disabled={busy} onClick={() => inputRef.current?.click()}>
          <FileUp size={14} /> {file ? '更换录音' : '选择录音文件'}
        </button>
        <span className="min-w-0 flex-1 truncate text-[11px] text-ink-400">
          {file ? `${file.name} · ${(file.size / 1048576).toFixed(1)} MB` : `支持 mp3 / wav / m4a / webm，单文件 ≤ ${MAX_MB} MB`}
        </span>
        {file && (
          <button type="button" className="btn-primary btn-sm" disabled={busy} onClick={transcribe}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Mic size={14} />}
            {busy ? '正在转写…' : result ? '重新转写' : '开始转写'}
          </button>
        )}
      </div>

      {url && <audio ref={audioRef} src={url} controls className="mt-2.5 h-9 w-full" preload="metadata" />}
      {busy && (
        <p className="mt-2 text-[11px] text-brand-600">
          本地 CPU 转写中，1 分钟录音约需 15–25 秒；录音只发送给本服务临时转写、完成后即删除，不经过第三方语音服务。
        </p>
      )}
      {error && <p className="mt-2 text-[11px] text-rose-600">{error}</p>}

      {segments.length > 0 && (
        <div className="mt-3 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] text-ink-500">
              {segments.length} 段 · {fmtDuration(result?.duration_ms)} · 转写耗时{' '}
              {result ? `${(result.elapsed_ms / 1000).toFixed(1)} 秒` : '—'}
            </span>
            <span className="text-[11px] text-ink-400">点左侧时间跳转录音；可直接改说话人和文字</span>
            <button type="button" className="btn-primary btn-sm ml-auto" onClick={apply}>
              <Volume2 size={13} /> 填入下方转写文本
            </button>
          </div>
          <div className="max-h-60 space-y-1.5 overflow-y-auto pr-1">
            {segments.map((s) => (
              <div
                key={s.idx}
                className="grid grid-cols-[46px_84px_1fr] items-start gap-1.5 rounded border border-ink-100 bg-white p-1.5"
              >
                <button
                  type="button"
                  className="pt-1 text-left font-mono text-[11px] text-brand-600 hover:underline"
                  title="跳到录音对应位置"
                  onClick={() => seek(s.start_ms)}
                >
                  {fmtStamp(s.start_ms)}
                </button>
                <input
                  className="rounded border border-ink-100 px-1.5 py-1 text-[11px] text-ink-700 focus:border-brand-300 focus:outline-none"
                  value={s.speaker}
                  placeholder="说话人"
                  onChange={(e) => update(s.idx, { speaker: e.target.value })}
                />
                <textarea
                  className="resize-none rounded border border-ink-100 px-1.5 py-1 text-[11px] leading-4 text-ink-700 focus:border-brand-300 focus:outline-none"
                  rows={Math.min(4, Math.max(1, Math.ceil(s.text.length / 34)))}
                  value={s.text}
                  onChange={(e) => update(s.idx, { text: e.target.value })}
                />
              </div>
            ))}
          </div>
          {applied && (
            <p className="text-[11px] text-emerald-600">
              已填入下方「转写文本」，可以继续编辑或直接点「立即分析」。请确认说话人一栏：本地转写不区分说话人，可手动补上或留空交给后续识别。
            </p>
          )}
        </div>
      )}
    </div>
  );
}
