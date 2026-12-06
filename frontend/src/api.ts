import type { ChannelItem, DashboardSummary, SwarmAccountItem, VideoJobItem } from './types'

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || `HTTP ${res.status}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  getSummary: () => req<DashboardSummary>('/api/dashboard/summary'),
  getJobs: () => req<VideoJobItem[]>('/api/jobs'),
  getJobDetail: (jobId: string) => req<VideoJobItem>(`/api/jobs/${jobId}`),
  createJob: (body: {
    channel_id: string
    topic_seed: string
    visual_mode: string
    dry_run_upload: boolean
  }) => req<VideoJobItem>('/api/jobs', { method: 'POST', body: JSON.stringify(body) }),
  approveJob: (jobId: string) => req<VideoJobItem>(`/api/jobs/${jobId}/approve`, { method: 'POST' }),
  requestRevision: (jobId: string, feedback: string) =>
    req<VideoJobItem>(`/api/jobs/${jobId}/request-revision`, {
      method: 'POST',
      body: JSON.stringify({ feedback }),
    }),
  resumeJob: (jobId: string) => req<VideoJobItem>(`/api/jobs/${jobId}/resume`, { method: 'POST' }),
  regenerateScene: (jobId: string, sceneId: number, narration: string, visual_prompt: string) =>
    req(`/api/jobs/${jobId}/scenes/${sceneId}/regenerate`, {
      method: 'POST',
      body: JSON.stringify({ narration, visual_prompt }),
    }),
  getChannels: () => req<ChannelItem[]>('/api/channels'),
  createChannel: (body: Record<string, unknown>) =>
    req('/api/channels', { method: 'POST', body: JSON.stringify(body) }),
  openLoginBrowser: (channelId: string) =>
    req(`/api/channels/${channelId}/open-login`, { method: 'POST' }),
  getSwarmAccounts: () => req<SwarmAccountItem[]>('/api/swarm/accounts'),
  createSwarmAccount: (body: Record<string, unknown>) =>
    req('/api/swarm/accounts', { method: 'POST', body: JSON.stringify(body) }),
  resetSwarmAccount: (accountId: string) =>
    req(`/api/swarm/accounts/${accountId}/reset`, { method: 'POST' }),
  updateQuota: (daily_token_limit: number, daily_video_limit_per_channel: number) =>
    req('/api/quota/settings', {
      method: 'POST',
      body: JSON.stringify({ daily_token_limit, daily_video_limit_per_channel }),
    }),
  cleanupWorkspace: () => req<{ cleaned_jobs: number; freed_mb: number }>('/api/maintenance/cleanup', { method: 'POST' }),
  getDiagnostics: (jobId: string) => req<{ files: Array<{ name: string; url: string; size_kb: number }> }>(`/api/diagnostics/${jobId}`),
}
