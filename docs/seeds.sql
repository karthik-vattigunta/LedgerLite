-- LedgerLite synthetic seed data (Week 2, Day 1)
-- Run AFTER schema.sql. Fake people, fake numbers. Same data every run.

BEGIN;

SELECT setseed(0.42);

-- 1. The bank itself: its funding account pays every opening deposit,
--    so even deposits are double-entry (bank debit, customer credit).
INSERT INTO customers (full_name, email, kyc_status)
VALUES ('LedgerLite Bank', 'treasury@ledgerlite.test', 'VERIFIED');

INSERT INTO accounts (customer_id, account_number, account_type, currency, opened_at)
VALUES (1, '9000000001', 'CHECKING', 'USD', '2026-05-01');

-- 2. 50 fake customers: most verified, some pending, a few rejected.
INSERT INTO customers (full_name, email, kyc_status, created_at)
SELECT
    'Customer ' || n,
    'customer' || n || '@example.test',
    CASE WHEN n % 10 = 0 THEN 'PENDING'
         WHEN n % 25 = 0 THEN 'REJECTED'
         ELSE 'VERIFIED' END,
    timestamptz '2026-05-01' + (n || ' hours')::interval
FROM generate_series(1, 50) AS n;

-- 3. Every customer gets a checking account; every third one also gets savings.
INSERT INTO accounts (customer_id, account_number, account_type, currency, opened_at)
SELECT c.id, lpad((1000000000 + c.id)::text, 10, '0'), 'CHECKING', 'USD', c.created_at
FROM customers c
WHERE c.id > 1;

INSERT INTO accounts (customer_id, account_number, account_type, currency, opened_at)
SELECT c.id, lpad((2000000000 + c.id)::text, 10, '0'), 'SAVINGS', 'USD', c.created_at
FROM customers c
WHERE c.id > 1 AND c.id % 3 = 0;

-- 4. Opening deposits + random transfers. Every transfer gets its two
--    ledger entries, and no account is ever overdrawn.
DO $$
DECLARE
    bank_account bigint := 1;
    acc          record;
    i            int;
    src          bigint;
    dst          bigint;
    amt          numeric(18,2);
    bal          numeric(18,2);
    ts           timestamptz;
    t_id         bigint;
BEGIN
    -- Opening deposit for every customer account: 500.00 to 5000.00
    FOR acc IN SELECT id, opened_at FROM accounts WHERE id <> bank_account ORDER BY id LOOP
        amt := round((500 + random() * 4500)::numeric, 2);
        INSERT INTO transfers (reference, from_account_id, to_account_id, amount, currency, created_at)
        VALUES ('open-' || acc.id, bank_account, acc.id, amt, 'USD', acc.opened_at)
        RETURNING id INTO t_id;
        INSERT INTO ledger_entries (account_id, transfer_id, direction, amount, currency, created_at)
        VALUES (bank_account, t_id, 'debit',  amt, 'USD', acc.opened_at),
               (acc.id,       t_id, 'credit', amt, 'USD', acc.opened_at);
    END LOOP;

    -- 3000 transfers from VERIFIED customers' accounts, June to November 2026
    FOR i IN 1..3000 LOOP
        SELECT a.id INTO src
        FROM accounts a JOIN customers c ON c.id = a.customer_id
        WHERE a.id <> bank_account AND c.kyc_status = 'VERIFIED'
        ORDER BY random() LIMIT 1;

        SELECT a.id INTO dst
        FROM accounts a
        WHERE a.id NOT IN (bank_account, src)
        ORDER BY random() LIMIT 1;

        amt := round((5 + random() * 295)::numeric, 2);
        -- Time moves forward with i, so balances are checked in time order.
        ts  := timestamptz '2026-06-01' + i * (interval '182 days' / 3000);

        SELECT COALESCE(SUM(CASE WHEN direction = 'credit' THEN amount ELSE -amount END), 0)
        INTO bal FROM ledger_entries WHERE account_id = src;

        CONTINUE WHEN bal < amt;   -- never overdraw: skip this one

        INSERT INTO transfers (reference, from_account_id, to_account_id, amount, currency, created_at)
        VALUES ('seed-' || i, src, dst, amt, 'USD', ts)
        RETURNING id INTO t_id;
        INSERT INTO ledger_entries (account_id, transfer_id, direction, amount, currency, created_at)
        VALUES (src, t_id, 'debit',  amt, 'USD', ts),
               (dst, t_id, 'credit', amt, 'USD', ts);
    END LOOP;
END $$;

COMMIT;

-- Quick summary
SELECT
    (SELECT count(*) FROM customers)      AS customers,
    (SELECT count(*) FROM accounts)       AS accounts,
    (SELECT count(*) FROM transfers)      AS transfers,
    (SELECT count(*) FROM ledger_entries) AS ledger_entries;