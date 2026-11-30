import { useCallback, useEffect, useState } from 'react'
import { api } from '../services/api'
import type {
    ActiveRun,
    AgentRun,
    BusinessMetrics,
    HealthResponse,
    Incident,
    SafetyStatus,
    Scenario,
} from '../types/api'

export interface DashboardData {
    health: HealthResponse
    metrics: BusinessMetrics
    scenarios: Scenario[]
    incidents: Incident[]
    activeRun: ActiveRun
    runs: AgentRun[]
    safety: SafetyStatus
}

export function useDashboard() {
    const [data, setData] = useState<DashboardData | null>(null)
    const [error, setError] = useState<string | null>(null)
    const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
    const [refreshKey, setRefreshKey] = useState(0)

    const refresh = useCallback(() => {
        setRefreshKey((value) => value + 1)
    }, [])

    useEffect(() => {
        let disposed = false
        let timer: ReturnType<typeof setTimeout> | undefined

        async function load() {
            try {
                const [
                    health,
                    metrics,
                    scenarios,
                    incidents,
                    activeRun,
                    runs,
                    safety,
                ] = await Promise.all([
                    api.health(),
                    api.metrics(),
                    api.scenarios(),
                    api.incidents(),
                    api.activeRun(),
                    api.runs(undefined, 20),
                    api.safetyStatus(),
                ])

                if (disposed) return

                setData({
                    health,
                    metrics,
                    scenarios,
                    incidents,
                    activeRun,
                    runs,
                    safety,
                })

                setError(null)
                setLastUpdated(new Date())
            } catch (err) {
                if (disposed) return

                setError(err instanceof Error ? err.message : 'Unable to refresh dashboard')
            } finally {
                if (!disposed) {
                    timer = setTimeout(load, 2000)
                }
            }
        }

        void load()

        return () => {
            disposed = true
            clearTimeout(timer)
        }
    }, [refreshKey])

    return {
        data,
        error,
        lastUpdated,
        refresh,
        loading: data === null && error === null,
        connected: data !== null && error === null,
    }
}