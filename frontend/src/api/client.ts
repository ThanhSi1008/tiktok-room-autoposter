/** Typed REST client for TikTok Room Auto-Poster Studio backend. */

export type PublishMode = 'INBOX_DRAFT' | 'DIRECT_POST' | 'WEB_STUDIO_HANDOFF'

export type JobStatus =
  | 'DRAFT'
  | 'QUEUED'
  | 'UPLOADING'
  | 'POLLING'
  | 'INBOX_READY'
  | 'READY_FOR_WEB_STUDIO'
  | 'SCHEDULED_ON_WEB'
  | 'PUBLISHED'
  | 'FAILED'
  | 'CANCELLED'

export interface SystemStatus {
  status: string
  timezone: string
  ffmpeg_available: boolean
  ffprobe_available: boolean
  tiktok_oauth_configured: boolean
  tiktok_direct_post_audited: boolean
  frame_ocr_enabled: boolean
  notifier_configured: boolean
  llm_configured: boolean
  max_upload_size_mb?: number
  max_pending_inbox_drafts_24h?: number
  web_studio_upload_url?: string
  web_studio_min_schedule_minutes?: number
  web_studio_max_schedule_days?: number
  os_reveal_supported?: boolean
}

export interface AccountCreate {
  nickname: string
  district_focus: string
  publish_mode: PublishMode | string
  warmup_stage: 'WARMUP' | 'ESTABLISHED' | string
  is_local_web?: boolean
}

export interface SandboxAccountSummary {
  id: string
  open_id: string
  nickname: string
  district_focus: string
  publish_mode: PublishMode
  warmup_stage: 'WARMUP' | 'ESTABLISHED' | 'PAUSED'
  is_sandbox: boolean
  is_local_web?: boolean
}

export interface TikTokAccount {
  id: string
  open_id: string
  nickname: string
  avatar_url: string
  district_focus: string
  publish_mode: PublishMode
  warmup_stage: 'WARMUP' | 'ESTABLISHED' | 'PAUSED'
  warmup_started_at: string | null
  daily_post_cap: number
  min_gap_minutes: number
  token_scope: string
  token_expires_at: string | null
  paused_until: string | null
  pause_reason: string
  consecutive_failures: number
  health_allowed: boolean
  health_reason: string
  today_posts: number
  pending_drafts_24h: number
  is_sandbox: boolean
  is_local_web?: boolean
  created_at: string | null
}

export interface CreatorInfo {
  creator_avatar_url: string
  creator_username: string
  creator_nickname: string
  privacy_level_options: string[]
  comment_disabled: boolean
  duet_disabled: boolean
  stitch_disabled: boolean
  max_video_post_duration_sec: number
  direct_post_audited: boolean
  source: string
}

export interface HealthLog {
  id: string
  event_type: string
  severity: string
  detail: string
  created_at: string | null
}

export interface Room {
  id: string
  room_code: string
  title: string
  district: string
  ward: string
  room_type: string
  price_vnd: number
  area_m2: number
  amenities: string[]
  pros_text: string
  cons_text: string
  status: 'AVAILABLE' | 'RENTED'
  last_posted_at: string | null
  cooldown_days: number
  cooldown_remaining_days: number
  video_count: number
  created_at: string | null
  cancelled_jobs?: number
}

export interface ScorecardCheck {
  code: string
  category: string
  severity: 'PASS' | 'WARN' | 'BLOCK'
  title: string
  detail: string
  fix_suggestion: string
}

export interface AntiSpamScorecardData {
  overall_status: 'PASS' | 'WARN' | 'BLOCK'
  score: number
  can_schedule: boolean
  checks: ScorecardCheck[]
}

export interface VideoAsset {
  id: string
  room_id: string
  room_code: string
  district: string
  original_filename: string
  file_size_bytes: number
  duration_sec: number
  width: number
  height: number
  fps: number
  has_audio: boolean
  avg_motion_score: number
  static_pair_ratio: number
  sha256_hash: string
  normalized_ready: boolean
  thumbnail_url: string
  qa_status: 'PENDING' | 'PASS' | 'WARN' | 'BLOCK'
  qa_report: AntiSpamScorecardData
  created_at: string | null
}

