import { useCallback, useEffect, useState } from 'react'
import { Building2, CalendarCheck2, LayoutDashboard, RefreshCw, ShieldCheck, Video, X } from 'lucide-react'
import {
  api,
  type PostJob,
  type Room,
  type SystemStatus,
  type TikTokAccount,
  type VideoAsset,
} from './api/client'
import { DashboardPage } from './pages/DashboardPage'
import { RoomsLibraryPage } from './pages/RoomsLibraryPage'
import { ScheduleQueuePage } from './pages/ScheduleQueuePage'
import { StudioComposerPage } from './pages/StudioComposerPage'

type TabKey = 'dashboard' | 'rooms' | 'studio' | 'queue'

export function App() {
  const [tab, setTab] = useState<TabKey>('dashboard')
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null)
  const [accounts, setAccounts] = useState<TikTokAccount[]>([])
  const [rooms, setRooms] = useState<Room[]>([])
  const [videos, setVideos] = useState<VideoAsset[]>([])
  const [jobs, setJobs] = useState<PostJob[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [oauthBanner, setOauthBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const connected = params.get('connected')
    const oauthError = params.get('oauth_error')
    const detail = params.get('detail')

    if (connected === '1') {
      setOauthBanner({
        type: 'ok',
        text: 'Kết nối kênh TikTok qua OAuth v2 thành công!',
      })
    } else if (oauthError) {
      setOauthBanner({
        type: 'err',
        text: `Kết nối TikTok OAuth thất bại (${oauthError})${detail ? `: ${detail}` : ''}`,
      })
    }

    if (connected !== null || oauthError !== null || detail !== null) {
      params.delete('connected')
      params.delete('oauth_error')
      params.delete('detail')
      const remaining = params.toString()
      const cleanUrl = `${window.location.pathname}${remaining ? `?${remaining}` : ''}${window.location.hash}`
      window.history.replaceState(null, '', cleanUrl)
    }
  }, [])

  const refreshAll = useCallback(async () => {
    try {
      setError(null)
      const [sys, accs, rms, vids, jbs] = await Promise.all([
        api.getSystemStatus(),
        api.listAccounts(),
        api.listRooms(),
        api.listVideos(),
        api.listJobs(),
      ])
      setSystemStatus(sys)
      setAccounts(accs)
      setRooms(rms)
      setVideos(vids)
      setJobs(jbs)
    } catch (err) {
      setError(`Không kết nối được backend FastAPI: ${(err as Error).message}`)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    refreshAll()
  }, [refreshAll])

  const hasActiveJobs = jobs.some((j) => j.status === 'UPLOADING' || j.status === 'POLLING')

  useEffect(() => {
    if (!hasActiveJobs) return
    const timer = window.setInterval(() => {
      void refreshAll()
    }, 8000)
    return () => window.clearInterval(timer)
  }, [hasActiveJobs, refreshAll])

  const readyForWebCount = jobs.filter((j) => j.status === 'READY_FOR_WEB_STUDIO').length
  const inboxReadyCount = jobs.filter((j) => j.status === 'INBOX_READY').length
  const pendingActionCount = readyForWebCount + inboxReadyCount

  const navItems: { key: TabKey; label: string; icon: typeof LayoutDashboard; badge?: number }[] = [
    { key: 'dashboard', label: 'Kênh & Sức khỏe', icon: LayoutDashboard },
    { key: 'rooms', label: 'Kho Phòng Trọ', icon: Building2, badge: rooms.length },
    { key: 'studio', label: 'Kiểm duyệt & Xếp lịch', icon: Video },
    { key: 'queue', label: 'Hàng đợi Đăng', icon: CalendarCheck2, badge: pendingActionCount || jobs.length },
  ]

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-800/90 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 border border-emerald-500/40">
              <ShieldCheck className="h-5 w-5 text-emerald-400" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <h1 className="text-base font-bold tracking-tight text-slate-50">
                TikTok Phòng Trọ Studio
              </h1>
              <p className="text-[11px] text-slate-400">
                PC Web Studio ($0) &amp; Official API v2 • Anti-Spam 5 lớp • Human Cadence
              </p>
            </div>
          </div>

          <nav aria-label="Điều hướng chính" className="flex flex-wrap items-center gap-1.5">
            {navItems.map((item) => {
              const Icon = item.icon
              const active = tab === item.key
              return (
                <button
                  key={item.key}
                  type="button"
                  aria-current={active ? 'page' : undefined}
                  onClick={() => setTab(item.key)}
                  className={`inline-flex items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition ${
                    active
                      ? 'bg-emerald-600 text-white'
                      : 'text-slate-300 hover:bg-slate-800/80 hover:text-white'
                  }`}
                >
                  <Icon className="h-4 w-4" aria-hidden="true" />
                  <span>{item.label}</span>
                  {item.badge ? (
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                        active ? 'bg-emerald-800 text-emerald-100' : 'bg-slate-800 text-slate-300'
                      }`}
                    >
                      {item.badge}
                    </span>
                  ) : null}
                </button>
              )
            })}

            <button
              type="button"
              onClick={refreshAll}
              aria-label="Làm mới dữ liệu"
              className="rounded-lg border border-slate-800 p-2 text-slate-400 hover:text-slate-100"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            </button>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6">
        {oauthBanner ? (
          <div
            role={oauthBanner.type === 'err' ? 'alert' : 'status'}
            aria-live="polite"
            className={`mb-4 flex items-center justify-between gap-3 rounded-xl border p-4 text-sm ${
              oauthBanner.type === 'ok'
                ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
                : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
            }`}
          >
            <span className="min-w-0 flex-1 break-words [overflow-wrap:anywhere]">{oauthBanner.text}</span>
            <button
              type="button"
              aria-label="Đóng thông báo OAuth"
              onClick={() => setOauthBanner(null)}
              className="shrink-0 rounded-lg p-1 opacity-80 hover:bg-slate-900/50 hover:opacity-100"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        ) : null}

        {error ? (
          <div role="alert" className="mb-4 rounded-xl border border-rose-500/40 bg-rose-950/30 p-4 text-sm text-rose-200 break-words [overflow-wrap:anywhere]">
            {error}
          </div>
        ) : null}

        {tab === 'dashboard' && (
          <DashboardPage systemStatus={systemStatus} accounts={accounts} onRefresh={refreshAll} />
        )}
        {tab === 'rooms' && <RoomsLibraryPage rooms={rooms} onRefresh={refreshAll} />}
        {tab === 'studio' && (
          <StudioComposerPage
            accounts={accounts}
            rooms={rooms}
            videos={videos}
            systemStatus={systemStatus}
            onRefresh={refreshAll}
            onNavigateQueue={() => setTab('queue')}
          />
        )}
        {tab === 'queue' && <ScheduleQueuePage jobs={jobs} systemStatus={systemStatus} onRefresh={refreshAll} />}
      </main>
    </div>
  )
}
