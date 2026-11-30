import { useEffect, useState } from 'react'
import { api, getRunStreamUrl } from '../services/api'
import type { AgentMonitoring, AuditEvent } from '../types/api'

type StreamStatus =
    | 'connecting'
    | 'connected'
    | 'reconnecting'
    | 'complete'
    | 'error'

interface StreamState {
    runId: string
    events: AuditEvent[]
    monitoring: AgentMonitoring | null
    status: StreamStatus
    error: string | null
}

function initialState(runId: string): StreamState {
    return {
        runId,
        events: [],
        monitoring: null,
        status: 'connecting',
        error: null,
    }
}

export function useRunStream(runId: string) {
    const [state, setState] = useState<StreamState>(() => initialState(runId))

    useEffect(() => {
        let disposed = false
        let completed = false
        let lastEventId = 0
        let inFlight: Promise<void> | null = null
        let timer: ReturnType<typeof setInterval> | undefined

        const controller = new AbortController()
        const source = new EventSource(getRunStreamUrl(runId))

        function update(updater: (previous: StreamState) => StreamState) {
            if (disposed) return

            setState((previous) => updater(previous.runId === runId ? previous : initialState(runId)))
        }

        function stopPolling() {
            if (timer !== undefined) {
                clearInterval(timer)
                timer = undefined
            }
        }

        function refreshMonitoring(): Promise<void> {
            if (disposed) return Promise.resolve()
            if (inFlight) return inFlight

            inFlight = (async () => {
                try {
                    const monitoring = await api.monitoring(runId, controller.signal)

                    update((previous) => ({
                        ...previous,
                        monitoring,
                        error: previous.status === 'error' ? previous.error : null,
                    }))
                } catch (err) {
                    if (disposed) return

                    update((previous) => ({
                        ...previous,
                        error: err instanceof Error ? err.message : 'Monitoring refresh failed',
                    }))
                } finally {
                    inFlight = null
                }
            })()

            return inFlight
        }

        async function finalizeMonitoring() {
            stopPolling()

            if (inFlight) {
                await inFlight
            }

            if (!disposed) {
                await refreshMonitoring()
            }
        }

        function failStream(message: string) {
            completed = true
            source.close()
            stopPolling()

            update((previous) => ({
                ...previous,
                status: 'error',
                error: message,
            }))
        }

        source.onopen = () => {
            if (disposed || completed) return

            update((previous) => ({
                ...previous,
                status: 'connected',
                error: null,
            }))
        }

        source.addEventListener('audit', (message) => {
            if (disposed || completed) return

            try {
                const event = JSON.parse(message.data) as AuditEvent

                if (
                    event.run_id !== runId || !Number.isSafeInteger(event.id) ||
                    event.id <= 0 || typeof event.event_type !== 'string' ||
                    typeof event.timestamp !== 'string' || !event.payload ||
                    typeof event.payload !== 'object' || Array.isArray(event.payload)
                ) {
                    throw new Error('Invalid audit event')
                }

                if (event.id <= lastEventId) return

                lastEventId = event.id

                update((previous) => {
                    if (previous.events.some((existing) => existing.id === event.id)) {
                        return previous
                    }

                    return {
                        ...previous,
                        events: [...previous.events, event].sort((a, b) => a.id - b.id),
                        status: 'connected',
                    }
                })
            } catch {
                failStream('Invalid audit stream payload')
            }
        })

        source.addEventListener('complete', () => {
            if (disposed || completed) return

            completed = true
            source.close()

            update((previous) => ({
                ...previous,
                status: 'complete',
            }))

            void finalizeMonitoring()
        })

        source.addEventListener('stream_error', () => {
            failStream('Backend terminated the audit stream')
        })

        source.onerror = () => {
            if (disposed || completed) return

            if (source.readyState === EventSource.CLOSED) {
                failStream('Audit stream connection closed')
                return
            }

            update((previous) => ({
                ...previous,
                status: 'reconnecting',
            }))
        }

        void refreshMonitoring()

        timer = setInterval(() => {
            if (!completed) {
                void refreshMonitoring()
            }
        }, 1000)

        return () => {
            disposed = true
            controller.abort()
            source.close()
            stopPolling()
        }
    }, [runId])

    return state.runId === runId ? state : initialState(runId)
}