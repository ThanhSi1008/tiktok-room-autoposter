import { useState } from 'react'
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  ExternalLink,
  Laptop,
  PauseCircle,
  PlayCircle,
  Plus,
  ShieldAlert,
  Trash2,
} from 'lucide-react'
import {
  api,
  formatLocalTime,
  type HealthLog,
  type PublishMode,
  type SystemStatus,
  type TikTokAccount,
} from '../api/client'

interface Props {
  systemStatus: SystemStatus | null
  accounts: TikTokAccount[]
  onRefresh: () => Promise<void>
}

export function DashboardPage({ systemStatus, accounts, onRefresh }: Props) {
  const [sandboxName, setSandboxName] = useState('')
  const [sandboxDistrict, setSandboxDistrict] = useState('Quận Bình Thạnh')
  const [sandboxMode, setSandboxMode] = useState<PublishMode>('WEB_STUDIO_HANDOFF')
  const [localWebName, setLocalWebName] = useState('')
  const [localWebDistrict, setLocalWebDistrict] = useState('Quận Bình Thạnh')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const [selectedLogsAccount, setSelectedLogsAccount] = useState<string | null>(null)
  const [healthLogs, setHealthLogs] = useState<HealthLog[]>([])
  const [resumeStages, setResumeStages] = useState<Record<string, 'WARMUP' | 'ESTABLISHED'>>({})

  function getDefaultResumeStage(acc: TikTokAccount): 'WARMUP' | 'ESTABLISHED' {
    return acc.daily_post_cap <= 1 ? 'WARMUP' : 'ESTABLISHED'
  }

  async function handleStartOAuth(mode: 'INBOX_DRAFT' | 'DIRECT_POST') {
    setFeedback(null)
    try {
      const res = await api.startTikTokOAuth(mode, sandboxDistrict)
      window.location.href = res.authorize_url
    } catch (err) {
      setFeedback({ type: 'err', text: (err as Error).message })
    }
  }

  async function handleCreateSandbox(e: React.FormEvent) {
    e.preventDefault()
    if (!sandboxName.trim()) return
    setBusy(true)
    setFeedback(null)
    try {
      await api.createDemoAccount({
        nickname: sandboxName.trim(),
        district_focus: sandboxDistrict.trim(),
        publish_mode: sandboxMode,
        warmup_stage: 'WARMUP',
        ...(sandboxMode === 'WEB_STUDIO_HANDOFF' ? { is_local_web: true } : {}),
      })
      setSandboxName('')
      setFeedback({
        type: 'ok',
        text:
          sandboxMode === 'WEB_STUDIO_HANDOFF'
            ? 'Đã tạo kênh PC Web Studio Handoff ($0 — chế độ Warmup 1 bài/ngày).'
            : 'Đã tạo kênh Sandbox cục bộ (chế độ Warmup 1 bài/ngày).',
      })
      await onRefresh()
    } catch (err) {
      setFeedback({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function handleCreateLocalWebChannel(e: React.FormEvent) {
    e.preventDefault()
    const nickname = localWebName.trim() || `Kênh Web Studio (${localWebDistrict.trim() || 'HCM'})`
    setBusy(true)
    setFeedback(null)
    try {
      await api.createDemoAccount({
        nickname,
        district_focus: localWebDistrict.trim() || 'Quận Bình Thạnh',
        publish_mode: 'WEB_STUDIO_HANDOFF',
        warmup_stage: 'WARMUP',
        is_local_web: true,
      })
      setLocalWebName('')
      setFeedback({
        type: 'ok',
        text: `Đã tạo kênh "$0 PC Web Studio Handoff" (${nickname}) — không cần API Key, sẵn sàng bàn giao lên TikTok Studio Web.`,
      })
      await onRefresh()
    } catch (err) {
      setFeedback({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function handleTogglePause(acc: TikTokAccount) {
    const isPaused = acc.warmup_stage === 'PAUSED' || !acc.health_allowed
    const targetStage = resumeStages[acc.id] ?? getDefaultResumeStage(acc)
    setBusy(true)
    setFeedback(null)
    try {
      if (isPaused) {
        const resumed = await api.resumeAccount(acc.id, targetStage)
        setResumeStages((prev) => {
          if (!(acc.id in prev)) return prev
          const next = { ...prev }
          delete next[acc.id]
          return next
        })
        setFeedback({
          type: 'ok',
          text: `Đã khôi phục kênh "${acc.nickname}" ở giai đoạn ${resumed.warmup_stage} (${resumed.daily_post_cap} bài/ngày).`,
        })
      } else {
        await api.pauseAccount(acc.id, 24, 'Tạm dừng thủ công từ Dashboard.')
        setFeedback({
          type: 'ok',
          text: `Đã tạm dừng kênh "${acc.nickname}" trong 24h.`,
        })
      }
      await onRefresh()
      if (selectedLogsAccount === acc.id) {
        try {
          const logs = await api.getHealthLogs(acc.id)
          setHealthLogs(logs)
        } catch {
          // keep existing logs if refresh fails
        }
      }
    } catch (err) {
      setFeedback({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function handleDeleteAccount(acc: TikTokAccount) {
    if (!window.confirm(`Xóa kênh ${acc.nickname} khỏi hệ thống?`)) return
    setBusy(true)
    setFeedback(null)
    try {
      await api.deleteAccount(acc.id)
      if (selectedLogsAccount === acc.id) {
        setSelectedLogsAccount(null)
        setHealthLogs([])
      }
      setFeedback({ type: 'ok', text: `Đã xóa kênh "${acc.nickname}".` })
      await onRefresh()
    } catch (err) {
      setFeedback({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function handleStageOrModeChange(acc: TikTokAccount, patch: Partial<TikTokAccount>) {
    setFeedback(null)
    try {
      await api.updateAccount(acc.id, patch)
      await onRefresh()
    } catch (err) {
      setFeedback({ type: 'err', text: (err as Error).message })
    }
  }

  async function handleShowLogs(accountId: string) {
    if (selectedLogsAccount === accountId) {
      setSelectedLogsAccount(null)
      return
    }
    setFeedback(null)
    try {
      const logs = await api.getHealthLogs(accountId)
      setHealthLogs(logs)
      setSelectedLogsAccount(accountId)
    } catch (err) {
      setFeedback({ type: 'err', text: `Không tải được nhật ký sức khỏe: ${(err as Error).message}` })
    }
  }

  return (
    <div className="space-y-6">
      {/* System Status Banner */}
      <section aria-label="Trạng thái hạ tầng cục bộ" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <p className="text-xs text-slate-400">FFmpeg / Chuẩn hóa Video</p>
          <p className="mt-1 flex items-center gap-2 text-sm font-semibold">
            <CheckCircle2
              className={`h-4 w-4 ${systemStatus?.ffmpeg_available ? 'text-emerald-400' : 'text-rose-400'}`}
              aria-hidden="true"
            />
            {systemStatus?.ffmpeg_available ? 'Sẵn sàng (H.264 + faststart)' : 'Chưa tìm thấy FFmpeg'}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <p className="text-xs text-slate-400">TikTok OAuth v2 API</p>
          <p className="mt-1 text-sm font-semibold text-slate-100">
            {systemStatus?.tiktok_oauth_configured ? 'Đã cấu hình Client Key' : 'Chưa nhập Key (.env)'}
          </p>
          <p className="text-[11px] text-slate-400 mt-0.5">
            Direct Post Audit: {systemStatus?.tiktok_direct_post_audited ? 'Đã bật Public' : 'Dùng Inbox Draft'}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <p className="text-xs text-slate-400">Thông báo Telegram / Webhook</p>
          <p className="mt-1 text-sm font-semibold text-slate-100">
            {systemStatus?.notifier_configured ? 'Đang bật đẩy caption về máy' : 'Chưa cấu hình (tùy chọn)'}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <p className="text-xs text-slate-400">Múi giờ xếp lịch</p>
          <p className="mt-1 text-sm font-semibold text-emerald-300">
            {systemStatus?.timezone ?? 'Asia/Ho_Chi_Minh'}
          </p>
          <p className="text-[11px] text-slate-400 mt-0.5">Khung giờ vàng + Jitter ngẫu nhiên</p>
        </div>
      </section>

      {feedback ? (
        <div
          role="status"
          aria-live="polite"
          className={`rounded-lg border px-4 py-3 text-sm break-words [overflow-wrap:anywhere] ${
            feedback.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {feedback.text}
        </div>
      ) : null}

      {/* Connect Official TikTok, $0 PC Web Studio Handoff, or Local Sandbox */}
      <section className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <form
          onSubmit={handleCreateLocalWebChannel}
          aria-labelledby="local-web-heading"
          className="rounded-xl border border-violet-500/45 bg-gradient-to-br from-slate-900/95 via-slate-900/90 to-violet-950/30 p-5 space-y-3"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 id="local-web-heading" className="text-base font-semibold text-violet-100 flex items-center gap-2">
              <Laptop className="h-4 w-4 text-violet-400 shrink-0" aria-hidden="true" />
              $0 PC Web Studio Handoff
            </h2>
            <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
              $0 mãi mãi
            </span>
          </div>
          <p className="text-xs text-slate-300 leading-relaxed">
            Không cần TikTok API Key hay Audit. Chạy đủ Anti-Spam 5 lớp + FFmpeg sạch trên máy, sau đó kéo thả
            và hẹn lịch Public (<strong>15 phút – 10 ngày</strong>) trực tiếp trên TikTok Studio Web chính chủ.
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div>
              <label htmlFor="lw-name" className="block text-xs text-slate-400 mb-1">
                Tên kênh TikTok
              </label>
              <input
                id="lw-name"
                name="local_web_nickname"
                value={localWebName}
                onChange={(e) => setLocalWebName(e.target.value)}
                placeholder="VD: Trọ Xinh Bình Thạnh"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              />
            </div>
            <div>
              <label htmlFor="lw-district" className="block text-xs text-slate-400 mb-1">
                Quận trọng tâm
              </label>
              <input
                id="lw-district"
                name="local_web_district"
                value={localWebDistrict}
                onChange={(e) => setLocalWebDistrict(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-2 text-sm font-semibold text-white hover:bg-violet-500 disabled:opacity-50"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            Tạo kênh PC Web Studio ($0)
          </button>
        </form>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 space-y-3">
          <h2 className="text-base font-semibold text-slate-100">Kết nối kênh TikTok chính thức (OAuth v2 PKCE)</h2>
          <p className="text-xs text-slate-400 leading-relaxed">
            Sử dụng Content Posting API chính thống (không dùng trình duyệt giả lập). Token được mã hóa Fernet và
            tự động xoay vòng refresh token an toàn.
          </p>
          <div className="flex flex-wrap gap-2.5 pt-1">
            <button
              type="button"
              onClick={() => handleStartOAuth('INBOX_DRAFT')}
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500"
            >
              <ExternalLink className="h-4 w-4" aria-hidden="true" />
              Kết nối chế độ Inbox Draft (Khuyến nghị)
            </button>
            <button
              type="button"
              onClick={() => handleStartOAuth('DIRECT_POST')}
              className="inline-flex items-center gap-2 rounded-lg border border-cyan-500/40 bg-cyan-950/30 px-4 py-2 text-sm font-medium text-cyan-200 hover:bg-cyan-900/40"
            >
              <ExternalLink className="h-4 w-4" aria-hidden="true" />
              Kết nối Direct Post
            </button>
          </div>
        </div>

        <form
          onSubmit={handleCreateSandbox}
          aria-labelledby="sandbox-heading"
          className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 space-y-3"
        >
          <h2 id="sandbox-heading" className="text-base font-semibold text-slate-100">
            Tạo kênh Sandbox cục bộ (Test toàn bộ luồng Anti-Spam ngay)
          </h2>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
              <label htmlFor="sb-name" className="block text-xs text-slate-400 mb-1">
                Tên kênh *
              </label>
              <input
                id="sb-name"
                name="nickname"
                required
                value={sandboxName}
                onChange={(e) => setSandboxName(e.target.value)}
                placeholder="VD: Review Trọ Bình Thạnh"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              />
            </div>
            <div>
              <label htmlFor="sb-district" className="block text-xs text-slate-400 mb-1">
                Quận trọng tâm
              </label>
              <input
                id="sb-district"
                name="district_focus"
                value={sandboxDistrict}
                onChange={(e) => setSandboxDistrict(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              />
            </div>
            <div>
              <label htmlFor="sb-mode" className="block text-xs text-slate-400 mb-1">
                Chế độ
              </label>
              <select
                id="sb-mode"
                name="publish_mode"
                value={sandboxMode}
                onChange={(e) => setSandboxMode(e.target.value as PublishMode)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              >
                <option value="WEB_STUDIO_HANDOFF">PC Web Studio ($0)</option>
                <option value="INBOX_DRAFT">Inbox Draft</option>
                <option value="DIRECT_POST">Direct Post</option>
              </select>
            </div>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-100 px-3.5 py-2 text-sm font-semibold text-slate-950 hover:bg-white disabled:opacity-50"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            Tạo kênh cục bộ
          </button>
        </form>
      </section>

      {/* Connected Accounts Health Cards */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-slate-100 flex items-center gap-2">
          <Activity className="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
          Danh sách Kênh &amp; Bảo vệ Circuit Breaker ({accounts.length})
        </h2>

        {accounts.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
            Chưa có kênh TikTok nào. Hãy kết nối OAuth v2 hoặc tạo 1 kênh Sandbox ở trên để bắt đầu.
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {accounts.map((acc) => {
              const isPaused = acc.warmup_stage === 'PAUSED' || !acc.health_allowed
              const effectiveCap = acc.warmup_stage === 'WARMUP' ? 1 : acc.daily_post_cap
              return (
                <article
                  key={acc.id}
                  className={`rounded-xl border p-4 space-y-3 ${
                    isPaused
                      ? 'border-rose-500/50 bg-rose-950/15'
                      : 'border-slate-800 bg-slate-900/80'
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="flex-[1_1_220px] min-w-0 max-w-full">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-semibold text-slate-100 break-words [overflow-wrap:anywhere]">
                          {acc.nickname}
                        </h3>
                        {acc.is_local_web ? (
                          <span className="rounded border border-violet-500/40 bg-violet-500/20 px-2 py-0.5 text-[11px] font-medium text-violet-200">
                            local_web • $0
                          </span>
                        ) : null}
                        {acc.is_sandbox ? (
                          <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                            Sandbox
                          </span>
                        ) : null}
                        {acc.publish_mode === 'WEB_STUDIO_HANDOFF' ? (
                          <span className="rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-200">
                            Web Studio $0
                          </span>
                        ) : null}
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            isPaused
                              ? 'bg-rose-500/20 text-rose-300'
                              : acc.warmup_stage === 'WARMUP'
                                ? 'bg-amber-500/20 text-amber-300'
                                : 'bg-emerald-500/20 text-emerald-300'
                          }`}
                        >
                          {acc.warmup_stage}
                        </span>
                      </div>
                      <p className="text-xs text-slate-400 mt-0.5 break-words">
                        Khu vực: {acc.district_focus || 'Đa khu vực'} • Giãn cách tối thiểu: {acc.min_gap_minutes} phút
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center justify-end gap-1.5 max-w-full">
                      {isPaused ? (
                        <select
                          aria-label={`Chọn giai đoạn khôi phục cho ${acc.nickname}`}
                          value={resumeStages[acc.id] ?? getDefaultResumeStage(acc)}
                          disabled={busy}
                          onChange={(e) =>
                            setResumeStages((prev) => ({
                              ...prev,
                              [acc.id]: e.target.value as 'WARMUP' | 'ESTABLISHED',
                            }))
                          }
                          className="max-w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200"
                        >
                          <option value="WARMUP">WARMUP (1 bài/ngày)</option>
                          <option value="ESTABLISHED">
                            ESTABLISHED ({Math.max(2, acc.daily_post_cap)} bài/ngày)
                          </option>
                        </select>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => handleTogglePause(acc)}
                        disabled={busy}
                        className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium disabled:opacity-50 ${
                          isPaused
                            ? 'bg-emerald-600 text-white hover:bg-emerald-500'
                            : 'border border-amber-500/40 text-amber-300 hover:bg-amber-950/40'
                        }`}
                      >
                        {isPaused ? (
                          <>
                            <PlayCircle className="h-3.5 w-3.5" aria-hidden="true" />
                            Resume
                          </>
                        ) : (
                          <>
                            <PauseCircle className="h-3.5 w-3.5" aria-hidden="true" />
                            Tạm dừng
                          </>
                        )}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Xóa kênh ${acc.nickname}`}
                        onClick={() => handleDeleteAccount(acc)}
                        className="rounded-lg border border-slate-700 p-1.5 text-slate-400 hover:text-rose-400 disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>

                  {isPaused ? (
                    <div className="flex items-start gap-2 rounded-lg bg-rose-950/40 border border-rose-500/30 p-2.5 text-xs text-rose-200">
                      <AlertOctagon className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" aria-hidden="true" />
                      <div className="min-w-0 flex-1 break-words [overflow-wrap:anywhere]">
                        <p className="font-medium">Circuit Breaker đang khóa đăng tự động</p>
                        <p>{acc.pause_reason || acc.health_reason}</p>
                        {acc.paused_until ? <p className="text-rose-300/80">Tới: {formatLocalTime(acc.paused_until)}</p> : null}
                      </div>
                    </div>
                  ) : null}

                  <div className="grid grid-cols-3 gap-2 text-xs">
                    <div className="rounded-lg bg-slate-950/70 p-2.5 border border-slate-800">
                      <span className="text-slate-400 block">Bài hôm nay</span>
                      <span className="text-sm font-semibold text-slate-100">
                        {acc.today_posts} / {effectiveCap}
                      </span>
                    </div>
                    <div className="rounded-lg bg-slate-950/70 p-2.5 border border-slate-800">
                      <span className="text-slate-400 block">Nháp chờ (24h)</span>
                      <span className="text-sm font-semibold text-slate-100">
                        {acc.pending_drafts_24h} / {systemStatus?.max_pending_inbox_drafts_24h ?? 4}
                      </span>
                    </div>
                    <div className="rounded-lg bg-slate-950/70 p-2.5 border border-slate-800">
                      <span className="text-slate-400 block">Lỗi liên tiếp</span>
                      <span
                        className={`text-sm font-semibold ${
                          acc.consecutive_failures > 0 ? 'text-amber-300' : 'text-emerald-400'
                        }`}
                      >
                        {acc.consecutive_failures} / 2
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs">
                    <div className="flex flex-wrap items-center gap-2 max-w-full">
                      <select
                        aria-label={`Chế độ đăng của ${acc.nickname}`}
                        value={acc.publish_mode}
                        onChange={(e) =>
                          handleStageOrModeChange(acc, {
                            publish_mode: e.target.value as PublishMode,
                          })
                        }
                        className="max-w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                      >
                        <option value="INBOX_DRAFT">Mode A: Inbox Draft</option>
                        <option value="DIRECT_POST">Mode B: Direct Post</option>
                        <option value="WEB_STUDIO_HANDOFF">Mode C: PC Web Studio Handoff ($0)</option>
                      </select>

                      {!isPaused ? (
                        <select
                          aria-label={`Giai đoạn warmup của ${acc.nickname}`}
                          value={acc.warmup_stage}
                          onChange={(e) =>
                            handleStageOrModeChange(acc, {
                              warmup_stage: e.target.value as 'WARMUP' | 'ESTABLISHED',
                              daily_post_cap: e.target.value === 'WARMUP' ? 1 : Math.max(2, acc.daily_post_cap),
                            })
                          }
                          className="max-w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                        >
                          <option value="WARMUP">Warmup (1 bài/ngày)</option>
                          <option value="ESTABLISHED">Ổn định (2–3 bài/ngày)</option>
                        </select>
                      ) : null}
                    </div>

                    <button
                      type="button"
                      onClick={() => handleShowLogs(acc.id)}
                      className="text-cyan-300 hover:underline inline-flex items-center gap-1"
                    >
                      <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                      Nhật ký sức khỏe
                    </button>
                  </div>

                  {selectedLogsAccount === acc.id ? (
                    <div className="rounded-lg bg-slate-950 p-3 border border-slate-800 space-y-1.5 text-xs">
                      {healthLogs.length === 0 ? (
                        <p className="text-slate-500">Chưa có sự kiện nào được ghi nhận.</p>
                      ) : (
                        healthLogs.slice(0, 8).map((log) => (
                          <div key={log.id} className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-900 pb-1">
                            <span className="flex-[1_1_180px] min-w-0 max-w-full text-slate-300 break-words [overflow-wrap:anywhere]">
                              <strong className="text-slate-100">[{log.event_type}]</strong> {log.detail}
                            </span>
                            <span className="text-slate-500 shrink-0">{formatLocalTime(log.created_at)}</span>
                          </div>
                        ))
                      )}
                    </div>
                  ) : null}
                </article>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}
