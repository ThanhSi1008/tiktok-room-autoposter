import { AlertTriangle, CheckCircle2, ShieldAlert, ShieldCheck } from 'lucide-react'
import type { AntiSpamScorecardData, VideoAsset } from '../api/client'

interface Props {
  video: VideoAsset
}

export function AntiSpamScorecard({ video }: Props) {
  const report: AntiSpamScorecardData | undefined = video.qa_report
  if (!report || !report.checks) {
    return null
  }

  const badgeStyles = {
    PASS: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
    WARN: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    BLOCK: 'bg-rose-500/15 text-rose-300 border-rose-500/40',
  }[report.overall_status]

  return (
    <section
      aria-label="Bảng điểm Anti-Spam cho video"
      className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 min-w-0">
        <div className="flex items-start gap-3 flex-[1_1_240px] min-w-0 max-w-full">
          {video.thumbnail_url ? (
            <img
              src={video.thumbnail_url}
              alt={`Thumbnail ${video.original_filename}`}
              className="h-20 w-12 shrink-0 rounded-lg object-cover border border-slate-700"
            />
          ) : null}
          <div className="min-w-0 flex-1">
            <div className="flex items-start gap-2 min-w-0">
              {report.overall_status === 'BLOCK' ? (
                <ShieldAlert className="h-5 w-5 shrink-0 mt-0.5 text-rose-400" aria-hidden="true" />
              ) : (
                <ShieldCheck className="h-5 w-5 shrink-0 mt-0.5 text-emerald-400" aria-hidden="true" />
              )}
              <h3 className="min-w-0 font-semibold text-slate-100 break-all [overflow-wrap:anywhere]">
                {video.original_filename}
              </h3>
            </div>
            <p className="text-xs text-slate-400 mt-1 break-words [overflow-wrap:anywhere]">
              {video.width}x{video.height} • {video.duration_sec}s • {video.fps}fps •{' '}
              {(video.file_size_bytes / (1024 * 1024)).toFixed(1)} MB •{' '}
              {video.normalized_ready ? 'Đã chuẩn hóa H.264/faststart' : 'Chưa chuẩn hóa (bị chặn QA)'}
            </p>
          </div>
        </div>

        <div
          className={`inline-flex flex-wrap items-center gap-2 max-w-full rounded-lg border px-3 py-1.5 text-sm font-semibold ${badgeStyles}`}
        >
          <span>Điểm an toàn: {report.score}/100</span>
          <span className="uppercase">({report.overall_status})</span>
        </div>
      </div>

      <ul className="space-y-2">
        {report.checks.map((check, idx) => {
          const isBlock = check.severity === 'BLOCK'
          const isWarn = check.severity === 'WARN'
          return (
            <li
              key={`${check.code}-${idx}`}
              className={`rounded-lg border p-3 text-sm ${
                isBlock
                  ? 'border-rose-500/40 bg-rose-950/30'
                  : isWarn
                    ? 'border-amber-500/35 bg-amber-950/20'
                    : 'border-slate-800 bg-slate-950/50'
              }`}
            >
              <div className="flex items-start gap-2.5">
                {isBlock ? (
                  <ShieldAlert className="h-4 w-4 text-rose-400 mt-0.5 shrink-0" aria-hidden="true" />
                ) : isWarn ? (
                  <AlertTriangle className="h-4 w-4 text-amber-400 mt-0.5 shrink-0" aria-hidden="true" />
                ) : (
                  <CheckCircle2 className="h-4 w-4 text-emerald-400 mt-0.5 shrink-0" aria-hidden="true" />
                )}
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-slate-100 break-words [overflow-wrap:anywhere]">
                      {check.title}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[11px] font-mono text-slate-300">
                      {check.category}
                    </span>
                  </div>
                  <p className="text-slate-300 text-xs mt-1 break-words [overflow-wrap:anywhere]">
                    {check.detail}
                  </p>
                  {check.fix_suggestion ? (
                    <p className="text-emerald-300/90 text-xs mt-1 break-words [overflow-wrap:anywhere]">
                      Gợi ý xử lý: {check.fix_suggestion}
                    </p>
                  ) : null}
                </div>
              </div>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
