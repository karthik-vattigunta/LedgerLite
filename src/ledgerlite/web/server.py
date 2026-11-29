"""A tiny LedgerLite HTTP server built by hand on http.server.

The point of Day 3 is to do by hand what FastAPI will hide from us on Day 4:
reading the body with Content-Length, checking Content-Type and Accept,
choosing status codes, and setting headers ourselves.

Run it from the project root:
    uv run python -m ledgerlite.web.server
"""

import json
import uuid
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from ..enums import AccountType, Currency, Direction, KYCStatus
from ..errors import LedgerError
from ..models import Account, Customer, LedgerEntry, Transfer
from ..money import Money

HOST = "127.0.0.1"
PORT = 8000

# Methods this server supports. Sent back in the Allow header on a 405.
ALLOWED_METHODS = "GET, POST"


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


def seed_accounts() -> dict[str, Account]:
    """Fresh in-memory accounts. Called once per server, so tests never share state."""
    owner = Customer("C1", "Ramya", KYCStatus.VERIFIED)
    a1 = Account("A1", owner, AccountType.CHECKING, Currency.USD)
    a2 = Account("A2", owner, AccountType.SAVINGS, Currency.USD)
    opening = Money(Decimal("500.00"), Currency.USD)
    a1.post(LedgerEntry("A1", opening, Direction.CREDIT))
    return {"A1": a1, "A2": a2}


def seed_account_numbers() -> dict[str, str]:
    """Synthetic account numbers (never real ones). Only the last 4 digits leave the server."""
    return {"A1": "4000123412344821", "A2": "4000123412349907"}


def mask(account_number: str) -> str:
    """PCI / privacy habit: show only the last 4 digits."""
    return "****" + account_number[-4:]


def account_to_dict(account: Account, account_number: str | None = None) -> dict:
    data = {
        "id": account.account_id,
        "type": account.account_type.value,
        "currency": account.currency.value,
        # Decimal -> str, never float, so no precision is lost in JSON.
        "balance": str(account.balance()),
    }
    if account_number is not None:
        data["account_number"] = mask(account_number)
    return data


def problem(status: int, title: str, detail: str) -> dict:
    """An error body in the Problem Details shape (RFC 9457)."""
    return {"title": title, "status": status, "detail": detail}


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class LedgerServer(ThreadingHTTPServer):
    """An HTTP server that owns its own data, so every instance starts clean."""

    def __init__(self, address: tuple[str, int]):
        super().__init__(address, Handler)
        self.accounts = seed_accounts()
        self.account_numbers = seed_account_numbers()
        self.transfers: dict[str, dict] = {}


