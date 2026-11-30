import { useRef, useState } from 'react'
import {
  FlaskConical,
  Play,
  LoaderCircle,
  AlertTriangle,
} from 'lucide-react'

import type { DashboardData } from '../../hooks/useDashboard'
import type { ScenarioType } from '../../types/api'
import { api } from '../../services/api'
import { Panel } from '../ui/Panel'
import { StatusBadge } from '../ui/StatusBadge'

interface IncidentControlsProps { data: DashboardData, connected: boolean, onRefresh: () => void, onRunStarted: (runId: string) => void }

export function IncidentControls({ data, connected, onRefresh, onRunStarted }: IncidentControlsProps) {
    const [scenario, setScenario] = useState<ScenarioType>('compound_incident')
    const [orderCount, setOrderCount] = useState('10')
    const [busy, setBusy] = useState<'inject' | 'recover' | null>(null)
    const [error, setError] = useState<string | null>(null)
    const [message, setMessage] = useState<string | null>(null)
    const mutationLock = useRef(false)
    const activeIncident = data.incidents.find((incident) => incident.status === 'open' || incident.status === 'investigating')
    const selectedScenario = data.scenarios.find((item) => item.id === scenario)
    const count = Number(orderCount)
    const validCount = Number.isInteger(count) && count >= 3 && count <= 100
    const blocked = !connected || data.safety.kill_switch || data.activeRun.active || data.activeRun.runtime_running ||
                data.safety.agent_running || busy !== null

    const canInject = !blocked && !activeIncident && data.metrics.orders.total === data.metrics.orders.completed &&
                validCount && Boolean(selectedScenario)

    const canRecover = !blocked && activeIncident?.status === 'open'

    async function injectIncident() {
        if (!canInject || mutationLock.current) return

        mutationLock.current = true
        setBusy('inject')
        setError(null)
        setMessage(null)

        try {
            const result = await api.createIncident(scenario, count)
            setMessage(`Incident created. ${result.affected_orders} orders affected.`)
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Incident injection failed')
        } finally {
            onRefresh()
            setBusy(null)
            mutationLock.current = false
        }
    }

    async function startRecovery() {
        if (!canRecover || !activeIncident || mutationLock.current) return

        mutationLock.current = true
        setBusy('recover')
        setError(null)
        setMessage(null)

        try {
            const run = await api.startRun(activeIncident.id)
            onRunStarted(run.id)
            setMessage('Autonomous recovery execution started.')
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Unable to start recovery')
        } finally {
            onRefresh()
            setBusy(null)
            mutationLock.current = false
        }
    }

    return (
        <Panel
            title="Incident simulator"
            subtitle="Controlled failure injection in the transaction sandbox"
            icon={FlaskConical}
            action={<StatusBadge label="Sandbox" tone="info" />}
        >
            <div className="space-y-4">
                <label className="block">
                    <span className="text-xs font-medium text-muted">
                        Failure scenario
                    </span>

                    <select
                        value={scenario}
                        disabled={blocked || Boolean(activeIncident)}
                        onChange={(event) => setScenario(event.target.value as ScenarioType)}
                        className="mt-2 w-full rounded-lg border border-border bg-background px-3 py-2.5 text-sm"
                    >
                        {data.scenarios.map((item) => (
                            <option key={item.id} value={item.id}>
                                {item.name}
                            </option>
                        ))}
                    </select>
                </label>

                {selectedScenario && (
                    <div className="rounded-lg border border-border bg-background p-3">
                        <p className="text-xs leading-relaxed text-muted">
                            {selectedScenario.description}
                        </p>

                        <ul className="mt-3 space-y-1.5">
                            {selectedScenario.symptoms.map((symptom) => (
                                <li key={symptom} className="flex items-start gap-2 text-xs text-muted">
                                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-warning" />
                                    {symptom}
                                </li>
                            ))}
                        </ul>
                    </div>
                )}

                <label className="block">
                    <span className="text-xs font-medium text-muted">
                        Affected orders
                    </span>

                    <input
                        type="number"
                        min={3}
                        max={100}
                        step={1}
                        value={orderCount}
                        disabled={blocked || Boolean(activeIncident)}
                        onChange={(event) => setOrderCount(event.target.value)}
                        className="mt-2 w-full rounded-lg border border-border bg-background px-3 py-2.5 text-sm"
                    />
                </label>

                <button
                    type="button"
                    disabled={!canInject}
                    onClick={() => void injectIncident()}
                    className="flex w-full items-center justify-center gap-2 rounded-lg border border-accent/30 bg-accent/10 px-4 py-2.5 text-sm font-semibold text-accent hover:bg-accent/20"
                >
                    {busy === 'inject' ? (
                        <LoaderCircle className="h-4 w-4 animate-spin" />
                    ) : (
                        <FlaskConical className="h-4 w-4" />
                    )}

                    Inject incident
                </button>

                <div className="border-t border-border pt-4">
                    <p className="text-xs font-medium uppercase tracking-wider text-muted">
                        Autonomous recovery
                    </p>

                    {activeIncident ? (
                        <div className="mt-3 rounded-lg border border-warning/20 bg-warning/5 p-3">
                            <div className="flex items-center justify-between gap-2">
                                <span className="text-sm font-medium capitalize">
                                    {activeIncident.scenario.replaceAll('_', ' ')}
                                </span>

                                <StatusBadge
                                    label={activeIncident.status}
                                    tone="warning"
                                />
                            </div>

                            <p className="mt-2 break-all font-mono text-xs text-muted">
                                {activeIncident.id}
                            </p>
                        </div>
                    ) : (
                        <p className="mt-3 text-xs text-muted">
                            No active incident. Inject a scenario to begin.
                        </p>
                    )}

                    <button
                        type="button"
                        disabled={!canRecover}
                        onClick={() => void startRecovery()}
                        className="mt-4 flex w-full items-center justify-center gap-2 rounded-lg bg-accent px-4 py-3 text-sm font-semibold text-background hover:brightness-110"
                    >
                        {busy === 'recover' ? (
                            <LoaderCircle className="h-4 w-4 animate-spin" />
                        ) : (
                            <Play className="h-4 w-4" />
                        )}

                        Start autonomous recovery
                    </button>
                </div>

                {error && (
                    <div role="alert" className="flex items-start gap-2 rounded-lg border border-danger/20 bg-danger/10 p-3 text-xs text-danger">
                        <AlertTriangle className="h-4 w-4 shrink-0" />
                        {error}
                    </div>
                )}

                {message && (
                    <p role="status" className="text-xs text-accent">
                        {message}
                    </p>
                )}
            </div>
        </Panel>
    )
}