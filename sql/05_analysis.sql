-- 05_analysis.sql
-- Each query answers one question. Run them one at a time, or all at once with
--   psql -d finance -f sql/05_analysis.sql


-- ================================================================
-- Q1. Does my data agree with the bank?
-- Rebuild the balance from opening balance + every txn and compare it with the
-- balance printed on the statement. Zero rows back = nothing is missing or
-- double counted. Worth running before trusting any other number here.
-- ================================================================
SELECT *
FROM (
    SELECT v.account_id, v.txn_date, v.txn_id, v.bank_balance,
           a.opening_balance
             + sum(v.signed_amount) OVER (PARTITION BY v.account_id
                                          ORDER BY v.txn_date, v.txn_id) AS my_balance
    FROM v_txn v
    JOIN accounts a USING (account_id)
) x
WHERE my_balance <> bank_balance;


-- ================================================================
-- Q2. Month by month: what came in, what went out, how much did I keep?
-- saved_pct counts the SIP as saved (income minus spending); left_over is
-- what is actually left in the bank after the SIP as well.
-- ================================================================
SELECT month,
       income,
       spend,
       invested,
       income - spend - coalesce(invested, 0)              AS left_over,
       round(100.0 * (income - spend) / income, 1)         AS saved_pct
FROM v_monthly
ORDER BY month;


-- ================================================================
-- Q3. Is spending going up or down compared with last month?
-- ================================================================
WITH m AS (
    SELECT date_trunc('month', txn_date)::date AS month, sum(net_spend) AS spent
    FROM v_spend
    GROUP BY 1
)
SELECT month,
       round(spent, 0)                                                   AS spent,
       round(spent - lag(spent) OVER w, 0)                               AS change,
       round(100 * (spent - lag(spent) OVER w) / lag(spent) OVER w, 1)   AS change_pct
FROM m
WINDOW w AS (ORDER BY month)
ORDER BY month;


-- ================================================================
-- Q4. Where does the money go overall? (Pareto: cumulative share by category)
-- ================================================================
WITH c AS (
    SELECT category, sum(net_spend) AS total
    FROM v_spend
    GROUP BY category
)
SELECT category,
       round(total, 0)                                                   AS total,
       round(100 * total / sum(total) OVER (), 1)                        AS pct,
       round(100 * sum(total) OVER (ORDER BY total DESC) / sum(total) OVER (), 1) AS cumulative_pct
FROM c
ORDER BY total DESC;


