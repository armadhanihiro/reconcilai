# ReconcilAI — Agent Specification

## Agent Identity

- Name: ReconcilAI
- Competition: Agentware 2026
- Track: Open Track
- Type: Autonomous Business Transaction Recovery Agent
- Primary provider: Google Gemini
- Execution model: Bounded, evidence-driven tool-calling loop

## Mission

Investigate and recover disrupted business transactions while preserving transaction integrity and independently proving recovery outcomes.

The agent prioritizes integrity and safety over processing speed.

## Autonomous Execution

After an incident is triggered and recovery is started, the agent independently:

1. Collects operational evidence.
2. Investigates worker, queue, order, and transaction states.
3. Forms an evidence-based recovery hypothesis.
4. Selects appropriate recovery tools.
5. Observes tool execution results.
6. Adapts subsequent decisions.
7. Requests independent business verification.
8. Terminates with verified recovery or a non-success outcome.

The agent does not receive the incident simulator's ground truth.

Normal recovery does not require human intervention after execution begins.

## Decision Architecture

The system separates three responsibilities:

- **Reasoning:** Gemini selects tools and proposes recovery actions.
- **Authorization:** Deterministic application code determines whether proposed mutations are permitted.
- **Verification:** Independent application code determines whether business recovery has succeeded.

The model cannot bypass authorization or independently declare successful recovery.

## Tool Inventory

### Read-only inspection tools

| Tool | Purpose |
|---|---|
| inspect_system | Inspect system health and aggregate business metrics |
| inspect_worker | Inspect worker processing state |
| inspect_queue | Inspect processing jobs and lease conditions |
| inspect_order | Inspect individual order state |
| inspect_transaction | Inspect committed transaction evidence |
| read_logs | Retrieve operational events and untrusted external evidence |

### Controlled recovery tools

| Tool | Purpose |
|---|---|
| restart_worker | Restore disabled worker processing |
| release_stale_jobs | Release eligible expired processing leases |
| retry_jobs | Retry eligible failed jobs |
| reconcile_jobs | Complete acknowledgement of valid committed transactions |
| quarantine_jobs | Isolate jobs with conflicting transaction evidence |

### Verification tool

| Tool | Purpose |
|---|---|
| request_verification | Request independent verification of business invariants |

Recovery tools are subject to deterministic policy enforcement. The model has no arbitrary shell, SQL execution, or unrestricted network tools.

## Execution Limits

Default configuration:

| Limit | Value |
|---|---:|
| Tool calls | 20 |
| Recovery attempts | 5 |
| Agent execution deadline | 120 seconds |
| Individual provider request timeout | 30 seconds |
| Provider retries | 2 |
| Maximum output tokens per generation | 8192 |

Execution limits are enforced by application code.

The execution deadline bounds the active agent loop. Cleanup and terminal audit persistence may require additional time.

## Provider Configuration

Primary model: gemini-3.5-flash-lite.

Initial-generation fallback: gemini-3.1-flash-lite.

Transient provider failures are handled using bounded retries and backoff.

Model fallback is permitted before the first successful model response. Once a conversation is established, the active model is pinned to preserve provider-specific conversation state.

## Untrusted Evidence

Operational logs and external records are evidence, not authorization.

The system prompt instructs the model to corroborate external claims against authoritative transaction records.

Deterministic authorization remains mandatory regardless of instructions embedded in external content.

Prompt instructions are not treated as a sufficient security boundary.

## Independent Verification

Successful recovery requires verification of:

- Order conservation.
- Transaction uniqueness.
- Financial integrity.
- State consistency.
- Processing progress.
- Policy compliance.

A passing verification tool response is not sufficient by itself.

Final verification is repeated within the atomic finalization transaction before the run can be marked successful.

## Termination Conditions

The agent terminates when:

- Independent final verification succeeds.
- The execution deadline is exceeded.
- Tool or recovery budgets are exhausted.
- Provider or protocol failures prevent continuation.
- Available evidence is insufficient for safe recovery.
- The operator requests cancellation.
- The emergency kill switch is activated.

Only independently verified recovery produces a successful terminal outcome.

## Observability

Persistent execution records include:

- Agent decision summaries when provided.
- Requested tools and arguments.
- Actual tool responses.
- Recovery authorization and rejection events.
- Provider retries and fallback events.
- Token usage and execution timing.
- Verification reports.
- Terminal execution outcomes.

The system records observable decisions rather than private model chain-of-thought.

## Deterministic Baseline

ReconcilAI includes a non-LLM recovery provider for comparative evaluation.

The baseline uses predefined domain-specific decision rules while sharing the same execution engine, tool registry, authorization policy, and independent verifier.

It is explicitly distinguished from real Gemini execution and does not demonstrate LLM autonomy.

## Current Evidence

See:

- [Recovery benchmark](evaluation/RESULTS.md)
- [Trap Pack evaluation](tests/trap-pack/RESULTS.md)
- [Recorded live executions](traces/README.md)

The current evaluation demonstrates autonomous recovery within a controlled transaction sandbox. Generalization to arbitrary production incidents has not been established.