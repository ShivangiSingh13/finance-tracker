-- 03_load.sql
-- Run from the project root (the \copy paths are relative to where you start psql):
--   psql -d finance -f sql/03_load.sql

\set ON_ERROR_STOP on

-- ---------------------------------------------------------------
-- Account 1: HDFC savings
-- ---------------------------------------------------------------
TRUNCATE stg_statement RESTART IDENTITY;

\copy stg_statement (txn_date, narration, ref_no, value_date, withdrawal, deposit, closing_balance) FROM 'statements/hdfc_savings.csv' CSV HEADER

INSERT INTO transactions
    (account_id, txn_date, narration, ref_no, direction, amount, bank_balance, payment_mode)
SELECT 1,
       to_date(trim(txn_date), 'DD/MM/YY'),
       trim(narration),
       trim(ref_no),
       CASE WHEN nullif(trim(withdrawal), '') IS NOT NULL THEN 'debit' ELSE 'credit' END,
       coalesce(nullif(trim(withdrawal), ''), nullif(trim(deposit), ''))::numeric,
       trim(closing_balance)::numeric,
       CASE
           WHEN narration LIKE 'UPI-%'      THEN 'UPI'
           WHEN narration LIKE 'NEFT%'      THEN 'NEFT'
           WHEN narration LIKE 'IMPS%'      THEN 'IMPS'
           WHEN narration LIKE 'POS %'      THEN 'Card'
           WHEN narration LIKE 'ATM WDL%'   THEN 'ATM'
           WHEN narration LIKE 'ACH D-%'    THEN 'Auto-debit'
           WHEN narration LIKE 'INT.PD%'    THEN 'Interest'
           ELSE 'Other'
       END
FROM stg_statement
ORDER BY line_no
ON CONFLICT (account_id, ref_no) DO NOTHING;

SELECT (SELECT count(*) FROM stg_statement)                       AS lines_in_csv,
       (SELECT count(*) FROM transactions WHERE account_id = 1)  AS loaded,
       (SELECT count(*) FROM stg_statement)
         - (SELECT count(*) FROM transactions WHERE account_id = 1) AS duplicates_skipped;

-- ---------------------------------------------------------------
-- Account 2: SBI backup account (same layout, same cleaning)
-- ---------------------------------------------------------------
TRUNCATE stg_statement RESTART IDENTITY;

\copy stg_statement (txn_date, narration, ref_no, value_date, withdrawal, deposit, closing_balance) FROM 'statements/sbi_backup.csv' CSV HEADER

INSERT INTO transactions
    (account_id, txn_date, narration, ref_no, direction, amount, bank_balance, payment_mode)
SELECT 2,
       to_date(trim(txn_date), 'DD/MM/YY'),
       trim(narration),
       trim(ref_no),
       CASE WHEN nullif(trim(withdrawal), '') IS NOT NULL THEN 'debit' ELSE 'credit' END,
       coalesce(nullif(trim(withdrawal), ''), nullif(trim(deposit), ''))::numeric,
       trim(closing_balance)::numeric,
       CASE
           WHEN narration LIKE 'NEFT%'    THEN 'NEFT'
           WHEN narration LIKE 'ATM WDL%' THEN 'ATM'
           WHEN narration LIKE 'INT.PD%'  THEN 'Interest'
           ELSE 'Other'
       END
FROM stg_statement
ORDER BY line_no
ON CONFLICT (account_id, ref_no) DO NOTHING;

TRUNCATE stg_statement RESTART IDENTITY;

-- ---------------------------------------------------------------
-- Categorise. First matching rule wins (priority, then longest pattern).
-- ---------------------------------------------------------------
WITH hit AS (
    SELECT DISTINCT ON (t.txn_id)
           t.txn_id, r.category_id, r.merchant_name
    FROM transactions t
    JOIN category_rules r ON t.narration ILIKE '%' || r.pattern || '%'
    ORDER BY t.txn_id, r.priority, length(r.pattern) DESC
)
UPDATE transactions t
SET category_id = hit.category_id,
    merchant    = hit.merchant_name
FROM hit
WHERE hit.txn_id = t.txn_id;

-- Whatever no rule caught: UPI narrations at least have the payee name in
-- position 2, so use that as the merchant and park the row in Uncategorized.
UPDATE transactions
SET merchant = initcap(split_part(narration, '-', 2))
WHERE merchant IS NULL AND narration LIKE 'UPI-%';

UPDATE transactions
SET category_id = (SELECT category_id FROM categories WHERE name = 'Uncategorized')
WHERE category_id IS NULL;

ANALYZE transactions;

SELECT c.name AS category, count(*) AS txns
FROM transactions t JOIN categories c USING (category_id)
GROUP BY c.name
ORDER BY txns DESC;
