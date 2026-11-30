import { History } from 'lucide-react'
import type { AgentRun } from '../../types/api'
import { Panel } from '../ui/Panel'
import { StatusBadge } from '../ui/StatusBadge'

interface RunHistoryProps {
    runs: AgentRun[]
    selectedRunId: string | null
    onSelect: (runId: string) => void
}

export function RunHistory({ runs, selectedRunId, onSelect }: RunHistoryProps) {
    return (
        <Panel
            title="Execution history"
            subtitle="Persisted autonomous recovery runs"
            icon={History}
        >
            {runs.length === 0 ? (
                <p className="py-5 text-center text-xs text-muted">
                    No execution history available.
                </p>
            ) : (
                <div className="max-h-72 space-y-2 overflow-y-auto">
                    {runs.map((run) => (
                        <button
                            key={run.id}
                            type="button"
                            aria-pressed={selectedRunId === run.id}
                            onClick={() => onSelect(run.id)}
                            className={`w-full rounded-lg border p-3 text-left transition-colors ${
                                selectedRunId === run.id
                                ? 'border-accent/50 bg-accent/5'
                                : 'border-border bg-background hover:border-accent/30'
                            }`}
                        >
                            <div className="flex items-center justify-between gap-2">
                                <span className="font-mono text-xs">
                                    {run.id.slice(0, 8)}
                                </span>

                                <StatusBadge
                                    label={run.status}
                                    tone={
                                        run.status === 'succeeded'
                                        ? 'success'
                                        : run.status === 'running'
                                            ? 'info'
                                            : 'warning'
                                    }
                                />
                            </div>

                            <div className="mt-2 flex justify-between gap-2 text-xs text-muted">
                                <span>
                                    {new Date(run.started_at).toLocaleString()}
                                </span>

                                <span>{run.step_count} tools</span>
                            </div>
                        </button>
                    ))}
                </div>
            )}
        </Panel>
    )
}