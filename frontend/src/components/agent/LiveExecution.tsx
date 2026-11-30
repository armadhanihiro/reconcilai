import { useEffect, useState } from 'react'
import { Terminal, Activity } from 'lucide-react'
import { useRunStream } from '../../hooks/useRunStream'
import { Panel } from '../ui/Panel'
import { StatusBadge } from '../ui/StatusBadge'
import { AuditTimeline } from './AuditTimeline'
import { VerificationPanel } from '../verification/VerificationPanel'

function Stat({ label, value }: { label: string, value: string | number }) {
    return (
        <div className="rounded-lg border border-border bg-background p-3">
            <p className="text-xs text-muted">{label}</p>
            <p className="mt-2 break-words font-mono text-lg font-semibold">
                {value}
            </p>
        </div>
    )
}

export function LiveExecution({ runId }: { runId: string }) {
    const { events, monitoring, status, error } = useRunStream(runId)
    const [now, setNow] = useState(() => Date.now())

    useEffect(() => {
        const timer = setInterval(() => {
            setNow(Date.now())
        }, 500)

        return () => clearInterval(timer)
    }, [])

    const run = monitoring?.run
    const duration = run ? Math.max(0, ((run.finished_at ? Date.parse(run.finished_at) : now) - Date.parse(run.started_at)) / 1000) : null
    const currentTool = monitoring?.current_tool

    const currentActivity =
        typeof currentTool === 'string'
        ? currentTool : currentTool && typeof currentTool === 'object'
            ? String(
                (currentTool as Record<string, unknown>).name ||
                (currentTool as Record<string, unknown>).tool ||
                'Executing tool',
            )
            : monitoring?.phase.replaceAll('_', ' ') || 'Awaiting telemetry'

    const cost = monitoring?.estimated_cost_usd

    return (
        <>
            <Panel
                title="Autonomous execution"
                subtitle="Live provider telemetry and persisted decisions"
                icon={Terminal}
                action={
                    <StatusBadge
                        label={
                            status === 'connected'
                            ? 'Live' : status === 'complete'
                                ? 'Recorded' : status
                        }
                        tone={
                            status === 'connected'
                            ? 'success' : status === 'error'
                                ? 'danger' : status === 'reconnecting'
                                ? 'warning' : 'neutral'
                        }
                    />
                }
            >
                <div className="space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="break-all font-mono text-[11px] text-muted">
                            {runId}
                        </span>

                        {run && (
                            <StatusBadge
                                label={run.status}
                                tone={
                                    monitoring?.verified_success
                                    ? 'success' : run.status === 'running'
                                        ? 'info' : 'warning'
                                }
                            />
                        )}
                    </div>

                    <div className="rounded-lg border border-accent/20 bg-accent/5 p-3">
                        <div className="flex items-center gap-2">
                            <Activity className="h-4 w-4 text-accent" />

                            <span className="text-xs font-medium capitalize text-accent">
                                {currentActivity}
                            </span>
                        </div>

                        <p className="mt-2 break-words font-mono text-xs text-muted">
                            {monitoring?.model || 'Model pending'}
                        </p>
                    </div>

                    <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
                        <Stat label="Tool calls" value={run?.step_count ?? '—'}/>
                        <Stat label="Recovery actions" value={run?.recovery_count ?? '—'}/>
                        <Stat label="Duration" value={duration === null ? '—' : `${duration.toFixed(1)}s`}/>
                        <Stat label="Total tokens" value={monitoring?.usage.total_tokens.toLocaleString() ?? '—'}/>
                        <Stat label="Provider retries" value={monitoring?.provider_retries ?? '—'}/>
                        <Stat label="Estimated cost" value={cost == null ? 'Unavailable' : `$${cost.toFixed(5)}`}/>
                    </div>

                    {monitoring && (
                        <div className="flex flex-wrap gap-2">
                            <StatusBadge label={`${monitoring.successful_tools} successful tools`} tone="success"/>
                            <StatusBadge label={`${monitoring.failed_tools} failed tools`} tone={monitoring.failed_tools ? 'danger' : 'neutral'}/>
                            <StatusBadge label={monitoring.fallback_used ? 'Fallback model used' : 'No fallback'}/>
                        </div>
                    )}

                    {monitoring && !monitoring.cost_estimation_complete && (
                        <p className="text-[11px] text-muted">
                            Cost estimate incomplete. Model pricing may not be configured.
                        </p>
                    )}

                    {error && (
                        <p role="alert" className="text-xs text-warning">
                            {error}
                        </p>
                    )}

                    <AuditTimeline events={events} />
                </div>
            </Panel>

            <VerificationPanel events={events} />
        </>
    )
}