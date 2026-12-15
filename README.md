# QueueLess — Smart Waiting System

QueueLess is a full-stack, multi-counter smart queue management and wait-time estimation platform built with **FastAPI**, **SQLite (SQLAlchemy ORM)**, and a responsive **HTML/CSS/JavaScript** dashboard. It replaces opaque physical queues at campus clinics, administrative offices, and fee counters with live queue visibility, urgency-aware priority dispatch, and moving-average ETA forecasting.

---

## Overview & Problem

College offices, campus clinics, and municipal service counters frequently suffer from crowded physical lobbies with zero visibility into queue length, wait times, or urgent-case handling:
- Citizens wait in person without knowing how many people are ahead or when they will be called.
- Emergency, senior citizen, and persons-with-disabilities (PWD) cases lack structured, auditable priority dispatch.
- Staff lack real-time throughput metrics and moving-average service duration feedback.

QueueLess solves this by modeling each service counter as an independent, strictly validated priority queue backed by persistent SQLite storage and an auto-refreshing live web console.

---

## Motivation & Objectives

- **Eliminate physical congestion:** Allow citizens to book tokens remotely and track live queue position and ETA from any browser.
- **Fairness + Urgency:** Dispatch `EMERGENCY > PWD > SENIOR > NORMAL` priority tiers while preserving strict First-In-First-Out (FIFO) ordering within each tier.
- **Adaptive ETA Estimation:** Replace static guesses with a sliding-window moving average computed directly from recent completed service durations.
- **Strict Lifecycle Integrity:** Enforce valid state transitions (`WAITING → CALLED → COMPLETED / NO_SHOW / CANCELLED`), single-active-token-per-counter guards, and idempotent retry semantics.

---

## Key Features

- **Multi-Counter Service Management:** Pre-seeded with `CLINIC` (Campus Health Clinic), `ADMIN` (Admin Office), and `FEES` (Fee Counter), plus live counter creation (`POST /api/counters`) and operational controls (`OPEN`, `PAUSED`, `CLOSED`).
- **Priority Queue + Intra-Tier FIFO:** Orders waiting tokens by `priority_rank DESC, created_at ASC, id ASC`.
- **Dynamic Moving-Average ETA Estimator:** Uses a configurable sliding window (`QUEUELESS_MOVING_AVG_WINDOW`, default `10`) of historical `COMPLETED` service durations per counter, falling back to counter defaults when no history exists, and factoring in remaining service time for any active `CALLED` token.
- **Live Queue Position & Audit Timeline:** Citizens can look up any token (e.g., `CL-004`) via `GET /api/tokens/{token_ref}` to inspect real-time queue position, tokens ahead, ETA, and transition logs.
- **Idempotent & Strictly Validated Transitions:** Repeated `complete`, `cancel`, or `no-show` calls return `200 OK` with `idempotent: true` without duplicating audit events; invalid transitions (e.g., completing a `WAITING` token or cancelling a `COMPLETED` token) return `409 Conflict`.
- **Interactive Web Dashboard (`/`):**
  - **Live Queue Board:** Auto-refreshes every 5 seconds with "Now Serving" spotlights and ordered waiting queues.
  - **Citizen Booking & Tracker:** Book tokens with priority tiers, view instant confirmation cards, cancel tokens, and track live status.
  - **Staff Counter Console:** Call next priority token, complete service, mark no-show, cancel waiting/called tokens, toggle counter status, and provision new counters.
  - **Wait-Time & Throughput Analytics:** Real-time KPIs, per-counter comparison metrics, completion rates, priority distribution, and recent service durations.

---

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic v2, Uvicorn
- **Database & ORM:** SQLite (WAL mode + foreign keys enabled) via SQLAlchemy 2.x
- **Frontend:** Vanilla HTML5, CSS3, ES6+ JavaScript (served directly by FastAPI at `/`)
- **Testing:** Pytest + FastAPI `TestClient` (`httpx`) with isolated `tmp_path` SQLite databases

---

## Architecture

```mermaid
flowchart LR
    Citizen["Citizen / Staff Browser<br/>Live Board • Booking • Console • Analytics"] -->|"REST JSON / Static UI"| App["FastAPI App (backend/app.py)"]
    App --> QS["Queue Service<br/>Priority Dispatch & State Machine"]
    App --> ETA["ETA Service<br/>Sliding-Window Moving Average"]
    App --> AN["Analytics Service<br/>Wait-Time & Throughput"]
    QS --> DB[("SQLite Database<br/>service_counters • queue_tokens • service_events")]
    ETA --> DB
    AN --> DB
```

For detailed state diagrams, priority weights, and ETA formulas, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Directory Structure

