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
        let lastEventId = 0
        let completed = false
        let refreshing = false

        const controller = new AbortController()
        const source = new EventSource(getRunStreamUrl(runId))

        function update(updater: (previous: StreamState) => StreamState) {
            if (disposed) return

            setState((previous) => updater(previous.runId === runId ? previous : initialState(runId)),)
        }

        async function refreshMonitoring() {
            if (disposed || refreshing) return

            refreshing = true

            try {
                const monitoring = await api.monitoring(runId, controller.signal)

                update((previous) => ({
                    ...previous,
                    monitoring,
                    error: null,
                }))
            } catch (err) {
                if (disposed) return

                update((previous) => ({
                    ...previous,
                    error: err instanceof Error ? err.message : 'Monitoring refresh failed',
                }))
            } finally {
                refreshing = false
            }
        }

        source.onopen = () => {
            update((previous) => ({
                ...previous,
                status: 'connected',
                error: null,
            }))
        }

        source.addEventListener('audit', (message) => {
            try {
                const event = JSON.parse(message.data) as AuditEvent

                if (
                    event.run_id !== runId || !Number.isSafeInteger(event.id) ||
                    typeof event.event_type !== 'string' || typeof event.timestamp !== 'string' ||
                    !event.payload || typeof event.payload !== 'object'
                ) {
                    throw new Error('Invalid audit event')
                }

                if (event.id <= lastEventId) return

                lastEventId = event.id

                update((previous) => ({
                    ...previous,
                    events: [...previous.events, event],
                    status: 'connected',
                }))
            } catch {
                source.close()

                update((previous) => ({
                    ...previous,
                    status: 'error',
                    error: 'Invalid audit stream payload',
                }))
            }
        })

        source.addEventListener('complete', () => {
            completed = true
            source.close()

            update((previous) => ({
                ...previous,
                status: 'complete',
            }))

            void refreshMonitoring()
        })

        source.addEventListener('stream_error', () => {
            source.close()

            update((previous) => ({
                ...previous,
                status: 'error',
                error: 'Backend terminated the audit stream',
            }))
        })

        source.onerror = () => {
            if (disposed || completed) return

            update((previous) => ({
                ...previous,
                status:
                source.readyState === EventSource.CLOSED ? 'error' : 'reconnecting',
            }))
        }

        void refreshMonitoring()
        const timer = setInterval(() => {
            void refreshMonitoring()
        }, 1000)

        return () => {
            disposed = true
            controller.abort()
            source.close()
            clearInterval(timer)
        }
    }, [runId])

    return state.runId === runId ? state : initialState(runId)
}