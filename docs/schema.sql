DROP TABLE IF EXISTS ledger_entries;
DROP TABLE IF EXISTS transfers;
DROP TABLE IF EXISTS accounts;
DROP TABLE IF EXISTS customers;

-- customers: one row per person (or the bank itself)
CREATE TABLE customers (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name   text        NOT NULL,
    email       text        NOT NULL UNIQUE,
    kyc_status  text        NOT NULL DEFAULT 'PENDING'
                CHECK (kyc_status IN ('PENDING', 'VERIFIED', 'REJECTED')),
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- accounts: a customer has 1..many accounts
CREATE TABLE accounts (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id     bigint      NOT NULL REFERENCES customers (id),
    account_number  text        NOT NULL UNIQUE
                    CHECK (account_number ~ '^[0-9]{10}$'),
    account_type    text        NOT NULL
                    CHECK (account_type IN ('CHECKING', 'SAVINGS')),
    currency        char(3)     NOT NULL
                    CHECK (currency IN ('USD', 'EUR', 'INR', 'GBP')),
    opened_at       timestamptz NOT NULL DEFAULT now()
);

-- PostgreSQL does NOT index foreign keys automatically.
CREATE INDEX accounts_customer_id_idx ON accounts (customer_id);

-- transfers: one row per money movement
CREATE TABLE transfers (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reference        text          NOT NULL UNIQUE,
    from_account_id  bigint        NOT NULL REFERENCES accounts (id),
    to_account_id    bigint        NOT NULL REFERENCES accounts (id),
    amount           numeric(18,2) NOT NULL CHECK (amount > 0),
    currency         char(3)       NOT NULL,
    created_at       timestamptz   NOT NULL DEFAULT now(),
    CHECK (from_account_id <> to_account_id)
);

CREATE INDEX transfers_from_account_idx ON transfers (from_account_id, created_at);
CREATE INDEX transfers_to_account_idx   ON transfers (to_account_id);

-- ledger_entries: the books. Every transfer writes exactly two rows
-- (one debit, one credit) that sum to zero.
CREATE TABLE ledger_entries (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id   bigint        NOT NULL REFERENCES accounts (id),
    transfer_id  bigint        NOT NULL REFERENCES transfers (id),
    direction    text          NOT NULL CHECK (direction IN ('debit', 'credit')),
    amount       numeric(18,2) NOT NULL CHECK (amount > 0),
    currency     char(3)       NOT NULL,
    created_at   timestamptz   NOT NULL DEFAULT now()
);

-- Statements and running balances read one account's entries in time order.
CREATE INDEX ledger_entries_account_time_idx ON ledger_entries (account_id, created_at, id);
CREATE INDEX ledger_entries_transfer_idx     ON ledger_entries (transfer_id);