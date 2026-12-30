import { useEffect, useMemo, useState } from 'react'
import { AlertOctagon, CalendarClock, Film, Info, Laptop, Send, Sparkles, UploadCloud } from 'lucide-react'
import {
  api,
  formatLocalTime,
  type CaptionLintResult,
  type CreatorInfo,
  type PublishMode,
  type ReviewAngleOption,
  type Room,
  type SlotPlanPreview,
  type SystemStatus,
  type TikTokAccount,
  type VideoAsset,
} from '../api/client'
import { AntiSpamScorecard } from '../components/AntiSpamScorecard'
import { CaptionLinterEditor } from '../components/CaptionLinterEditor'
import { TikTokDirectPostConsentForm } from '../components/TikTokDirectPostConsentForm'

interface Props {
  accounts: TikTokAccount[]
  rooms: Room[]
  videos: VideoAsset[]
  systemStatus: SystemStatus | null
  onRefresh: () => Promise<void>
  onNavigateQueue: () => void
}

export function StudioComposerPage({
  accounts,
  rooms,
  videos,
  systemStatus,
  onRefresh,
  onNavigateQueue,
}: Props) {
  const availableRooms = useMemo(() => rooms.filter((r) => r.status === 'AVAILABLE'), [rooms])
  const [selectedRoomId, setSelectedRoomId] = useState(availableRooms[0]?.id ?? '')
  const [selectedVideoId, setSelectedVideoId] = useState('')
  const [selectedAccountId, setSelectedAccountId] = useState(accounts[0]?.id ?? '')
  const [publishMode, setPublishMode] = useState<PublishMode>(accounts[0]?.publish_mode ?? 'INBOX_DRAFT')

  const [uploading, setUploading] = useState(false)
  const [angles, setAngles] = useState<ReviewAngleOption[]>([])
  const [selectedAngle, setSelectedAngle] = useState('')
  const [caption, setCaption] = useState('')
  const [useLlm, setUseLlm] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [lintResult, setLintResult] = useState<CaptionLintResult | null>(null)

  // TikTok Direct Post UX Guidelines state (all defaults strictly compliant!)
  const [creatorInfo, setCreatorInfo] = useState<CreatorInfo | null>(null)
  const [loadingCreatorInfo, setLoadingCreatorInfo] = useState(false)
  const [privacyLevel, setPrivacyLevel] = useState('') // NEVER pre-select!
  const [allowComment, setAllowComment] = useState(false)
  const [allowDuet, setAllowDuet] = useState(false)
  const [allowStitch, setAllowStitch] = useState(false)
  const [isCommercial, setIsCommercial] = useState(false)
  const [brandOrganic, setBrandOrganic] = useState(false)
  const [brandContent, setBrandContent] = useState(false)
  const [musicConsent, setMusicConsent] = useState(false)

  const [slotPreview, setSlotPreview] = useState<SlotPlanPreview | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  useEffect(() => {
    api.listAngles().then(setAngles).catch(() => {})
  }, [])

  useEffect(() => {
    if (selectedRoomId && !availableRooms.some((r) => r.id === selectedRoomId)) {
      setSelectedRoomId(availableRooms[0]?.id ?? '')
      setSelectedVideoId('')
    } else if (!selectedRoomId && availableRooms[0]) {
      setSelectedRoomId(availableRooms[0].id)
    }
  }, [availableRooms, selectedRoomId])

  useEffect(() => {
    if (selectedAccountId && !accounts.some((a) => a.id === selectedAccountId)) {
      const next = accounts[0]
      setSelectedAccountId(next?.id ?? '')
      if (next) setPublishMode(next.publish_mode)
      setSlotPreview(null)
    } else if (!selectedAccountId && accounts[0]) {
      setSelectedAccountId(accounts[0].id)
      setPublishMode(accounts[0].publish_mode)
    }
  }, [accounts, selectedAccountId])

  // Sync creator_info whenever Direct Post mode + account changes
  useEffect(() => {
    if (!selectedAccountId || publishMode !== 'DIRECT_POST') {
      setCreatorInfo(null)
      return
    }
    let active = true
    setCreatorInfo(null)
    setLoadingCreatorInfo(true)
    setPrivacyLevel('') // Reset to force explicit user selection per TikTok UX Guidelines
    api
      .getCreatorInfo(selectedAccountId)
      .then((info) => {
        if (active) setCreatorInfo(info)
      })
      .catch((err) => {
        if (active) setBanner({ type: 'err', text: `Không lấy được creator_info: ${(err as Error).message}` })
      })
      .finally(() => {
        if (active) setLoadingCreatorInfo(false)
      })
    return () => {
      active = false
    }
  }, [selectedAccountId, publishMode])

  // Debounced live caption lint
  useEffect(() => {
    if (!caption.trim()) {
      setLintResult(null)
      return
    }
    let active = true
    const timer = setTimeout(() => {
      api
        .lintCaption({
          caption,
          account_id: selectedAccountId || undefined,
          room_id: selectedRoomId || undefined,
        })
        .then((res) => {
          if (active) setLintResult(res)
        })
        .catch(() => {})
    }, 350)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [caption, selectedAccountId, selectedRoomId])

  const roomVideos = videos.filter((v) => v.room_id === selectedRoomId)
  const activeVideo = roomVideos.find((v) => v.id === selectedVideoId) ?? roomVideos[0] ?? null

  async function handleVideoUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file || !selectedRoomId) return
    setUploading(true)
    setBanner(null)
    try {
      const uploaded = await api.uploadVideo(selectedRoomId, file)
      await onRefresh()
      setSelectedVideoId(uploaded.id)
      setBanner({
        type: uploaded.qa_status === 'BLOCK' ? 'err' : 'ok',
        text:
          uploaded.qa_status === 'BLOCK'
            ? 'Video bị Anti-Spam Scorecard chặn (BLOCK). Xem chi tiết các lỗi màu đỏ bên dưới.'
            : 'Đã phân tích Anti-Spam & chuẩn hóa video sạch bằng FFmpeg.',
      })
    } catch (err) {
      setBanner({ type: 'err', text: (err as Error).message })
    } finally {
      setUploading(false)
      e.target.value = ''
    }
  }

  async function handleGenerateCaption() {
    if (!selectedRoomId) return
    setGenerating(true)
    setBanner(null)
    try {
      const res = await api.generateCaption({
        room_id: selectedRoomId,
        account_id: selectedAccountId || undefined,
        angle: selectedAngle || undefined,
        use_llm: useLlm,
      })
      setCaption(res.caption)
      setSelectedAngle(res.angle)
      setLintResult(res.lint)
    } catch (err) {
      setBanner({ type: 'err', text: (err as Error).message })
    } finally {
      setGenerating(false)
    }
  }

  async function handlePreviewSlot() {
    if (!selectedAccountId) return
    setBanner(null)
    try {
      const plan = await api.planSlot(selectedAccountId, publishMode)
      setSlotPreview(plan)
    } catch (err) {
      setBanner({ type: 'err', text: (err as Error).message })
    }
  }

  async function submitJob(prepareImmediately: boolean) {
    if (!activeVideo || !selectedAccountId) {
      setBanner({ type: 'err', text: 'Hãy chọn kênh TikTok và tải lên 1 video hợp lệ trước.' })
      return
    }
    const derivedHashtags = Array.from(new Set(caption.match(/#[\w\u00C0-\u1EF9]+/g) ?? []))
    const isDirectPost = publishMode === 'DIRECT_POST'
    const isWebHandoff = publishMode === 'WEB_STUDIO_HANDOFF'
    setSubmitting(true)
    setBanner(null)
    try {
      await api.createJob({
        account_id: selectedAccountId,
        video_asset_id: activeVideo.id,
        caption_text: caption,
        hashtags: derivedHashtags,
        review_angle: selectedAngle || 'HONEST_PROS_CONS',
        publish_mode: publishMode,
        privacy_level: isDirectPost ? privacyLevel : '',
        disable_comment: isDirectPost ? !allowComment : false,
        disable_duet: isDirectPost ? !allowDuet : false,
        disable_stitch: isDirectPost ? !allowStitch : false,
        is_commercial_content: isDirectPost ? isCommercial : false,
        brand_organic_toggle: isDirectPost ? brandOrganic : false,
        brand_content_toggle: isDirectPost ? brandContent : false,
        music_consent_accepted: isDirectPost ? musicConsent : false,
        scheduled_at: slotPreview?.scheduled_at_utc ?? null,
        ...(isWebHandoff ? { prepare_immediately: prepareImmediately } : {}),
      })
      await onRefresh()
      setBanner({
        type: 'ok',
        text:
          isWebHandoff && prepareImmediately
            ? 'Đã chuẩn bị xong gói bàn giao TikTok Studio Web (READY_FOR_WEB_STUDIO)!'
            : 'Đã đưa video vào hàng đợi đăng an toàn!',
      })
      setSlotPreview(null)
      onNavigateQueue()
    } catch (err) {
      setBanner({ type: 'err', text: (err as Error).message })
    } finally {
      setSubmitting(false)
    }
  }

  async function handleSubmitJob(e: React.FormEvent) {
    e.preventDefault()
    await submitJob(false)
  }

  const selectedAccount = accounts.find((a) => a.id === selectedAccountId) ?? null
  const selectedAccountPaused = Boolean(
    selectedAccount && (selectedAccount.warmup_stage === 'PAUSED' || !selectedAccount.health_allowed)
  )
  const videoBlocked = activeVideo?.qa_status === 'BLOCK'
  const captionBlocked = lintResult?.status === 'BLOCK'
  const directPostIncomplete =
    publishMode === 'DIRECT_POST' &&
    (!creatorInfo ||
      loadingCreatorInfo ||
      !privacyLevel ||
      !musicConsent ||
      (isCommercial && !brandOrganic && !brandContent) ||
      (brandContent && privacyLevel === 'SELF_ONLY'))
  const submitDisabled =
    submitting ||
    !activeVideo ||
    !selectedAccountId ||
    selectedAccountPaused ||
    !caption.trim() ||
    videoBlocked ||
    captionBlocked ||
    directPostIncomplete

  return (
    <form onSubmit={handleSubmitJob} aria-label="Studio kiểm duyệt và xếp lịch đăng video" className="space-y-6">
      {banner ? (
        <div
          role="status"
          aria-live="polite"
          className={`rounded-lg border px-4 py-3 text-sm break-words [overflow-wrap:anywhere] ${
            banner.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {banner.text}
        </div>
      ) : null}

      {/* Step 1: Select Room & Upload Video */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
        <h2 className="text-base font-semibold text-slate-100 flex items-center gap-2">
          <Film className="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
          Bước 1: Chọn Phòng &amp; Kiểm duyệt Video (Anti-Duplicate + FFmpeg)
        </h2>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="min-w-0">
            <label htmlFor="studio-room-select" className="block text-xs text-slate-300 mb-1.5">
              Chọn phòng đang còn trống *
            </label>
            <select
              id="studio-room-select"
              required
              value={selectedRoomId}
              onChange={(e) => {
                setSelectedRoomId(e.target.value)
                setSelectedVideoId('')
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            >
              <option value="" disabled>
                -- Chọn mã phòng --
              </option>
              {availableRooms.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.room_code} — {r.district} ({(r.price_vnd / 1_000_000).toFixed(1)}tr)
                  {r.cooldown_remaining_days > 0 ? ` [Cooldown ${r.cooldown_remaining_days}d]` : ''}
                </option>
              ))}
            </select>
          </div>

          <div>
            <span className="block text-xs text-slate-300 mb-1.5">Tải lên video review (.mp4 / .mov)</span>
            <label className="flex items-center justify-center gap-2 rounded-lg border border-dashed border-emerald-500/50 bg-emerald-950/15 px-4 py-2 text-sm font-medium text-emerald-200 hover:bg-emerald-950/30 cursor-pointer">
              <UploadCloud className="h-4 w-4" aria-hidden="true" />
              {uploading ? 'Đang chạy FFmpeg & kiểm tra trùng lặp...' : 'Chọn file video để phân tích'}
              <input
                type="file"
                accept=".mp4,.mov,.m4v,.webm,.mkv"
                disabled={!selectedRoomId || uploading}
                onChange={handleVideoUpload}
                className="visually-hidden"
              />
            </label>
          </div>
        </div>

        {roomVideos.length > 1 ? (
          <div>
            <label htmlFor="studio-video-select" className="block text-xs text-slate-400 mb-1">
              Hoặc chọn video đã tải của phòng này
            </label>
            <select
              id="studio-video-select"
              value={activeVideo?.id ?? ''}
              onChange={(e) => setSelectedVideoId(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            >
              {roomVideos.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.original_filename} ({v.qa_status} • {v.duration_sec}s)
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {activeVideo ? <AntiSpamScorecard video={activeVideo} /> : null}
      </section>

      {/* Step 2: Caption Studio & Live Policy Linter */}
      <section className="space-y-2">
        <h2 className="text-base font-semibold text-slate-100">
          Bước 2: Soạn &amp; Kiểm duyệt Caption tiếng Việt (Chặn SĐT, Zalo, lặp mẫu)
        </h2>
        <CaptionLinterEditor
          caption={caption}
          onCaptionChange={setCaption}
          selectedAngle={selectedAngle}
          onAngleChange={setSelectedAngle}
          angles={angles}
          onGenerate={handleGenerateCaption}
          generating={generating}
          lintResult={lintResult}
          llmConfigured={Boolean(systemStatus?.llm_configured)}
          useLlm={useLlm}
          onUseLlmChange={setUseLlm}
        />
      </section>

      {/* Step 3: Target Channel, TikTok UX Form & Smart Jitter Scheduler */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
        <h2 className="text-base font-semibold text-slate-100 flex items-center gap-2">
          <CalendarClock className="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
          Bước 3: Chọn Kênh, Chế độ đăng &amp; Khung giờ vàng tự nhiên
        </h2>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="min-w-0">
            <label htmlFor="studio-account-select" className="block text-xs text-slate-300 mb-1.5">
              Kênh TikTok đích *
            </label>
            <select
              id="studio-account-select"
              required
              value={selectedAccountId}
              onChange={(e) => {
                const accId = e.target.value
                setSelectedAccountId(accId)
                const found = accounts.find((a) => a.id === accId)
                if (found) setPublishMode(found.publish_mode)
                setSlotPreview(null)
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            >
              <option value="" disabled>
                -- Chọn kênh TikTok --
              </option>
              {accounts.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {acc.nickname} ({acc.warmup_stage} • {acc.publish_mode})
                </option>
              ))}
            </select>
          </div>

          <fieldset className="min-w-0">
            <legend className="text-xs text-slate-300 mb-1.5">Phương thức đẩy lên TikTok</legend>
            <div className="flex flex-col sm:flex-row sm:flex-wrap gap-3 pt-1 text-sm">
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="radio"
                  name="publish_mode"
                  value="WEB_STUDIO_HANDOFF"
                  checked={publishMode === 'WEB_STUDIO_HANDOFF'}
                  onChange={() => {
                    setPublishMode('WEB_STUDIO_HANDOFF')
                    setSlotPreview(null)
                  }}
                  className="accent-violet-500"
                />
                <span className="text-violet-200 font-medium">
                  PC Web Studio Handoff ($0 — Kéo thả lên web chính chủ)
                </span>
              </label>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="radio"
                  name="publish_mode"
                  value="INBOX_DRAFT"
                  checked={publishMode === 'INBOX_DRAFT'}
                  onChange={() => {
                    setPublishMode('INBOX_DRAFT')
                    setSlotPreview(null)
                  }}
                  className="accent-emerald-500"
                />
                <span>Inbox Draft (chạy ngay kênh Public)</span>
              </label>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="radio"
                  name="publish_mode"
                  value="DIRECT_POST"
                  checked={publishMode === 'DIRECT_POST'}
                  onChange={() => {
                    setPublishMode('DIRECT_POST')
                    setSlotPreview(null)
                  }}
                  className="accent-cyan-500"
                />
                <span>Direct Post (cần Audit)</span>
              </label>
            </div>
          </fieldset>
        </div>

        {selectedAccountPaused && selectedAccount ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-lg border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-200"
          >
            <AlertOctagon className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" aria-hidden="true" />
            <div className="min-w-0 flex-1 break-words [overflow-wrap:anywhere]">
              <p className="font-semibold">
                Circuit Breaker đang tạm khóa kênh &ldquo;{selectedAccount.nickname}&rdquo;
              </p>
              <p>{selectedAccount.pause_reason || selectedAccount.health_reason}</p>
              {selectedAccount.paused_until ? (
                <p className="text-rose-300/80 mt-0.5">
                  Tạm dừng tới: {formatLocalTime(selectedAccount.paused_until)} — Hãy khôi phục ở tab Kênh &amp; Sức khỏe trước khi xếp lịch.
                </p>
              ) : null}
            </div>
          </div>
        ) : null}

        {publishMode === 'WEB_STUDIO_HANDOFF' ? (
          <div className="flex items-start gap-3 rounded-xl border border-violet-500/40 bg-violet-950/25 p-4 text-xs text-violet-100">
            <Laptop className="h-5 w-5 text-violet-300 shrink-0 mt-0.5" aria-hidden="true" />
            <div className="space-y-1.5 min-w-0 flex-1">
              <p className="font-semibold text-sm text-violet-100 flex items-center gap-1.5">
                <Info className="h-4 w-4 text-emerald-300 shrink-0" aria-hidden="true" />
                Quy chuẩn TikTok Studio Web ($0 — Không dùng Bot / Không cần API Key)
              </p>
              <ul className="space-y-1 text-violet-200/90 list-disc pl-4">
                <li>
                  <strong>Khung giờ hẹn lịch hợp lệ:</strong> tối thiểu{' '}
                  <strong>+{systemStatus?.web_studio_min_schedule_minutes ?? 15} phút</strong> từ hiện tại và tối đa{' '}
                  <strong>+{systemStatus?.web_studio_max_schedule_days ?? 10} ngày</strong> tới.
                </li>
                <li>
                  <strong>Quyền xem khuyến nghị:</strong>{' '}
                  <span className="text-emerald-300 font-semibold">Everyone (Công khai)</span> để thuật toán TikTok
                  Studio Web cho phép Schedule trước 15 phút – 10 ngày và phân phối FYP bình thường.
                </li>
                <li>
                  Video vẫn được chạy đủ Anti-Spam 5 lớp, chuẩn hóa FFmpeg sạch, gán Golden Slot + Jitter + Multi-Account
                  Stagger và bảo toàn Room Cooldown / Daily Cap.
                </li>
              </ul>
            </div>
          </div>
        ) : null}

        {publishMode === 'DIRECT_POST' ? (
          <TikTokDirectPostConsentForm
            creatorInfo={creatorInfo}
            loading={loadingCreatorInfo}
            privacyLevel={privacyLevel}
            onPrivacyLevelChange={setPrivacyLevel}
            allowComment={allowComment}
            onAllowCommentChange={setAllowComment}
            allowDuet={allowDuet}
            onAllowDuetChange={setAllowDuet}
            allowStitch={allowStitch}
            onAllowStitchChange={setAllowStitch}
            isCommercial={isCommercial}
            onIsCommercialChange={setIsCommercial}
            brandOrganic={brandOrganic}
            onBrandOrganicChange={setBrandOrganic}
            brandContent={brandContent}
            onBrandContentChange={setBrandContent}
            musicConsent={musicConsent}
            onMusicConsentChange={setMusicConsent}
          />
        ) : null}

        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-slate-300">
              Hệ thống tự chọn khung giờ vàng ICT + cộng jitter ngẫu nhiên (không đăng giờ chẵn hay nửa đêm).
            </p>
            <button
              type="button"
              onClick={handlePreviewSlot}
              disabled={!selectedAccountId}
              className="rounded-lg border border-emerald-500/40 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-950/40"
            >
              Xem trước khung giờ vàng tiếp theo
            </button>
          </div>
          {slotPreview ? (
            <div className="text-xs space-y-1 pt-1 border-t border-slate-800">
              <p className="text-emerald-300 font-semibold">
                Giờ dự kiến: {formatLocalTime(slotPreview.scheduled_at_utc)}
              </p>
              <p className="text-slate-400">{slotPreview.rationale}</p>
              {slotPreview.warnings.map((w, i) => (
                <p key={i} className="text-amber-300">
                  Cảnh báo: {w}
                </p>
              ))}
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
          <p className="text-xs text-slate-400">
            {selectedAccountPaused
              ? 'Kênh đang bị Circuit Breaker khóa — hãy khôi phục ở tab Kênh & Sức khỏe.'
              : videoBlocked
                ? 'Video đang bị BLOCK — hãy xử lý lỗi đỏ trước khi xếp lịch.'
                : captionBlocked
                  ? 'Caption đang bị BLOCK — hãy xóa SĐT/Zalo/nội dung trùng.'
                  : !caption.trim()
                    ? 'Hãy nhập hoặc sinh caption trước khi xếp lịch.'
                    : directPostIncomplete
                      ? 'Hoàn tất đủ thông tin Direct Post (quyền riêng tư, thương mại, đồng ý bản quyền nhạc) trước khi xếp lịch.'
                      : 'Tất cả điều kiện chống spam đều sẵn sàng.'}
          </p>
          {publishMode === 'WEB_STUDIO_HANDOFF' ? (
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="submit"
                disabled={submitDisabled}
                className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800 px-4 py-2.5 text-sm font-semibold text-slate-100 hover:bg-slate-700 disabled:opacity-45 disabled:cursor-not-allowed"
              >
                <Send className="h-4 w-4" aria-hidden="true" />
                {submitting ? 'Đang xử lý...' : 'Xếp vào lịch tuần (QUEUED)'}
              </button>
              <button
                type="button"
                disabled={submitDisabled}
                onClick={() => void submitJob(true)}
                className="inline-flex items-center gap-2 rounded-lg bg-violet-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-violet-500 disabled:opacity-45 disabled:cursor-not-allowed"
              >
                <Sparkles className="h-4 w-4" aria-hidden="true" />
                {submitting ? 'Đang chuẩn bị...' : 'Chuẩn bị bàn giao ngay (READY_FOR_WEB_STUDIO)'}
              </button>
            </div>
          ) : (
            <button
              type="submit"
              disabled={submitDisabled}
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-45 disabled:cursor-not-allowed"
            >
              <Send className="h-4 w-4" aria-hidden="true" />
              {submitting ? 'Đang xếp lịch...' : 'Đưa vào hàng đợi an toàn'}
            </button>
          )}
        </div>
      </section>
    </form>
  )
}
