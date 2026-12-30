import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Laptop,
  Play,
  RotateCcw,
  Sparkles,
  XCircle,
} from 'lucide-react'
import {
  api,
  buildFullCaption,
  formatLocalTime,
  formatVnd,
  type PostJob,
  type SystemStatus,
} from '../api/client'
import { WebStudioHandoffCard } from '../components/WebStudioHandoffCard'

interface Props {
  jobs: PostJob[]
  systemStatus?: SystemStatus | null
  onRefresh: () => Promise<void>
}

const STATUS_BADGE: Record<string, string> = {
  QUEUED: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
  UPLOADING: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
  POLLING: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
  INBOX_READY: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
  READY_FOR_WEB_STUDIO: 'bg-violet-500/20 text-violet-200 border-violet-500/40',
  SCHEDULED_ON_WEB: 'bg-sky-500/20 text-sky-200 border-sky-500/40',
  PUBLISHED: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
  FAILED: 'bg-rose-500/15 text-rose-300 border-rose-500/40',
  CANCELLED: 'bg-slate-700/50 text-slate-400 border-slate-700',
}

const FILTER_STATUSES = [
  'ALL',
  'READY_FOR_WEB_STUDIO',
  'SCHEDULED_ON_WEB',
  'QUEUED',
  'UPLOADING',
  'POLLING',
  'INBOX_READY',
  'PUBLISHED',
  'FAILED',
  'CANCELLED',
] as const

