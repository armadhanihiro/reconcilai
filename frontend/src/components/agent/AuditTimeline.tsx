import {
    Terminal,
    BrainCircuit,
    ShieldCheck,
    Wrench,
    AlertTriangle,
    CircleCheck,
    ChevronRight,
} from 'lucide-react'

import type { AuditEvent } from '../../types/api'

function describeEvent(event: AuditEvent) {
    const p = event.payload

    switch (event.event_type) {
        case 'agent_decision': {
            const calls = Array.isArray(p.tool_calls) ? p.tool_calls : []
            const names = calls.map((call) => String(call.name)).join(', ')

            return {
                title: `Decision ${p.decision_number}`,
                description: String(p.summary || '') || (names ? `Selected tools: ${names}` : 'Provider returned a decision'),
                icon: BrainCircuit,
                color: 'text-accent',
            }
        }

        case 'agent_tool_requested': {
            const args = p.arguments as
                | Record<string, unknown>
                | undefined

            return {
                title: `Step ${p.step} · ${p.tool}`,
                description: typeof args?.reason === 'string' ? args.reason : 'Tool execution requested',
                icon: Terminal,
                color: 'text-accent',
            }
        }

        case 'agent_tool_completed': {
            const result = p.result as
                | Record<string, unknown>
                | undefined

            return {
                title: `${p.tool} completed`,
                description: result?.success === true ? 'Tool returned successfully' : String(result?.message || 'Tool did not succeed'),
                icon: CircleCheck,
                color: result?.success === true ? 'text-success' : 'text-danger',
            }
        }

        case 'recovery_applied':
            return {
                title: `Recovery · ${p.action}`,
                description: String(p.reason || 'Recovery committed'),
                icon: Wrench,
                color: 'text-success',
            }

        case 'recovery_rejected':
            return {
                title: 'Recovery blocked by policy',
                description: String(
                p.message || p.reason || 'Policy rejected the action',
                ),
                icon: ShieldCheck,
                color: 'text-warning',
            }

        case 'verification_completed':
        case 'final_verification_completed':
            return {
                title: event.event_type === 'final_verification_completed' ? 'Final integrity verification' : 'Independent verification',
                description: p.passed === true ? 'Integrity checks passed' : 'Integrity checks did not pass',
                icon: ShieldCheck,
                color: p.passed === true ? 'text-success' : 'text-warning',
            }

        case 'agent_run_finalized':
            return {
                title: `Run finalized · ${p.run_status}`,
                description: String(p.message || p.termination_reason || ''),
                icon: ShieldCheck,
                color: p.verified_success === true ? 'text-success' : 'text-warning',
            }

        case 'provider_retry':
        case 'provider_fallback':
            return {
                title: event.event_type.replaceAll('_', ' '),
                description: String(p.error_type || ''),
                icon: AlertTriangle,
                color: 'text-warning',
            }

        default:
            return {
                title: event.event_type.replaceAll('_', ' '),
                description: '',
                icon: Terminal,
                color: 'text-muted',
            }
    }
}

export function AuditTimeline({ events }: { events: AuditEvent[] }) {
    if (!events.length) {
        return (
            <div className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted">
                Waiting for persisted execution events...
            </div>
        )
    }

    return (
        <div className="space-y-3">
            <div className="flex justify-between text-xs text-muted">
                <span>Execution audit trail</span>
                <span>{events.length} events · newest first</span>
            </div>

            <div className="max-h-[480px] space-y-2 overflow-y-auto pr-1">
                {[...events].reverse().map((event) => {
                    const item = describeEvent(event)
                    const Icon = item.icon

                    return (
                        <details key={event.id} className="group rounded-lg border border-border bg-background">
                            <summary className="flex cursor-pointer list-none items-start gap-3 p-3">
                                <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${item.color}`}/>

                                <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className={`text-xs font-medium ${item.color}`}>
                                            {item.title}
                                        </span>

                                        <span className="font-mono text-[10px] text-muted">
                                            {new Date(event.timestamp).toLocaleTimeString()}
                                        </span>
                                    </div>

                                    {item.description && (
                                        <p className="mt-1 break-words text-xs leading-relaxed text-muted">
                                            {item.description}
                                        </p>
                                    )}
                                </div>

                                <ChevronRight className="h-4 w-4 shrink-0 text-muted transition-transform group-open:rotate-90" />
                            </summary>

                            <div className="border-t border-border p-3">
                                <p className="mb-2 font-mono text-[10px] text-muted">
                                    Audit event #{event.id}
                                </p>

                                <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md bg-surface p-3 font-mono text-[11px] leading-relaxed text-muted">
                                    {JSON.stringify(event.payload, null, 2)}
                                </pre>
                            </div>
                        </details>
                    )
                })}
            </div>
        </div>
    )
}