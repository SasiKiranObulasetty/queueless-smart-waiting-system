"""Unit and integration tests for moving-average ETA, analytics, and seeding."""

from fastapi.testclient import TestClient


def _book(
    client: TestClient,
    counter_code: str,
    citizen_name: str,
    priority_tier: str = "NORMAL",
) -> dict:
    resp = client.post(
        "/api/tokens",
        json={
            "counter_code": counter_code,
            "citizen_name": citizen_name,
            "priority_tier": priority_tier,
        },
    )
    assert resp.status_code == 201
    return resp.json()


def test_eta_recalculates_with_moving_average_window(client: TestClient) -> None:
    # Default CLINIC service time is 6.0 min; window size in test fixture is 3.
    t1 = _book(client, "CLINIC", "Patient One")
    t2 = _book(client, "CLINIC", "Patient Two")
    t3 = _book(client, "CLINIC", "Patient Three")
    t4 = _book(client, "CLINIC", "Patient Four")
    t5 = _book(client, "CLINIC", "Patient Five")

    # Initially no completions -> default_fallback (6.0 min)
    t5_initial = client.get(f"/api/tokens/{t5['token_number']}").json()
    assert t5_initial["estimation_source"] == "default_fallback"
    assert t5_initial["avg_service_minutes"] == 6.0
    assert t5_initial["queue_position"] == 5
    assert t5_initial["estimated_wait_minutes"] == 24.0

    # Complete t1 (12.0 min) and t2 (8.0 min) -> moving average = (12 + 8) / 2 = 10.0 min
    client.post("/api/counters/CLINIC/call-next")
    client.post(
        f"/api/tokens/{t1['token_number']}/complete",
        json={"actual_duration_minutes": 12.0},
    )
    client.post("/api/counters/CLINIC/call-next")
    client.post(
        f"/api/tokens/{t2['token_number']}/complete",
        json={"actual_duration_minutes": 8.0},
    )

    t5_mid = client.get(f"/api/tokens/{t5['token_number']}").json()
    assert t5_mid["estimation_source"] == "moving_average"
    assert t5_mid["avg_service_minutes"] == 10.0
    assert t5_mid["queue_position"] == 3
    assert t5_mid["estimated_wait_minutes"] == 20.0

    # Complete t3 (4.0 min) -> window [12, 8, 4] avg = 8.0 min
    client.post("/api/counters/CLINIC/call-next")
    client.post(
        f"/api/tokens/{t3['token_number']}/complete",
        json={"actual_duration_minutes": 4.0},
    )

    # Complete t4 (3.0 min) -> sliding window of 3 drops 12.0: [8, 4, 3] avg = 5.0 min
    client.post("/api/counters/CLINIC/call-next")
    client.post(
        f"/api/tokens/{t4['token_number']}/complete",
        json={"actual_duration_minutes": 3.0},
    )

    t5_after = client.get(f"/api/tokens/{t5['token_number']}").json()
    assert t5_after["avg_service_minutes"] == 5.0
    assert t5_after["queue_position"] == 1
    assert t5_after["estimated_wait_minutes"] == 0.0


def test_eta_accounts_for_active_called_token_remaining_time(
    client: TestClient,
) -> None:
    t1 = _book(client, "FEES", "Active Payer")
    t2 = _book(client, "FEES", "Next Payer")

    # No active CALLED token: t2 at #2 waits 1 * 4.0 = 4.0 min
    before_call = client.get(f"/api/tokens/{t2['token_number']}").json()
    assert before_call["estimated_wait_minutes"] == 4.0

    # Call t1: now t2 is #1, and t1 just started -> remaining time ~ 4.0 min
    client.post("/api/counters/FEES/call-next")
    after_call = client.get(f"/api/tokens/{t2['token_number']}").json()
    assert after_call["queue_position"] == 1
    assert 3.8 <= after_call["estimated_wait_minutes"] <= 4.0
    assert t1["token_number"] != t2["token_number"]


def test_no_show_frees_counter_and_updates_analytics(client: TestClient) -> None:
    t1 = _book(client, "ADMIN", "Absent Person", "NORMAL")
    t2 = _book(client, "ADMIN", "Emergency Person", "EMERGENCY")
    t3 = _book(client, "ADMIN", "Cancelled Person", "SENIOR")

    # Call t2 (EMERGENCY jumps ahead of t1) and complete in 3.0 min
    c1 = client.post("/api/counters/ADMIN/call-next").json()
    assert c1["token_number"] == t2["token_number"]
    client.post(
        f"/api/tokens/{t2['token_number']}/complete",
        json={"actual_duration_minutes": 3.0},
    )

    # Cancel t3
    client.post(f"/api/tokens/{t3['token_number']}/cancel")

    # Call t1 and mark NO_SHOW
    c2 = client.post("/api/counters/ADMIN/call-next").json()
    assert c2["token_number"] == t1["token_number"]
    ns = client.post(f"/api/tokens/{t1['token_number']}/no-show")
    assert ns.status_code == 200

    # Counter is now free to accept and call new tokens
    t4 = _book(client, "ADMIN", "Fresh Arrival", "NORMAL")
    c3 = client.post("/api/counters/ADMIN/call-next")
    assert c3.status_code == 200
    assert c3.json()["token_number"] == t4["token_number"]

    analytics = client.get("/api/analytics").json()
    assert analytics["total_tokens"] == 4
    assert analytics["completed_tokens"] == 1
    assert analytics["no_show_tokens"] == 1
    assert analytics["cancelled_tokens"] == 1
    assert analytics["called_tokens"] == 1
    assert analytics["priority_breakdown"]["EMERGENCY"] == 1
    assert analytics["priority_breakdown"]["SENIOR"] == 1
    assert analytics["priority_breakdown"]["NORMAL"] == 2

    admin_stats = next(
        c for c in analytics["counters"] if c["counter_code"] == "ADMIN"
    )
    assert admin_stats["completed_count"] == 1
    assert admin_stats["moving_avg_service_minutes"] == 3.0
    assert admin_stats["completion_rate_pct"] == 33.3


def test_seeded_sample_tokens_and_token_filtering(seeded_client: TestClient) -> None:
    board = seeded_client.get("/api/board").json()
    assert len(board["counters"]) == 3
    assert board["total_completed"] >= 7
    assert board["total_waiting"] >= 4
    assert board["total_in_service"] >= 1

    waiting_clinic = seeded_client.get(
        "/api/tokens",
        params={"counter_code": "CLINIC", "status": "WAITING"},
    )
    assert waiting_clinic.status_code == 200
    items = waiting_clinic.json()
    assert len(items) == 2
    # PWD sample must appear ahead of NORMAL sample in CLINIC waiting queue
    assert items[0]["priority_tier"] == "PWD"
    assert items[1]["priority_tier"] == "NORMAL"
