import { useEffect, useState } from 'react'
import { Info, ShieldCheck } from 'lucide-react'
import type { CreatorInfo } from '../api/client'

interface Props {
  creatorInfo: CreatorInfo | null
  loading: boolean
  privacyLevel: string
  onPrivacyLevelChange: (value: string) => void
  allowComment: boolean
  onAllowCommentChange: (value: boolean) => void
  allowDuet: boolean
  onAllowDuetChange: (value: boolean) => void
  allowStitch: boolean
  onAllowStitchChange: (value: boolean) => void
  isCommercial: boolean
  onIsCommercialChange: (value: boolean) => void
  brandOrganic: boolean
  onBrandOrganicChange: (value: boolean) => void
  brandContent: boolean
  onBrandContentChange: (value: boolean) => void
  musicConsent: boolean
  onMusicConsentChange: (value: boolean) => void
}

const PRIVACY_LABELS: Record<string, string> = {
  PUBLIC_TO_EVERYONE: 'Công khai (Everyone)',
  MUTUAL_FOLLOW_FRIENDS: 'Bạn bè (Mutual Follow Friends)',
  FOLLOWER_OF_CREATOR: 'Người theo dõi (Followers)',
  SELF_ONLY: 'Chỉ mình tôi (Private / SELF_ONLY)',
}

/**
 * Strictly implements TikTok Content Posting API Direct Post UX Guidelines:
 * 1. Displays live creator avatar & nickname from /v2/post/creator_info/query/
 * 2. Manual privacy_level dropdown with NO pre-selected default value
 * 3. Interaction checkboxes honoring account-level disabled flags (unchecked by default)
 * 4. Commercial Content Disclosure toggle (OFF by default) with Your Brand / Branded Content sub-options
 * 5. Explicit TikTok Music Usage Confirmation consent before submission
 */
