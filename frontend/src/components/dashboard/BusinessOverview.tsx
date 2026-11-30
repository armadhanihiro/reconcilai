import {
    Package,
    CheckCircle2,
    Clock3,
    ShieldCheck,
    Database,
    Activity,
} from 'lucide-react'

import type { LucideIcon } from 'lucide-react'
import type { BusinessMetrics } from '../../types/api'
import { Panel } from '../ui/Panel'

interface MetricCardProps {
    label: string
    value: number | string
    description: string
    icon: LucideIcon
    color?: string
}

function MetricCard({ label, value, description, icon: Icon, color = 'text-accent' }: MetricCardProps) {
    return (
        <div className="rounded-xl border border-border bg-surface p-5">
            <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-muted">
                    {label}
                </span>

                <Icon className={`h-5 w-5 ${color}`} />
            </div>

            <p className={`mt-4 text-3xl font-semibold tabular-nums ${color}`}>
                {value}
            </p>

            <p className="mt-2 text-xs text-muted">{description}</p>
        </div>
    )
}

export function BusinessOverview({ metrics }: { metrics: BusinessMetrics }) {
    const unresolved = metrics.orders.total - metrics.orders.completed
    const completion = Math.min(100, Math.max(0, metrics.completion_rate))

    return (
        <div className="space-y-4">
            <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-muted" />

                <h2 className="text-xs font-semibold uppercase tracking-widest text-muted">
                    Business transaction overview
                </h2>
            </div>

            <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
                <MetricCard
                    label="Total orders"
                    value={metrics.orders.total}
                    description="Persisted business orders"
                    icon={Package}
                />

                <MetricCard
                    label="Completed orders"
                    value={metrics.orders.completed}
                    description="Successfully acknowledged"
                    icon={CheckCircle2}
                    color="text-success"
                />

                <MetricCard
                    label="Unresolved orders"
                    value={unresolved}
                    description="Pending or quarantined"
                    icon={Clock3}
                    color={unresolved ? 'text-warning' : 'text-success'}
                />

                <MetricCard
                    label="Duplicate transactions"
                    value={metrics.duplicate_transactions}
                    description="Transaction integrity indicator"
                    icon={ShieldCheck}
                    color={metrics.duplicate_transactions ? 'text-danger' : 'text-success'}
                />
            </div>

            <Panel
                title="Transaction processing"
                subtitle="Persisted business state and ledger reconciliation"
                icon={Database}
            >
                <div className="flex items-center justify-between">
                    <span className="text-sm text-muted">Completion rate</span>

                    <span className="font-mono text-lg font-semibold text-accent">
                        {completion.toFixed(1)}%
                    </span>
                </div>

                <div
                    role="progressbar"
                    aria-label="Transaction completion"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={completion}
                    className="mt-3 h-2 overflow-hidden rounded-full bg-surface-raised"
                >
                    <div
                        className="h-full rounded-full bg-success transition-all duration-500"
                        style={{ width: `${completion}%` }}
                    />
                </div>

            <div className="mt-5 grid grid-cols-2 gap-4 md:grid-cols-4">
                {[
                    {
                        label: 'Committed transactions',
                        value: metrics.ledger.committed_transactions,
                    },
                    {
                        label: 'Committed amount',
                        value: (metrics.ledger.committed_amount_cents / 100).toFixed(2),
                    },
                    {
                        label: 'Uncertain transactions',
                        value: metrics.uncertain_transactions,
                    },
                    {
                        label: 'Missing jobs',
                        value: metrics.missing_jobs,
                    },
                ].map((item) => (
                    <div key={item.label}>
                        <p className="text-xs text-muted">{item.label}</p>
                        <p className="mt-1 font-mono text-lg font-semibold">
                            {item.value}
                        </p>
                    </div>
                ))}
            </div>

                <div className="mt-5 grid grid-cols-2 gap-3 border-t border-border pt-4 sm:grid-cols-5">
                    {Object.entries(metrics.jobs).map(([status, count]) => (
                        <div key={status}>
                            <p className="text-xs capitalize text-muted">{status}</p>
                            <p className="mt-1 font-mono text-sm">{count}</p>
                        </div>
                    ))}
                </div>
            </Panel>
        </div>
    )
}