export function ScheduleQueuePage({ jobs, systemStatus, onRefresh }: Props) {
  const [filter, setFilter] = useState<string>('ALL')
  const [horizonDays, setHorizonDays] = useState<number>(7)
  const [batchPreparing, setBatchPreparing] = useState(false)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const [viewsDraft, setViewsDraft] = useState<Record<string, string>>({})
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'warn' | 'err'; text: string } | null>(null)
  const [inFlightJobs, setInFlightJobs] = useState<Record<string, boolean>>({})

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const j of jobs) {
      counts[j.status] = (counts[j.status] ?? 0) + 1
    }
    return counts
  }, [jobs])

  const queuedWebCount = useMemo(
    () => jobs.filter((j) => j.status === 'QUEUED' && j.publish_mode === 'WEB_STUDIO_HANDOFF').length,
    [jobs]
  )

  const sortedFiltered = useMemo(() => {
    const filtered = filter === 'ALL' ? jobs : jobs.filter((j) => j.status === filter)
    const timeAsc = (a: PostJob, b: PostJob) => {
      const ta = new Date(a.recommended_web_scheduled_at || a.scheduled_at || 0).getTime()
      const tb = new Date(b.recommended_web_scheduled_at || b.scheduled_at || 0).getTime()
      return ta - tb
    }
    if (filter === 'READY_FOR_WEB_STUDIO') {
      return [...filtered].sort(timeAsc)
    }
    if (filter === 'ALL') {
      const readyWeb = filtered.filter((j) => j.status === 'READY_FOR_WEB_STUDIO').sort(timeAsc)
      const others = filtered.filter((j) => j.status !== 'READY_FOR_WEB_STUDIO')
      return [...readyWeb, ...others]
    }
    return filtered
  }, [jobs, filter])

  async function handlePrepareWeeklyBatch() {
    if (batchPreparing) return
    setBatchPreparing(true)
    setFeedback(null)
    try {
      const res = await api.prepareWebHandoff({ horizon_days: horizonDays })
      await onRefresh()
      const parts = [`Đã chuẩn bị ${res.prepared_count} video bàn giao trong ${horizonDays} ngày tới`]
      if (res.cancelled_count > 0) parts.push(`tự hủy ${res.cancelled_count} phòng đã cho thuê`)
      if (res.skipped_count > 0) {
        const reasonPreview = res.skipped
          .slice(0, 3)
          .map((s) => `${s.job_id.slice(0, 6)}: ${s.reason}`)
          .join(', ')
        parts.push(`bỏ qua ${res.skipped_count} (${reasonPreview})`)
      }
      setFeedback({
        type: res.prepared_count > 0 ? 'ok' : res.skipped_count > 0 ? 'warn' : 'ok',
        text: `${parts.join(' • ')}.`,
      })
      if (res.prepared_count > 0 && filter !== 'ALL' && filter !== 'READY_FOR_WEB_STUDIO') {
        setFilter('READY_FOR_WEB_STUDIO')
      }
    } catch (err) {
      setFeedback({ type: 'err', text: `Lỗi chuẩn bị bàn giao tuần: ${(err as Error).message}` })
    } finally {
      setBatchPreparing(false)
    }
  }

  async function handleCopyCaption(job: PostJob) {
    setFeedback(null)
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error('Trình duyệt không hỗ trợ Clipboard API.')
      }
      await navigator.clipboard.writeText(buildFullCaption(job.caption_text, job.hashtags ?? []))
      setCopiedId(job.id)
      setTimeout(() => setCopiedId((curr) => (curr === job.id ? null : curr)), 2000)
    } catch (err) {
      setFeedback({ type: 'err', text: `Không thể copy caption: ${(err as Error).message}` })
    }
  }

  async function handleAction(jobId: string, fn: () => Promise<unknown>, successText: string) {
    if (inFlightJobs[jobId]) return
    setFeedback(null)
    setInFlightJobs((prev) => ({ ...prev, [jobId]: true }))
    try {
      await fn()
      setFeedback({ type: 'ok', text: successText })
      await onRefresh()
    } catch (err) {
      setFeedback({ type: 'err', text: `Lỗi: ${(err as Error).message}` })
    } finally {
      setInFlightJobs((prev) => ({ ...prev, [jobId]: false }))
    }
  }

  async function handleRunNow(job: PostJob) {
    if (inFlightJobs[job.id]) return
    setFeedback(null)
    setInFlightJobs((prev) => ({ ...prev, [job.id]: true }))
    try {
      const res = await api.runJobNow(job.id)
      await onRefresh()
      if (res.status === 'FAILED') {
        const updatedJob = (await api.listJobs()).find((j) => j.id === job.id)
        const errDetail = updatedJob?.error_message || res.message || 'Đẩy video thất bại.'
        setFeedback({ type: 'err', text: `Chạy job thất bại: ${errDetail}` })
      } else if (res.status === 'QUEUED') {
        setFeedback({
          type: 'warn',
          text:
            res.message ||
            'Job bị hoãn lại (QUEUED) do giới hạn an toàn / nháp 24h. Xem chi tiết ở nhật ký thực thi.',
        })
      } else if (res.status === 'INBOX_READY' || res.status === 'PUBLISHED') {
        setFeedback({
          type: 'ok',
          text:
            res.message ||
            (job.account_is_sandbox
              ? 'Đã chạy mô phỏng đẩy video trên kênh Sandbox.'
              : res.status === 'INBOX_READY'
                ? 'Đã đẩy video vào Hộp thư Nháp TikTok (INBOX_READY).'
                : 'Đã đăng video lên TikTok thành công (PUBLISHED).'),
        })
      } else {
        setFeedback({
          type: 'warn',
          text: res.message || `Trạng thái job hiện tại: ${res.status}`,
        })
      }
    } catch (err) {
      setFeedback({ type: 'err', text: `Lỗi: ${(err as Error).message}` })
    } finally {
      setInFlightJobs((prev) => ({ ...prev, [job.id]: false }))
    }
  }

  return (
    <div className="space-y-4">
      {/* Web Studio Weekly Batch Workbench */}
      <section
        aria-label="Bàn làm việc bàn giao TikTok Studio Web theo tuần"
        className="rounded-xl border border-violet-500/40 bg-gradient-to-r from-slate-900/95 via-violet-950/25 to-slate-900/95 p-4 flex flex-wrap items-center justify-between gap-4"
      >
        <div className="space-y-1 min-w-0 flex-1">
          <h2 className="text-sm font-semibold text-violet-100 flex items-center gap-2">
            <Laptop className="h-4 w-4 text-violet-400 shrink-0" aria-hidden="true" />
            Web Studio Weekly Batch Workbench ($0 — Kéo thả 1 lần cho cả tuần)
          </h2>
          <p className="text-xs text-slate-300">
            Sẵn sàng bàn giao: <strong className="text-violet-200">{statusCounts.READY_FOR_WEB_STUDIO ?? 0}</strong> •
            Đã hẹn trên Web: <strong className="text-sky-300">{statusCounts.SCHEDULED_ON_WEB ?? 0}</strong> • Đang chờ
            chuẩn hóa (QUEUED Web): <strong className="text-cyan-300">{queuedWebCount}</strong>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <label htmlFor="horizon-days-select" className="text-xs text-slate-300">
            Khung chuẩn bị:
          </label>
          <select
            id="horizon-days-select"
            value={horizonDays}
            onChange={(e) => setHorizonDays(Number(e.target.value))}
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100"
          >
            <option value={7}>7 ngày tới (Tuần tới)</option>
            <option value={10}>10 ngày tới (Tối đa Web Studio)</option>
          </select>

          <button
            type="button"
            disabled={batchPreparing}
            onClick={handlePrepareWeeklyBatch}
            className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-50"
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            {batchPreparing ? 'Đang chuẩn hóa hàng loạt...' : `Chuẩn bị bàn giao tuần tới (${horizonDays} ngày)`}
          </button>
        </div>
      </section>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Lọc trạng thái lịch đăng">
          {FILTER_STATUSES.map((st) => {
            const count = st === 'ALL' ? jobs.length : statusCounts[st] ?? 0
            return (
              <button
                key={st}
                type="button"
                onClick={() => setFilter(st)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium border ${
                  filter === st
                    ? 'border-emerald-500 bg-emerald-600/20 text-emerald-200'
                    : 'border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200'
                }`}
              >
                {st === 'ALL' ? `Tất cả (${jobs.length})` : count > 0 ? `${st} (${count})` : st}
              </button>
            )
          })}
        </div>
      </div>

      {feedback ? (
        <div
          role={feedback.type === 'err' ? 'alert' : 'status'}
          aria-live="polite"
          className={`rounded-lg border px-4 py-2.5 text-sm break-words [overflow-wrap:anywhere] ${
            feedback.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : feedback.type === 'warn'
                ? 'border-amber-500/40 bg-amber-950/30 text-amber-200'
                : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {feedback.text}
        </div>
      ) : null}

      {sortedFiltered.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-800 p-10 text-center text-sm text-slate-400">
          Không có lịch đăng nào trong mục này.
        </div>
      ) : (
        <div className="space-y-3">
          {sortedFiltered.map((job) => {
            const useWebHandoffCard =
              job.status === 'READY_FOR_WEB_STUDIO' ||
              job.status === 'SCHEDULED_ON_WEB' ||
              (job.status === 'QUEUED' && job.publish_mode === 'WEB_STUDIO_HANDOFF')
            if (useWebHandoffCard) {
              return (
                <WebStudioHandoffCard
                  key={job.id}
                  job={job}
                  systemStatus={systemStatus}
                  busy={Boolean(inFlightJobs[job.id])}
                  onRefresh={onRefresh}
                  onFeedback={setFeedback}
                />
              )
            }
            return (
            <article key={job.id} className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-3 flex-[1_1_220px] min-w-0 max-w-full">
                  {job.thumbnail_url ? (
                    <img
                      src={job.thumbnail_url}
                      alt={job.room_code}
                      className="h-16 w-10 rounded object-cover border border-slate-700 shrink-0"
                    />
                  ) : null}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-slate-100 break-words [overflow-wrap:anywhere]">
                        {job.account_nickname}
                      </span>
                      <span className="font-mono text-xs text-emerald-300 break-all">{job.room_code}</span>
                      <span className="text-xs text-slate-400 break-words [overflow-wrap:anywhere]">
                        {job.room_district} • {formatVnd(job.room_price_vnd)}
                      </span>
                    </div>
                    <p className="text-xs text-slate-400 mt-0.5 break-words [overflow-wrap:anywhere]">
                      Lịch chạy: <strong className="text-slate-200">{formatLocalTime(job.scheduled_at)}</strong> •{' '}
                      {job.publish_mode}
                      {job.privacy_level ? ` (${job.privacy_level})` : ''} • Góc: {job.review_angle}
                    </p>
                  </div>
                </div>

                <span
                  className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                    STATUS_BADGE[job.status] ?? 'bg-slate-800 text-slate-300 border-slate-700'
                  }`}
                >
                  {job.status}
                </span>
              </div>

              <div className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 text-xs text-slate-200 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
                {job.caption_text}
              </div>

              {job.error_message ? (
                <p className="text-xs text-rose-300 break-words [overflow-wrap:anywhere]">
                  Lỗi [{job.error_code}]: {job.error_message}
                </p>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleCopyCaption(job)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                  >
                    {copiedId === job.id ? (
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

                  {job.status === 'QUEUED' ? (
                    <>
                      <button
                        type="button"
                        disabled={Boolean(inFlightJobs[job.id])}
                        onClick={() => handleRunNow(job)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                      >
                        <Play className="h-3.5 w-3.5" aria-hidden="true" />
                        {job.account_is_sandbox ? 'Chạy mô phỏng ngay' : 'Đẩy lên TikTok ngay'}
                      </button>
                      <button
                        type="button"
                        disabled={Boolean(inFlightJobs[job.id])}
                        onClick={() => handleAction(job.id, () => api.cancelJob(job.id), 'Đã hủy lịch đăng.')}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-950/30 disabled:opacity-50"
                      >
                        <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                        Hủy lịch
                      </button>
                    </>
                  ) : null}

                  {job.status === 'INBOX_READY' ? (
                    <button
                      type="button"
                      disabled={Boolean(inFlightJobs[job.id])}
                      onClick={() =>
                        handleAction(
                          job.id,
                          () => api.confirmPublished(job.id),
                          'Đã xác nhận đăng trên App TikTok và bắt đầu tính cooldown phòng!'
                        )
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      Xác nhận đã bấm Đăng trên App TikTok
                    </button>
                  ) : null}

                  {job.status === 'FAILED' ? (
                    <button
                      type="button"
                      disabled={Boolean(inFlightJobs[job.id])}
                      onClick={() =>
                        handleAction(job.id, () => api.retryJob(job.id), 'Đã xếp lịch thử lại vào khung giờ vàng kế tiếp.')
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Xếp lịch thử lại
                    </button>
                  ) : null}
                </div>

                {/* Feedback loop: 24h Views & FYP Warning Circuit Breaker */}
                {job.status === 'PUBLISHED' ? (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <input
                      type="text"
                      inputMode="numeric"
                      aria-label={`Nhập lượt xem 24h của phòng ${job.room_code}`}
                      placeholder={job.views_24h !== null ? `${job.views_24h} view` : 'View sau 24h'}
                      value={viewsDraft[job.id] ?? ''}
                      onChange={(e) =>
                        setViewsDraft((prev) => ({
                          ...prev,
                          [job.id]: e.target.value.replace(/\D/g, ''),
                        }))
                      }
                      className="w-28 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100"
                    />
                    <button
                      type="button"
                      disabled={Boolean(inFlightJobs[job.id])}
                      onClick={() => {
                        const raw = (viewsDraft[job.id] ?? '').trim()
                        if (!raw) {
                          setFeedback({ type: 'err', text: 'Lỗi: Vui lòng nhập số lượt xem 24h hợp lệ (>= 0).' })
                          return
                        }
                        const val = Number(raw)
                        if (!Number.isInteger(val) || val < 0) {
                          setFeedback({ type: 'err', text: 'Lỗi: Lượt xem 24h phải là số nguyên không âm.' })
                          return
                        }
                        void handleAction(
                          job.id,
                          () => api.updateJobMetrics(job.id, val),
                          `Đã lưu ${val} lượt xem 24h.`
                        )
                      }}
                      className="rounded border border-slate-700 px-2.5 py-1 text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                    >
                      Lưu view
                    </button>
                    {!job.fyp_warning_flagged ? (
                      <button
                        type="button"
                        disabled={Boolean(inFlightJobs[job.id])}
                        onClick={() =>
                          handleAction(
                            job.id,
                            () =>
                              api.flagFypWarning(
                                job.id,
                                'Video có dấu hiệu 0–50 view / Không đủ điều kiện FYP',
                                24
                              ),
                            'Đã gắn cờ cảnh báo FYP và tạm dừng kênh 24h để kiểm tra nội dung.'
                          )
                        }
                        className="inline-flex items-center gap-1 rounded border border-rose-500/40 px-2.5 py-1 text-rose-300 hover:bg-rose-950/30 disabled:opacity-50"
                      >
                        <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                        Báo 0-view / FYP
                      </button>
                    ) : (
                      <span className="text-rose-400 font-medium">Đã gắn cờ FYP</span>
                    )}
                  </div>
                ) : null}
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
          })}
        </div>
      )}
    </div>
  )
}
