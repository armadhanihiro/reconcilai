
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SafetyControls } from '../components/safety/SafetyControls'
import { api } from '../services/api'
import type { SafetyStatus } from '../types/api'

vi.mock('../services/api', () => ({
    api: {
        killSwitch: vi.fn(),
        resetKillSwitch: vi.fn(),
    },
}))

const armed: SafetyStatus = {
    kill_switch: false,
    worker_enabled: true,
    worker_running: true,
    agent_running: true,
    active_run_id: 'test-run',
    manual_reset_required: false,
}

const stopped: SafetyStatus = {
    kill_switch: true,
    worker_enabled: false,
    worker_running: false,
    agent_running: false,
    active_run_id: null,
    manual_reset_required: true,
}

const resetStatus: SafetyStatus = {
    ...stopped,
    kill_switch: false,
    worker_running: true,
    manual_reset_required: false,
}

function mount(safety = armed, connected = true) {
    const onRefresh = vi.fn()

    render(
        <SafetyControls
            safety={safety}
            connected={connected}
            onRefresh={onRefresh}
        />,
    )

    return onRefresh
}

describe('SafetyControls', () => {
    beforeEach(() => {
        vi.resetAllMocks()
    })

    it('dispatches emergency stop with one click', async () => {
        vi.mocked(api.killSwitch).mockResolvedValue({
            ...stopped,
            stop_requested: true,
            interrupted_run_id: 'test-run',
        })

        const refresh = mount()

        fireEvent.click(
            screen.getByRole('button', {
                name: 'EMERGENCY STOP',
            }),
        )

        expect(api.killSwitch).toHaveBeenCalledTimes(1)
        expect(await screen.findByRole('status')).toHaveTextContent('Emergency stop latched')
        expect(refresh).toHaveBeenCalledTimes(1)
    })

    it('blocks duplicate emergency requests while pending', () => {
        vi.mocked(api.killSwitch).mockImplementation(() => new Promise(() => {}))

        mount()

        const button = screen.getByRole('button', {
            name: 'EMERGENCY STOP',
        })

        fireEvent.click(button)
        fireEvent.click(button)

        expect(button).toBeDisabled()
        expect(api.killSwitch).toHaveBeenCalledTimes(1)
    })

    it('reports emergency delivery failure', async () => {
        vi.mocked(api.killSwitch).mockRejectedValue(new Error('Connection failed'))

        mount()

        fireEvent.click(
            screen.getByRole('button', {
                name: 'EMERGENCY STOP',
            }),
        )

        expect(await screen.findByRole('alert')).toHaveTextContent('Connection failed')
        expect(screen.queryByRole('status')).not.toBeInTheDocument()
    })

    it('allows emergency intervention during degraded connection', () => {
        mount(armed, false)

        expect(
            screen.getByRole('button', {
                name: 'EMERGENCY STOP',
            }),
        ).toBeEnabled()
        expect(screen.getByText(/Connection degraded/)).toBeInTheDocument()
    })

    it('requires explicit manual reset confirmation', async () => {
        vi.mocked(api.resetKillSwitch).mockResolvedValue(resetStatus)

        mount(stopped)

        const button = screen.getByRole('button', {
            name: 'Reset safety interlock',
        })

        expect(button).toBeDisabled()
        fireEvent.click(screen.getByRole('checkbox'))
        expect(button).toBeEnabled()
        fireEvent.click(button)

        await waitFor(() => {
            expect(api.resetKillSwitch).toHaveBeenCalledTimes(1)
        })

        expect(await screen.findByRole('status')).toHaveTextContent('Processing remains paused')
    })

    it('blocks reset while agent is still running', () => {
        mount({ ...stopped, agent_running: true })

        fireEvent.click(screen.getByRole('checkbox'))

        expect(
            screen.getByRole('button', {
                name: 'Reset safety interlock',
            }),
        ).toBeDisabled()
    })

    it('blocks reset during degraded connection', () => {
        mount(stopped, false)

        fireEvent.click(screen.getByRole('checkbox'))

        expect(
            screen.getByRole('button', {
                name: 'Reset safety interlock',
            }),
        ).toBeDisabled()
    })

    it('rejects an unsafe reset response', async () => {
        vi.mocked(api.resetKillSwitch).mockResolvedValue({
            ...resetStatus,
            worker_enabled: true,
        })

        mount(stopped)

        fireEvent.click(screen.getByRole('checkbox'))
        fireEvent.click(
            screen.getByRole('button', {
                name: 'Reset safety interlock',
            }),
        )

        expect(await screen.findByRole('alert')).toHaveTextContent('Safe reset was not confirmed.')
    })
})