```text
QueueLess_Smart_Waiting_System/
├── backend/
│   ├── __init__.py
│   ├── app.py                   # FastAPI application, lifespan, API routes, static mount
│   ├── config.py                # Environment-based runtime settings
│   ├── db.py                    # SQLAlchemy engine, session factory, idempotent seed loader
│   ├── models.py                # ORM models (ServiceCounter, QueueToken, ServiceEventLog)
│   ├── schemas.py               # Pydantic request/response contracts
│   └── services/
│       ├── __init__.py
│       ├── analytics_service.py # Wait-time, throughput, and priority metrics
│       ├── eta_service.py       # Moving-average service duration & ETA estimator
│       └── queue_service.py     # Counter CRUD, priority queue ordering, state machine
├── data/
│   └── seed_data.json           # Zero-PII synthetic counters & sample queue history
├── deploy/
│   ├── .env.example             # Sample environment configuration
│   ├── Dockerfile               # Container image definition
│   ├── docker-compose.yml       # Single-service Compose setup with persistent volume
│   └── render.yaml              # Render web service blueprint
├── docs/
│   └── ARCHITECTURE.md          # Domain architecture, state machine, and ETA spec
├── frontend/
│   ├── app.js                   # Interactive dashboard logic wired to all API endpoints
│   ├── index.html               # Multi-tab UI (Board, Citizen, Staff, Analytics)
│   └── styles.css               # Responsive dark-slate UI styling
├── tests/
│   ├── conftest.py              # Isolated tmp_path SQLite fixtures
│   ├── test_eta_and_analytics.py# Moving-average ETA, no-show, analytics, seeding tests
│   └── test_queue_api.py        # Priority ordering, FIFO, idempotency, validation tests
├── .gitignore
├── README.md
└── requirements.txt
```

---

## Prerequisites & Setup

- **Python:** 3.11+ (tested on Python 3.14)
- **Virtual Environment & Dependencies:**

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

---

## Environment Variables

All configuration is optional and falls back to sensible local defaults (see `deploy/.env.example`):

| Variable | Default | Description |
| --- | --- | --- |
| `QUEUELESS_APP_NAME` | `QueueLess - Smart Waiting System` | FastAPI application title |
| `QUEUELESS_DB_PATH` | `data/queueless.db` | SQLite database file path |
| `QUEUELESS_AUTO_SEED` | `true` | Automatically populate initial counters on empty DB |
| `QUEUELESS_SEED_SAMPLE_TOKENS` | `true` | Include synthetic historical/waiting sample tokens on initial seed |
| `QUEUELESS_MOVING_AVG_WINDOW` | `10` | Number of recent completed tokens used for moving-average ETA |
| `QUEUELESS_BOARD_REFRESH_SECONDS` | `5` | Frontend auto-refresh interval advertised by `/api/board` |

---

## Verified Run & Test Commands

### Run the Application Locally

```bash
uvicorn backend.app:app --reload --host 127.0.0.1 --port 8000
```

Once running:
- **Web Dashboard:** `http://127.0.0.1:8000/`
- **Interactive API Docs (Swagger):** `http://127.0.0.1:8000/docs`
- **Health Check:** `http://127.0.0.1:8000/health`

### Run the Automated Test Suite

```bash
python -m pytest tests -v
```

**Verified Test Result:**
- Command run from project root: `python -m pytest tests -v`
- Result observed: **11 passed, 0 failed** across `tests/test_eta_and_analytics.py` (4 tests) and `tests/test_queue_api.py` (7 tests) using isolated temporary SQLite databases via `tmp_path`.

---

## Deployment (`deploy/`)

Ready-to-use deployment manifests are included under `deploy/`:
- `deploy/Dockerfile` & `deploy/docker-compose.yml` for containerized deployments with a persistent `/app/data` volume.
- `deploy/render.yaml` for Render Web Service deployment.
- `deploy/.env.example` documenting all environment variables.

> **Note:** `deploy/Dockerfile` and `deploy/docker-compose.yml` are prepared for container environments; a local Docker image build/run was not executed because the Docker daemon is not installed on the local Windows host.

---

## Limitations

- **Single-Node SQLite Persistence:** Uses SQLite in WAL mode, which is ideal for single-instance campus/clinic deployments but would require migrating to PostgreSQL for multi-replica horizontal scaling.
- **No Role-Based Authentication:** Staff Counter Console endpoints (`/api/counters/{code}/call-next`, `/complete`, `/no-show`, `PATCH /api/counters/{code}`) are open for local/demo usability; production deployments should place staff routes behind authentication/RBAC middleware.
- **Polling-Based Refresh:** The Live Queue Board polls `/api/board` every 5 seconds rather than maintaining WebSocket/SSE push connections.
