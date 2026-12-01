"""The correlation id: accepted at the edge, returned, and sent on to LiteLLM."""

from __future__ import annotations

from fastapi.testclient import TestClient
from papaia_kit.correlation import CORRELATION_HEADER, is_valid_correlation_id

from conftest import FakeLiteLLM


def test_a_request_without_id_gets_a_new_one(client: TestClient) -> None:
    first = client.get("/healthz").headers[CORRELATION_HEADER]
    second = client.get("/healthz").headers[CORRELATION_HEADER]
    assert is_valid_correlation_id(first)
    assert is_valid_correlation_id(second)
    assert first != second


def test_a_valid_id_is_kept(client: TestClient) -> None:
    response = client.get("/healthz", headers={CORRELATION_HEADER: "work-test-0001"})
    assert response.headers[CORRELATION_HEADER] == "work-test-0001"


def test_an_invalid_id_is_replaced_and_not_echoed(client: TestClient) -> None:
    response = client.get("/healthz", headers={CORRELATION_HEADER: "not valid!"})
    returned = response.headers[CORRELATION_HEADER]
    assert returned != "not valid!"
    assert is_valid_correlation_id(returned)


def test_the_model_call_carries_the_id_of_the_request(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    response = signed_in.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"content": "Hallo"},
        headers={CORRELATION_HEADER: "work-turn-0001"},
    )
    assert response.status_code == 200
    assert response.headers[CORRELATION_HEADER] == "work-turn-0001"
    assert fake_llm.headers[-1][CORRELATION_HEADER] == "work-turn-0001"