export function TikTokDirectPostConsentForm({
  creatorInfo,
  loading,
  privacyLevel,
  onPrivacyLevelChange,
  allowComment,
  onAllowCommentChange,
  allowDuet,
  onAllowDuetChange,
  allowStitch,
  onAllowStitchChange,
  isCommercial,
  onIsCommercialChange,
  brandOrganic,
  onBrandOrganicChange,
  brandContent,
  onBrandContentChange,
  musicConsent,
  onMusicConsentChange,
}: Props) {
  const [privacyTouched, setPrivacyTouched] = useState(false)

  useEffect(() => {
    setPrivacyTouched(false)
  }, [creatorInfo])

  if (loading) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-sm text-slate-400">
        Đang đồng bộ thông tin Creator từ TikTok (/v2/post/creator_info/query/)...
      </div>
    )
  }

  if (!creatorInfo) {
    return null
  }

  const brandedSelfOnlyConflict = brandContent && privacyLevel === 'SELF_ONLY'
  const privacyInvalid = (privacyTouched && privacyLevel === '') || brandedSelfOnlyConflict
  const commercialMissingSubOption = isCommercial && !brandOrganic && !brandContent

  return (
    <fieldset className="min-w-0 rounded-xl border border-cyan-500/30 bg-slate-900/80 p-4 space-y-4">
      <legend className="px-2 text-sm font-semibold text-cyan-300 flex items-center gap-1.5">
        <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
        Cấu hình Direct Post (Chuẩn TikTok Audit UX Guidelines)
      </legend>

      {/* 1. Creator Identification */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-slate-950/70 p-3 border border-slate-800">
        <div className="flex items-center gap-3 flex-[1_1_220px] min-w-0 max-w-full">
          {creatorInfo.creator_avatar_url ? (
            <img
              src={creatorInfo.creator_avatar_url}
              alt={creatorInfo.creator_nickname}
              className="h-10 w-10 shrink-0 rounded-full object-cover border border-slate-700"
            />
          ) : (
            <div className="h-10 w-10 shrink-0 rounded-full bg-cyan-900/50 border border-cyan-500/40 flex items-center justify-center font-semibold text-cyan-200">
              {creatorInfo.creator_nickname.slice(0, 2).toUpperCase()}
            </div>
          )}
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-slate-100 break-words [overflow-wrap:anywhere]">
              {creatorInfo.creator_nickname}
            </p>
            <p className="text-xs text-slate-400">
              Thời lượng video tối đa kênh cho phép: {creatorInfo.max_video_post_duration_sec}s
            </p>
          </div>
        </div>
        <span
          className={`max-w-full rounded-full px-2.5 py-1 text-xs font-medium ${
            creatorInfo.direct_post_audited
              ? 'bg-emerald-500/15 text-emerald-300'
              : 'bg-amber-500/15 text-amber-300'
          }`}
        >
          {creatorInfo.direct_post_audited ? 'App đã Audit Public' : 'Chưa Audit (chỉ SELF_ONLY)'}
        </span>
      </div>

      {!creatorInfo.direct_post_audited ? (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-950/20 p-3 text-xs text-amber-200">
          <Info className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
          <p>
            App chưa qua TikTok Direct Post Audit nên chỉ cho phép đăng <strong>SELF_ONLY</strong> lên tài khoản Private.
            Để đăng lên kênh Public ngay lập tức, hãy chọn chế độ <strong>Inbox Draft Upload</strong> ở trên.
          </p>
        </div>
      ) : null}

      {/* 2. Mandatory Manual Privacy Selector (no pre-selected default) */}
      <div>
        <label htmlFor="tiktok-privacy-select" className="block text-sm font-medium text-slate-200 mb-1.5">
          Ai có thể xem video này? <span className="text-rose-400">*</span>
        </label>
        <select
          id="tiktok-privacy-select"
          name="privacy_level"
          required
          aria-invalid={privacyInvalid ? 'true' : 'false'}
          aria-describedby={privacyInvalid ? 'tiktok-privacy-error' : undefined}
          value={privacyLevel}
          onBlur={() => setPrivacyTouched(true)}
          onChange={(e) => {
            setPrivacyTouched(true)
            onPrivacyLevelChange(e.target.value)
          }}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
        >
          <option value="" disabled>
            -- Bắt buộc chọn tay quyền riêng tư --
          </option>
          {creatorInfo.privacy_level_options.map((opt) => {
            const disabledOpt = opt === 'SELF_ONLY' && brandContent
            return (
              <option key={opt} value={opt} disabled={disabledOpt}>
                {PRIVACY_LABELS[opt] ?? opt}
                {disabledOpt ? ' (Không khả dụng cho Branded Content)' : ''}
              </option>
            )
          })}
        </select>
        {privacyInvalid ? (
          <p id="tiktok-privacy-error" role="alert" className="mt-1.5 text-xs text-rose-300">
            {brandedSelfOnlyConflict
              ? 'Nội dung có tài trợ (Branded Content) không được phép chọn quyền riêng tư SELF_ONLY.'
              : 'Vui lòng chọn quyền riêng tư cho video trước khi đăng.'}
          </p>
        ) : null}
      </div>

      {/* 3. Interaction Controls honoring Creator settings */}
      <fieldset className="space-y-2">
        <legend className="text-xs font-medium text-slate-300 mb-1">Cho phép người xem tương tác:</legend>
        <div className="flex flex-wrap gap-5 text-sm">
          <label className={`inline-flex items-center gap-2 ${creatorInfo.comment_disabled ? 'opacity-45' : 'cursor-pointer'}`}>
            <input
              type="checkbox"
              disabled={creatorInfo.comment_disabled}
              checked={!creatorInfo.comment_disabled && allowComment}
              onChange={(e) => onAllowCommentChange(e.target.checked)}
              className="h-4 w-4 accent-cyan-500"
            />
            <span>Bình luận (Comment)</span>
          </label>
          <label className={`inline-flex items-center gap-2 ${creatorInfo.duet_disabled ? 'opacity-45' : 'cursor-pointer'}`}>
            <input
              type="checkbox"
              disabled={creatorInfo.duet_disabled}
              checked={!creatorInfo.duet_disabled && allowDuet}
              onChange={(e) => onAllowDuetChange(e.target.checked)}
              className="h-4 w-4 accent-cyan-500"
            />
            <span>Duet</span>
          </label>
          <label className={`inline-flex items-center gap-2 ${creatorInfo.stitch_disabled ? 'opacity-45' : 'cursor-pointer'}`}>
            <input
              type="checkbox"
              disabled={creatorInfo.stitch_disabled}
              checked={!creatorInfo.stitch_disabled && allowStitch}
              onChange={(e) => onAllowStitchChange(e.target.checked)}
              className="h-4 w-4 accent-cyan-500"
            />
            <span>Stitch</span>
          </label>
        </div>
      </fieldset>

      {/* 4. Commercial Content Disclosure (OFF by default) */}
      <div className="space-y-2 border-t border-slate-800 pt-3">
        <label className="inline-flex items-center gap-2.5 text-sm font-medium text-slate-200 cursor-pointer">
          <input
            type="checkbox"
            checked={isCommercial}
            aria-expanded={isCommercial}
            aria-controls="commercial-suboptions"
            onChange={(e) => {
              onIsCommercialChange(e.target.checked)
              if (!e.target.checked) {
                onBrandOrganicChange(false)
                onBrandContentChange(false)
              }
            }}
            className="h-4 w-4 accent-cyan-500"
          />
          <span>Công bố nội dung thương mại (Commercial Content Disclosure)</span>
        </label>

        {isCommercial ? (
          <div id="commercial-suboptions" className="ml-6 space-y-2 rounded-lg bg-slate-950/60 p-3 text-xs text-slate-300">
            <label className="flex items-start gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={brandOrganic}
                onChange={(e) => onBrandOrganicChange(e.target.checked)}
                className="h-4 w-4 mt-0.5 accent-cyan-500"
              />
              <span>
                <strong>Thương hiệu của bạn (Your Brand):</strong> Quảng bá phòng trọ/dịch vụ do chính bạn quản lý.
              </span>
            </label>
            <label className="flex items-start gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={brandContent}
                onChange={(e) => {
                  const checked = e.target.checked
                  onBrandContentChange(checked)
                  if (checked && privacyLevel === 'SELF_ONLY') {
                    onPrivacyLevelChange('')
                  }
                }}
                className="h-4 w-4 mt-0.5 accent-cyan-500"
              />
              <span>
                <strong>Nội dung có tài trợ (Branded Content):</strong> Quảng bá cho chủ nhà / đối tác thứ 3 có trả phí.
              </span>
            </label>
            {commercialMissingSubOption ? (
              <p role="alert" className="text-rose-300 font-medium pt-1">
                Vui lòng chọn ít nhất 1 mục: &ldquo;Thương hiệu của bạn&rdquo; hoặc &ldquo;Nội dung có tài trợ&rdquo;.
              </p>
            ) : null}
            {brandContent ? (
              <p className="text-amber-300 pt-1">
                Lưu ý: Nội dung có tài trợ (Branded Content) không hỗ trợ chế độ riêng tư SELF_ONLY.
              </p>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* 5. Mandatory Music Usage Confirmation */}
      <div className="border-t border-slate-800 pt-3">
        <label className="flex items-start gap-2.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            required
            checked={musicConsent}
            onChange={(e) => onMusicConsentChange(e.target.checked)}
            className="h-4 w-4 mt-0.5 accent-emerald-500"
          />
          <span>
            Bằng việc đăng tải, tôi đồng ý với{' '}
            <strong>Xác nhận Quyền Sử Dụng Âm Nhạc của TikTok (Music Usage Confirmation)</strong>
            {brandContent ? ' và Chính sách Nội dung Thương hiệu (Branded Content Policy).' : '.'}
          </span>
        </label>
      </div>
    </fieldset>
  )
}
