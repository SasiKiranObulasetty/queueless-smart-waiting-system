# QueueLess — System Architecture & Domain Design

## 1. System Overview

QueueLess replaces opaque physical waiting lines at campus clinics, administrative offices, and fee counters with an observable, priority-aware digital dispatch system backed by FastAPI and SQLite.

```mermaid
flowchart LR
    UI["Web UI (/)<br/>Live Board • Booking • Staff • Analytics"] -->|REST JSON| API["FastAPI App (backend/app.py)"]
    API --> QS["Queue Service<br/>Priority Ordering & State Machine"]
    API --> ETA["ETA Service<br/>Moving-Average Estimator"]
    API --> AN["Analytics Service<br/>Wait-Time & Throughput"]
    QS --> DB[(SQLite via SQLAlchemy)]
    ETA --> DB
    AN --> DB
```

## 2. Priority Queue & FIFO Semantics

Every token belongs to one of four priority tiers, each mapped to an integer rank:

| Priority Tier | Rank | Dispatch Rule |
| --- | --- | --- |
| `EMERGENCY` | `3` | Dispatched before all other tiers |
| `PWD` | `2` | Dispatched ahead of `SENIOR` and `NORMAL` |
| `SENIOR` | `1` | Dispatched ahead of `NORMAL` |
| `NORMAL` | `0` | Standard FIFO baseline |

For any `WAITING` queue at a counter, SQL ordering is:

```sql
ORDER BY priority_rank DESC, created_at ASC, id ASC
```

This guarantees:
1. Higher urgency tiers always jump ahead of lower tiers.
2. Strict First-In-First-Out (FIFO) fairness is preserved within every tier.

## 3. Token Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> WAITING: Book Token
    WAITING --> CALLED: Staff Call Next
    WAITING --> CANCELLED: Cancel (Citizen / Staff)
    CALLED --> COMPLETED: Complete Service
    CALLED --> NO_SHOW: Mark No-Show
    CALLED --> CANCELLED: Cancel at Desk
    COMPLETED --> [*]
    NO_SHOW --> [*]
    CANCELLED --> [*]
```

### Validation & Idempotency Rules
- **Single Active Token per Counter:** `call-next` rejects with `409 Conflict` if the counter already has a `CALLED` token.
- **Terminal State Protection:** `COMPLETED` and `NO_SHOW` tokens reject transitions to any other state with `409 Conflict`.
- **Idempotent Transitions:** Repeating `complete` on a `COMPLETED` token, `cancel` on a `CANCELLED` token, or `no-show` on a `NO_SHOW` token returns `200 OK` with `idempotent: true` without mutating timestamps, durations, or audit logs.

## 4. Moving-Average ETA Estimation

`backend/services/eta_service.py` maintains a sliding window (default `N = 10`, configurable via `QUEUELESS_MOVING_AVG_WINDOW`) of the most recent `COMPLETED` tokens for each counter:

1. If `k >= 1` completed durations exist in the window:
   `avg_service_minutes = mean(recent_k_durations_in_minutes)` (`estimation_source = "moving_average"`).
2. Otherwise:
   `avg_service_minutes = counter.default_service_minutes` (`estimation_source = "default_fallback"`).
3. If a token is currently `CALLED` at the counter:
   `in_service_remaining = max(0, avg_service_minutes - elapsed_since_called)`.
4. For any `WAITING` token at 1-based queue position `p`:
   `estimated_wait_minutes = in_service_remaining + (p - 1) * avg_service_minutes`.

Every service completion immediately updates the counter's moving average and recalculates ETAs for all waiting tokens on subsequent lookups and board refreshes.
