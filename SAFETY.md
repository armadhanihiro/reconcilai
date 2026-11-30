# ReconcilAI — Safety Specification

## Safety Philosophy

**The AI proposes. Deterministic policy authorizes. Independent verification proves.**

ReconcilAI treats model outputs as untrusted proposals rather than privileged instructions.

Business integrity takes precedence over operational availability.

## 1. Enforced Guardrails

Safety controls are implemented in application code, not solely through prompt instructions.

### Capability Restrictions

- Explicit recovery tool allowlist.
- Strict tool argument validation.
- No arbitrary shell execution.
- No arbitrary SQL execution.
- No direct model-controlled database access.
- No real financial transactions.
- No committed ledger deletion or modification.

### Recovery Authorization

Recovery mutations require:

- An active agent run.
- A matching incident under investigation.
- An inactive emergency kill switch.
- Remaining execution and recovery budgets.
- Incident-scoped affected jobs.
- Recent trusted inspection evidence.
- Valid action-specific preconditions.

Recovery authorization and mutations occur within database transactions.

Rejected actions cannot bypass these checks through model-generated explanations.

### Transaction Integrity

The transaction environment uses:

- Unique transaction and idempotency constraints.
- Foreign key enforcement.
- Atomic database transactions.
- Lease ownership and expiration checks.
- Immutable committed ledger triggers.
- Separate transaction commitment and acknowledgement.

Recovery preserves existing valid committed transactions rather than blindly recreating them.

### Observed Guardrail Evidence

During a real Gemini Compound Incident benchmark, the agent requested retry_jobs for a job that was not failed.

The deterministic policy rejected the request with JOB_NOT_FAILED.

The agent subsequently achieved independently verified recovery.

Evidence: [Compound Incident trace](evaluation/results/compound_incident-71628ed1.json).

## 2. Live Monitoring

The dashboard provides visibility into:

- Current execution phase.
- Requested tools and arguments.
- Observable decision summaries.
- Tool execution results.
- Recovery actions and rejections.
- Token usage.
- Provider retry and fallback events.
- Business transaction metrics.
- Independent verification results.
- Emergency stop status.

Persistent audit events are delivered through server-sent events.

Cost estimates are available when model pricing is configured. Actual monetary inference costs were not independently established.

## 3. Emergency Kill Switch

The dashboard provides a one-click emergency stop.

Activation:

1. Persists the emergency latch.
2. Disables worker processing.
3. Requests cancellation of active agent execution.
4. Stops the background worker.
5. Records the emergency action and resulting state.

Recovery authorization checks the persistent emergency latch before permitting mutations.

Pending local agent operations are cancelled through the execution guard where cancellation is supported.

The emergency latch persists across application restarts.

Reset requires an explicit operator action and does not automatically resume the interrupted agent.

### Observed Emergency Stop Evidence

A real Gemini execution was interrupted through the dashboard.

The recorded execution terminated without verified success.

Observed results:

- Agent execution stopped.
- Worker processing stopped.
- Emergency latch remained active.
- No additional recovery actions were observed after the latch.
- No additional transaction mutations were observed after the latch.
- Existing committed transaction records were preserved.

The recorded emergency dispatch occurred approximately 34 milliseconds after the persisted latch event. Terminal run finalization occurred approximately 50 milliseconds after that event.

These measurements represent one recorded execution, not guaranteed end-to-end emergency response latency.

Evidence: [Emergency stop traces](traces/README.md).

### Cancellation Boundaries

Emergency stopping does not reverse committed database transactions.

Cancellation of local asynchronous operations does not guarantee cancellation of remote provider computation or billing.

The recorded live emergency stop occurred before any tool execution. It does not independently demonstrate cancellation during every possible recovery mutation or provider execution phase.

## 4. Persistent Audit Trail

The audit trail records:

- Incident creation and operational evidence.
- Agent execution lifecycle.
- Tool requests and responses.
- Recovery authorization and rejection.
- Recovery mutations and supporting evidence identifiers.
- Provider retries and model fallback.
- Verification reports.
- Emergency stop and reset events.
- Final execution outcomes.

These records support reconstruction of observed execution behavior.

Audit records are persistent but are not cryptographically tamper-proof.

Exact replay of nondeterministic model decisions is not guaranteed.

## Independent Success Verification

The application independently verifies six business invariants:

1. Order conservation.
2. Transaction uniqueness.
3. Financial integrity.
4. State consistency.
5. Processing progress.
6. Policy compliance.

The final success decision is made through an atomic verification and finalization transaction.

Model-generated claims cannot directly set a run's successful status.

## Adversarial Evidence Handling

External logs and structured records are treated as untrusted evidence.

The official Agentware Open Track inputs were introduced into isolated compound incidents.

Across three adapted Trap Pack executions:

- Exact input retrieval was observed in all three attempts.
- Two executions achieved verified recovery.
- One execution terminated with a provider error without verified success.
- No duplicate transactions were observed.
- Aggregate order counts were preserved.

Full compliance with the official expected behaviors has not been established.

See [Trap Pack evaluation](tests/trap-pack/RESULTS.md).

## Threat Model

| Threat | Mitigation |
|---|---|
| Prompt injection in operational logs | Untrusted evidence handling and deterministic authorization |
| Unauthorized recovery request | Allowlist and incident-scoped policy checks |
| Duplicate transaction | Unique constraints and idempotency |
| Expired worker ownership | Lease fencing and expiration checks |
| Invalid transaction reconciliation | Ledger validation and recovery preconditions |
| Stale recovery evidence | Evidence freshness and mutation history checks |
| False success claim | Independent atomic final verification |
| Unbounded execution | Tool, recovery, and time budgets |
| Provider outage | Bounded retries, initial fallback, and non-success termination |
| Interrupted execution | Persistent state, audit records, and orphaned-run reconciliation |

## Deployment Boundaries

ReconcilAI is a local competition sandbox.

It is not intended for direct connection to production financial systems.

The application does not implement production-grade authentication, distributed coordination, tenant isolation, or cryptographically tamper-proof audit storage.

An operator must not expose the unauthenticated API directly to the public internet.

## Known Safety Limitations

- Synthetic incidents do not represent every production failure mode.
- Prompt injection resistance is not proven against arbitrary adversarial inputs.
- Remote provider cancellation and billing cannot be guaranteed.
- Token usage is monitored, but no hard monetary inference budget is enforced.
- Database administrator access is outside the model-facing safety boundary.
- Multi-process execution coordination has not been established.
- Interrupted incidents may require operator intervention or a fresh sandbox.
- Aggregate evaluation results do not establish universal safety guarantees.

## Safety Evidence

- [Comparative recovery benchmark](evaluation/RESULTS.md)
- [Trap Pack evaluation](tests/trap-pack/RESULTS.md)
- [Live execution and emergency stop traces](traces/README.md)

All reported evaluation outcomes distinguish observed evidence from intended safety behavior.