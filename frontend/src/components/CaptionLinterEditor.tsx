import { AlertTriangle, CheckCircle2, ShieldAlert, Sparkles } from 'lucide-react'
import type { CaptionLintResult, ReviewAngleOption } from '../api/client'

interface Props {
  caption: string
  onCaptionChange: (value: string) => void
  selectedAngle: string
  onAngleChange: (value: string) => void
  angles: ReviewAngleOption[]
  onGenerate: () => void
  generating: boolean
  lintResult: CaptionLintResult | null
  llmConfigured: boolean
  useLlm: boolean
  onUseLlmChange: (checked: boolean) => void
}

export function CaptionLinterEditor({
  caption,
  onCaptionChange,
  selectedAngle,
  onAngleChange,
  angles,
  onGenerate,
  generating,
  lintResult,
  llmConfigured,
  useLlm,
  onUseLlmChange,
}: Props) {
  const isBlocked = lintResult?.status === 'BLOCK'

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex-[1_1_220px] min-w-0 max-w-full">
          <label htmlFor="review-angle-select" className="block text-sm font-medium text-slate-200 mb-1.5">
            Góc tiếp cận review (tự xoay vòng tránh lặp mẫu)
          </label>
          <select
            id="review-angle-select"
            name="review_angle"
            value={selectedAngle}
            onChange={(e) => onAngleChange(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
          >
            <option value="">Tự động xoay góc mới nhất</option>
            {angles.map((a) => (
              <option key={a.code} value={a.code}>
                {a.label}
              </option>
            ))}
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {llmConfigured ? (
            <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={useLlm}
                onChange={(e) => onUseLlmChange(e.target.checked)}
                className="h-4 w-4 accent-emerald-500"
              />
              Trợ lý LLM viết mượt hơn
            </label>
          ) : null}

          <button
            type="button"
            onClick={onGenerate}
            disabled={generating}
            className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            {generating ? 'Đang tạo...' : 'Sinh caption sạch'}
          </button>
        </div>
      </div>

      <div>
        <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
          <label htmlFor="caption-textarea" className="text-sm font-medium text-slate-200">
            Nội dung Caption &amp; Hashtag <span className="text-rose-400">*</span>
          </label>
          {lintResult ? (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
              <span>{lintResult.char_count} ký tự</span>
              <span
                className={
                  lintResult.hashtag_count >= 3 && lintResult.hashtag_count <= 5
                    ? 'text-emerald-400'
                    : 'text-amber-400'
                }
              >
                {lintResult.hashtag_count} hashtag (chuẩn 3–5)
              </span>
              <span
                className={
                  lintResult.max_similarity >= 0.7
                    ? 'text-rose-400 font-semibold'
                    : lintResult.max_similarity >= 0.5
                      ? 'text-amber-400'
                      : 'text-emerald-400'
                }
              >
                Trùng bài cũ: {Math.round(lintResult.max_similarity * 100)}%
              </span>
            </div>
          ) : null}
        </div>
        <textarea
          id="caption-textarea"
          name="caption_text"
          rows={5}
          required
          aria-invalid={isBlocked ? 'true' : 'false'}
          value={caption}
          onChange={(e) => onCaptionChange(e.target.value)}
          placeholder="Nhập mô tả review thực tế (ưu/nhược điểm, khu vực, tầm giá) kèm 3–5 hashtag địa phương. Tuyệt đối không ghi SĐT, Zalo hay link ngoài..."
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-500"
        />
      </div>

      {lintResult ? (
        <div aria-live="polite" className="space-y-2">
          {lintResult.issues.length === 0 ? (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-950/20 px-3 py-2 text-xs text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Caption sạch, không chứa SĐT/Zalo/link ngoài, không trùng lặp 30 bài gần nhất.</span>
            </div>
          ) : (
            lintResult.issues.map((issue, idx) => (
              <div
                key={`${issue.code}-${idx}`}
                className={`rounded-lg border px-3 py-2 text-xs ${
                  issue.severity === 'BLOCK'
                    ? 'border-rose-500/40 bg-rose-950/30 text-rose-200'
                    : 'border-amber-500/40 bg-amber-950/25 text-amber-200'
                }`}
              >
                <div className="flex items-start gap-2">
                  {issue.severity === 'BLOCK' ? (
                    <ShieldAlert className="h-4 w-4 text-rose-400 mt-0.5 shrink-0" aria-hidden="true" />
                  ) : (
                    <AlertTriangle className="h-4 w-4 text-amber-400 mt-0.5 shrink-0" aria-hidden="true" />
                  )}
                  <div className="min-w-0 flex-1 break-words [overflow-wrap:anywhere]">
                    <p className="font-medium">
                      [{issue.severity}] {issue.message}
                      {issue.matched_text ? (
                        <code className="ml-1.5 rounded bg-slate-900 px-1.5 py-0.5 text-rose-300 break-all [overflow-wrap:anywhere]">
                          {issue.matched_text}
                        </code>
                      ) : null}
                    </p>
                    {issue.fix_suggestion ? (
                      <p className="text-slate-300 mt-0.5">Cách sửa: {issue.fix_suggestion}</p>
                    ) : null}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      ) : null}
    </div>
  )
}
