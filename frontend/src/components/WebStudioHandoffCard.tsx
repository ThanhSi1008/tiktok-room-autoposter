import { useEffect, useMemo, useState } from 'react'
import {
  CalendarCheck2,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  FolderOpen,
  Laptop,
  Play,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react'
import {
  api,
  buildFullCaption,
  formatIctDateTimeLocal,
  formatLocalTime,
  formatVnd,
  ictDateTimeLocalToIso,
  type PostJob,
  type RevealFileResponse,
  type SystemStatus,
  type WebHandoffBundle,
  type WebHandoffConfirmPayload,
} from '../api/client'

interface Props {
  job: PostJob
  systemStatus?: SystemStatus | null
  busy?: boolean
  onRefresh: () => Promise<void>
  onFeedback?: (fb: { type: 'ok' | 'warn' | 'err'; text: string }) => void
}

const DEFAULT_STUDIO_UPLOAD_URL = 'https://www.tiktok.com/tiktokstudio/upload'

async function copyTextWithFallback(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fallback to execCommand below
    }
  }
  if (typeof document === 'undefined') return false
  try {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.setAttribute('readonly', '')
    textarea.style.position = 'fixed'
    textarea.style.top = '-9999px'
    textarea.style.left = '-9999px'
    document.body.appendChild(textarea)
    textarea.focus()
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    return ok
  } catch {
    return false
  }
}

