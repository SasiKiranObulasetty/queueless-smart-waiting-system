"""Integration and state-machine tests for QueueLess API routes."""

from fastapi.testclient import TestClient


def _book(
    client: TestClient,
    counter_code: str,
    citizen_name: str,
    priority_tier: str = "NORMAL",
    reason: str = "General visit",
) -> dict:
    resp = client.post(
        "/api/tokens",
        json={
            "counter_code": counter_code,
            "citizen_name": citizen_name,
            "priority_tier": priority_tier,
            "reason": reason,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_health_and_static_frontend_served(client: TestClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["db_connected"] is True
    assert payload["counters"] == 3

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "QueueLess" in index_resp.text

    css_resp = client.get("/styles.css")
    assert css_resp.status_code == 200

    js_resp = client.get("/app.js")
    assert js_resp.status_code == 200


def test_priority_ordering_ahead_of_normal_with_fifo_within_tier(
    client: TestClient,
) -> None:
    t_norm_1 = _book(client, "CLINIC", "Normal One", "NORMAL")
    t_norm_2 = _book(client, "CLINIC", "Normal Two", "NORMAL")
    t_senior = _book(client, "CLINIC", "Senior Citizen", "SENIOR")
    t_pwd_1 = _book(client, "CLINIC", "PWD First", "PWD")
    t_emerg = _book(client, "CLINIC", "Emergency Case", "EMERGENCY")
    t_norm_3 = _book(client, "CLINIC", "Normal Three", "NORMAL")
    t_pwd_2 = _book(client, "CLINIC", "PWD Second", "PWD")

    board = client.get("/api/board").json()
    clinic_entry = next(
        item for item in board["counters"] if item["counter"]["code"] == "CLINIC"
    )
    queued_numbers = [tok["token_number"] for tok in clinic_entry["waiting_queue"]]
    assert queued_numbers == [
        t_emerg["token_number"],
        t_pwd_1["token_number"],
        t_pwd_2["token_number"],
        t_senior["token_number"],
        t_norm_1["token_number"],
        t_norm_2["token_number"],
        t_norm_3["token_number"],
    ]

    expected_dispatch_order = list(queued_numbers)
    dispatched: list[str] = []
    for _ in expected_dispatch_order:
        called = client.post("/api/counters/CLINIC/call-next", json={"actor": "staff"})
        assert called.status_code == 200
        tok_num = called.json()["token_number"]
        dispatched.append(tok_num)
        done = client.post(f"/api/tokens/{tok_num}/complete", json={"actor": "staff"})
        assert done.status_code == 200

    assert dispatched == expected_dispatch_order


def test_live_queue_position_lookup_updates_dynamically(client: TestClient) -> None:
    t1 = _book(client, "ADMIN", "First Normal", "NORMAL")
    t2 = _book(client, "ADMIN", "Second Normal", "NORMAL")
    t3 = _book(client, "ADMIN", "Third Normal", "NORMAL")

    lookup_t3 = client.get(f"/api/tokens/{t3['token_number']}").json()
    assert lookup_t3["queue_position"] == 3
    assert lookup_t3["tokens_ahead"] == 2

    # Booking a PRIORITY token ahead shifts t3 to position 4
    t_priority = _book(client, "ADMIN", "Senior Priority", "SENIOR")
    lookup_t3_after_priority = client.get(f"/api/tokens/{t3['token_number']}").json()
    assert lookup_t3_after_priority["queue_position"] == 4
    assert lookup_t3_after_priority["tokens_ahead"] == 3

    # Cancelling t1 shifts t3 back to position 3
    cancel_resp = client.post(f"/api/tokens/{t1['token_number']}/cancel")
    assert cancel_resp.status_code == 200
    lookup_t3_after_cancel = client.get(f"/api/tokens/{t3['token_number']}").json()
    assert lookup_t3_after_cancel["queue_position"] == 3
    assert lookup_t3_after_cancel["tokens_ahead"] == 2

    # Calling next dispatches t_priority, then t2 is #1 and t3 is #2
    called = client.post("/api/counters/ADMIN/call-next").json()
    assert called["token_number"] == t_priority["token_number"]

    lookup_t2 = client.get(f"/api/tokens/{t2['token_number']}").json()
    assert lookup_t2["queue_position"] == 1
    assert lookup_t3["token_number"] != lookup_t2["token_number"]


def test_cancel_complete_and_no_show_idempotency(client: TestClient) -> None:
    t_cancel = _book(client, "FEES", "Cancel Me", "NORMAL")
    first_cancel = client.post(f"/api/tokens/{t_cancel['token_number']}/cancel")
    assert first_cancel.status_code == 200
    assert first_cancel.json()["status"] == "CANCELLED"
    assert first_cancel.json()["idempotent"] is False
    event_count_1 = len(first_cancel.json()["events"])

    second_cancel = client.post(f"/api/tokens/{t_cancel['token_number']}/cancel")
    assert second_cancel.status_code == 200
    assert second_cancel.json()["status"] == "CANCELLED"
    assert second_cancel.json()["idempotent"] is True
    assert len(second_cancel.json()["events"]) == event_count_1

    t_comp = _book(client, "FEES", "Complete Me", "NORMAL")
    client.post("/api/counters/FEES/call-next")
    first_complete = client.post(
        f"/api/tokens/{t_comp['token_number']}/complete",
        json={"actual_duration_minutes": 4.25},
    )
    assert first_complete.status_code == 200
    assert first_complete.json()["status"] == "COMPLETED"
    assert first_complete.json()["idempotent"] is False
    duration_1 = first_complete.json()["service_duration_seconds"]

    second_complete = client.post(
        f"/api/tokens/{t_comp['token_number']}/complete",
        json={"actual_duration_minutes": 99.0},
    )
    assert second_complete.status_code == 200
    assert second_complete.json()["status"] == "COMPLETED"
    assert second_complete.json()["idempotent"] is True
    assert second_complete.json()["service_duration_seconds"] == duration_1

    t_noshow = _book(client, "FEES", "Absent Citizen", "NORMAL")
    client.post("/api/counters/FEES/call-next")
    first_ns = client.post(f"/api/tokens/{t_noshow['token_number']}/no-show")
    assert first_ns.status_code == 200
    assert first_ns.json()["idempotent"] is False
    second_ns = client.post(f"/api/tokens/{t_noshow['token_number']}/no-show")
    assert second_ns.status_code == 200
    assert second_ns.json()["idempotent"] is True


def test_invalid_state_transitions_return_conflict(client: TestClient) -> None:
    t_wait = _book(client, "CLINIC", "Waiting Citizen", "NORMAL")
    t_wait_2 = _book(client, "CLINIC", "Second Citizen", "NORMAL")

    # Cannot complete or mark no-show while WAITING
    assert client.post(f"/api/tokens/{t_wait['token_number']}/complete").status_code == 409
    assert client.post(f"/api/tokens/{t_wait['token_number']}/no-show").status_code == 409

    # Call first token
    assert client.post("/api/counters/CLINIC/call-next").status_code == 200

    # Cannot call-next while another token is actively CALLED
    busy_call = client.post("/api/counters/CLINIC/call-next")
    assert busy_call.status_code == 409

    # Complete first token, then verify terminal transitions fail
    assert client.post(f"/api/tokens/{t_wait['token_number']}/complete").status_code == 200
    assert client.post(f"/api/tokens/{t_wait['token_number']}/cancel").status_code == 409
    assert client.post(f"/api/tokens/{t_wait['token_number']}/no-show").status_code == 409

    # Mark second token NO_SHOW, then verify terminal transitions fail
    assert client.post("/api/counters/CLINIC/call-next").status_code == 200
    assert client.post(f"/api/tokens/{t_wait_2['token_number']}/no-show").status_code == 200
    assert client.post(f"/api/tokens/{t_wait_2['token_number']}/complete").status_code == 409
    assert client.post(f"/api/tokens/{t_wait_2['token_number']}/cancel").status_code == 409

    # Calling next on empty queue returns 404
    assert client.post("/api/counters/CLINIC/call-next").status_code == 404


def test_counter_status_controls_and_creation(client: TestClient) -> None:
    t1 = _book(client, "ADMIN", "In Queue Before Pause", "NORMAL")

    paused = client.patch("/api/counters/ADMIN", json={"status": "PAUSED"})
    assert paused.status_code == 200
    assert paused.json()["status"] == "PAUSED"

    # Booking and calling while PAUSED are rejected
    blocked_book = client.post(
        "/api/tokens",
        json={"counter_code": "ADMIN", "citizen_name": "Blocked User"},
    )
    assert blocked_book.status_code == 400
    assert client.post("/api/counters/ADMIN/call-next").status_code == 400

    # Reopen counter and verify queued token can now be called
    reopen = client.patch("/api/counters/ADMIN", json={"status": "OPEN"})
    assert reopen.status_code == 200
    called = client.post("/api/counters/ADMIN/call-next")
    assert called.status_code == 200
    assert called.json()["token_number"] == t1["token_number"]

    # Create new counter dynamically and prevent duplicate code
    created = client.post(
        "/api/counters",
        json={
            "code": "LIBRARY",
            "name": "Central Library Desk",
            "token_prefix": "LB",
            "default_service_minutes": 3.5,
            "location": "Block C",
        },
    )
    assert created.status_code == 201
    assert created.json()["code"] == "LIBRARY"

    dup = client.post(
        "/api/counters",
        json={
            "code": "LIBRARY",
            "name": "Duplicate Desk",
            "token_prefix": "LB",
        },
    )
    assert dup.status_code == 400

    lb_tok = _book(client, "LIBRARY", "Book Borrower", "NORMAL")
    assert lb_tok["token_number"] == "LB-001"


def test_input_validation_and_not_found_responses(client: TestClient) -> None:
    assert (
        client.post(
            "/api/tokens",
            json={"counter_code": "CLINIC", "citizen_name": "   "},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/tokens",
            json={
                "counter_code": "CLINIC",
                "citizen_name": "Valid Name",
                "priority_tier": "VIP_UNKNOWN",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/tokens",
            json={"counter_code": "UNKNOWN_COUNTER", "citizen_name": "Valid Name"},
        ).status_code
        == 404
    )
    assert client.get("/api/tokens/NO-SUCH-TOKEN").status_code == 404
