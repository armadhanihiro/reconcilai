
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useRunStream } from '../hooks/useRunStream'
import { api } from '../services/api'
import type { AgentMonitoring } from '../types/api'

vi.mock('../services/api', () => ({
    api: {
        monitoring: vi.fn(),
    },
    getRunStreamUrl: (runId: string) => `/stream/${runId}`,
}))

class MockEventSource {
    static CONNECTING = 0
    static OPEN = 1
    static CLOSED = 2

    static instances: MockEventSource[] = []

    readyState = MockEventSource.CONNECTING

    onopen: (() => void) | null = null
    onerror: (() => void) | null = null

    listeners = new Map<
        string,
        (event: MessageEvent) => void
    >()

    readonly url: string

    constructor(url: string) {
        this.url = url
        MockEventSource.instances.push(this)
    }

    addEventListener(
        name: string,
        listener: (event: MessageEvent) => void,
    ) {
        this.listeners.set(name, listener)
    }

    close = vi.fn(() => {
        this.readyState = MockEventSource.CLOSED
    })

    emit(name: string, data: unknown = {}) {
        this.listeners.get(name)?.(
            new MessageEvent(name, {
                data: JSON.stringify(data),
            }),
        )
    }

    open() {
        this.readyState = MockEventSource.OPEN
        this.onopen?.()
    }
}

function audit(id: number, runId = 'run-1') {
    return {
        id,
        run_id: runId,
        event_type: 'agent_decision',
        timestamp: '2026-11-30T12:00:00Z',
        payload: {},
    }
}

function source() {
    return MockEventSource.instances.at(-1)!
}

describe('useRunStream', () => {
    beforeEach(() => {
        MockEventSource.instances = []

        vi.stubGlobal('EventSource', MockEventSource)

        vi.mocked(api.monitoring).mockReset()
        vi.mocked(api.monitoring).mockResolvedValue(
            {} as AgentMonitoring,
        )
    })

    afterEach(() => {
        vi.unstubAllGlobals()
    })

    it('connects and ingests persisted audit events', async () => {
        const { result } = renderHook(
            () => useRunStream('run-1'),
        )

        act(() => {
            source().open()
            source().emit('audit', audit(1))
        })

        expect(result.current.status).toBe('connected')
        expect(result.current.events).toHaveLength(1)

        await waitFor(() => {
            expect(result.current.monitoring).not.toBeNull()
        })
    })

    it('deduplicates replayed audit events', async () => {
        const { result } = renderHook(
            () => useRunStream('run-1'),
        )

        act(() => {
            source().emit('audit', audit(1))
            source().emit('audit', audit(1))
            source().emit('audit', audit(2))
            source().emit('audit', audit(1))
        })

        expect(
            result.current.events.map((event) => event.id),
        ).toEqual([1, 2])

        await waitFor(() => {
            expect(result.current.monitoring).not.toBeNull()
        })
    })

    it('handles reconnect without losing previous events', async () => {
        const { result } = renderHook(
            () => useRunStream('run-1'),
        )

        act(() => {
            source().open()
            source().emit('audit', audit(1))
            source().readyState = MockEventSource.CONNECTING
            source().onerror?.()
        })

        expect(result.current.status).toBe('reconnecting')

        act(() => {
            source().open()
            source().emit('audit', audit(1))
            source().emit('audit', audit(2))
        })

        expect(result.current.status).toBe('connected')
        expect(result.current.events).toHaveLength(2)

        await waitFor(() => {
            expect(result.current.monitoring).not.toBeNull()
        })
    })

    it('closes the stream and refreshes terminal monitoring', async () => {
        const { result } = renderHook(
            () => useRunStream('run-1'),
        )

        await waitFor(() => {
            expect(result.current.monitoring).not.toBeNull()
        })

        const callsBefore = vi.mocked(api.monitoring).mock.calls.length

        act(() => {
            source().emit('complete')
        })

        expect(result.current.status).toBe('complete')
        expect(source().close).toHaveBeenCalled()

        await waitFor(() => {
            expect(api.monitoring).toHaveBeenCalledTimes(
                callsBefore + 1,
            )
        })
    })

    it('rejects audit events from another run', async () => {
        const { result } = renderHook(
            () => useRunStream('run-1'),
        )

        act(() => {
            source().emit('audit', audit(1, 'wrong-run'))
        })

        expect(result.current.status).toBe('error')
        expect(result.current.events).toHaveLength(0)
        expect(source().close).toHaveBeenCalled()

        await waitFor(() => {
            expect(result.current.monitoring).not.toBeNull()
        })
    })

    it('handles backend stream errors', async () => {
        const { result } = renderHook(
            () => useRunStream('run-1'),
        )

        act(() => {
            source().emit('stream_error')
        })

        expect(result.current.status).toBe('error')
        expect(source().close).toHaveBeenCalled()

        await waitFor(() => {
            expect(result.current.monitoring).not.toBeNull()
        })
    })

    it('closes old streams when the selected run changes', () => {
        const { result, rerender } = renderHook(
            ({ runId }) => useRunStream(runId),
            { initialProps: { runId: 'run-1' } },
        )

        const oldSource = source()

        act(() => {
            oldSource.emit('audit', audit(1))
        })

        rerender({ runId: 'run-2' })

        expect(oldSource.close).toHaveBeenCalled()
        expect(result.current.events).toHaveLength(0)
        expect(result.current.runId).toBe('run-2')

        act(() => {
            oldSource.emit('audit', audit(2))
        })

        expect(result.current.events).toHaveLength(0)
    })

    it('closes the stream and aborts requests on unmount', () => {
        const { unmount } = renderHook(
            () => useRunStream('run-1'),
        )

        const currentSource = source()
        const signal = vi.mocked(api.monitoring).mock.calls[0][1]

        unmount()

        expect(currentSource.close).toHaveBeenCalled()
        expect(signal?.aborted).toBe(true)
    })
})