export interface LintIssue {
  code: string
  severity: 'WARN' | 'BLOCK'
  message: string
  matched_text: string
  fix_suggestion: string
}

export interface CaptionLintResult {
  status: 'PASS' | 'WARN' | 'BLOCK'
  hashtag_count: number
  char_count: number
  max_similarity: number
  most_similar_caption: string
  issues: LintIssue[]
}

export interface CaptionGenerateResponse {
  angle: string
  caption: string
  hashtags: string[]
  used_llm: boolean
  lint: CaptionLintResult
}

export interface ReviewAngleOption {
  code: string
  label: string
}

export interface SlotPlanPreview {
  scheduled_at_utc: string
  local_time_iso: string
  rationale: string
  warnings: string[]
}

export interface PublishEventItem {
  id: string
  stage: string
  level: string
  message: string
  created_at: string | null
}

export interface PostJob {
  id: string
  account_id: string
  account_nickname: string
  account_is_sandbox: boolean
  account_is_local_web?: boolean
  video_asset_id: string
  video_filename: string
  thumbnail_url: string
  normalized_video_path?: string
  normalized_ready?: boolean
  room_id: string
  room_code: string
  room_district: string
  room_price_vnd: number
  caption_text: string
  hashtags: string[]
  review_angle: string
  publish_mode: PublishMode
  privacy_level: string
  disable_comment: boolean
  disable_duet: boolean
  disable_stitch: boolean
  is_commercial_content: boolean
  brand_organic_toggle: boolean
  brand_content_toggle: boolean
  scheduled_at: string | null
  handoff_prepared_at?: string | null
  recommended_web_scheduled_at?: string | null
  web_scheduled_at?: string | null
  handoff_notes?: string
  status: JobStatus
  tiktok_publish_id: string
  error_code: string
  error_message: string
  uploaded_at: string | null
  published_at: string | null
  views_24h: number | null
  fyp_warning_flagged: boolean
  created_at: string | null
  events: PublishEventItem[]
}

export interface WebHandoffBundle {
  job_id: string
  status: JobStatus
  publish_mode: PublishMode
  account_nickname: string
  room_code: string
  room_district: string
  room_price_vnd: number
  caption_text: string
  hashtags: string[]
  full_caption: string
  video_file_path: string
  video_folder_path: string
  video_filename: string
  normalized_ready: boolean
  file_exists: boolean
  file_size_bytes: number
  duration_sec: number
  recommended_web_scheduled_at_utc: string | null
  recommended_web_scheduled_at_local: string | null
  recommended_local_date: string | null
  recommended_local_time: string | null
  window_valid: boolean
  window_note: string
  studio_upload_url: string
  recommended_privacy: string
  recommended_privacy_label: string
  checklist: string[]
}

export interface WebHandoffPrepareResponse {
  ok: boolean
  prepared_count: number
  skipped_count: number
  cancelled_count: number
  prepared_job_ids: string[]
  skipped: { job_id: string; reason: string }[]
}

export interface RevealFileResponse {
  ok: boolean
  opened: boolean
  file_path: string
  folder_path: string
  filename: string
  simulated_in_test: boolean
  error?: string
}

export interface WebHandoffConfirmPayload {
  outcome: 'SCHEDULED_ON_WEB' | 'PUBLISHED' | 'RETURN_TO_QUEUE'
  web_scheduled_at?: string | null
  note?: string
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init)
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const errBody = await res.json()
      if (errBody?.detail) {
        if (typeof errBody.detail === 'string') {
          detail = errBody.detail
        } else if (Array.isArray(errBody.detail)) {
          detail = errBody.detail
            .map((item: { msg?: string }) => (item?.msg ? item.msg : JSON.stringify(item)))
            .join('; ')
        } else {
          detail = JSON.stringify(errBody.detail)
        }
      }
    } catch {
      // keep status fallback
    }
    throw new Error(detail)
  }
  if (res.status === 204) {
    return undefined as T
  }
  return res.json() as Promise<T>
}

