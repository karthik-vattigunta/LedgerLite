-- LedgerLite practice queries (Week 2, Day 1)

-- Q1. Every account of one customer, with its current balance (JOIN + GROUP BY)
SELECT c.full_name, a.account_number, a.account_type,
       SUM(CASE WHEN e.direction = 'credit' THEN e.amount ELSE -e.amount END) AS balance
FROM customers c
JOIN accounts a       ON a.customer_id = c.id
JOIN ledger_entries e ON e.account_id  = a.id
WHERE c.email = 'customer3@example.test'
GROUP BY c.full_name, a.account_number, a.account_type
ORDER BY a.account_number;

-- Q2. The 10 customer accounts with the highest balance
SELECT a.account_number,
       SUM(CASE WHEN e.direction = 'credit' THEN e.amount ELSE -e.amount END) AS balance
FROM accounts a
JOIN ledger_entries e ON e.account_id = a.id
WHERE a.customer_id <> 1
GROUP BY a.account_number
ORDER BY balance DESC
LIMIT 10;

-- Q3. Running balance per account (WINDOW FUNCTION)
SELECT a.account_number,
       e.created_at,
       e.direction,
       e.amount,
       SUM(CASE WHEN e.direction = 'credit' THEN e.amount ELSE -e.amount END)
           OVER (PARTITION BY e.account_id ORDER BY e.created_at, e.id) AS running_balance
FROM ledger_entries e
JOIN accounts a ON a.id = e.account_id
WHERE a.account_number = '1000000003'
ORDER BY e.created_at, e.id;

-- Q4. Monthly statement: account 1000000003, October 2026
WITH params AS (
    SELECT (SELECT id FROM accounts WHERE account_number = '1000000003') AS account_id,
           timestamptz '2026-10-01' AS month_start,
           timestamptz '2026-11-01' AS month_end
),
opening AS (
    SELECT COALESCE(SUM(CASE WHEN e.direction = 'credit' THEN e.amount ELSE -e.amount END), 0) AS balance
    FROM ledger_entries e, params p
    WHERE e.account_id = p.account_id AND e.created_at < p.month_start
)
SELECT e.created_at::date AS day,
       e.direction,
       e.amount,
       (SELECT balance FROM opening)
         + SUM(CASE WHEN e.direction = 'credit' THEN e.amount ELSE -e.amount END)
           OVER (ORDER BY e.created_at, e.id) AS balance_after
FROM ledger_entries e, params p
WHERE e.account_id = p.account_id
  AND e.created_at >= p.month_start
  AND e.created_at <  p.month_end
ORDER BY e.created_at, e.id;

-- Q5. Top 10 customers by transfer volume (money SENT), excluding the bank
SELECT c.full_name,
       COUNT(*)      AS transfers_sent,
       SUM(t.amount) AS total_sent
FROM transfers t
JOIN accounts a  ON a.id = t.from_account_id
JOIN customers c ON c.id = a.customer_id
WHERE c.id <> 1
GROUP BY c.id, c.full_name
ORDER BY total_sent DESC
LIMIT 10;

-- Q6. Customers who have NEVER sent a transfer (LEFT JOIN ... IS NULL)
SELECT c.full_name, c.kyc_status
FROM customers c
LEFT JOIN accounts a  ON a.customer_id = c.id
LEFT JOIN transfers t ON t.from_account_id = a.id
WHERE t.id IS NULL
GROUP BY c.id, c.full_name, c.kyc_status
ORDER BY c.id;

-- Q7. Transfer count and total per month
SELECT date_trunc('month', created_at)::date AS month,
       COUNT(*)    AS transfers,
       SUM(amount) AS total
FROM transfers
WHERE reference LIKE 'seed-%'
GROUP BY 1
ORDER BY 1;

-- Q8. Double-entry check: every transfer's entries sum to zero.
--     Expected: NO ROWS. Any row here is a broken transfer.
SELECT transfer_id,
       SUM(CASE WHEN direction = 'credit' THEN amount ELSE -amount END) AS net
FROM ledger_entries
GROUP BY transfer_id
HAVING SUM(CASE WHEN direction = 'credit' THEN amount ELSE -amount END) <> 0;

-- Q9. Reconciliation: no customer account below zero, whole ledger sums to zero
SELECT
    (SELECT COUNT(*) FROM (
        SELECT account_id
        FROM ledger_entries
        WHERE account_id <> 1
        GROUP BY account_id
        HAVING SUM(CASE WHEN direction = 'credit' THEN amount ELSE -amount END) < 0
     ) x) AS overdrawn_accounts,
    (SELECT SUM(CASE WHEN direction = 'credit' THEN amount ELSE -amount END)
     FROM ledger_entries) AS whole_ledger_total;

-- Q10. Each customer's single largest transfer sent (DISTINCT ON)
SELECT DISTINCT ON (c.id)
       c.full_name, t.amount, t.created_at::date AS day, t.reference
FROM transfers t
JOIN accounts a  ON a.id = t.from_account_id
JOIN customers c ON c.id = a.customer_id
WHERE c.id <> 1
ORDER BY c.id, t.amount DESC, t.id
LIMIT 10;

-- E1. EXPLAIN: the monthly statement's lookup (should use the index)
EXPLAIN ANALYZE
SELECT *
FROM ledger_entries
WHERE account_id = 3
  AND created_at >= '2026-10-01' AND created_at < '2026-11-01'
ORDER BY created_at, id;

-- E2. EXPLAIN: top 10 by volume (reads every transfer, so a full scan is expected)
EXPLAIN ANALYZE
SELECT a.customer_id, SUM(t.amount) AS total_sent
FROM transfers t
JOIN accounts a ON a.id = t.from_account_id
GROUP BY a.customer_id
ORDER BY total_sent DESC
LIMIT 10;