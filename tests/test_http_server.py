"""HTTP-level tests: start the real server on a free port and send real requests."""

import threading

import httpx
import pytest

from ledgerlite.web.server import make_server


@pytest.fixture
def client():
    # Port 0 = let the OS pick a free port, so tests never clash.
    server = make_server("127.0.0.1", 0)
    port = server.server_address[1]
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as c:
        yield c
    server.shutdown()
    server.server_close()


def transfer(client, body, **kwargs):
    return client.post("/transfers", json=body, **kwargs)


VALID = {"from_account_id": "A1", "to_account_id": "A2", "amount": "40.00"}


# ---- GET --------------------------------------------------------------------


def test_health_returns_200_json(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json"
    assert r.json() == {"status": "ok"}


def test_get_account_returns_200(client):
    r = client.get("/accounts/A1")
    assert r.status_code == 200
    assert r.json()["balance"] == "500.00"


def test_account_number_is_masked(client):
    body = client.get("/accounts/A1").json()
    assert body["account_number"] == "****4821"
    assert "4000123412344821" not in client.get("/accounts/A1").text


def test_unknown_account_returns_404(client):
    r = client.get("/accounts/NOPE")
    assert r.status_code == 404
    assert r.json()["status"] == 404


def test_unknown_path_returns_404(client):
    assert client.get("/whatever").status_code == 404


def test_content_length_matches_body(client):
    r = client.get("/health")
    assert int(r.headers["content-length"]) == len(r.content)


# ---- Content negotiation ------------------------------------------------------


def test_accept_html_only_returns_406(client):
    assert client.get("/health", headers={"Accept": "text/html"}).status_code == 406


@pytest.mark.parametrize(
    "accept", ["application/json", "*/*", "text/html, application/json;q=0.9"]
)
def test_accept_json_variants_are_ok(client, accept):
    assert client.get("/health", headers={"Accept": accept}).status_code == 200


# ---- POST /transfers ----------------------------------------------------------


def test_valid_transfer_returns_201_with_location(client):
    r = transfer(client, VALID)
    assert r.status_code == 201
    location = r.headers["location"]
    assert location == f"/transfers/{r.json()['id']}"
    # The Location really points at the new resource.
    assert client.get(location).status_code == 200


def test_valid_transfer_moves_money(client):
    transfer(client, VALID)
    assert client.get("/accounts/A1").json()["balance"] == "460.00"
    assert client.get("/accounts/A2").json()["balance"] == "40.00"


def test_broken_json_returns_400(client):
    r = client.post(
        "/transfers", content=b"{bad", headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 400


def test_json_that_is_not_an_object_returns_400(client):
    r = client.post(
        "/transfers", content=b"[1, 2]", headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 400


def test_missing_content_type_returns_415(client):
    r = client.post("/transfers", content=b"{}")
    assert r.status_code == 415


def test_wrong_content_type_returns_415(client):
    r = client.post(
        "/transfers",
        content=b"a=b",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 415


def test_missing_fields_returns_422(client):
    assert transfer(client, {"from_account_id": "A1"}).status_code == 422


def test_amount_as_json_number_is_rejected(client):
    r = transfer(client, {**VALID, "amount": 0.1})
    assert r.status_code == 422
    assert client.get("/accounts/A1").json()["balance"] == "500.00"


def test_amount_not_a_number_returns_422(client):
    assert transfer(client, {**VALID, "amount": "abc"}).status_code == 422


def test_negative_amount_returns_422(client):
    assert transfer(client, {**VALID, "amount": "-5.00"}).status_code == 422


def test_same_account_returns_422(client):
    assert transfer(client, {**VALID, "to_account_id": "A1"}).status_code == 422


def test_unknown_account_in_transfer_returns_404(client):
    assert transfer(client, {**VALID, "to_account_id": "NOPE"}).status_code == 404


# ---- 405 ----------------------------------------------------------------------


@pytest.mark.parametrize("method", ["DELETE", "PUT", "PATCH"])
def test_unsupported_methods_return_405_with_allow(client, method):
    r = client.request(method, "/accounts/A1")
    assert r.status_code == 405
    assert r.headers["allow"] == "GET, POST"
    assert r.headers["content-type"] == "application/json"


# ---- The double-POST experiment ---------------------------------------------------


def test_same_post_twice_moves_money_twice(client):
    """Documents the danger: POST is not idempotent.

    A client that retries after a timeout sends the same transfer again, and the
    server has no way to know it's a retry. Fixed in Week 2 Day 5 with an
    Idempotency-Key header. This test describes today's (unsafe) behaviour.
    """
    first = transfer(client, VALID)
    second = transfer(client, VALID)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert client.get("/accounts/A1").json()["balance"] == "420.00"  # 40 taken twice
