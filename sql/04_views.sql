-- 04_views.sql
-- Safe to rerun: drops and recreates the three views.

DROP VIEW IF EXISTS v_monthly, v_spend, v_txn CASCADE;

-- Every transaction with its category and a signed amount (credits +, debits -).
--
-- period_month is the month a transaction belongs to for monthly reporting.
-- It is the credit date for everything except salary. Salary is filed under the
-- month printed in its narration ("SALARY MAR 2026") when there is one, because
-- when the 1st falls on a weekend the bank credits it the Friday before, which
-- can be in the previous month and makes income look doubled in one month and
-- missing in the next. If the narration has no month (most real statements),
-- it falls back to the credit date.
CREATE VIEW v_txn AS
SELECT t.txn_id, t.account_id, t.txn_date, t.narration, t.direction, t.amount,
       t.bank_balance, t.payment_mode, t.merchant, t.category_id,
       c.name AS category,
       c.kind,
       CASE t.direction WHEN 'credit' THEN t.amount ELSE -t.amount END AS signed_amount,
       CASE
           WHEN c.name = 'Salary'
               THEN coalesce(
                        to_date(substring(t.narration FROM 'SALARY ([A-Z]{3} [0-9]{4})'), 'MON YYYY'),
                        date_trunc('month', t.txn_date)::date)
           ELSE date_trunc('month', t.txn_date)::date
       END AS period_month
FROM transactions t
JOIN categories c USING (category_id);

-- What I actually spent. Only 'expense' categories, and net of refunds and
-- friends paying me back, so a returned Myntra order reduces Shopping instead
-- of showing up as income.
CREATE VIEW v_spend AS
SELECT txn_id, account_id, txn_date, merchant, category_id, category, payment_mode,
       -signed_amount AS net_spend
FROM v_txn
WHERE kind = 'expense';

-- One row per month: money in, money out, money put away.
CREATE VIEW v_monthly AS
SELECT period_month                                                                AS month,
       sum(amount) FILTER (WHERE kind = 'income'     AND direction = 'credit')     AS income,
       sum(-signed_amount) FILTER (WHERE kind = 'expense')                         AS spend,
       sum(amount) FILTER (WHERE kind = 'investment' AND direction = 'debit')      AS invested
FROM v_txn
GROUP BY period_month;
