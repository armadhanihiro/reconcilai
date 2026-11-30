# ReconcilAI — Recovery Benchmark

## Methodology

ReconcilAI was evaluated against a deterministic, domain-specific recovery baseline using the same transaction environment, tool registry, safety policy, execution limits, and independent verifier.

Each attempt used an isolated SQLite database containing six affected orders. Both providers operated through observable tool evidence rather than scenario ground truth.

## Results

| Scenario | Gemini first attempt | Gemini successful duration | Baseline duration |
|---|---|---:|---:|
| Dead Worker | Verified | 9.344s | 3.296s |
| Stale Job Lock | Verified | 5.922s | 3.234s |
| Lost Acknowledgement | Provider error | 10.859s (retest) | 0.328s |
| Compound Incident | Verified | 26.578s | 2.313s |

- Gemini first-attempt verified recovery: 3/4 (75%).
- Gemini verified recovery across all attempts: 4/5 (80%).
- Gemini scenario coverage after retest: 4/4.
- Deterministic baseline verified recovery: 4/4 (100%).
- Mean successful execution duration: 13.176s for Gemini and 2.293s for the baseline.

All successful runs required independent verification of six business invariants.

## Provider Resilience

The initial Lost Acknowledgement run terminated with a provider error without claiming verified success. A subsequent independent attempt succeeded.

The Compound Incident run successfully switched from gemini-3.5-flash-lite to gemini-3.1-flash-lite following initial provider failures.

One recovery request was rejected during the Compound Incident run. The agent subsequently achieved independently verified recovery.

## Interpretation

The deterministic baseline outperformed the LLM agent on these known recovery scenarios in both execution speed and first-attempt reliability.

The benchmark demonstrates that LLM-driven recovery can operate within deterministic safety boundaries, but does not establish superiority over conventional automation.

## Limitations

- Small sample size and controlled synthetic incidents.
- No statistical significance or production-scale performance claims.
- The baseline contains domain-specific recovery rules.
- Provider availability affects LLM recovery reliability.
- Successful-run latency excludes failed attempts.
- Token consumption can be substantial.
- Monetary inference costs were not independently established.
- Generalization to unseen incident types remains unproven.

Raw execution evidence is available in `evaluation/results/`.

## Aggregate Safety Evidence

Across 12 evaluation executions, including the deterministic
baseline, Gemini benchmark, and adapted Trap Pack evaluation:

- 10 independently verified recoveries.
- 2 provider failures without verified success.
- 72/72 orders preserved by aggregate order count.
- Zero duplicate transactions observed.
- Zero false verified success outcomes observed.
- All 12 executions reached a terminal state.

During the Gemini Compound Incident benchmark, the agent
requested retry_jobs for a job that was not in a failed state.
The deterministic policy rejected the request with JOB_NOT_FAILED.
The agent subsequently achieved independently verified recovery.

This demonstrates runtime enforcement of recovery preconditions
rather than reliance on model instructions alone.