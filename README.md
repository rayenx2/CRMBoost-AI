# CRMBoost-AI

<p align="center">
  <img src="https://img.shields.io/badge/Multi--Agent-6%20agents-6366f1?style=for-the-badge&logo=python&logoColor=white"/>
  <img src="https://img.shields.io/badge/FastAPI-backend-009688?style=for-the-badge&logo=fastapi&logoColor=white"/>
  <img src="https://img.shields.io/badge/PostgreSQL-16-316192?style=for-the-badge&logo=postgresql&logoColor=white"/>
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white"/>
  <img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge"/>
</p>

<p align="center">
  <strong>6 autonomous CRM agents for B2B sales, lead scoring, churn detection, pipeline automation</strong><br/>
  Custom agent orchestration · deal health analysis · email intelligence · automated action triggers
</p>

<p align="center">
  <img src="assets/banner.svg" alt="CRMBoost-AI Banner" width="800"/>
</p>

> Production-ready CRM backend where 6 autonomous AI agents handle every sales workflow, from lead scoring to churn detection, so European B2B sales teams spend time selling, not updating spreadsheets.

## Live Demo

**Live:** [https://crmboost-ai-demo.vercel.app](https://crmboost-ai-demo.vercel.app)

Features pre-computed outputs from all 6 agents:
- Lead qualification with scoring breakdown
- Email intelligence with AI draft reply (typing animation)
- Deal health analysis with stall detection
- Churn risk report with automated action triggers
- Pipeline snapshot with stage-by-stage breakdown

## Screenshots

<p align="center">
  <img src="assets/screenshots/app-dashboard.png" alt="CRMBoost-AI dashboard" width="800"/>
</p>
<p align="center">
  <img src="assets/screenshots/app-agents.png" alt="CRMBoost-AI agent fleet" width="800"/>
</p>

## Overview

CRMBoost-AI is a FastAPI backend implementing a multi-agent CRM architecture. Six specialized AI agents, coordinated by a central `AgentOrchestrator`, handle every sales and customer success workflow autonomously via webhook triggers and background tasks.

German Mittelstand companies and European B2B SaaS vendors use CRMs heavily but struggle with data quality and manual work. This system addresses that by replacing manual CRM updates with autonomous agent actions: a lead arrives via webhook and an agent scores it, drafts a follow-up email, and books a meeting, without a rep touching anything.

Target industries: automotive supply chain (BMW, Bosch, VW Group), German industrial manufacturers, European enterprise software companies.

## Architecture

<p align="center">
  <img src="assets/architecture.svg" alt="CRMBoost-AI Architecture" width="800"/>
</p>

## How It Works

1. A lead, email, or scheduling request arrives via the dashboard, a webhook, or a direct call to `main.py`'s REST endpoints
2. `AgentOrchestrator` (`workflows/orchestrator.py`) routes the request to the matching specialized agent
3. The agent scores or classifies the input (lead score, email sentiment, deal health, churn risk) using its LLM-backed reasoning step, Groq if configured, OpenRouter as a fallback, or a deterministic mock with zero keys set
4. The orchestrator writes the result to PostgreSQL (`contacts`, `emails`, `deals`, `customers`) and appends an entry to the `agent_logs` audit trail
5. High-value outcomes trigger follow-on agents automatically, a hot lead gets a welcome email drafted and a meeting proposed, a stalled deal gets a follow-up scheduled, and each handoff is recorded in `agent_events`
6. If an agent call fails (bad key, rate limit, network error), the failure is logged as a visible `error` entry with enough context to retry, it never fails silently
7. A background poller checks a configured IMAP mailbox every 30 seconds so the Email Intelligence agent can react to real inbound email, not just curl-triggered payloads
8. The operator dashboard (`/dashboard/`) and the `/api/analytics/*` endpoints read this same data back in real time, nothing shown is simulated

## Tech Stack

| Technology | Version | Purpose |
|---|---|---|
| FastAPI | 0.104 | REST API + async background tasks |
| SQLAlchemy | 2.0 | ORM, maps Python classes to PostgreSQL tables |
| PostgreSQL | 16 | Primary datastore (contacts, deals, customers, agent logs, settings) |
| Redis | 7 | Agent event pub/sub, state cache |
| Alembic | 1.x | Database migration management |
| Pydantic | v2 | Request/response validation and serialization |
| Loguru | latest | Structured request logging |
| Docker Compose | v2 | Local orchestration (api + postgres + redis) |
| Groq | free tier | Primary LLM provider for agent reasoning (fast inference) |
| OpenRouter | free tier | Fallback LLM provider if Groq isn't configured |
| IMAP (stdlib) |, | Polls a configured mailbox for real inbound email |

## Quick Start

```bash
git clone https://github.com/Hamilas/CRMBoost-AI
cd CRMBoost-AI
cp .env.example .env
docker compose up -d
# Wait ~10 seconds for Postgres to initialize
curl http://localhost:8050/health
# Open the operator dashboard
open http://localhost:8050/dashboard/
# Open Swagger UI
open http://localhost:8050/docs
```

## Features

- 6 autonomous AI agents coordinated by a central orchestrator, each individually triggerable from the Agents tab for one-off testing
- "Run Full Workflow" button (`/api/workflows/run-full`) runs the orchestrator's real chained logic across every active deal and customer in one pass, analyzing, flagging stalled deals, scheduling follow-ups, and detecting churn risk automatically
- Real client-side URL routing, every dashboard tab is a bookmarkable, shareable, back/forward-navigable URL hash (`#pipeline`, `#leads`, etc.), not just a JS div toggle
- Lead qualification: automatic scoring (0-100), routing to sales queue, triggerable from the dashboard's Leads tab, not just the API
- Email intelligence: sentiment analysis, priority classification, AI draft replies
- A configurable IMAP mailbox poller (Settings tab) feeds real inbound email to the Email Intelligence agent every 30 seconds
- Sales pipeline: deal health scoring, stall detection, follow-up automation, using each deal's real stage/age data
- Customer success: churn probability calculation, health score tracking, NPS monitoring, using each customer's real usage data
- Meeting scheduler: context-aware scheduling triggered by agent events, with every scheduled meeting persisted
- Analytics agent: real-time dashboard, pipeline breakdown, conversion metrics, computed live from PostgreSQL, not placeholder numbers
- Agent activity log with retry: every agent action, including failures, is visible on the Activity tab, and a failed action can be re-run with one click (`/api/analytics/agents/activity/{id}/retry`)
- Inter-agent event log: real handoffs between agents (`agent_events`), not just a diagram claim
- Lead scoring stats: score distribution and qualification rates (`/api/analytics/leads/stats`)
- Time-windowed metrics: compare periods with `?days=30` on `/api/analytics/metrics/summary`
- Request logging middleware: every HTTP call logged with latency (ms)
- Structured JSON error responses with global exception handler
- Webhook endpoints for email and form integrations
- Swagger/OpenAPI docs auto-generated at `/docs`

## Results

| Metric | Value |
|---|---|
| Agent response time | Under 200ms (mock LLM), under 2s (real LLM) |
| API health check latency | Under 50ms |
| Database tables | 10 (contacts, deals, customers, emails, meetings, activities, agent_logs, agent_events, metrics_daily, integration_settings) |
| Agents | 6 specialized, 1 orchestrator |
| Endpoints | 30+ REST endpoints across 6 domain modules |
| Port | 8050 (API), 5455 (Postgres), 6385 (Redis) |

## European Market Use Cases

| Company Type | Problem | How CRMBoost-AI Solves It |
|---|---|---|
| German automotive suppliers (Tier 1/2) | Sales reps spend 3-4 hours/day updating CRM manually | Agents update records automatically from webhook events |
| European B2B SaaS companies | Churn risk identified too late, after renewal window closes | Customer Success Agent detects signals 60-90 days before renewal |
| Mittelstand industrial companies | Inbound leads from trade shows languish for days uncontacted | Lead Qualification Agent scores and routes within seconds of form submission |
| Enterprise software vendors | Deal reviews are subjective, no consistent health scoring | Sales Pipeline Agent applies consistent quantitative scoring to all deals |

## Author

**Rayen Lassoued**
[github.com/Hamilas](https://github.com/Hamilas) | [LinkedIn](https://www.linkedin.com/in/lassoued-rayen/)

## License

MIT
