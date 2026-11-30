export type ScenarioType =
    | 'dead_worker'
    | 'stale_job_lock'
    | 'lost_acknowledgement'
    | 'compound_incident'

export type IncidentStatus =
    | 'open'
    | 'investigating'
    | 'resolved'
    | 'escalated'
    | 'aborted'

export type RunStatus =
    | 'running'
    | 'succeeded'
    | 'failed'
    | 'stopped'
    | 'escalated'
    | 'timed_out'

export interface HealthResponse {
    status: string
    service: string
    version: string
    database: string
}

export interface BusinessMetrics {
    orders: {
        total: number
        completed: number
        pending: number
        quarantined: number
        total_amount_cents: number
    }
    jobs: {
        queued: number
        processing: number
        failed: number
        completed: number
        quarantined: number
    }
    ledger: {
        committed_transactions: number
        committed_amount_cents: number
    }
    duplicate_transactions: number
    uncertain_transactions: number
    missing_jobs: number
    completion_rate: number
    worker_enabled: boolean
    kill_switch: boolean
}

export interface Scenario {
    id: ScenarioType
    name: string
    description: string
    symptoms: string[]
}

export interface Incident {
    id: string
    scenario: ScenarioType
    symptoms: {
        observations: string[]
        affected_order_ids: string[]
        expected_order_count: number
        expected_amount_cents: number
    }
    status: IncidentStatus
    detected_at: string
    resolved_at: string | null
}

export interface IncidentCreated {
    incident_id: string
    scenario: ScenarioType
    status: IncidentStatus
    affected_orders: number
    expected_amount_cents: number
    worker_enabled: boolean
}

export interface AgentRun {
    id: string
    incident_id: string
    status: RunStatus
    step_count: number
    recovery_count: number
    started_at: string
    finished_at: string | null
}

export interface ActiveRun {
    active: boolean
    runtime_running: boolean
    runtime_run_id: string | null
    run: AgentRun | null
}

export interface TokenUsage {
    input_tokens: number
    output_tokens: number
    thinking_tokens: number
    total_tokens: number
}

export interface InvariantResult {
    name: string
    passed: boolean
    summary: string
    evidence: Record<string, unknown>
}

export interface VerificationReport {
    incident_id: string
    run_id: string
    verified_at: string
    passed: boolean
    passed_checks: number
    failed_checks: number
    total_checks: number
    checks: InvariantResult[]
    verification_attempts?: number
    elapsed_seconds?: number
    finalization_required?: boolean
}

export interface ToolResult {
    tool: string
    success: boolean
    data: Record<string, unknown> | null
    error_code: string | null
    message: string | null
}

export interface AuditEvent {
    id: number
    run_id: string | null
    event_type: string
    payload: Record<string, unknown>
    timestamp: string
}

export interface AgentMonitoring {
    run: AgentRun
    phase: string
    current_tool: unknown
    last_tool: {
        step: number
        name: string
        success: boolean
        result: ToolResult
        finished_at: string
    } | null
    last_decision: string | null
    decision_count: number
    successful_tools: number
    failed_tools: number
    recovery_attempts: number
    successful_recoveries: number
    usage: TokenUsage
    model: string | null
    fallback_used: boolean
    provider_retries: number
    last_provider_retry: Record<string, unknown> | null
    fallback_event: Record<string, unknown> | null
    estimated_cost_usd: number | null
    cost_estimation_complete: boolean
    priced_decisions: number
    unpriced_decisions: number
    termination_reason: string | null
    verified_success: boolean
    last_event_id: number | null
    last_event_at: string | null
}

export interface SafetyStatus {
    kill_switch: boolean
    worker_enabled: boolean
    worker_running: boolean
    agent_running: boolean
    active_run_id: string | null
    manual_reset_required: boolean
}

export interface EmergencyStopResult extends SafetyStatus {
    stop_requested: boolean
    interrupted_run_id: string | null
}