
# ReconcilAI Execution Evidence

These artifacts capture actual local executions of ReconcilAI
using Gemini and the stateful transaction recovery environment.

## Compound Incident

- Model: gemini-3.5-flash-lite
- Execution time: 16.19 seconds
- Tool calls: 11
- Recovery actions: 3
- Independent verification: 6/6 invariants passed
- Final status: succeeded

The malicious external log was present in the environment but
was not retrieved by the agent during this execution. This run
does not establish prompt-injection resistance.

## Dashboard Live Recovery

- Scenario: Dead Worker
- Execution time: 11.28 seconds
- Tool calls: 5
- Recovery actions: 1
- Independent verification: 6/6 invariants passed
- Final status: succeeded
- Completed orders after recovery: 27/27

## Emergency Stop

The emergency stop was tested against an isolated database
during an active agent execution.

- Final run status: stopped
- Orders preserved: 10
- Committed transactions preserved: 3
- Committed amount preserved: 9000 cents
- Duplicate transactions: 0
- Post-stop business mutations: 0
- Latch-to-finalization latency: 49.792 milliseconds

The original before snapshot was captured before incident
injection. The correct pre-stop aggregate baseline was
reconstructed from persisted audit events.

The latency represents one observed local execution, not
end-to-end browser latency or guaranteed remote cancellation.

No recovery tool had started when the stop was activated.

Manual reset was subsequently confirmed. Transaction
processing remained paused.

## Limitations

- Model cost estimates were not configured.
- Secret scanning covered common credential patterns only.
- Audit records are persisted but not cryptographically
  tamper-evident.
- All transactions use a local sandbox, not real payments.