-- ================================================================
-- Q5. Rolling 3-month average per category.
-- Single months are noisy (one flight ruins Travel), so smooth them out.
-- Months with no spend still need a row or the window skips over them,
-- hence the calendar cross join.
-- ================================================================
WITH months AS (
    SELECT generate_series(date '2025-12-01', date '2026-11-01', interval '1 month')::date AS month
),
cats AS (
    SELECT DISTINCT category FROM v_spend
),
monthly AS (
    SELECT date_trunc('month', txn_date)::date AS month, category, sum(net_spend) AS spent
    FROM v_spend
    GROUP BY 1, 2
)
SELECT c.category, m.month,
       round(coalesce(x.spent, 0), 0) AS spent,
       round(avg(coalesce(x.spent, 0)) OVER (PARTITION BY c.category
                                             ORDER BY m.month
                                             ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 0) AS rolling_3m
FROM months m
CROSS JOIN cats c
LEFT JOIN monthly x ON x.month = m.month AND x.category = c.category
WHERE c.category IN ('Food Delivery', 'Groceries', 'Shopping')
ORDER BY c.category, m.month;


-- ================================================================
-- Q6. Food delivery: is it creeping up?
-- Orders, spend and average basket per month, with the change in order count.
-- ================================================================
WITH f AS (
    SELECT date_trunc('month', txn_date)::date AS month,
           count(*)                            AS orders,
           sum(net_spend)                      AS spent
    FROM v_spend
    WHERE category = 'Food Delivery'
    GROUP BY 1
)
SELECT month, orders,
       round(spent, 0)                                  AS spent,
       round(spent / orders, 0)                         AS avg_order,
       orders - lag(orders) OVER (ORDER BY month)       AS orders_vs_prev
FROM f
ORDER BY month;


-- ================================================================
-- Q7. Recurring payments.
-- For each payee, look at the gap in days between consecutive debits. If there
-- are at least 4 of them, they're roughly a month apart and the gap doesn't
-- wobble much, it is a subscription/bill/standing arrangement.
-- Quarterly stuff (gym) won't show up here; change the gap range to catch it.
-- ================================================================
WITH gaps AS (
    SELECT merchant, category, txn_date, amount,
           txn_date - lag(txn_date) OVER (PARTITION BY merchant ORDER BY txn_date) AS gap_days
    FROM v_txn
    WHERE direction = 'debit' AND merchant IS NOT NULL
      AND kind <> 'transfer'            -- moving my own money around isn't a subscription
)
SELECT merchant,
       category,
       count(*)                                                AS payments,
       round(avg(gap_days), 1)                                 AS avg_gap_days,
       round(stddev_samp(gap_days), 1)                         AS gap_sd,
       round(avg(amount), 0)                                   AS avg_amount,
       round(100 * stddev_samp(amount) / avg(amount), 1)       AS amount_cv_pct,
       min(txn_date)                                           AS first_seen,
       max(txn_date)                                           AS last_seen
FROM gaps
GROUP BY merchant, category
HAVING count(*) >= 4
   AND avg(gap_days) BETWEEN 26 AND 35
   AND stddev_samp(gap_days) <= 6
ORDER BY avg(amount) DESC;


-- ================================================================
-- Q8. Fixed monthly commitments: total of everything Q7 found,
-- excluding my own transfers (the SIP stays in, it is a commitment too),
-- as a share of average monthly income.
-- ================================================================
WITH gaps AS (
    SELECT merchant, category, amount,
           txn_date - lag(txn_date) OVER (PARTITION BY merchant ORDER BY txn_date) AS gap_days
    FROM v_txn
    WHERE direction = 'debit' AND merchant IS NOT NULL AND kind <> 'transfer'
),
recurring AS (
    SELECT merchant, avg(amount) AS avg_amount
    FROM gaps
    GROUP BY merchant
    HAVING count(*) >= 4 AND avg(gap_days) BETWEEN 26 AND 35 AND stddev_samp(gap_days) <= 6
)
SELECT round(sum(avg_amount), 0)                                        AS fixed_per_month,
       round((SELECT avg(income) FROM v_monthly WHERE income > 0), 0)  AS avg_income,
       round(100 * sum(avg_amount) / (SELECT avg(income) FROM v_monthly WHERE income > 0), 1) AS pct_of_income
FROM recurring;


-- ================================================================
-- Q9. Unusual transactions: z-score within each category.
-- Needs at least 8 txns in the category for the mean/sd to mean anything.
-- Caveat: a huge outlier inflates the standard deviation it is measured
-- against, so the real z-score is higher than shown for the biggest ones.
-- ================================================================
WITH stats AS (
    SELECT category,
           avg(amount)         AS mu,
           stddev_samp(amount) AS sd,
           count(*)            AS n
    FROM v_txn
    WHERE direction = 'debit' AND kind = 'expense'
      AND category <> 'Uncategorized'   -- a pile of unrelated payees, scoring it is meaningless
    GROUP BY category
    HAVING count(*) >= 8
)
SELECT t.txn_date, t.merchant, t.category, t.amount,
       round(s.mu, 0) AS category_avg,
       round((t.amount - s.mu) / s.sd, 1) AS z_score
FROM v_txn t
JOIN stats s USING (category)
WHERE t.direction = 'debit'
  AND (t.amount - s.mu) / s.sd > 2.5
ORDER BY z_score DESC;


-- ================================================================
-- Q10. Same idea, but compared with the category median instead of the mean.
-- Median doesn't get dragged around by the outliers it is trying to find.
-- ================================================================
WITH med AS (
    SELECT category, percentile_cont(0.5) WITHIN GROUP (ORDER BY amount) AS median_amt
    FROM v_txn
    WHERE direction = 'debit' AND kind = 'expense'
      AND category <> 'Uncategorized'
    GROUP BY category
)
SELECT t.txn_date, t.merchant, t.category, t.amount,
       round(m.median_amt::numeric, 0)     AS category_median,
       round((t.amount / m.median_amt)::numeric, 1) AS times_median
FROM v_txn t
JOIN med m USING (category)
WHERE t.direction = 'debit'
  AND t.amount >= 5 * m.median_amt
  AND t.amount >= 2000
ORDER BY times_median DESC;


-- ================================================================
-- Q11. Which months were unusually expensive overall?
-- ================================================================
WITH m AS (
    SELECT date_trunc('month', txn_date)::date AS month, sum(net_spend) AS spent
    FROM v_spend
    GROUP BY 1
)
SELECT month,
       round(spent, 0)                                            AS spent,
       round(avg(spent) OVER (), 0)                               AS avg_month,
       round((spent - avg(spent) OVER ()) / stddev_samp(spent) OVER (), 2) AS z_score
FROM m
ORDER BY z_score DESC;


-- ================================================================
-- Q12. Budget vs actual, for every category and month.
-- ================================================================
WITH actual AS (
    SELECT category_id, date_trunc('month', txn_date)::date AS month, sum(net_spend) AS spent
    FROM v_spend
    GROUP BY 1, 2
)
SELECT b.month,
       c.name                                         AS category,
       b.amount                                       AS budget,
       round(coalesce(a.spent, 0), 0)                 AS spent,
       round(coalesce(a.spent, 0) - b.amount, 0)      AS over_by,
       round(100 * coalesce(a.spent, 0) / b.amount, 0) AS pct_used
FROM budgets b
JOIN categories c USING (category_id)
LEFT JOIN actual a ON a.category_id = b.category_id AND a.month = b.month
WHERE b.month = date '2026-11-01'
ORDER BY over_by DESC;
-- change the date above to look at a different month


-- ================================================================
-- Q13. Which categories blow their budget most often?
-- ================================================================
WITH actual AS (
    SELECT category_id, date_trunc('month', txn_date)::date AS month, sum(net_spend) AS spent
    FROM v_spend
    GROUP BY 1, 2
)
SELECT c.name                                                          AS category,
       count(*) FILTER (WHERE coalesce(a.spent, 0) > b.amount)        AS months_over,
       count(*)                                                        AS months,
       round(avg(coalesce(a.spent, 0) - b.amount), 0)                  AS avg_over_under
FROM budgets b
JOIN categories c USING (category_id)
LEFT JOIN actual a ON a.category_id = b.category_id AND a.month = b.month
GROUP BY c.name
ORDER BY months_over DESC, avg_over_under DESC;


-- ================================================================
-- Q14. Month-to-date spend, day by day, for the latest month.
-- A running total inside one month; handy for "am I on track?" checks.
-- ================================================================
SELECT txn_date,
       round(sum(net_spend), 0)                                  AS day_total,
       round(sum(sum(net_spend)) OVER (ORDER BY txn_date), 0)    AS month_to_date
FROM v_spend
WHERE txn_date >= date '2026-11-01' AND txn_date < date '2026-12-01'
GROUP BY txn_date
ORDER BY txn_date;


-- ================================================================
-- Q15. Which day of the week do I spend most?
-- Average over every calendar day (including zero-spend days),
-- not just the days that had a payment.
-- ================================================================
WITH cal AS (
    SELECT d::date AS day
    FROM generate_series(date '2025-12-01', date '2026-11-30', interval '1 day') d
),
daily AS (
    SELECT txn_date, sum(net_spend) AS spent
    FROM v_spend
    WHERE category NOT IN ('Rent', 'Travel')           -- lumpy stuff would drown the pattern
    GROUP BY txn_date
)
SELECT to_char(c.day, 'Dy')                       AS weekday,
       round(avg(coalesce(d.spent, 0)), 0)        AS avg_daily_spend
FROM cal c
LEFT JOIN daily d ON d.txn_date = c.day
GROUP BY to_char(c.day, 'Dy'), extract(isodow FROM c.day)
ORDER BY extract(isodow FROM c.day);


-- ================================================================
-- Q16. How do I pay? Share of debits by payment mode.
-- ================================================================
SELECT payment_mode,
       count(*)                                              AS txns,
       round(sum(amount), 0)                                 AS total,
       round(100 * sum(amount) / sum(sum(amount)) OVER (), 1) AS pct_of_value
FROM v_txn
WHERE direction = 'debit' AND kind <> 'transfer'
GROUP BY payment_mode
ORDER BY total DESC;


-- ================================================================
-- Q17. Where does the money go after payday?
-- LATERAL finds the most recent salary credit on or before each spend,
-- then spend is bucketed by days since payday. Rent and bills are left out
-- since they get paid on fixed days whatever my mood. (The three buckets
-- aren't exactly equal in length, ~10/10/10-12 days, close enough.)
-- ================================================================
SELECT CASE
           WHEN s.txn_date - p.pay_date < 10 THEN '1: days 0-9'
           WHEN s.txn_date - p.pay_date < 20 THEN '2: days 10-19'
           ELSE                                   '3: days 20+'
       END                                              AS since_payday,
       count(*)                                         AS txns,
       round(sum(s.net_spend), 0)                       AS spent,
       round(100 * sum(s.net_spend) / sum(sum(s.net_spend)) OVER (), 1) AS pct
FROM v_spend s
CROSS JOIN LATERAL (
    SELECT max(txn_date) AS pay_date
    FROM v_txn
    WHERE category = 'Salary' AND txn_date <= s.txn_date
) p
WHERE p.pay_date IS NOT NULL
  AND s.category NOT IN ('Rent', 'Utilities', 'Mobile & Internet', 'Subscriptions', 'Travel')
GROUP BY 1
ORDER BY 1;


-- ================================================================
-- Q18. Biggest spending day of each month, and what caused it.
-- ================================================================
WITH daily AS (
    SELECT date_trunc('month', txn_date)::date AS month,
           txn_date,
           sum(net_spend)                      AS spent,
           string_agg(DISTINCT merchant, ', ')  AS merchants
    FROM v_spend
    GROUP BY 1, 2
),
ranked AS (
    SELECT *, row_number() OVER (PARTITION BY month ORDER BY spent DESC) AS rn
    FROM daily
)
SELECT month, txn_date, round(spent, 0) AS spent, merchants
FROM ranked
WHERE rn = 1
ORDER BY month;


-- ================================================================
-- Q19. Top 10 merchants by spend, with how often and how much per visit.
-- ================================================================
SELECT row_number() OVER (ORDER BY sum(net_spend) DESC) AS rank,
       merchant,
       category,
       count(*)                      AS txns,
       round(sum(net_spend), 0)      AS total,
       round(avg(net_spend), 0)      AS avg_per_txn
FROM v_spend
WHERE category NOT IN ('Cash Withdrawal')
GROUP BY merchant, category
ORDER BY sum(net_spend) DESC
LIMIT 10;


-- ================================================================
-- Q20. Review queue: who am I paying that no rule recognises?
-- Anything here with a high total or a regular rhythm deserves a rule in
-- category_rules. Rerun 03_load.sql's categorise step after adding one.
-- ================================================================
SELECT merchant,
       count(*)                  AS txns,
       round(sum(amount), 0)     AS total,
       min(txn_date)             AS first_seen,
       max(txn_date)             AS last_seen
FROM v_txn
WHERE category = 'Uncategorized'
GROUP BY merchant
ORDER BY total DESC;


-- ================================================================
-- Q21. Money sitting in the bank at each month end, both accounts together.
-- DISTINCT ON picks the last line of every month per account.
-- ================================================================
WITH eom AS (
    SELECT DISTINCT ON (account_id, date_trunc('month', txn_date))
           account_id,
           date_trunc('month', txn_date)::date AS month,
           bank_balance
    FROM transactions
    ORDER BY account_id, date_trunc('month', txn_date), txn_date DESC, txn_id DESC
)
SELECT month,
       sum(bank_balance)                                                  AS total_balance,
       sum(bank_balance) - lag(sum(bank_balance)) OVER (ORDER BY month)   AS change
FROM eom
GROUP BY month
ORDER BY month;
