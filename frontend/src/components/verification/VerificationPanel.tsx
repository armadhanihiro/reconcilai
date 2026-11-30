import {
    ShieldCheck,
    CheckCircle2,
    XCircle,
    Clock3,
    ChevronDown,
} from 'lucide-react'

import type {
    AuditEvent,
    VerificationReport,
} from '../../types/api'

import { Panel } from '../ui/Panel'
import { StatusBadge } from '../ui/StatusBadge'

interface Props {
    events: AuditEvent[]
}

const invariantLabels: Record<string, string> = {
    order_conservation: 'Order conservation',
    transaction_uniqueness: 'Transaction uniqueness',
    financial_integrity: 'Financial integrity',
    state_consistency: 'State consistency',
    processing_progress: 'Processing progress',
    policy_compliance: 'Policy compliance',
}

export function VerificationPanel({ events }: Props) {
    const finalEvent = events.findLast((event) => event.event_type === 'final_verification_completed')
    const finalized = events.findLast((event) => event.event_type === 'agent_run_finalized')
    const report = finalEvent?.payload.report as
        | VerificationReport
        | undefined

    const verified =
        report?.passed === true && report.total_checks === 6 &&
        report.passed_checks === 6 && report.failed_checks === 0 &&
        Array.isArray(report.checks) && report.checks.length === 6 &&
        Object.keys(invariantLabels).every((name) => report.checks.filter((check) => check.name === name && check.passed === true).length === 1) &&
        finalized?.payload.verified_success === true && finalized?.payload.run_status === 'succeeded'

    const status = verified
        ? 'Verified': report?.passed === false
        ? 'Failed' : finalized
        ? 'Not verified' : 'Pending'

    return (
        <Panel
            title="Independent verification"
            subtitle="Business integrity verified independently of the agent"
            icon={ShieldCheck}
            action={
                <StatusBadge
                    label={status}
                    tone={
                        verified
                        ? 'success' : report?.passed === false
                        ? 'danger' : 'neutral'
                    }
                />
            }
        >
            {!report ? (
                <div className="flex flex-col items-center gap-3 py-10 text-center">
                    <Clock3 className="h-8 w-8 text-muted" />

                    <p className="text-sm text-muted">
                        {finalized
                        ? 'Execution ended without final verification.'
                        : 'Awaiting independent verification.'}
                    </p>
                </div>
            ) : (
                <div className="space-y-4">
                    <div
                        className={`rounded-xl border p-4 ${
                        verified
                            ? 'border-success/30 bg-success/5'
                            : 'border-border bg-background'
                        }`}
                    >
                        <div className="flex items-center justify-between">
                            <div>
                                <p className="text-xs text-muted">
                                    Business invariants
                                </p>

                                <p className="mt-1 font-mono text-3xl font-semibold">
                                    {report.passed_checks}
                                    <span className="text-muted">
                                        /{report.total_checks}
                                    </span>
                                </p>
                            </div>

                            <ShieldCheck
                                className={`h-9 w-9 ${
                                verified ? 'text-success' : 'text-muted'
                                }`}
                            />
                        </div>

                        <p className="mt-3 text-xs text-muted">
                            {verified
                                ? 'Recovery independently verified and finalized.'
                                : 'Verified recovery has not been established.'}
                        </p>
                    </div>

                    <div className="space-y-2">
                        {report.checks.map((check, index) => (
                            <details key={`${check.name}-${index}`} className="group rounded-lg border border-border bg-background">
                                <summary className="flex cursor-pointer list-none items-start gap-3 p-3">
                                    {check.passed ? (
                                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                                    ) : (
                                        <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
                                    )}

                                    <div className="min-w-0 flex-1">
                                        <p className="text-sm font-medium">
                                            {invariantLabels[check.name] ?? check.name}
                                        </p>

                                        <p className="mt-1 text-xs text-muted">
                                            {check.summary}
                                        </p>
                                    </div>

                                    <ChevronDown className="h-4 w-4 shrink-0 text-muted group-open:rotate-180" />
                                </summary>

                                <div className="border-t border-border p-3">
                                    <p className="mb-2 text-xs text-muted">
                                        Verification evidence
                                    </p>

                                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-surface p-3 font-mono text-xs text-muted">
                                        {JSON.stringify(check.evidence, null, 2)}
                                    </pre>
                                </div>
                            </details>
                        ))}
                    </div>

                    <p className="text-xs text-muted">
                        Verified at{' '}{new Date(report.verified_at).toLocaleString()}
                    </p>
                </div>
            )}
        </Panel>
    )
}