# ReconcilAI

**Recover operations. Preserve integrity. Prove every outcome.**

An autonomous AI agent designed to investigate and recover disrupted business transactions without losing orders, duplicating transactions, or claiming success without evidence.

![Status](https://img.shields.io/badge/status-in%20development-orange)
![Python](https://img.shields.io/badge/Python-3.12-blue)
![TypeScript](https://img.shields.io/badge/TypeScript-5-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## Overview

Traditional infrastructure monitoring can report a healthy system while critical business transactions remain incomplete.

ReconcilAI aims to bridge the gap between infrastructure health and business integrity through autonomous investigation, controlled recovery actions, transaction reconciliation, and independent outcome verification.

## Core Objectives

- Autonomous incident investigation and recovery.
- Evidence-driven tool selection and decision-making.
- Idempotent transaction processing.
- Deterministic safety enforcement.
- Independent business outcome verification.
- Real-time monitoring and emergency kill switch.
- Transparent and auditable execution.

## Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite |
| Backend | Python, FastAPI |
| Database | SQLite, SQLAlchemy Async |
| Migrations | Alembic |
| AI Integration | Google Gemini |
| Testing | Pytest, Pytest-Asyncio |
| Code Quality | Ruff, Oxlint |

## Development Status

ReconcilAI is currently under active development for Agentware 2026.

- [x] M1 — Business Transaction Foundation
- [ ] M2 — Transaction Worker & Incident Simulator
- [ ] M3 — Autonomous AI Agent
- [ ] M4 — Safety, Kill Switch & Verification
- [ ] M5 — Dashboard & Live Monitoring
- [ ] M6 — Trap Pack, Benchmark & Evaluation
- [ ] M7 — Documentation, Demo & Submission

## Current Validation

The initial database foundation has passed seven automated tests covering transaction integrity, atomic rollback, foreign key enforcement, and uniqueness constraints.

The business API has also passed initial smoke testing.

## Safety

ReconcilAI operates within a controlled sandbox using simulated business transactions. No real payments or external financial transactions are performed.

## Hackathon

- Event: Agentware 2026
- Track: Open Track
- Team: Solo

## Author

Armadhani Hiro Juni Permana

## License

MIT License.