class Handler(BaseHTTPRequestHandler):
    """Answers one request. http.server calls do_<METHOD> for each HTTP method."""

    server: LedgerServer  # tells type checkers what self.server is

    # ---- response helpers -------------------------------------------------

    def send_json(
        self, status: int, payload: dict, headers: dict | None = None
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()  # writes the blank line that separates headers from body
        self.wfile.write(body)

    def accepts_json(self) -> bool:
        """Content negotiation: can the client accept a JSON response?

        No Accept header means "anything is fine".
        """
        accept = self.headers.get("Accept")
        if not accept:
            return True
        # "text/html, application/json;q=0.9" -> ["text/html", "application/json"]
        types = [part.split(";")[0].strip().lower() for part in accept.split(",")]
        return any(t in ("application/json", "application/*", "*/*") for t in types)

    def reject_if_not_acceptable(self) -> bool:
        """Send 406 and return True if the client can't take JSON."""
        if self.accepts_json():
            return False
        self.send_json(
            406,
            problem(
                406, "Not Acceptable", "This server only produces application/json"
            ),
        )
        return True

    # ---- GET ----------------------------------------------------------------

    def do_GET(self) -> None:
        if self.reject_if_not_acceptable():
            return

        path = urlsplit(self.path).path
        parts = path.strip("/").split("/")

        if path == "/health":
            self.send_json(200, {"status": "ok"})
        elif len(parts) == 2 and parts[0] == "accounts":
            account = self.server.accounts.get(parts[1])
            if account is None:
                self.send_json(
                    404, problem(404, "Account not found", f"No account {parts[1]}")
                )
            else:
                number = self.server.account_numbers.get(account.account_id)
                self.send_json(200, account_to_dict(account, number))
        elif len(parts) == 2 and parts[0] == "transfers":
            transfer = self.server.transfers.get(parts[1])
            if transfer is None:
                self.send_json(
                    404, problem(404, "Transfer not found", f"No transfer {parts[1]}")
                )
            else:
                self.send_json(200, transfer)
        else:
            self.send_json(404, problem(404, "Not found", f"Nothing at {path}"))

    # ---- POST ---------------------------------------------------------------

    def do_POST(self) -> None:
        if self.reject_if_not_acceptable():
            return

        path = urlsplit(self.path).path
        if path != "/transfers":
            self.send_json(404, problem(404, "Not found", f"Nothing at {path}"))
            return

        # 1. Content-Type must be JSON, checked BEFORE reading the body.
        content_type = (
            (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        )
        if content_type != "application/json":
            self.send_json(
                415,
                problem(
                    415, "Unsupported Media Type", "Send the body as application/json"
                ),
            )
            return

        # 2. Content-Length tells us exactly how many bytes the body has.
        #    Without it we would not know where the body ends.
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_json(400, problem(400, "Bad Request", "Invalid Content-Length"))
            return
        raw = self.rfile.read(length)

        # 3. Syntax: is it valid JSON at all?  Broken syntax -> 400.
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json(400, problem(400, "Bad Request", "Body is not valid JSON"))
            return
        if not isinstance(data, dict):
            self.send_json(
                400, problem(400, "Bad Request", "Body must be a JSON object")
            )
            return

        # 4. Meaning: well-formed JSON, but does it make sense?  -> 422.
        missing = [
            f for f in ("from_account_id", "to_account_id", "amount") if f not in data
        ]
        if missing:
            self.send_json(
                422,
                problem(
                    422,
                    "Unprocessable Content",
                    f"Missing fields: {', '.join(missing)}",
                ),
            )
            return

        # Money must arrive as a string like "40.00". A JSON number like 40.1 is
        # parsed by Python as a float, which is exactly what we never allow.
        if not isinstance(data["amount"], str):
            self.send_json(
                422,
                problem(
                    422,
                    "Unprocessable Content",
                    'amount must be a string, e.g. "40.00"',
                ),
            )
            return
        try:
            amount = Decimal(data["amount"])
        except InvalidOperation:
            self.send_json(
                422,
                problem(
                    422,
                    "Unprocessable Content",
                    f"amount is not a number: {data['amount']!r}",
                ),
            )
            return

        source = self.server.accounts.get(data["from_account_id"])
        destination = self.server.accounts.get(data["to_account_id"])
        if source is None or destination is None:
            self.send_json(
                404,
                problem(
                    404,
                    "Account not found",
                    "from_account_id or to_account_id does not exist",
                ),
            )
            return

        # 5. Business rules live in the domain. Any rule it refuses -> 422.
        try:
            money = Money(amount, source.currency)
            Transfer(source, destination, money).execute()
        except LedgerError as error:
            self.send_json(422, problem(422, "Transfer rejected", str(error)))
            return

        # 6. Created: 201 + Location pointing at the new resource.
        transfer_id = str(uuid.uuid4())
        record = {
            "id": transfer_id,
            "from_account_id": source.account_id,
            "to_account_id": destination.account_id,
            "amount": str(money.amount),
            "currency": money.currency.value,
        }
        self.server.transfers[transfer_id] = record
        self.send_json(201, record, headers={"Location": f"/transfers/{transfer_id}"})

    # ---- methods we don't support: 405 + Allow -------------------------------
    # 405 = "this URL exists, but not for this method".
    # Without these, http.server answers 501 "not implemented" as an HTML page.

    def method_not_allowed(self) -> None:
        self.send_json(
            405,
            problem(405, "Method Not Allowed", f"{self.command} is not supported here"),
            headers={"Allow": ALLOWED_METHODS},
        )

    do_PUT = method_not_allowed
    do_PATCH = method_not_allowed
    do_DELETE = method_not_allowed


def make_server(host: str = HOST, port: int = PORT) -> LedgerServer:
    return LedgerServer((host, port))


def main() -> None:
    server = make_server()
    print(f"Listening on http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
