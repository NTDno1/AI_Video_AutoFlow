import { Background, Controls, MarkerType, ReactFlow, type Edge, type Node } from '@xyflow/react'
import type { StageMetric } from '../types'

const STAGE_LABELS: Record<string, string> = {
  STAGE_1_IDEATION: '1. Ideation (Dedup)',
  STAGE_2_SCRIPT: '2. Script + Style Bible',
  STAGE_3_CRITIQUE_SEO: '3. Critique & SEO',
  STAGE_4_VOICE_SUB: '4. Edge-TTS Audio-First',
  STAGE_5_VISUAL: '5. Visual 5A→5B Swarm',
  STAGE_6_RENDER: '6. FFmpeg Auto Render',
  STAGE_7_UPLOAD: '7. Browser Upload',
}

export function PipelineDag({ metrics }: { metrics: StageMetric[] }) {
  const nodes: Node[] = metrics.map((m, idx) => ({
    id: m.stage,
    position: { x: idx * 215, y: idx % 2 === 0 ? 30 : 120 },
    data: {
      label: (
        <div className="text-left leading-tight">
          <div className="font-semibold text-slate-100">{STAGE_LABELS[m.stage] || m.stage}</div>
          <div className="mt-1 text-[11px] text-slate-400">
            Jobs: <span className="text-cyan-300 font-semibold">{m.active_jobs}</span> •{' '}
            {m.avg_duration_ms > 0 ? `${(m.avg_duration_ms / 1000).toFixed(1)}s` : '—'}
          </div>
          {m.tokens_used > 0 && (
            <div className="text-[11px] text-amber-300">{m.tokens_used.toLocaleString()} tok</div>
          )}
        </div>
      ),
    },
    style: {
      background: m.active_jobs > 0 ? '#0f2942' : '#0f172a',
      border: m.active_jobs > 0 ? '1.5px solid #06b6d4' : '1px solid #334155',
      borderRadius: '10px',
      padding: '8px 10px',
      width: 190,
      color: '#f8fafc',
    },
  }))

  const edges: Edge[] = metrics.slice(0, -1).map((m, idx) => ({
    id: `e-${idx}`,
    source: m.stage,
    target: metrics[idx + 1].stage,
    animated: m.active_jobs > 0,
    markerEnd: { type: MarkerType.ArrowClosed, color: '#38bdf8' },
    style: { stroke: '#38bdf8', strokeWidth: 1.5 },
  }))

  // Feedback loop edge Stage 3 -> Stage 2
  edges.push({
    id: 'e-rev',
    source: 'STAGE_3_CRITIQUE_SEO',
    target: 'STAGE_2_SCRIPT',
    label: 'Sửa (max 2)',
    style: { stroke: '#f59e0b', strokeDasharray: '4 3' },
    labelStyle: { fill: '#fbbf24', fontSize: 10 },
  })

  return (
    <div className="h-64 w-full rounded-xl border border-slate-800 bg-slate-950/70 overflow-hidden">
      <ReactFlow nodes={nodes} edges={edges} fitView proOptions={{ hideAttribution: true }}>
        <Background color="#1e293b" gap={18} />
        <Controls className="!bg-slate-900 !border-slate-700" />
      </ReactFlow>
    </div>
  )
}
