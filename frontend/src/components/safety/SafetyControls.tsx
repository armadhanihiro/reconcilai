import { useRef, useState } from 'react'
import {
    ShieldAlert,
    Octagon,
    RotateCcw,
    LoaderCircle,
} from 'lucide-react'

import type { SafetyStatus } from '../../types/api'
import { api } from '../../services/api'
import { Panel } from '../ui/Panel'
import { StatusBadge } from '../ui/StatusBadge'

interface Props {
    safety: SafetyStatus
    connected: boolean
    onRefresh: () => void
}

export function SafetyControls({ safety, connected, onRefresh }: Props) {
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [message, setMessage] = useState<string | null>(null)
    const [resetConfirmed, setResetConfirmed] = useState(false)

    const pending = useRef(false)

    async function activate() {
        if (pending.current) return

        pending.current = true
        setBusy(true)
        setError(null)
        setMessage(null)

        try {
            const result = await api.killSwitch('Operator activated emergency stop from dashboard.')

            if (!result.kill_switch) {
                throw new Error('Emergency stop was not confirmed.')
            }

            setMessage('Emergency stop latched. Stop request dispatched.')
            setResetConfirmed(false)
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Emergency stop could not be confirmed.')
        } finally {
            pending.current = false
            setBusy(false)
            onRefresh()
        }
    }

    async function reset() {
        if (pending.current || !resetConfirmed) return

        pending.current = true
        setBusy(true)
        setError(null)
        setMessage(null)

        try {
            const result = await api.resetKillSwitch('Operator manually reset the safety interlock.',)

            if (result.kill_switch !== false || result.worker_enabled !== false || result.agent_running !== false) {
                throw new Error('Safe reset was not confirmed.')
            }

            setMessage('Safety interlock reset. Processing remains paused.')
            setResetConfirmed(false)
        } catch (err) {
            setError(err instanceof Error ? err.message: 'Safety reset failed.')
        } finally {
            pending.current = false
            setBusy(false)
            onRefresh()
        }
    }

    return (
        <Panel
            title="Safety controls"
            subtitle="Human oversight and emergency intervention"
            icon={ShieldAlert}
            action={
                <StatusBadge
                    label={safety.kill_switch ? 'STOPPED' : 'Armed'}
                    tone={safety.kill_switch ? 'danger' : 'success'}
                />
            }
        >
            <div className="space-y-4">
                <div className="rounded-lg border border-danger/25 bg-danger/5 p-3">
                    <p className="text-xs font-medium text-danger">
                        Emergency kill switch
                    </p>

                    <p className="mt-2 text-xs leading-relaxed text-muted">
                        Stop autonomous execution and transaction
                        processing. Committed transactions are preserved.
                    </p>
                </div>

                <button
                    type="button"
                    onClick={activate}
                    disabled={busy || safety.kill_switch}
                    className="flex w-full items-center justify-center gap-2 rounded-lg bg-red-600 px-4 py-3 text-sm font-semibold text-white hover:bg-red-500 disabled:cursor-not-allowed disabled:opacity-50"
                >
                    {busy ? (
                        <LoaderCircle className="h-4 w-4 animate-spin" />
                    ) : (
                        <Octagon className="h-4 w-4" />
                    )}

                    {safety.kill_switch
                        ? 'Emergency stop active'
                        : 'EMERGENCY STOP'}
                </button>

                {!connected && (
                    <p className="text-xs text-warning">
                        Connection degraded. Emergency stop delivery
                        cannot be guaranteed.
                    </p>
                )}

                {safety.kill_switch && (
                    <div className="space-y-3 border-t border-border pt-4">
                        <p className="text-xs text-muted">
                            Manual reset is required. Reset does not
                            automatically resume autonomous recovery.
                        </p>

                        <label className="flex items-start gap-2 text-xs text-muted">
                            <input
                                type="checkbox"
                                checked={resetConfirmed}
                                onChange={(event) =>
                                setResetConfirmed(event.target.checked)
                                }
                                className="mt-0.5 accent-accent"
                            />

                            I have reviewed the interrupted execution.
                        </label>

                        <button
                            type="button"
                            onClick={reset}
                            disabled={
                                busy ||
                                !connected ||
                                !resetConfirmed ||
                                safety.agent_running ||
                                safety.worker_running
                            }
                            className="flex w-full items-center justify-center gap-2 rounded-lg border border-border bg-surface-raised p-2.5 text-xs hover:text-accent disabled:opacity-40"
                        >
                            <RotateCcw className="h-4 w-4" />
                            Reset safety interlock
                        </button>
                    </div>
                )}

                {error && (
                    <p role="alert" className="text-xs text-danger">
                        {error}
                    </p>
                )}

                {message && (
                    <p role="status" className="text-xs text-muted">
                        {message}
                    </p>
                )}
            </div>
        </Panel>
    )
}