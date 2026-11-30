import type {
    ActiveRun,
    AgentMonitoring,
    AgentRun,
    AuditEvent,
    BusinessMetrics,
    EmergencyStopResult,
    HealthResponse,
    Incident,
    IncidentCreated,
    SafetyStatus,
    Scenario,
    ScenarioType,
} from '../types/api'

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '')

export class ApiError extends Error {
    readonly status: number
    readonly detail: unknown

    constructor(status: number, detail: unknown) {
        super(typeof detail === 'string' ? detail : `API request failed (${status})`)

        this.name = 'ApiError'
        this.status = status
        this.detail = detail
    }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
    const headers = new Headers(options.headers)
    headers.set('Accept', 'application/json')

    if (options.body) {
        headers.set('Content-Type', 'application/json')
    }

    const response = await fetch(`${API_BASE}${path}`, {
        ...options,
        headers,
        cache: 'no-store',
    })

    const data: unknown = await response.json().catch(() => null)

    if (!response.ok) {
        const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data
        throw new ApiError(response.status, detail)
    }

    return data as T
}

function post<T>(path: string, body?: unknown): Promise<T> {
    return request<T>(path, {
        method: 'POST',
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
}

function query(values: Record<string, string | number | undefined>): string {
    const params = new URLSearchParams()

    for (const [key, value] of Object.entries(values)) {
        if (value !== undefined) {
            params.set(key, String(value))
        }
    }

    const encoded = params.toString()
    return encoded ? `?${encoded}` : ''
}

const id = encodeURIComponent

export const api = {
    health: (signal?: AbortSignal) => request<HealthResponse>('/api/health', { signal }),
    metrics: (signal?: AbortSignal) => request<BusinessMetrics>('/api/metrics', { signal }),
    scenarios: () => request<Scenario[]>('/api/scenarios'),
    incidents: () => request<Incident[]>('/api/incidents'),
    incident: (incidentId: string) => request<Incident>(`/api/incidents/${id(incidentId)}`),
    createIncident: (scenario: ScenarioType, orderCount = 10) =>
        post<IncidentCreated>('/api/incidents', {
            scenario,
            order_count: orderCount,
        }),
    runs: (incidentId?: string, limit = 100) =>
        request<AgentRun[]>(
            `/api/agent/runs${query({
                incident_id: incidentId,
                limit,
            })}`,
        ),

    activeRun: () => request<ActiveRun>('/api/agent/runs/active'),
    run: (runId: string) => request<AgentRun>(`/api/agent/runs/${id(runId)}`),
    startRun: (incidentId: string) => post<AgentRun>('/api/agent/runs', { incident_id: incidentId }),
    stopRun: (runId: string) => post<{ stop_requested: boolean }>(`/api/agent/runs/${id(runId)}/stop`),
    monitoring: (runId: string, signal?: AbortSignal) => request<AgentMonitoring>(`/api/agent/runs/${id(runId)}/monitoring`, { signal }),
    runAudit: (runId: string, afterId?: number, limit = 1000) =>
        request<AuditEvent[]>(
            `/api/agent/runs/${id(runId)}/audit${query({
                after_id: afterId,
                limit,
            })}`,
        ),
    audit: (afterId?: number, limit = 100) => request<AuditEvent[]>(`/api/audit${query({ after_id: afterId, limit })}`),
    safetyStatus: () => request<SafetyStatus>('/api/safety/status'),
    killSwitch: (reason: string) => post<EmergencyStopResult>('/api/safety/kill-switch', { reason }),
    resetKillSwitch: (reason: string) => post<SafetyStatus>('/api/safety/reset', { reason }),
}

export function getRunStreamUrl(runId: string, afterId = 0): string {
    return (`${API_BASE}/api/agent/runs/` + `${encodeURIComponent(runId)}/stream?after_id=${afterId}`)
}