export function WebStudioHandoffCard({ job, systemStatus, busy = false, onRefresh, onFeedback }: Props) {
  const isReady = job.status === 'READY_FOR_WEB_STUDIO'
  const isScheduledOnWeb = job.status === 'SCHEDULED_ON_WEB'
  const isQueued = job.status === 'QUEUED'

  // Synchronous full caption derived strictly from job props (never await network before clipboard/popup)
  const fullCaption = useMemo(
    () => buildFullCaption(job.caption_text, job.hashtags ?? []),
    [job.caption_text, job.hashtags]
  )

  const initialTargetIso = job.web_scheduled_at || job.recommended_web_scheduled_at || job.scheduled_at
  const [scheduledInput, setScheduledInput] = useState<string>(() => formatIctDateTimeLocal(initialTargetIso))
  const [note, setNote] = useState<string>(job.handoff_notes ?? '')
  const [bundle, setBundle] = useState<WebHandoffBundle | null>(null)
  const [revealInfo, setRevealInfo] = useState<RevealFileResponse | null>(null)
  const [popupBlockedUrl, setPopupBlockedUrl] = useState<string | null>(null)
  const [copiedCaption, setCopiedCaption] = useState(false)
  const [copiedPath, setCopiedPath] = useState(false)
  const [localBusy, setLocalBusy] = useState(false)
  const [cardMessage, setCardMessage] = useState<{ type: 'ok' | 'warn' | 'err'; text: string } | null>(null)

  useEffect(() => {
    setScheduledInput(formatIctDateTimeLocal(job.web_scheduled_at || job.recommended_web_scheduled_at || job.scheduled_at))
  }, [job.web_scheduled_at, job.recommended_web_scheduled_at, job.scheduled_at])

  useEffect(() => {
    setNote(job.handoff_notes ?? '')
  }, [job.handoff_notes])

  useEffect(() => {
    if (!isReady && !isScheduledOnWeb) {
      setBundle(null)
      return
    }
    let active = true
    api
      .getWebHandoffBundle(job.id)
      .then((res) => {
        if (active) setBundle(res)
      })
      .catch(() => {
        // Non-blocking enrichment; card remains fully functional via job props
      })
    return () => {
      active = false
    }
  }, [job.id, job.status, isReady, isScheduledOnWeb])

  const studioUploadUrl =
    bundle?.studio_upload_url || systemStatus?.web_studio_upload_url || DEFAULT_STUDIO_UPLOAD_URL

  const fallbackWindowValidity = useMemo(() => {
    if (bundle) {
      return { valid: bundle.window_valid, note: bundle.window_note }
    }
    const targetIso = job.recommended_web_scheduled_at || job.scheduled_at
    if (!targetIso) {
      return { valid: false, note: 'Chưa có khung giờ đề xuất.' }
    }
    const targetMs = new Date(targetIso).getTime()
    const nowMs = Date.now()
    const minMs = (systemStatus?.web_studio_min_schedule_minutes ?? 15) * 60_000
    const maxMs = (systemStatus?.web_studio_max_schedule_days ?? 10) * 86_400_000
    const valid = targetMs >= nowMs + minMs && targetMs <= nowMs + maxMs
    return {
      valid,
      note: valid
        ? 'Hợp lệ trong khung TikTok Studio Web (tối thiểu +15 phút, tối đa +10 ngày).'
        : 'Ngoài khung 15 phút – 10 ngày của TikTok Studio Web, hãy kiểm tra lại giờ hẹn.',
    }
  }, [bundle, job.recommended_web_scheduled_at, job.scheduled_at, systemStatus])

  const displayFilePath = revealInfo?.file_path || bundle?.video_file_path || job.normalized_video_path || ''
  const displayFolderPath = revealInfo?.folder_path || bundle?.video_folder_path || ''
  const displayFilename = revealInfo?.filename || bundle?.video_filename || job.video_filename
  const isDisabled = busy || localBusy

  async function handleOneClickLaunch() {
    if (isDisabled) return
    setCardMessage(null)
    setPopupBlockedUrl(null)

    // 1. Copy fullCaption FIRST while Studio tab still has focus
    const copied = await copyTextWithFallback(fullCaption)
    if (copied) {
      setCopiedCaption(true)
      window.setTimeout(() => setCopiedCaption(false), 2500)
    }

    // 2. Open TikTok Studio Web SECOND (catch popup blocker cleanly)
    const popup = window.open(studioUploadUrl, '_blank', 'noopener,noreferrer')
    if (!popup) {
      setPopupBlockedUrl(studioUploadUrl)
    }

    // 3. Reveal file in OS Explorer LAST (so OS Explorer never steals focus before clipboard/popup)
    setLocalBusy(true)
    try {
      const revealRes = await api.revealJobFile(job.id)
      setRevealInfo(revealRes)
      if (!copied) {
        setCardMessage({
          type: 'warn',
          text: 'Trình duyệt chặn copy tự động — hãy bấm "Copy caption" thủ công bên dưới.',
        })
      } else if (!popup) {
        setCardMessage({
          type: 'warn',
          text: 'Đã copy caption & mở thư mục video. Trình duyệt chặn popup — hãy bấm link TikTok Studio bên dưới.',
        })
      } else if (revealRes.error) {
        setCardMessage({
          type: 'warn',
          text: `Đã copy caption & mở TikTok Studio. Không thể mở Explorer tự động (${revealRes.error}) — hãy copy đường dẫn file bên dưới.`,
        })
      } else {
        setCardMessage({
          type: 'ok',
          text: revealRes.opened
            ? 'Đã copy full caption, mở TikTok Studio Web và highlight file MP4 sạch trong thư mục!'
            : 'Đã copy full caption & mở TikTok Studio Web. Đường dẫn file MP4 sẵn sàng bên dưới.',
        })
      }
    } catch (err) {
      setCardMessage({
        type: 'warn',
        text: `${copied ? 'Đã copy caption' : 'Chưa copy được caption'}, nhưng không gọi được reveal-file: ${(err as Error).message}`,
      })
    } finally {
      setLocalBusy(false)
    }
  }

  async function handleCopyCaptionOnly() {
    const ok = await copyTextWithFallback(fullCaption)
    if (ok) {
      setCopiedCaption(true)
      window.setTimeout(() => setCopiedCaption(false), 2000)
      setCardMessage({ type: 'ok', text: 'Đã copy full caption + hashtag.' })
    } else {
      setCardMessage({ type: 'err', text: 'Không thể truy cập Clipboard của trình duyệt.' })
    }
  }

  async function handleCopyPath() {
    if (!displayFilePath) return
    const ok = await copyTextWithFallback(displayFilePath)
    if (ok) {
      setCopiedPath(true)
      window.setTimeout(() => setCopiedPath(false), 2000)
    }
  }

  async function handleConfirm(outcome: WebHandoffConfirmPayload['outcome']) {
    if (isDisabled) return
    setCardMessage(null)

    let webScheduledIso: string | null | undefined = undefined
    if (outcome === 'SCHEDULED_ON_WEB') {
      if (!scheduledInput) {
        setCardMessage({
          type: 'err',
          text: 'Vui lòng chọn ngày giờ đã hẹn trên TikTok Studio (theo giờ Việt Nam +07:00).',
        })
        return
      }
      webScheduledIso = ictDateTimeLocalToIso(scheduledInput)
    }

    setLocalBusy(true)
    try {
      const res = await api.confirmWebHandoff(job.id, {
        outcome,
        ...(webScheduledIso ? { web_scheduled_at: webScheduledIso } : {}),
        ...(note.trim() ? { note: note.trim() } : {}),
      })
      const successMsg =
        res.message ||
        (outcome === 'SCHEDULED_ON_WEB'
          ? 'Đã xác nhận hẹn lịch trên TikTok Studio Web và cập nhật Cooldown phòng!'
          : outcome === 'PUBLISHED'
            ? 'Đã xác nhận video đã đăng công khai!'
            : 'Đã đưa job trở lại hàng đợi (QUEUED).')
      onFeedback?.({ type: 'ok', text: successMsg })
      await onRefresh()
    } catch (err) {
      const errText = `Lỗi xác nhận handoff: ${(err as Error).message}`
      setCardMessage({ type: 'err', text: errText })
      onFeedback?.({ type: 'err', text: errText })
    } finally {
      setLocalBusy(false)
    }
  }

  async function handlePrepareNow() {
    if (isDisabled) return
    setCardMessage(null)
    setLocalBusy(true)
    try {
      const res = await api.runJobNow(job.id)
      onFeedback?.({
        type: 'ok',
        text: res.message || 'Đã chuẩn hóa FFmpeg & chuẩn bị gói bàn giao TikTok Studio Web!',
      })
      await onRefresh()
    } catch (err) {
      const msg = `Chuẩn bị bàn giao thất bại: ${(err as Error).message}`
      setCardMessage({ type: 'err', text: msg })
      onFeedback?.({ type: 'err', text: msg })
    } finally {
      setLocalBusy(false)
    }
  }

  async function handleCancelQueued() {
    if (isDisabled) return
    setLocalBusy(true)
    try {
      await api.cancelJob(job.id)
      onFeedback?.({ type: 'ok', text: 'Đã hủy lịch đăng.' })
      await onRefresh()
    } catch (err) {
      onFeedback?.({ type: 'err', text: `Lỗi hủy lịch: ${(err as Error).message}` })
    } finally {
      setLocalBusy(false)
    }
  }

  // Compact prep view for QUEUED WEB_STUDIO_HANDOFF jobs
  if (isQueued) {
    return (
      <article className="rounded-xl border border-violet-500/35 bg-slate-900/85 p-4 space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3 flex-[1_1_240px] min-w-0 max-w-full">
            {job.thumbnail_url ? (
              <img
                src={job.thumbnail_url}
                alt={job.room_code}
                className="h-16 w-10 rounded object-cover border border-slate-700 shrink-0"
              />
            ) : null}
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 rounded bg-violet-500/20 px-2 py-0.5 text-[11px] font-medium text-violet-200">
                  <Laptop className="h-3 w-3" aria-hidden="true" />
                  PC Web Studio $0
                </span>
                <span className="font-semibold text-slate-100 break-words [overflow-wrap:anywhere]">
                  {job.account_nickname}
                </span>
                <span className="font-mono text-xs text-emerald-300">{job.room_code}</span>
                <span className="text-xs text-slate-400">
                  {job.room_district} • {formatVnd(job.room_price_vnd)}
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-1">
                Slot tuần dự kiến: <strong className="text-slate-200">{formatLocalTime(job.scheduled_at)}</strong> • Góc:{' '}
                {job.review_angle}
              </p>
            </div>
          </div>

          <span className="rounded-full border border-cyan-500/30 bg-cyan-500/15 px-2.5 py-0.5 text-xs font-semibold text-cyan-300">
            QUEUED
          </span>
        </div>

        <div className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 text-xs text-slate-200 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
          {fullCaption}
        </div>

        {cardMessage ? (
          <p
            className={`text-xs ${
              cardMessage.type === 'err'
                ? 'text-rose-300'
                : cardMessage.type === 'warn'
                  ? 'text-amber-300'
                  : 'text-emerald-300'
            }`}
          >
            {cardMessage.text}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={isDisabled}
            onClick={handlePrepareNow}
            className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            {localBusy ? 'Đang chuẩn hóa...' : 'Chuẩn bị gói bàn giao ngay'}
          </button>
          <button
            type="button"
            onClick={handleCopyCaptionOnly}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            {copiedCaption ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                Đã copy caption
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                Copy caption
              </>
            )}
          </button>
          <button
            type="button"
            disabled={isDisabled}
            onClick={handleCancelQueued}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-950/30 disabled:opacity-50"
          >
            <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
            Hủy lịch
          </button>
        </div>
      </article>
    )
  }

  return (
    <article
      className={`rounded-xl border p-4 space-y-4 ${
        isScheduledOnWeb
          ? 'border-sky-500/45 bg-sky-950/15'
          : 'border-violet-500/50 bg-gradient-to-br from-slate-900/95 via-slate-900/90 to-violet-950/25'
      }`}
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3 flex-[1_1_250px] min-w-0 max-w-full">
          {job.thumbnail_url ? (
            <img
              src={job.thumbnail_url}
              alt={job.room_code}
              className="h-20 w-12 rounded-lg object-cover border border-slate-700 shrink-0"
            />
          ) : null}
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1 rounded bg-violet-500/20 border border-violet-500/35 px-2 py-0.5 text-[11px] font-semibold text-violet-200">
                <Laptop className="h-3 w-3" aria-hidden="true" />
                PC Web Studio ($0)
              </span>
              <span className="font-semibold text-slate-100 break-words [overflow-wrap:anywhere]">
                {job.account_nickname}
              </span>
              <span className="font-mono text-xs text-emerald-300">{job.room_code}</span>
              <span className="text-xs text-slate-400">
                {job.room_district} • {formatVnd(job.room_price_vnd)}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="inline-flex items-center gap-1 text-amber-300 font-semibold">
                <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                Giờ đề xuất (ICT): {formatLocalTime(job.recommended_web_scheduled_at || job.scheduled_at)}
              </span>
              {isScheduledOnWeb && job.web_scheduled_at ? (
                <span className="inline-flex items-center gap-1 text-sky-300 font-semibold">
                  • Đã hẹn trên Web: {formatLocalTime(job.web_scheduled_at)}
                </span>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] ${
                  fallbackWindowValidity.valid
                    ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200'
                    : 'border-amber-500/40 bg-amber-500/15 text-amber-200'
                }`}
              >
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                {fallbackWindowValidity.valid ? 'Khung 15m–10d hợp lệ' : 'Kiểm tra khung 15m–10d'}
              </span>
              <span className="rounded-full border border-slate-700 bg-slate-950/70 px-2 py-0.5 text-[11px] text-slate-300">
                Quyền xem khuyên dùng: <strong className="text-emerald-300">Everyone (Công khai)</strong>
              </span>
            </div>
          </div>
        </div>

        <span
          className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
            isScheduledOnWeb
              ? 'border-sky-500/40 bg-sky-500/20 text-sky-200'
              : 'border-violet-500/40 bg-violet-500/20 text-violet-200'
          }`}
        >
          {job.status}
        </span>
      </div>

      {/* Video file & caption bundle */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-slate-200">File MP4 sạch đã chuẩn hóa</span>
            {bundle ? (
              <span className="text-[11px] text-slate-400">
                {bundle.duration_sec}s • {(bundle.file_size_bytes / (1024 * 1024)).toFixed(1)} MB
              </span>
            ) : null}
          </div>
          <p className="font-mono text-xs text-emerald-300 break-all">{displayFilename}</p>
          {displayFilePath ? (
            <div className="flex items-center justify-between gap-2 rounded bg-slate-900/90 px-2.5 py-1.5 text-[11px] text-slate-300">
              <span className="font-mono break-all min-w-0 flex-1">{displayFilePath}</span>
              <button
                type="button"
                onClick={handleCopyPath}
                className="shrink-0 rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-800"
              >
                {copiedPath ? 'Đã copy' : 'Copy path'}
              </button>
            </div>
          ) : null}
          {displayFolderPath ? (
            <p className="text-[11px] text-slate-400 break-all">Thư mục: {displayFolderPath}</p>
          ) : null}
          {bundle?.checklist?.length ? (
            <ul className="space-y-1 pt-1 text-[11px] text-slate-400 border-t border-slate-800/80">
              {bundle.checklist.map((step, idx) => (
                <li key={idx}>{step}</li>
              ))}
            </ul>
          ) : null}
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2 flex flex-col">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-slate-200">Full Caption &amp; Hashtag (đã qua Anti-Spam)</span>
            <button
              type="button"
              onClick={handleCopyCaptionOnly}
              className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
            >
              {copiedCaption ? (
                <>
                  <Check className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                  Đã copy
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" aria-hidden="true" />
                  Copy caption
                </>
              )}
            </button>
          </div>
          <div className="text-xs text-slate-200 whitespace-pre-wrap break-words [overflow-wrap:anywhere] flex-1">
            {fullCaption}
          </div>
        </div>
      </div>

      {/* 1-Click Launch CTA */}
      <div className="flex flex-wrap items-center gap-2.5">
        <button
          type="button"
          disabled={isDisabled}
          onClick={handleOneClickLaunch}
          className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-violet-600 to-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow hover:from-violet-500 hover:to-emerald-500 disabled:opacity-50"
        >
          <Sparkles className="h-4 w-4" aria-hidden="true" />
          <FolderOpen className="h-4 w-4" aria-hidden="true" />
          <ExternalLink className="h-4 w-4" aria-hidden="true" />
          Copy Caption + Mở Thư Mục + Mở TikTok Studio
        </button>

        {popupBlockedUrl ? (
          <a
            href={popupBlockedUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/50 bg-amber-950/40 px-3 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-900/50"
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            Mở TikTok Studio Upload (Popup bị chặn)
          </a>
        ) : null}
      </div>

      {cardMessage ? (
        <div
          role={cardMessage.type === 'err' ? 'alert' : 'status'}
          aria-live="polite"
          className={`rounded-lg border px-3 py-2 text-xs break-words [overflow-wrap:anywhere] ${
            cardMessage.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : cardMessage.type === 'warn'
                ? 'border-amber-500/40 bg-amber-950/30 text-amber-200'
                : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {cardMessage.text}
        </div>
      ) : null}

      {/* Confirmation Controls (ICT +07:00) */}
      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-3">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div>
            <label htmlFor={`web-sched-${job.id}`} className="block text-xs font-medium text-slate-300 mb-1">
              Giờ đã hẹn trên TikTok Studio (Múi giờ Việt Nam +07:00)
            </label>
            <input
              id={`web-sched-${job.id}`}
              type="datetime-local"
              value={scheduledInput}
              onChange={(e) => setScheduledInput(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
            />
          </div>
          <div>
            <label htmlFor={`web-note-${job.id}`} className="block text-xs font-medium text-slate-300 mb-1">
              Ghi chú bàn giao (tùy chọn)
            </label>
            <input
              id={`web-note-${job.id}`}
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="VD: Đã chọn Everyone + hẹn lịch chuẩn trên Chrome"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isReady ? (
            <button
              type="button"
              disabled={isDisabled}
              onClick={() => handleConfirm('SCHEDULED_ON_WEB')}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              <CalendarCheck2 className="h-3.5 w-3.5" aria-hidden="true" />
              Đã hẹn lịch trên TikTok Studio
            </button>
          ) : null}

          <button
            type="button"
            disabled={isDisabled}
            onClick={() => handleConfirm('PUBLISHED')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
            Đã đăng ngay
          </button>

          <button
            type="button"
            disabled={isDisabled}
            onClick={() => handleConfirm('RETURN_TO_QUEUE')}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Đưa lại hàng đợi
          </button>
        </div>
      </div>

      {job.events.length > 0 ? (
        <details className="text-xs text-slate-400">
          <summary className="cursor-pointer hover:text-slate-200">
            Xem nhật ký thực thi ({job.events.length} sự kiện)
          </summary>
          <ul className="mt-2 space-y-1 pl-3 border-l border-slate-800">
            {job.events.map((ev) => (
              <li key={ev.id} className="break-words [overflow-wrap:anywhere]">
                <span className="font-mono text-slate-300">[{ev.stage}]</span> {ev.message}{' '}
                <span className="text-slate-500">({formatLocalTime(ev.created_at)})</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </article>
  )
}
