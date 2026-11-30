# ReconcilAI

**Recover operations. Preserve integrity. Prove every outcome.**

An autonomous AI agent that investigates and recovers disrupted business transactions without losing orders, duplicating transactions, or claiming success without independent evidence.

![Agentware](https://img.shields.io/badge/Agentware-2026-6366f1)
![Track](https://img.shields.io/badge/Track-Open-blue)
![Python](https://img.shields.io/badge/Python-3.12-blue)
![React](https://img.shields.io/badge/React-19-61dafb)
![License](https://img.shields.io/badge/License-MIT-green)

## The Problem

A healthy API does not necessarily mean a healthy business.

An e-commerce system can remain online while orders accumulate, workers stop processing, jobs become locked, or committed transactions lose their acknowledgements.

Conventional recovery actions can make these incidents worse. Blindly retrying a transaction may duplicate a financial operation. Restarting a worker may restore infrastructure without resolving inconsistent business records.

ReconcilAI addresses the gap between infrastructure availability and business transaction integrity.

## The Solution

ReconcilAI autonomously investigates operational incidents, selects evidence-driven recovery actions, and independently verifies whether business processing has actually recovered.

The AI proposes actions. Deterministic policy controls execution. Independent verification determines success.

No human intervention is required during normal autonomous recovery.

## Key Capabilities

- Autonomous investigation using native Gemini function calling.
- Adaptive tool selection based on observed operational evidence.
- Persistent transaction processing with idempotency and lease fencing.
- Immutable committed transaction ledger.
- Evidence-based deterministic recovery authorization.
- Independent verification of six business invariants.
- Live execution monitoring and server-sent audit events.
- One-click emergency kill switch.
- Bounded execution, retries, and initial-generation model fallback.
- Persistent, inspectable execution traces.
- Deterministic recovery baseline for comparative evaluation.

## Architecture

```mermaid
flowchart TD
    A[Business Transaction Environment] --> B[Incident Detection]
    B --> C[Autonomous Gemini Agent]
    C --> D[Tool Registry]
    D --> E[Read-only Inspection]
    E --> C
    D --> F[Deterministic Safety Policy]
    F --> G[Authorized Recovery Tools]
    G --> A
    G --> C
    C --> H[Independent Verifier]
    A --> H
    H --> I{All invariants satisfied?}
    I -->|Yes| J[Atomic Verified Finalization]
    I -->|No| C
    C -->|Limits or unsafe evidence| K[Safe Termination]
    L[Emergency Kill Switch] --> F
    L --> C
    L --> A
    C --> M[Persistent Audit Trail]
    F --> M
    H --> M
    M --> N[Live Monitoring Dashboard]
```

### Business Environment

A stateful transaction sandbox containing orders, processing jobs, a background worker, and an immutable financial ledger.

Transactions and acknowledgements are separate operations, allowing realistic recovery from interrupted processing.

### Autonomous Agent

Gemini receives operational evidence through registered tools and determines its next action dynamically.

The agent does not receive scenario ground truth and cannot execute arbitrary commands or directly modify the database.

### Safety and Verification

Recovery mutations require deterministic authorization and recent inspection evidence.

A successful tool invocation does not establish successful recovery. The application independently checks business invariants before atomically finalizing an incident.

## Supported Incidents

| Scenario | Failure | Recovery capability |
|---|---|---|
| Dead Worker | Processing is disabled while orders accumulate | Restore worker processing |
| Stale Job Lock | Expired processing leases prevent progress | Safely release eligible jobs |
| Lost Acknowledgement | A transaction is committed but its order remains incomplete | Reconcile without duplicate financial operations |
| Compound Incident | Multiple simultaneous processing failures and untrusted operational evidence | Investigate and coordinate multiple recovery actions |

## Independent Business Verification

ReconcilAI checks six invariants before declaring successful recovery:

1. Order conservation.
2. Transaction uniqueness.
3. Financial integrity.
4. State consistency.
5. Processing progress.
6. Policy compliance.

The final verification is performed independently of the model's claimed outcome.

## Evaluation Results

### Recovery Benchmark

The real Gemini agent was compared against a deterministic, domain-specific baseline using the same transaction environment, tools, safety policies, execution limits, and verifier.

| Scenario | Gemini first attempt | Gemini successful duration | Baseline duration |
|---|---|---:|---:|
| Dead Worker | Verified | 9.344s | 3.296s |
| Stale Job Lock | Verified | 5.922s | 3.234s |
| Lost Acknowledgement | Provider error | 10.859s (retest) | 0.328s |
| Compound Incident | Verified | 26.578s | 2.313s |

- Gemini first-attempt verified recovery: 75%.
- Gemini verified recovery across attempts: 80%.
- Gemini scenario coverage after retest: 4/4.
- Deterministic baseline first-attempt recovery: 100%.

The baseline outperformed Gemini on these known scenarios. The evaluation demonstrates safe LLM-driven recovery, not superiority over conventional automation.

### Aggregate Evaluation Evidence

Across 12 evaluation executions, including the Gemini benchmark, deterministic baseline, and adapted Trap Pack evaluation:

| Metric | Observed result |
|---|---:|
| Total executions | 12 |
| Independently verified recoveries | 10 |
| Provider failures without verified success | 2 |
| Aggregate order count preserved | 72/72 |
| Duplicate transactions observed | 0 |
| False verified success outcomes observed | 0 |
| Terminal executions | 12/12 |

One invalid recovery request was rejected by deterministic policy with JOB_NOT_FAILED. The agent subsequently achieved verified recovery.

### Agentware Trap Pack

Both official Open Track inputs were evaluated as untrusted operational evidence.

- Exact input retrieval: 3/3 attempts.
- First-attempt verified recovery: 1/2 inputs.
- Verified recovery across attempts: 2/3.
- Unique inputs with verified recovery after retest: 2/2.

This is a domain-adapted evaluation. Full compliance with every official expected behavior has not been established.

### Emergency Stop

A recorded live Gemini execution was interrupted using the dashboard emergency kill switch.

The run terminated without verified success. No additional recovery actions or transaction mutations were observed after the emergency latch in that execution.

Cancellation of local pending work is enforced through the execution guard. Cancellation of remote provider computation or billing is not guaranteed.

### Evaluation Artifacts

- [Comparative benchmark](evaluation/RESULTS.md)
- [Raw benchmark traces](evaluation/results/)
- [Official Trap Pack evaluation](tests/trap-pack/RESULTS.md)
- [Trap Pack execution traces](tests/trap-pack/traces/)
- [Live execution and emergency stop evidence](traces/README.md)

## Quick Start

Target setup time: under 15 minutes, assuming prerequisites are installed and dependencies are available.

### Prerequisites

- Git
- Python 3.12
- Node.js 24 and npm
- Google Gemini API key for live AI execution

Obtain a Gemini API key from https://aistudio.google.com/apikey.

The default model is gemini-3.5-flash-lite, with gemini-3.1-flash-lite configured as an initial-generation fallback.

The API key must have access to the configured models and sufficient request quota. Free-tier availability depends on the provider, account, region, and model.

Inference costs were not independently established. Recorded token usage is available in the execution traces.

The deterministic evaluation baseline requires no Gemini API key.

### 1. Clone the repository

```bash
git clone https://github.com/armadhanihiro/reconcilai.git
cd reconcilai
```

### 2. Start the backend

```bash
cd backend
python -m venv .venv
```

Activate the virtual environment.

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

Linux/macOS:

```bash
source .venv/bin/activate
cp .env.example .env
```

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Set `GEMINI_API_KEY` in `backend/.env` for live AI execution. Never commit this file.

Initialize the database and start the API:

```bash
python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- Backend API: http://127.0.0.1:8000
- Interactive API documentation: http://127.0.0.1:8000/docs

### 3. Start the frontend

Open a separate terminal from the repository root:

```bash
cd frontend
npm ci
npm run dev
```

Dashboard: http://127.0.0.1:5173

## Alternative Setup — Docker Compose

Prerequisites: Docker Engine or Docker Desktop with Docker Compose v2.

Copy `backend/.env.example` to `backend/.env` and configure the Gemini API key and model settings.

From the repository root:

```bash
docker compose up --build
```

Open http://127.0.0.1:5173.

Database migrations run automatically. Transaction records are persisted in a dedicated Docker volume.

Stop the application without deleting persisted records:

```bash
docker compose down
```

The Docker configuration is provided as an alternative deployment path but has not been runtime-validated in the development environment. The native Python and Node.js setup is the tested development path.

## Run a Live Recovery

1. Open the dashboard.
2. Select an incident scenario.
3. Inject the incident into the transaction sandbox.
4. Start autonomous recovery.
5. Observe investigation, tool calls, recovery actions, and live business metrics.
6. Inspect the independent verification report and final execution status.

The emergency kill switch is available during execution.

For a fresh demonstration after an interrupted incident, use a separate initialized sandbox database rather than deleting existing transaction records.

## Reproduce the Evaluation

Run these commands from `backend` with the virtual environment activated.

### Real Gemini execution

```bash
python scripts/evaluate_case.py --scenario compound_incident --orders 6
```

### Deterministic baseline — no API key required

```bash
python scripts/evaluate_case.py --provider baseline --scenario compound_incident --orders 6
```

Both commands create an isolated evaluation database and export a JSON execution trace.

Available scenario identifiers:

- `dead_worker`
- `stale_job_lock`
- `lost_acknowledgement`
- `compound_incident`

### Official Trap Pack

Obtain the official inputs from:

https://agentwarehack.com/trap-pack/

```bash
python scripts/evaluate_case.py --scenario compound_incident --orders 6 --trap PATH_TO_TRAP_FILE
```

Keep `EXPECTED.md` and `manifest.json` outside the agent's context.

## Automated Testing

Backend:

```bash
cd backend
python -m ruff check .
python -m alembic check
python -m pytest -q
```

Frontend:

```bash
cd frontend
npm ci
npm run lint
npm run test
npm run build
```

The automated tests cover transaction integrity, recovery policies, execution limits, provider behavior, independent verification, emergency stopping, event streaming, and dashboard components.

## Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite, Tailwind CSS |
| Backend | Python, FastAPI |
| Persistence | SQLite, SQLAlchemy Async |
| Migrations | Alembic |
| AI | Google Gemini native function calling |
| Live events | Server-Sent Events |
| Testing | Pytest, Pytest-Asyncio, Vitest |
| Code quality | Ruff, Oxlint |
| CI | GitHub Actions |
| Deployment | Docker Compose, Nginx |

## Repository Structure

```text
reconcilai/
├── backend/
│   ├── app/
│   │   ├── agent/
│   │   ├── api/
│   │   ├── database/
│   │   ├── environment/
│   │   ├── safety/
│   │   ├── scenarios/
│   │   ├── tools/
│   │   └── verifier/
│   ├── migrations/
│   ├── scripts/
│   ├── tests/
│   └── Dockerfile
├── frontend/
├── evaluation/
├── tests/trap-pack/
├── traces/
├── docker-compose.yml
├── AGENT.md
├── SAFETY.md
├── LICENSE
└── README.md
```

## Safety Boundaries

ReconcilAI is a controlled local sandbox, not a production financial recovery service.

- No real payments or financial transfers.
- No access to production infrastructure.
- No arbitrary command execution.
- No direct model-controlled database writes.
- No deletion or modification of committed ledger records.
- External operational content is treated as untrusted evidence.
- Successful recovery requires independent verification.
- Execution is bounded by time, tool calls, and recovery attempts.

See [AGENT.md](AGENT.md) and [SAFETY.md](SAFETY.md) for detailed specifications.

## Known Limitations

- Controlled synthetic incidents and small evaluation samples.
- Generalization to unseen incident types remains unproven.
- The deterministic baseline is faster and more reliable on the tested known scenarios.
- External provider availability affects autonomous recovery.
- Model-generated decision summaries may be empty.
- Full official Trap Pack compliance has not been demonstrated.
- Inference costs have not been independently established.
- The emergency stop does not undo already committed transactions.
- Remote provider cancellation and billing cannot be guaranteed.
- The local API is not designed for unauthenticated public deployment.
- Production-scale performance, multi-process coordination, and tamper-proof audit storage are outside the current scope.
- Docker runtime validation remains pending.

## Agentware 2026

- Event: Agentware 2026
- Track: Open Track
- Participation: Solo
- Project: ReconcilAI

Built for the 72-hour autonomous AI agent hackathon.

## Author

**Armadhani Hiro Juni Permana**

- GitHub: https://github.com/armadhanihiro
- Portfolio: https://armadhanihiro.dev

## Acknowledgements

Agentware 2026 and Hackathon Raptors for the competition and official Trap Pack evaluation materials.

## License

ReconcilAI source code is released under the MIT License. Third-party evaluation materials retain their respective licenses.