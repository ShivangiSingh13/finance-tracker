-- 01_schema.sql
-- PostgreSQL 13+. Rerunnable: drops everything it creates.

DROP VIEW  IF EXISTS v_monthly, v_spend, v_txn CASCADE;
DROP TABLE IF EXISTS budgets, transactions, category_rules, stg_statement, categories, accounts CASCADE;

CREATE TABLE accounts (
    account_id      serial PRIMARY KEY,
    bank_name       text NOT NULL,
    account_type    text NOT NULL CHECK (account_type IN ('savings', 'current', 'credit_card', 'wallet')),
    nickname        text,
    opening_balance numeric(12,2) NOT NULL DEFAULT 0,
    opening_date    date NOT NULL
);

-- 'kind' is what lets me leave salary, SIPs and self-transfers out of "spending"
-- without hardcoding category names in every query.
CREATE TABLE categories (
    category_id serial PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    kind        text NOT NULL CHECK (kind IN ('income', 'expense', 'investment', 'transfer'))
);

-- Narration text from the bank is a mess, so categorising is done with
-- ILIKE patterns. Lower priority number wins; if two rules tie on priority
-- the longer pattern wins (so 'AMAZON PRIME' beats 'AMAZON').
CREATE TABLE category_rules (
    rule_id       serial PRIMARY KEY,
    pattern       text NOT NULL,
    merchant_name text,
    category_id   int  NOT NULL REFERENCES categories,
    priority      int  NOT NULL DEFAULT 100
);

-- Raw CSV lands here as text. Bank exports have blank cells, dd/mm/yy dates
-- and stray spaces, so I don't trust any of it until it is cleaned.
CREATE TABLE stg_statement (
    line_no         serial,
    txn_date        text,
    narration       text,
    ref_no          text,
    value_date      text,
    withdrawal      text,
    deposit         text,
    closing_balance text
);

CREATE TABLE transactions (
    txn_id       bigserial PRIMARY KEY,
    account_id   int NOT NULL REFERENCES accounts,
    txn_date     date NOT NULL,
    narration    text NOT NULL,
    ref_no       text NOT NULL,
    direction    text NOT NULL CHECK (direction IN ('debit', 'credit')),
    amount       numeric(12,2) NOT NULL CHECK (amount > 0),
    bank_balance numeric(14,2),            -- as printed by the bank, used for reconciliation
    payment_mode text,
    merchant     text,
    category_id  int REFERENCES categories,
    UNIQUE (account_id, ref_no)            -- catches overlapping statement downloads
);

CREATE INDEX idx_txn_date     ON transactions (txn_date);
CREATE INDEX idx_txn_category ON transactions (category_id);
CREATE INDEX idx_txn_merchant ON transactions (merchant);

CREATE TABLE budgets (
    category_id int NOT NULL REFERENCES categories,
    month       date NOT NULL CHECK (EXTRACT(day FROM month) = 1),
    amount      numeric(10,2) NOT NULL,
    PRIMARY KEY (category_id, month)
);
