import { Activity, Server, Database, Cpu, Bot } from 'lucide-react'
import type { DashboardData } from '../../hooks/useDashboard'
import { Panel } from '../ui/Panel'
import { StatusBadge } from '../ui/StatusBadge'

export function SystemHealth({ data, connected }: { data: DashboardData, connected: boolean }) {
    const { health, safety, activeRun } = data
    const workerRunning = safety.worker_enabled && safety.worker_running
    const rows = [
        {
            label: 'Backend API',
            icon: Server,
            value: connected ? health.status : 'Disconnected',
            healthy: connected && health.status === 'healthy',
        },
        {
            label: 'Database',
            icon: Database,
            value: connected ? health.database : 'Unknown',
            healthy: connected && health.database === 'connected',
        },
        {
            label: 'Transaction worker',
            icon: Cpu,
            value: !connected
                ? 'Unknown' : workerRunning
                ? 'Running': safety.worker_running
                ? 'Paused' : 'Stopped',
            healthy: connected && workerRunning,
        },
        {
            label: 'Autonomous agent',
            icon: Bot,
            value: !connected
                ? 'Unknown' : activeRun.runtime_running
                ? 'Executing': activeRun.active
                ? 'Finalizing' : 'Idle',
            healthy: connected && activeRun.runtime_running,
        },
    ]

    return (
        <Panel
            title="System health"
            subtitle="Service and runtime availability"
            icon={Activity}
        >
            <div className="divide-y divide-border">
                {rows.map(({ label, icon: Icon, value, healthy }) => (
                    <div
                        key={label}
                        className="flex items-center justify-between gap-3 py-3 first:pt-0"
                    >
                        <div className="flex items-center gap-2">
                            <Icon className="h-4 w-4 text-muted" />
                            <span className="text-sm">{label}</span>
                        </div>

                        <StatusBadge
                            label={value}
                            tone={healthy ? 'success' : 'neutral'}
                        />
                    </div>
                ))}
            </div>

            <div className="mt-4 rounded-lg border border-border bg-background p-3">
                <div className="flex items-center justify-between">
                    <span className="text-xs text-muted">Safety interlock</span>

                    <StatusBadge
                        label={
                            !connected
                                ? 'Unknown' : safety.kill_switch
                                ? 'Engaged' : 'Armed'
                        }
                        tone={
                            !connected
                                ? 'neutral' : safety.kill_switch
                                ? 'danger' : 'success'
                        }
                    />
                </div>
            </div>
        </Panel>
    )
}