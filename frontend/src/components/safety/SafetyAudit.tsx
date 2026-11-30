import { useEffect, useState } from 'react'
import {
    ShieldAlert,
    ShieldCheck,
    History,
} from 'lucide-react'

import { api } from '../../services/api'
import type { AuditEvent } from '../../types/api'
import { Panel } from '../ui/Panel'

const safetyEvents: Record<string, string> = {
    recovery_rejected: 'Recovery action blocked',
    recovery_applied: 'Authorized recovery applied',
    kill_switch_activated: 'Emergency stop activated',
    emergency_stop_dispatched: 'Emergency stop dispatched',
    kill_switch_reset: 'Safety interlock reset',
    orphaned_run_reconciled: 'Orphaned execution reconciled',
}

export function SafetyAudit() {
    const [events, setEvents] = useState<AuditEvent[]>([])
    const [error, setError] = useState<string | null>(null)
    const [loading, setLoading] = useState(true)

    useEffect(() => {
        let disposed = false
        let refreshing = false

        async function refresh() {
            if (disposed || refreshing) return

            refreshing = true

            try {
                const result = await api.audit(undefined, 1000)

                if (disposed) return

                setEvents(result.filter((event) => Object.hasOwn(safetyEvents, event.event_type)).sort((a, b) => b.id - a.id))
                setError(null)
            } catch (err) {
                if (!disposed) {
                    setError(err instanceof Error ? err.message : 'Safety audit unavailable',)
                }
            } finally {
                refreshing = false

                if (!disposed) {
                    setLoading(false)
                }
            }
        }

        void refresh()

        const timer = setInterval(() => {
            void refresh()
        }, 2000)

        return () => {
            disposed = true
            clearInterval(timer)
        }
    }, [])

    return (
        <Panel
            title="Safety audit"
            subtitle="Recent persisted safety and policy events"
            icon={History}
        >
            <div className="space-y-3">
                {error && (
                    <p role="alert" className="text-xs text-danger">
                        {error}. Displayed events may be stale.
                    </p>
                )}

                {loading ? (
                    <p className="py-4 text-xs text-muted">
                        Loading safety events...
                    </p>
                ) : events.length === 0 ? (
                    <p className="py-4 text-xs text-muted">
                        No safety events in the retrieved audit window.
                    </p>
                ) : (
                    <div className="max-h-80 space-y-2 overflow-y-auto">
                        {events.map((event) => {
                            const warning =
                                event.event_type === 'recovery_rejected' ||
                                event.event_type === 'kill_switch_activated' ||
                                event.event_type === 'emergency_stop_dispatched'

                            const Icon = warning ? ShieldAlert : ShieldCheck

                            return (
                                <details key={event.id} className="rounded-lg border border-border bg-background">
                                    <summary className="flex cursor-pointer list-none items-start gap-2 p-3">
                                        <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${warning ? 'text-warning' : 'text-success'}`}/>

                                        <div className="min-w-0 flex-1">
                                            <p className="text-xs font-medium">
                                                {safetyEvents[event.event_type]}
                                            </p>

                                            <p className="mt-1 text-[10px] text-muted">
                                                #{event.id} ·{' '}{new Date(event.timestamp).toLocaleTimeString()}
                                            </p>
                                        </div>
                                    </summary>

                                    <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-all border-t border-border p-3 font-mono text-[10px] text-muted">
                                        {JSON.stringify(event.payload, null, 2)}
                                    </pre>
                                </details>
                            )
                        })}
                    </div>
                )}

                <p className="text-[10px] text-muted">
                    {events.length} matching events · latest 1,000
                    audit records
                </p>
            </div>
        </Panel>
    )
}