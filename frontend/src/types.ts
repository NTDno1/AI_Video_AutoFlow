export interface StageMetric {
  stage: string
  active_jobs: number
  avg_duration_ms: number
  tokens_used: number
}

export interface JobEvent {
  id: number
  job_id: string
  stage: string
  level: string
  message: string
  tokens_delta: number
  duration_ms: number
  created_at: string | null
}

export interface DashboardSummary {
  total_jobs: number
  status_counts: Record<string, number>
  stage_metrics: StageMetric[]
  budget: {
    llm_tokens: { limit: number; committed: number; reserved: number; remaining: number }
    channel_videos: { limit: number; committed: number; reserved: number; remaining: number }
    video_credits: { committed: number; reserved: number }
  }
  router9: {
    online: boolean
    base_url: string
    models: string[]
    usage_stats: Record<string, unknown> | null
    error: string | null
  }
  active_tasks: number
  workspace_used_mb: number
  workspace_limit_mb: number
  swarm_active: number
  swarm_cooldown: number
  recent_events: JobEvent[]
}

export interface ChannelItem {
  id: string
  name: string
  platform: string
  niche: string
  format_preset: string
  voice: string
  profile_dir: string
  require_manual_approval: boolean
  ai_disclosure_default: boolean
  visibility: string
  daily_video_limit: number
  jitter_minutes: number
  is_profile_locked: boolean
  locked_by: string | null
}

export interface SceneItem {
  scene_id: number
  narration: string
  estimated_duration: number
  actual_duration?: number
  visual_prompt: string
  motion_prompt: string
}

export interface VideoJobItem {
  id: string
  channel_id: string
  topic_seed: string
  title: string | null
  status: string
  current_stage: string
  visual_mode: string
  format_preset: string
  music_mood: string
  revision_count: number
  dry_run_upload: boolean
  script_json: {
    style_bible?: Record<string, string>
    scenes?: SceneItem[]
    metadata?: Record<string, unknown>
  } | null
  tokens_used: number
  credits_used: number
  output_video_url: string | null
  thumbnail_url: string | null
  published_urls: Record<string, string> | null
  diagnostic_bundle_dir: string | null
  error_message: string | null
  created_at: string | null
  updated_at: string | null
  shots?: Array<{
    id: number
    scene_id: number
    shot_id: string
    shot_order: number
    is_scene_cut: boolean
    duration: number
    status: string
    provider_used: string | null
    account_id: string | null
    external_task_id: string | null
  }>
  events?: JobEvent[]
}

export interface SwarmAccountItem {
  id: string
  name: string
  provider: string
  capability: string
  weight: number
  daily_credit_limit: number
  credits_used_today: number
  status: string
  cooldown_until: string | null
}
