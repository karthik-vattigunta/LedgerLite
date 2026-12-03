"""Call the LedgerLite server with httpx and print what comes back.

Start the server in one terminal:
    uv run python -m ledgerlite.web.server
Then run this in a second terminal:
    uv run python -m ledgerlite.web.client
"""

import httpx

BASE_URL = "http://127.0.0.1:8000"

TRANSFER = {"from_account_id": "A1", "to_account_id": "A2", "amount": "40.00"}
JSON = {"Content-Type": "application/json"}


def show(title: str, response: httpx.Response) -> None:
    """Print the request, the status and  the main headers"""
    print(f"\n=={title}")
    print(
        f"{response.request.method} {response.request.url.path} "
        f"{response.status_code} {response.reason_phrase}"
    )
    for name in ("content-type", "content-length"):
        if name in response.headers:
            print(f"{name}: {response.headers[name]}")
    print(f"  body:{response.text}")


def main() -> None:
    with httpx.Client(base_url=BASE_URL, timeout=5.0) as client:
        show("Health check", client.get("/health"))
        show("Account A1", client.get("/accounts/A1"))
        show("Account A2", client.get("/accounts/A2"))
        show("Unknown account (404)", client.get("/accounts/NOPE"))
        show("Unknown path (404)", client.get("/whatever"))
        show("Query string is ignored", client.get("/accounts/A1?x=1"))
        show(
            "Client only accepts HTML (406)",
            client.get("/health", headers={"Accept": "text/html"}),
        )
        show(
            "Valid transfer (201 + Location)", client.post("/transfers", json=TRANSFER)
        )
        show(
            "Broken JSON (400)",
            client.post("/transfers", content=b"{bad", headers=JSON),
        )
        show("No Content-Type (415)", client.post("/transfers", content=b"{}"))
        show(
            "Amount sent as a JSON number (422)",
            client.post("/transfers", json={**TRANSFER, "amount": 0.1}),
        )
        show(
            "Same account (422)",
            client.post("/transfers", json={**TRANSFER, "to_account_id": "A1"}),
        )

        # Unsupported method
        show("DELETE (405 + Allow)", client.delete("/accounts/A1"))

        # The double-POST experiment: the same request twice moves money twice.
        before = client.get("/accounts/A1").json()["balance"]
        client.post("/transfers", json=TRANSFER)
        client.post("/transfers", json=TRANSFER)
        after = client.get("/accounts/A1").json()["balance"]
        print(f"\n== Double POST: A1 balance {before} -> {after} (40.00 taken twice)")

        # Timeout: a tiny timeout against a non-routable address.
        # trust_env=False ignores any proxy settings, so the request really goes nowhere.
    try:
        response = httpx.get("http://10.255.255.1/", timeout=2.0, trust_env=False)
        print(f"\n== No timeout: something answered with {response.status_code}")
    except httpx.TimeoutException as error:
        print(f"\n== Timeout after 2s: {type(error).__name__}")
    except httpx.HTTPError as error:
        print(f"\n== Request failed before the timeout: {type(error).__name__}")


if __name__ == "__main__":
    try:
        main()
    except httpx.ConnectError:
        print(f"Could not connect to {BASE_URL}. Start the server first.")
