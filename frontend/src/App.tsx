import { useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  ExternalLink,
  Film,
  FolderCog,
  HardDrive,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from './api'
import { PipelineDag } from './components/PipelineDag'
import type { ChannelItem, DashboardSummary, SwarmAccountItem, VideoJobItem } from './types'

type TabKey = 'pipeline' | 'budget' | 'swarm' | 'channels' | 'logs'

const STATUS_STYLE: Record<string, string> = {
  COMPLETED: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  RUNNING: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
  WAITING_APPROVAL: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  PAUSED_AUTH_REQUIRED: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  UPLOAD_SUBMITTED_UNVERIFIED: 'bg-orange-500/15 text-orange-300 border-orange-500/30',
  FAILED_RETRYABLE: 'bg-red-500/15 text-red-300 border-red-500/30',
  FAILED_FATAL: 'bg-red-700/20 text-red-400 border-red-700/40',
  QUEUED: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
}

export default function App() {
  const [tab, setTab] = useState<TabKey>('pipeline')
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [jobs, setJobs] = useState<VideoJobItem[]>([])
  const [selectedJob, setSelectedJob] = useState<VideoJobItem | null>(null)
  const [channels, setChannels] = useState<ChannelItem[]>([])
  const [swarm, setSwarm] = useState<SwarmAccountItem[]>([])
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  // New Job form
  const [newTopic, setNewTopic] = useState('')
  const [newChannelId, setNewChannelId] = useState('yt_shorts_01')
  const [newVisualMode, setNewVisualMode] = useState('image_motion')
  const [dryRunUpload, setDryRunUpload] = useState(true)

  // Quota form
  const [tokenLimitInput, setTokenLimitInput] = useState('500000')
  const [videoLimitInput, setVideoLimitInput] = useState('6')

  // Scene editor state
  const [editingSceneId, setEditingSceneId] = useState<number | null>(null)
  const [editNarration, setEditNarration] = useState('')
  const [editPrompt, setEditPrompt] = useState('')

  // Diagnostics
  const [diagFiles, setDiagFiles] = useState<Array<{ name: string; url: string; size_kb: number }>>([])

  const refreshAll = async () => {
    try {
      const [sum, jobList, chList, swList] = await Promise.all([
        api.getSummary(),
        api.getJobs(),
        api.getChannels(),
        api.getSwarmAccounts(),
      ])
      setSummary(sum)
      setJobs(jobList)
      setChannels(chList)
      setSwarm(swList)
      setTokenLimitInput(String(sum.budget.llm_tokens.limit))
      if (chList.length > 0 && !chList.some((c) => c.id === newChannelId)) {
        setNewChannelId(chList[0].id)
      }
      if (selectedJob) {
        const updated = await api.getJobDetail(selectedJob.id)
        setSelectedJob(updated)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Lỗi kết nối Backend')
    }
  }

  useEffect(() => {
    void refreshAll()
    const es = new EventSource('/api/events/stream')
    es.onmessage = () => {
      void refreshAll()
    }
    const timer = setInterval(() => void refreshAll(), 6000)
    return () => {
      es.close()
      clearInterval(timer)
    }
  }, [])

  const openJobDetail = async (jobId: string) => {
    const detail = await api.getJobDetail(jobId)
    setSelectedJob(detail)
    const diag = await api.getDiagnostics(jobId)
    setDiagFiles(diag.files)
  }

  const handleCreateJob = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newTopic.trim()) return
    setErrorMsg(null)
    try {
      const created = await api.createJob({
        channel_id: newChannelId,
        topic_seed: newTopic.trim(),
        visual_mode: newVisualMode,
        dry_run_upload: dryRunUpload,
      })
      setNewTopic('')
      await refreshAll()
      await openJobDetail(created.id)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Không tạo được Job')
    }
  }

  const budgetData = summary
    ? [
        { name: 'Committed', value: summary.budget.llm_tokens.committed, color: '#06b6d4' },
        { name: 'Reserved', value: summary.budget.llm_tokens.reserved, color: '#f59e0b' },
        { name: 'Remaining', value: summary.budget.llm_tokens.remaining, color: '#10b981' },
      ]
    : []

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      {/* Header */}
      <header className="border-b border-slate-800 bg-slate-900/70 backdrop-blur sticky top-0 z-20">
        <div className="max-w-7xl mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-lg bg-cyan-500/15 border border-cyan-500/30 flex items-center justify-center text-cyan-400">
              <Film className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight">AI Video AutoFlow v2.1</h1>
              <p className="text-xs text-slate-400">Windows Local-First • 127.0.0.1 • Audio-First + Keyframe-First</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span
              className={`px-2.5 py-1 rounded-full border flex items-center gap-1.5 ${
                summary?.router9.online
                  ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
                  : 'bg-amber-500/10 text-amber-300 border-amber-500/30'
              }`}
            >
              <Activity className="h-3.5 w-3.5" />
              9Router (:20128): {summary?.router9.online ? 'Online' : 'Fallback Mode'}
            </span>
            <span className="px-2.5 py-1 rounded-full border border-slate-700 bg-slate-800/80 flex items-center gap-1.5">
              <HardDrive className="h-3.5 w-3.5 text-cyan-400" />
              Workspace: {summary?.workspace_used_mb ?? 0} / {summary?.workspace_limit_mb ?? 3072} MB
            </span>
            <button
              onClick={() => void refreshAll()}
              className="px-2.5 py-1 rounded-lg border border-slate-700 hover:bg-slate-800 flex items-center gap-1"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Làm mới
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="max-w-7xl mx-auto px-4 flex gap-1 overflow-x-auto">
          {(
            [
              ['pipeline', 'Pipeline & DAG'],
              ['budget', '9Router & Ngân sách'],
              ['swarm', 'Swarm Pool & Slots'],
              ['channels', 'Kênh & Profiles'],
              ['logs', 'Nhật ký & Diagnostics'],
            ] as Array<[TabKey, string]>
          ).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={`px-3.5 py-2 text-xs font-medium border-b-2 whitespace-nowrap transition-colors ${
                tab === key
                  ? 'border-cyan-400 text-cyan-300'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 py-5 space-y-5">
        {errorMsg && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200 flex items-center justify-between">
            <span>{errorMsg}</span>
            <button onClick={() => setErrorMsg(null)} className="underline">
              Đóng
            </button>
          </div>
        )}

        {/* KPI Strip */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
            <div className="text-xs text-slate-400">Tổng số Video Jobs</div>
            <div className="mt-1 text-xl font-bold">{summary?.total_jobs ?? 0}</div>
            <div className="mt-0.5 text-xs text-cyan-400">Đang chạy: {summary?.active_tasks ?? 0}</div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
            <div className="text-xs text-slate-400">Chờ duyệt / Xác thực</div>
            <div className="mt-1 text-xl font-bold text-amber-300">
              {(summary?.status_counts['WAITING_APPROVAL'] ?? 0) +
                (summary?.status_counts['PAUSED_AUTH_REQUIRED'] ?? 0)}
            </div>
            <div className="mt-0.5 text-xs text-slate-400">Human-in-the-Loop</div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
            <div className="text-xs text-slate-400">Token còn lại hôm nay</div>
            <div className="mt-1 text-xl font-bold text-emerald-300">
              {(summary?.budget.llm_tokens.remaining ?? 0).toLocaleString()}
            </div>
            <div className="mt-0.5 text-xs text-slate-400">
              Đã dùng: {(summary?.budget.llm_tokens.committed ?? 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
            <div className="text-xs text-slate-400">Swarm Media Pool</div>
            <div className="mt-1 text-xl font-bold">
              {summary?.swarm_active ?? 0} <span className="text-xs font-normal text-slate-400">Active</span>
            </div>
            <div className="mt-0.5 text-xs text-amber-400">Cooldown: {summary?.swarm_cooldown ?? 0}</div>
          </div>
        </div>

        {/* TAB 1: PIPELINE & DAG */}
        {tab === 'pipeline' && (
          <div className="space-y-5">
            {/* Create Job Form */}
            <form
              onSubmit={(e) => void handleCreateJob(e)}
              className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 grid grid-cols-1 md:grid-cols-12 gap-3 items-end"
            >
              <div className="md:col-span-5">
                <label className="block text-xs text-slate-400 mb-1">Ý tưởng / Chủ đề Video mới</label>
                <input
                  value={newTopic}
                  onChange={(e) => setNewTopic(e.target.value)}
                  placeholder="Ví dụ: 3 mẹo dùng AI tự động làm video Shorts trong 5 phút"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs focus:outline-none focus:border-cyan-400"
                />
              </div>
              <div className="md:col-span-2">
                <label className="block text-xs text-slate-400 mb-1">Kênh đích</label>
                <select
                  value={newChannelId}
                  onChange={(e) => setNewChannelId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs"
                >
                  {channels.map((ch) => (
                    <option key={ch.id} value={ch.id}>
                      {ch.name} ({ch.platform})
                    </option>
                  ))}
                </select>
              </div>
              <div className="md:col-span-2">
                <label className="block text-xs text-slate-400 mb-1">Chế độ Visual</label>
                <select
                  value={newVisualMode}
                  onChange={(e) => setNewVisualMode(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs"
                >
                  <option value="image_motion">Ảnh AI + Ken Burns (Nhanh)</option>
                  <option value="full_video">Swarm Video AI (I2V)</option>
                </select>
              </div>
              <div className="md:col-span-3 flex items-center justify-between gap-2">
                <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={dryRunUpload}
                    onChange={(e) => setDryRunUpload(e.target.checked)}
                    className="accent-cyan-400"
                  />
                  Upload thử (Dry-run)
                </label>
                <button
                  type="submit"
                  className="px-3.5 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-semibold text-xs flex items-center gap-1.5"
                >
                  <Plus className="h-4 w-4" /> Tạo Video
                </button>
              </div>
            </form>

            {/* Live DAG + Funnel Chart */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              <div className="lg:col-span-8 space-y-2">
                <div className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                  <Sparkles className="h-4 w-4 text-cyan-400" /> Sơ đồ Pipeline 7 Giai đoạn (Live DAG)
                </div>
                <PipelineDag metrics={summary?.stage_metrics ?? []} />
              </div>
              <div className="lg:col-span-4 rounded-xl border border-slate-800 bg-slate-900/60 p-3.5">
                <div className="text-xs font-semibold text-slate-300 mb-2">Stage Funnel (Jobs theo giai đoạn)</div>
                <div className="h-56">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={summary?.stage_metrics ?? []} layout="vertical" margin={{ left: 10, right: 15 }}>
                      <XAxis type="number" stroke="#64748b" fontSize={11} allowDecimals={false} />
                      <YAxis
                        type="category"
                        dataKey="stage"
                        stroke="#94a3b8"
                        fontSize={10}
                        width={110}
                        tickFormatter={(v: string) => v.replace('STAGE_', 'S')}
                      />
                      <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                      <Bar dataKey="active_jobs" fill="#06b6d4" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>

            {/* Jobs List & Detail Inspector */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              <div className="lg:col-span-5 rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 space-y-2.5">
                <div className="text-xs font-semibold text-slate-300">Danh sách Jobs</div>
                {jobs.length === 0 ? (
                  <div className="text-xs text-slate-500 py-8 text-center">Chưa có job nào. Hãy tạo video đầu tiên ở trên!</div>
                ) : (
                  <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
                    {jobs.map((job) => (
                      <button
                        key={job.id}
                        onClick={() => void openJobDetail(job.id)}
                        className={`w-full text-left rounded-lg border p-2.5 transition-colors ${
                          selectedJob?.id === job.id
                            ? 'border-cyan-400 bg-slate-800/80'
                            : 'border-slate-800 bg-slate-950/60 hover:border-slate-700'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-xs truncate">{job.title || job.topic_seed}</span>
                          <span
                            className={`px-2 py-0.5 rounded-full border text-[10px] font-medium shrink-0 ${
                              STATUS_STYLE[job.status] || STATUS_STYLE.QUEUED
                            }`}
                          >
                            {job.status}
                          </span>
                        </div>
                        <div className="mt-1 text-[11px] text-slate-400 flex items-center justify-between">
                          <span>{job.current_stage}</span>
                          <span>{job.tokens_used.toLocaleString()} tok • {job.visual_mode}</span>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Detail Panel */}
              <div className="lg:col-span-7 rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
                {!selectedJob ? (
                  <div className="text-xs text-slate-500 py-16 text-center">Chọn một Job bên trái để xem kịch bản, duyệt, hoặc xem trước video.</div>
                ) : (
                  <>
                    <div className="flex flex-wrap items-start justify-between gap-2 pb-2 border-b border-slate-800">
                      <div>
                        <h3 className="text-sm font-bold">{selectedJob.title || selectedJob.topic_seed}</h3>
                        <p className="text-xs text-slate-400">
                          ID: {selectedJob.id} • Kênh: {selectedJob.channel_id} • {selectedJob.format_preset}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {selectedJob.status === 'WAITING_APPROVAL' && (
                          <>
                            <button
                              onClick={() => void api.approveJob(selectedJob.id).then(refreshAll)}
                              className="px-3 py-1.5 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold text-xs flex items-center gap-1"
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" /> Duyệt & Chạy tiếp
                            </button>
                            <button
                              onClick={() =>
                                void api
                                  .requestRevision(selectedJob.id, 'Làm Hook 3 giây đầu ngắn gọn và mạnh hơn')
                                  .then(refreshAll)
                              }
                              className="px-3 py-1.5 rounded-lg bg-amber-500/20 border border-amber-500/40 text-amber-300 text-xs flex items-center gap-1"
                            >
                              <RotateCcw className="h-3.5 w-3.5" /> Trả sửa
                            </button>
                          </>
                        )}
                        {['PAUSED_AUTH_REQUIRED', 'FAILED_RETRYABLE', 'UPLOAD_SUBMITTED_UNVERIFIED', 'PAUSED_QUOTA'].includes(
                          selectedJob.status
                        ) && (
                          <button
                            onClick={() => void api.resumeJob(selectedJob.id).then(refreshAll)}
                            className="px-3 py-1.5 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-semibold text-xs flex items-center gap-1"
                          >
                            <Play className="h-3.5 w-3.5" /> Tiếp tục (Resume)
                          </button>
                        )}
                      </div>
                    </div>

                    {selectedJob.error_message && (
                      <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200 flex items-start gap-2">
                        <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                        <span>{selectedJob.error_message}</span>
                      </div>
                    )}

                    {/* Video Preview if rendered */}
                    {selectedJob.output_video_url && (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center bg-slate-950/60 p-3 rounded-lg border border-slate-800">
                        <video
                          src={selectedJob.output_video_url}
                          controls
                          className="w-full max-h-56 rounded-lg bg-black"
                        />
                        <div className="space-y-2 text-xs">
                          <div className="font-semibold text-emerald-300">Video đã render hoàn chỉnh</div>
                          <a
                            href={selectedJob.output_video_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-cyan-400 hover:underline"
                          >
                            Mở file MP4 <ExternalLink className="h-3 w-3" />
                          </a>
                          {selectedJob.published_urls && (
                            <div className="space-y-1 pt-1">
                              {Object.entries(selectedJob.published_urls).map(([plat, url]) => (
                                <div key={plat} className="text-[11px] text-slate-300">
                                  <span className="uppercase font-semibold">{plat}:</span>{' '}
                                  <a href={url} target="_blank" rel="noreferrer" className="text-cyan-400 underline break-all">
                                    {url}
                                  </a>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>
                    )}

                    {/* Scene Editor */}
                    <div className="space-y-2">
                      <div className="text-xs font-semibold text-slate-300">
                        Phân cảnh kịch bản ({selectedJob.script_json?.scenes?.length ?? 0} scenes)
                      </div>
                      <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                        {(selectedJob.script_json?.scenes ?? []).map((sc) => (
                          <div key={sc.scene_id} className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs space-y-1">
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-cyan-300">
                                Scene {sc.scene_id} ({sc.actual_duration ?? sc.estimated_duration}s)
                              </span>
                              <button
                                onClick={() => {
                                  setEditingSceneId(sc.scene_id)
                                  setEditNarration(sc.narration)
                                  setEditPrompt(sc.visual_prompt)
                                }}
                                className="text-[11px] text-slate-400 hover:text-cyan-300 underline"
                              >
                                Sửa & Tái tạo cảnh
                              </button>
                            </div>
                            {editingSceneId === sc.scene_id ? (
                              <div className="space-y-2 pt-1">
                                <textarea
                                  value={editNarration}
                                  onChange={(e) => setEditNarration(e.target.value)}
                                  rows={2}
                                  className="w-full rounded border border-slate-700 bg-slate-900 p-1.5 text-xs"
                                />
                                <input
                                  value={editPrompt}
                                  onChange={(e) => setEditPrompt(e.target.value)}
                                  className="w-full rounded border border-slate-700 bg-slate-900 p-1.5 text-xs"
                                />
                                <div className="flex gap-2">
                                  <button
                                    onClick={() => {
                                      void api
                                        .regenerateScene(selectedJob.id, sc.scene_id, editNarration, editPrompt)
                                        .then(() => {
                                          setEditingSceneId(null)
                                          void refreshAll()
                                        })
                                    }}
                                    className="px-2.5 py-1 rounded bg-cyan-500 text-slate-950 font-semibold"
                                  >
                                    Render lại cảnh này
                                  </button>
                                  <button
                                    onClick={() => setEditingSceneId(null)}
                                    className="px-2.5 py-1 rounded border border-slate-700 text-slate-300"
                                  >
                                    Hủy
                                  </button>
                                </div>
                              </div>
                            ) : (
                              <>
                                <div className="text-slate-200">{sc.narration}</div>
                                <div className="text-[11px] text-slate-400 italic">Visual: {sc.visual_prompt}</div>
                              </>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: 9ROUTER & BUDGET LEDGER */}
        {tab === 'budget' && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-7 rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
              <h2 className="text-sm font-bold">Daily Budget Ledger (Reserve → Commit / Refund)</h2>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={budgetData}>
                    <XAxis dataKey="name" stroke="#94a3b8" fontSize={12} />
                    <YAxis stroke="#64748b" fontSize={11} />
                    <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                    <Bar dataKey="value" radius={[6, 6, 0, 0]}>
                      {budgetData.map((entry, idx) => (
                        <Cell key={idx} fill={entry.color} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="lg:col-span-5 rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-4">
              <h2 className="text-sm font-bold">Cấu hình 9Router & Trần Ngân sách</h2>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-1">
                <div>Endpoint: <span className="font-mono text-cyan-300">{summary?.router9.base_url}</span></div>
                <div>Trạng thái: {summary?.router9.online ? 'Kết nối thành công' : 'Đang dùng Local Fallback Template'}</div>
                {summary?.router9.models.length ? (
                  <div>Models: {summary.router9.models.join(', ')}</div>
                ) : null}
              </div>

              <div className="space-y-3 text-xs">
                <div>
                  <label className="block text-slate-400 mb-1">Giới hạn Token / Ngày (Toàn hệ thống)</label>
                  <input
                    type="number"
                    value={tokenLimitInput}
                    onChange={(e) => setTokenLimitInput(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">Giới hạn Video / Ngày / Kênh</label>
                  <input
                    type="number"
                    value={videoLimitInput}
                    onChange={(e) => setVideoLimitInput(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2"
                  />
                </div>
                <button
                  onClick={() =>
                    void api
                      .updateQuota(Number(tokenLimitInput), Number(videoLimitInput))
                      .then(refreshAll)
                  }
                  className="px-4 py-2 rounded-lg bg-cyan-500 text-slate-950 font-semibold"
                >
                  Lưu hạn mức Quota
                </button>
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: SWARM POOL & WORKER SLOTS */}
        {tab === 'swarm' && (
          <div className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <Cpu className="h-5 w-5 text-cyan-400" />
                  <div>
                    <div className="font-semibold">FFmpeg Render Concurrency Slot</div>
                    <div className="text-slate-400">Khóa cứng tối đa 1 tiến trình tránh quá tải Intel UHD 620</div>
                  </div>
                </div>
                <span className="px-2.5 py-1 rounded bg-slate-800 font-mono">MAX = 1</span>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <FolderCog className="h-5 w-5 text-amber-400" />
                  <div>
                    <div className="font-semibold">Browser Headed Concurrency Slot</div>
                    <div className="text-slate-400">Dùng Chrome/Edge sẵn có • Cache cap 50MB/profile</div>
                  </div>
                </div>
                <span className="px-2.5 py-1 rounded bg-slate-800 font-mono">MAX = 1</span>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {swarm.map((acc) => {
                const pct = acc.daily_credit_limit > 0 ? Math.min(100, Math.round((acc.credits_used_today / acc.daily_credit_limit) * 100)) : 0
                return (
                  <div key={acc.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-bold">{acc.name}</span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-medium ${
                          acc.status === 'ACTIVE'
                            ? 'bg-emerald-500/15 text-emerald-300'
                            : 'bg-amber-500/15 text-amber-300'
                        }`}
                      >
                        {acc.status}
                      </span>
                    </div>
                    <div className="text-slate-400">
                      Provider: <span className="text-slate-200">{acc.provider}</span> • Weight: {acc.weight}
                    </div>
                    <div className="w-full h-2 rounded-full bg-slate-800 overflow-hidden">
                      <div className="h-full bg-cyan-400" style={{ width: `${pct}%` }} />
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      <span>{acc.credits_used_today} / {acc.daily_credit_limit} credits</span>
                      <button
                        onClick={() => void api.resetSwarmAccount(acc.id).then(refreshAll)}
                        className="text-cyan-400 hover:underline"
                      >
                        Reset Quota
                      </button>
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        )}

        {/* TAB 4: CHANNELS & PROFILES */}
        {tab === 'channels' && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {channels.map((ch) => (
              <div key={ch.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-sm font-bold">{ch.name}</div>
                    <div className="text-slate-400">{ch.platform.toUpperCase()} • {ch.format_preset} • Voice: {ch.voice}</div>
                  </div>
                  <span
                    className={`px-2 py-0.5 rounded-full border text-[10px] ${
                      ch.is_profile_locked
                        ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                        : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                    }`}
                  >
                    {ch.is_profile_locked ? `Locked (${ch.locked_by})` : 'Profile Unlocked'}
                  </span>
                </div>
                <div className="text-slate-300">Chủ đề: {ch.niche}</div>
                <div className="text-slate-400 font-mono text-[11px] truncate">Profile: {ch.profile_dir}</div>
                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    disabled={ch.is_profile_locked}
                    onClick={() => void api.openLoginBrowser(ch.id).then(refreshAll)}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 disabled:opacity-40"
                  >
                    Mở trình duyệt đăng nhập
                  </button>
                  <span className="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-slate-400">
                    AI Disclosure: {ch.ai_disclosure_default ? 'Bật' : 'Tắt'} • Duyệt tay: {ch.require_manual_approval ? 'Có' : 'Auto'}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* TAB 5: LOGS & DIAGNOSTICS */}
        {tab === 'logs' && (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <div className="text-sm font-bold flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-cyan-400" /> Nhật ký hệ thống & Dọn dẹp ổ C:
              </div>
              <button
                onClick={() => void api.cleanupWorkspace().then(refreshAll)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs flex items-center gap-1.5"
              >
                <Trash2 className="h-3.5 w-3.5 text-rose-400" /> Dọn file tạm quá hạn
              </button>
            </div>

            {diagFiles.length > 0 && (
              <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 text-xs space-y-1">
                <div className="font-semibold text-amber-300">Diagnostic Bundle của Job đang chọn:</div>
                <div className="flex flex-wrap gap-3">
                  {diagFiles.map((f) => (
                    <a key={f.name} href={f.url} target="_blank" rel="noreferrer" className="text-cyan-400 underline">
                      {f.name} ({f.size_kb} KB)
                    </a>
                  ))}
                </div>
              </div>
            )}

            <div className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-3 py-2">Job</th>
                    <th className="px-3 py-2">Stage</th>
                    <th className="px-3 py-2">Level</th>
                    <th className="px-3 py-2">Thông điệp</th>
                    <th className="px-3 py-2">Thời gian</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {(summary?.recent_events ?? []).map((ev) => (
                    <tr key={ev.id} className="hover:bg-slate-800/30">
                      <td className="px-3 py-2 font-mono text-[11px]">{ev.job_id}</td>
                      <td className="px-3 py-2 text-cyan-300">{ev.stage}</td>
                      <td className="px-3 py-2">{ev.level}</td>
                      <td className="px-3 py-2 text-slate-200">{ev.message}</td>
                      <td className="px-3 py-2 text-slate-400">{ev.duration_ms > 0 ? `${ev.duration_ms}ms` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  )
}
