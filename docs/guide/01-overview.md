# 1. Overview

## What it is
NexusAI is a multi-tenant business-intelligence assistant. You connect your databases and upload business documents (policies, contracts, reports). Then you ask questions in plain language, such as *"Why did Electronics revenue fall in Q3 2026?"*. NexusAI plans an investigation, queries your data read-only, searches your documents, and writes an answer. Every number comes with the SQL, sources and assumptions behind it, so you can check it.

Answers can include charts, diagrams, timelines, checklists and forms. From answers you can build dashboards, reports and scheduled automations. Admin controls cover roles, approvals, quotas, a tamper-evident audit log and an admin console where administrators switch features on and off.

## Who it is for
- **Business users and analysts** who want answers without writing SQL.
- **Team leads and admins** who need control over who sees which data, what the AI can do, and what it costs.
- **Engineers** who deploy and operate it.

## Principles
- **Read-only.** NexusAI never writes to your databases.
- **Evidence-based.** Answers cite queries, analyses and documents. With no evidence, it says so instead of guessing.
- **Your keys, your data.** Each user adds their own AI key. Database passwords are encrypted and never shown again.
- **Workspaces are isolated.** One organization's data is never visible to another.
- **Humans approve external actions.** Sending a report by email or activating an automation needs an approval.
- **Administrators decide what is active.** Every major feature can be switched off for the whole platform or for one workspace.

## Technology
| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, a PostgreSQL-backed job queue |
| App database | PostgreSQL 16 with pgvector (tenants, documents, vectors, runs, audit) |
| Frontend | React 19, Vite, Tailwind CSS v4, TanStack Query, React Router, Recharts, Mermaid (landing page, setup wizard, app, admin console) |
| AI providers | Claude (Anthropic), OpenAI, Google Gemini, Groq, OpenRouter, Ollama, or any OpenAI-compatible server |
| Data sources | PostgreSQL, MySQL/MariaDB, Microsoft SQL Server, MongoDB |
| Packaging | Docker Compose (database, API, worker, web) |

It is one deployable backend (a modular monolith) plus a single-page app. See [architecture](../architecture.md) for details.

## Repository layout
```
backend/    FastAPI app, migrations, tests
frontend/   React single-page app
infra/      database init script
docs/       this guide, architecture, roadmap, decisions, requirement documents
backend/config/features.json   platform feature defaults (see chapter 8)
```