export const api = {
  getSystemStatus: () => request<SystemStatus>('/api/system/status'),

  // Auth & Accounts
  startTikTokOAuth: (publishMode: string, districtFocus: string) =>
    request<{ authorize_url: string; state: string; scopes: string[] }>(
      `/api/auth/tiktok/start?publish_mode=${encodeURIComponent(publishMode)}&district_focus=${encodeURIComponent(districtFocus)}`
    ),
  createDemoAccount: (payload: AccountCreate) =>
    request<SandboxAccountSummary>('/api/auth/demo-account', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  createSandboxAccount: (payload: AccountCreate) =>
    request<SandboxAccountSummary>('/api/auth/demo-account', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listAccounts: () => request<TikTokAccount[]>('/api/accounts'),
  updateAccount: (id: string, payload: Partial<TikTokAccount>) =>
    request<TikTokAccount>(`/api/accounts/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  pauseAccount: (id: string, hours = 24, reason = 'Tạm dừng thủ công để kiểm tra kênh.') =>
    request<TikTokAccount>(`/api/accounts/${id}/pause`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ hours, reason }),
    }),
  resumeAccount: (id: string, targetStage?: 'WARMUP' | 'ESTABLISHED') =>
    request<TikTokAccount>(
      targetStage
        ? `/api/accounts/${id}/resume?target_stage=${encodeURIComponent(targetStage)}`
        : `/api/accounts/${id}/resume`,
      {
        method: 'POST',
      }
    ),
  getCreatorInfo: (id: string, forceRefresh = false) =>
    request<CreatorInfo>(`/api/accounts/${id}/creator-info?force_refresh=${forceRefresh}`),
  getHealthLogs: (id: string) => request<HealthLog[]>(`/api/accounts/${id}/health-logs`),
  deleteAccount: (id: string) => request<{ ok: boolean }>(`/api/accounts/${id}`, { method: 'DELETE' }),

  // Rooms
  listRooms: () => request<Room[]>('/api/rooms'),
  createRoom: (payload: {
    room_code: string
    title: string
    district: string
    ward: string
    room_type: string
    price_vnd: number
    area_m2: number
    amenities: string[]
    pros_text: string
    cons_text: string
    cooldown_days: number
  }) =>
    request<Room>('/api/rooms', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  updateRoom: (id: string, payload: Partial<Room>) =>
    request<Room>(`/api/rooms/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  importRoomsCsv: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ created: number; skipped: number; errors: string[] }>('/api/rooms/import-csv', {
      method: 'POST',
      body: fd,
    })
  },
  deleteRoom: (id: string) => request<{ ok: boolean }>(`/api/rooms/${id}`, { method: 'DELETE' }),

  // Videos
  listVideos: (roomId?: string) =>
    request<VideoAsset[]>(roomId ? `/api/videos?room_id=${encodeURIComponent(roomId)}` : '/api/videos'),
  uploadVideo: (roomId: string, file: File) => {
    const fd = new FormData()
    fd.append('room_id', roomId)
    fd.append('file', file)
    return request<VideoAsset>('/api/videos/upload', { method: 'POST', body: fd })
  },
  deleteVideo: (id: string) => request<{ ok: boolean }>(`/api/videos/${id}`, { method: 'DELETE' }),

  // Captions
  listAngles: () => request<ReviewAngleOption[]>('/api/captions/angles'),
  generateCaption: (payload: { room_id: string; account_id?: string; angle?: string; use_llm?: boolean }) =>
    request<CaptionGenerateResponse>('/api/captions/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  lintCaption: (payload: { caption: string; account_id?: string; room_id?: string }) =>
    request<CaptionLintResult>('/api/captions/lint', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  // Jobs
  listJobs: (status?: string) =>
    request<PostJob[]>(status ? `/api/jobs?status=${encodeURIComponent(status)}` : '/api/jobs'),
  planSlot: (accountId: string, publishMode?: PublishMode) =>
    request<SlotPlanPreview>('/api/jobs/plan-slot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        account_id: accountId,
        ...(publishMode ? { publish_mode: publishMode } : {}),
      }),
    }),
  createJob: (payload: {
    account_id: string
    video_asset_id: string
    caption_text: string
    hashtags: string[]
    review_angle: string
    publish_mode: PublishMode
    privacy_level: string
    disable_comment: boolean
    disable_duet: boolean
    disable_stitch: boolean
    is_commercial_content: boolean
    brand_organic_toggle: boolean
    brand_content_toggle: boolean
    music_consent_accepted: boolean
    scheduled_at?: string | null
    prepare_immediately?: boolean
  }) =>
    request<PostJob>('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  prepareWebHandoff: (payload: { account_id?: string; job_ids?: string[]; horizon_days?: number }) =>
    request<WebHandoffPrepareResponse>('/api/jobs/web-handoff/prepare', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getWebHandoffBundle: (id: string) =>
    request<WebHandoffBundle>(`/api/jobs/${id}/web-handoff-bundle`),
  revealJobFile: (id: string) =>
    request<RevealFileResponse>(`/api/jobs/${id}/reveal-file`, { method: 'POST' }),
  confirmWebHandoff: (id: string, payload: WebHandoffConfirmPayload) =>
    request<{ ok: boolean; status: JobStatus; message?: string }>(`/api/jobs/${id}/confirm-web-handoff`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  runJobNow: (id: string) => request<{ job_id: string; status: string; message?: string }>(`/api/jobs/${id}/run-now`, { method: 'POST' }),
  confirmPublished: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}/confirm-published`, { method: 'POST' }),
  flagFypWarning: (id: string, reason: string, autoPauseHours = 24) =>
    request<{ ok: boolean }>(`/api/jobs/${id}/flag-fyp-warning`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason, auto_pause_hours: autoPauseHours }),
    }),
  updateJobMetrics: (id: string, views24h: number) =>
    request<{ ok: boolean; reach_tier: string }>(`/api/jobs/${id}/metrics`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ views_24h: views24h }),
    }),
  cancelJob: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}/cancel`, { method: 'POST' }),
  retryJob: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}/retry`, { method: 'POST' }),
}

export function formatVnd(amount: number): string {
  if (amount >= 1_000_000) {
    const m = amount / 1_000_000
    return `${Number.isInteger(m) ? m : m.toFixed(1)} triệu/tháng`
  }
  return `${amount.toLocaleString('vi-VN')} đ`
}

export function formatLocalTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat('vi-VN', {
    timeZone: 'Asia/Ho_Chi_Minh',
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(date)
}

/**
 * Case-insensitive hashtag merge matching backend `build_full_caption`.
 */
export function buildFullCaption(captionText: string, hashtags: string[] = []): string {
  const base = (captionText || '').trim()
  const existingTags = new Set<string>(
    (base.match(/#[^\s#,.;!?]+/g) ?? []).map((m) => m.toLowerCase())
  )
  const missing: string[] = []
  for (const raw of hashtags) {
    const tag = (raw || '').trim()
    if (!tag) continue
    const normalized = tag.startsWith('#') ? tag : `#${tag}`
    const lowerTag = normalized.toLowerCase()
    if (!existingTags.has(lowerTag)) {
      existingTags.add(lowerTag)
      missing.push(normalized)
    }
  }
  if (missing.length === 0) return base
  return base ? `${base}\n\n${missing.join(' ')}` : missing.join(' ')
}

/**
 * Format an ISO timestamp into `YYYY-MM-DDTHH:mm` strictly in `Asia/Ho_Chi_Minh` (+07:00),
 * completely independent of the browser/OS local timezone.
 */
export function formatIctDateTimeLocal(iso: string | null | undefined): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Ho_Chi_Minh',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date)
  const map: Record<string, string> = {}
  for (const p of parts) {
    if (p.type !== 'literal') map[p.type] = p.value
  }
  if (!map.year || !map.month || !map.day || !map.hour || !map.minute) return ''
  const hour = map.hour === '24' ? '00' : map.hour
  return `${map.year}-${map.month}-${map.day}T${hour}:${map.minute}`
}

/**
 * Convert a `<input type="datetime-local">` string (`YYYY-MM-DDTHH:mm`) interpreted in ICT (+07:00)
 * into an explicit offset ISO-8601 string (`YYYY-MM-DDTHH:mm:00+07:00`).
 */
export function ictDateTimeLocalToIso(localInput: string): string | null {
  const trimmed = localInput.trim()
  if (!trimmed) return null
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(trimmed)) {
    return `${trimmed}:00+07:00`
  }
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(trimmed)) {
    return `${trimmed}+07:00`
  }
  return trimmed
}
