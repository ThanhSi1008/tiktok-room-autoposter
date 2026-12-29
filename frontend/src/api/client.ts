/** Typed REST client for TikTok Room Auto-Poster Studio backend. */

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
}

export interface SandboxAccountSummary {
  id: string
  open_id: string
  nickname: string
  district_focus: string
  publish_mode: 'INBOX_DRAFT' | 'DIRECT_POST'
  warmup_stage: 'WARMUP' | 'ESTABLISHED' | 'PAUSED'
  is_sandbox: boolean
}

export interface TikTokAccount {
  id: string
  open_id: string
  nickname: string
  avatar_url: string
  district_focus: string
  publish_mode: 'INBOX_DRAFT' | 'DIRECT_POST'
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
  video_asset_id: string
  video_filename: string
  thumbnail_url: string
  room_id: string
  room_code: string
  room_district: string
  room_price_vnd: number
  caption_text: string
  hashtags: string[]
  review_angle: string
  publish_mode: 'INBOX_DRAFT' | 'DIRECT_POST'
  privacy_level: string
  disable_comment: boolean
  disable_duet: boolean
  disable_stitch: boolean
  is_commercial_content: boolean
  brand_organic_toggle: boolean
  brand_content_toggle: boolean
  scheduled_at: string | null
  status: 'DRAFT' | 'QUEUED' | 'UPLOADING' | 'POLLING' | 'INBOX_READY' | 'PUBLISHED' | 'FAILED' | 'CANCELLED'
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
  createSandboxAccount: (payload: {
    nickname: string
    district_focus: string
    publish_mode: string
    warmup_stage: string
  }) =>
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
  planSlot: (accountId: string) =>
    request<SlotPlanPreview>('/api/jobs/plan-slot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ account_id: accountId }),
    }),
  createJob: (payload: {
    account_id: string
    video_asset_id: string
    caption_text: string
    hashtags: string[]
    review_angle: string
    publish_mode: 'INBOX_DRAFT' | 'DIRECT_POST'
    privacy_level: string
    disable_comment: boolean
    disable_duet: boolean
    disable_stitch: boolean
    is_commercial_content: boolean
    brand_organic_toggle: boolean
    brand_content_toggle: boolean
    music_consent_accepted: boolean
    scheduled_at?: string | null
  }) =>
    request<PostJob>('/api/jobs', {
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

export function formatLocalTime(iso: string | null): string {
  if (!iso) return '—'
  const date = new Date(iso)
  return new Intl.DateTimeFormat('vi-VN', {
    timeZone: 'Asia/Ho_Chi_Minh',
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(date)
}
