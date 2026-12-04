
"""
Database helpers for the Personal Finance Tracker.

Supports:
1. Neon PostgreSQL on Streamlit Community Cloud.
2. Local PostgreSQL for local development.

Uses pg8000, a pure-Python PostgreSQL driver.
"""

import datetime as dt
from decimal import Decimal
from urllib.parse import urlparse, unquote

import pandas as pd
import pg8000.dbapi as pg


_conn = None
_key = None


# ----------------------------------------------------------------
# DATABASE CONNECTION
# ----------------------------------------------------------------

def init(params=None):
    """
    Connect to Neon using Streamlit Secrets when configured.
    Otherwise, accept local PostgreSQL connection parameters.

    Neon always takes priority over localhost parameters.
    """

    global _conn, _key

    import streamlit as st

    # ------------------------------------------------------------
    # 1. Prefer Neon on Streamlit Cloud
    # ------------------------------------------------------------

    db_url = None

    try:
        db_url = st.secrets.get("database", {}).get("url")
    except Exception:
        db_url = None

    if db_url:
        parsed = urlparse(db_url)

        if not parsed.hostname or not parsed.username:
            raise ValueError(
                "Invalid PostgreSQL URL in Streamlit Secrets."
            )

        params = {
            "host": parsed.hostname,
            "port": parsed.port or 5432,
            "dbname": unquote(parsed.path.lstrip("/")),
            "user": unquote(parsed.username),
            "password": unquote(parsed.password or ""),
        }

    # ------------------------------------------------------------
    # 2. Local PostgreSQL fallback
    # ------------------------------------------------------------

    elif params is None:
        raise RuntimeError(
            "PostgreSQL credentials not found. "
            "Add your Neon connection string under "
            "Streamlit Secrets using [database] and url."
        )

    # ------------------------------------------------------------
    # 3. Validate connection parameters
    # ------------------------------------------------------------

    required = ["host", "dbname", "user", "password"]

    missing = [
        field for field in required
        if field not in params or params[field] is None
    ]

    if missing:
        raise ValueError(
            "Missing database parameters: "
            + ", ".join(missing)
        )

    key = tuple(sorted(params.items()))

    # ------------------------------------------------------------
    # 4. Reuse an existing connection if it is healthy
    # ------------------------------------------------------------

    if _conn is not None and _key == key:
        try:
            cur = _conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchall()
            return

        except Exception:
            try:
                _conn.close()
            except Exception:
                pass

            _conn = None
            _key = None

    # ------------------------------------------------------------
    # 5. Create PostgreSQL connection
    # ------------------------------------------------------------

    try:
        _conn = pg.connect(
            host=params["host"],
            port=int(params.get("port", 5432)),
            database=params["dbname"],
            user=params["user"],
            password=params["password"],
            timeout=15,
            ssl_context=True
        )

        _conn.autocommit = True
        _key = key

    except Exception:
        _conn = None
        _key = None
        raise


def close():
    """Close the active database connection."""

    global _conn, _key

    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass

    _conn = None
    _key = None


# ----------------------------------------------------------------
# QUERY HELPERS
# ----------------------------------------------------------------

def _cursor_run(sql, params):
    if _conn is None:
        raise RuntimeError(
            "Database is not connected. Call init() first."
        )

    cur = _conn.cursor()

    if params is not None:
        cur.execute(sql, params)
    else:
        cur.execute(sql)

    return cur


def q(sql, params=None):
    """Run a SELECT query and return a Pandas DataFrame."""

    cur = _cursor_run(sql, params)

    if cur.description is None:
        return pd.DataFrame()

    cols = [
        d[0].decode() if isinstance(d[0], bytes) else d[0]
        for d in cur.description
    ]

    rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=cols)

    for c in df.columns:

        if len(df) and df[c].dtype == object:

            first = next(
                (v for v in df[c] if v is not None),
                None
            )

            if isinstance(first, Decimal):
                df[c] = pd.to_numeric(
                    df[c].map(
                        lambda v: float(v) if v is not None else None
                    )
                )

            elif (
                isinstance(first, dt.date)
                and not isinstance(first, dt.datetime)
            ):
                df[c] = pd.to_datetime(df[c])

    return df


def run(sql, params=None):
    """Execute a statement that changes data."""

    return _cursor_run(sql, params).rowcount


def scalar(sql, params=None):
    """Return the first value from the first row."""

    row = _cursor_run(sql, params).fetchone()

    return row[0] if row else None


# ----------------------------------------------------------------
# TRANSACTIONS
# ----------------------------------------------------------------

class _Tx:
    """Execute multiple operations as one transaction."""

    def __enter__(self):

        if _conn is None:
            raise RuntimeError(
                "Database is not connected. Call init() first."
            )

        _conn.autocommit = False

        return self

    def __exit__(self, exc_type, exc, tb):

        try:

            if exc_type is None:
                _conn.commit()
            else:
                _conn.rollback()

        finally:
            _conn.autocommit = True

        return False


# ----------------------------------------------------------------
# DATABASE ERROR HELPERS
# ----------------------------------------------------------------

def _err_code(e):
    a = e.args[0] if e.args else None

    return a.get("C") if isinstance(a, dict) else None


def schema_status():
    """
    Returns:
        ok        - database views exist
        missing   - setup SQL files have not been executed
        old_views - views need updating
    """

    try:

        _cursor_run(
            "SELECT period_month FROM v_txn LIMIT 1",
            None
        ).fetchall()

        return "ok"

    except pg.DatabaseError as e:

        code = _err_code(e)

        if code == "42703":
            return "old_views"

        if code == "42P01":
            return "missing"

        raise


# ----------------------------------------------------------------
# CATEGORIES
# ----------------------------------------------------------------

def categories():

    return q("""
        SELECT category_id, name, kind
        FROM categories
        ORDER BY kind, name
    """)


# ----------------------------------------------------------------
# CATEGORY RULES
# ----------------------------------------------------------------

def _escape_like(s):

    return (
        s.replace("\\", "\\\\")
         .replace("%", "\\%")
         .replace("_", "\\_")
    )


def apply_rules(everything=False):
    """
    Categorise transactions using category_rules.

    Lowest priority number wins,
    followed by the longest matching pattern.
    """

    scope = (
        "TRUE" if everything else
        "(t.category_id IS NULL OR t.category_id = "
        "(SELECT category_id FROM categories "
        "WHERE name = 'Uncategorized'))"
    )

    changed = run(f"""
        WITH hit AS (
            SELECT DISTINCT ON (t.txn_id)
                t.txn_id,
                r.category_id,
                r.merchant_name
            FROM transactions t
            JOIN category_rules r
                ON t.narration ILIKE '%' || r.pattern || '%'
            WHERE {scope}
            ORDER BY
                t.txn_id,
                r.priority,
                length(r.pattern) DESC
        )
        UPDATE transactions t
        SET
            category_id = hit.category_id,
            merchant = COALESCE(
                hit.merchant_name,
                t.merchant
            )
        FROM hit
        WHERE hit.txn_id = t.txn_id
    """)

    run("""
        UPDATE transactions
        SET category_id = (
            SELECT category_id
            FROM categories
            WHERE name = 'Uncategorized'
        )
        WHERE category_id IS NULL
    """)

    return changed


def add_rule(pattern, merchant, category, priority=60):

    pattern = pattern.strip()

    if not pattern:
        return 0

    return run("""
        INSERT INTO category_rules
            (pattern, merchant_name, category_id, priority)
        SELECT %s, %s, category_id, %s
        FROM categories
        WHERE name = %s
    """, (
        _escape_like(pattern),
        (merchant or "").strip() or None,
        priority,
        category
    ))


# ----------------------------------------------------------------
# STARTER CATEGORY RULES
# ----------------------------------------------------------------

STARTER_RULES = {
    "Salary": ["SALARY"],

    "Interest": [
        "INT.PD", "INT PD", "INTEREST PAID",
        "CREDIT INTEREST"
    ],

    "Cash Withdrawal": [
        "ATM WDL", "NWD-", "CASH WDL",
        "CASH WITHDRAWAL"
    ],

    "Investments": [
        "ZERODHA", "GROWW", "ICCL",
        "INDIAN CLEARING", "UPSTOX", "KUVERA"
    ],

    "Groceries": [
        "BIGBASKET", "BLINKIT", "ZEPTO", "DMART",
        "JIOMART", "MORE RETAIL", "RELIANCE FRESH",
        "RELIANCE SMART", "STAR BAZAAR", "BIG BAZAAR",
        "BIGBAZAAR", "SPENCER", "KIRANA", "INSTAMART"
    ],

    "Food Delivery": [
        "SWIGGY", "ZOMATO", "EATCLUB", "MAGICPIN"
    ],

    "Dining Out": [
        "MCDONALD", "KFC", "STARBUCKS", "PIZZA HUT",
        "BURGER KING", "SUBWAY", "DOMINOS",
        "CAFE COFFEE DAY", "BARBEQUE NATION",
        "HALDIRAM", "CHAAYOS"
    ],

    "Transport": [
        "UBER", "OLACABS", "RAPIDO", "DMRC",
        "BLUSMART", "NAMMA YATRI", "FASTAG", "NETC"
    ],

    "Fuel": [
        "IOCL", "BPCL", "HPCL", "INDIAN OIL",
        "BHARAT PETROLEUM", "HINDUSTAN PETROLEUM",
        "HP PETROL", "NAYARA"
    ],

    "Utilities": [
        "BESCOM", "TATA POWER", "ADANI ELECTRICITY",
        "MSEDCL", "ELECTRICITY", "WATER BOARD",
        "MAHANAGAR GAS", "INDRAPRASTHA GAS", "BHARATGAS"
    ],

    "Mobile & Internet": [
        "AIRTEL", "RELIANCE JIO", "JIOFIBER",
        "JIO PREPAID", "BSNL", "ACT FIBERNET",
        "HATHWAY", "TATA PLAY", "TATASKY"
    ],

    "Subscriptions": [
        "NETFLIX", "SPOTIFY", "HOTSTAR", "PRIME VIDEO",
        "AMAZON PRIME", "YOUTUBE", "GOOGLE ONE",
        "GOOGLE PLAY", "APPLE.COM", "ICLOUD",
        "SONYLIV", "ZEE5", "LINKEDIN"
    ],

    "Shopping": [
        "AMAZON", "FLIPKART", "MYNTRA", "AJIO",
        "NYKAA", "MEESHO", "DECATHLON", "IKEA",
        "CROMA", "RELIANCE DIGITAL", "WESTSIDE",
        "PANTALOONS", "TATA CLIQ", "SNAPDEAL"
    ],

    "Health": [
        "APOLLO", "PHARMEASY", "NETMEDS", "1MG",
        "MEDPLUS", "PRACTO", "CULT FIT", "CULT.FIT",
        "HOSPITAL", "CLINIC", "PATHLAB",
        "THYROCARE", "DENTAL"
    ],

    "Entertainment": [
        "BOOKMYSHOW", "PVR", "INOX", "STEAM"
    ],

    "Travel": [
        "IRCTC", "MAKEMYTRIP", "GOIBIBO", "REDBUS",
        "IXIGO", "CLEARTRIP", "INDIGO", "AIR INDIA",
        "SPICEJET", "AKASA AIR", "OYO", "AIRBNB"
    ],
}


_PRIORITY = {
    "AMAZON PRIME": 20,
    "SALARY": 20,
    "AMAZON": 80,
    "INT.PD": 10,
    "INT PD": 10,
    "INTEREST PAID": 10,
    "CREDIT INTEREST": 10,
}


def ensure_starter_rules():
    """Add missing starter rules."""

    added = 0

    for cat, patterns in STARTER_RULES.items():

        for p in patterns:

            exists = scalar(
                "SELECT 1 FROM category_rules "
                "WHERE upper(pattern) = upper(%s)",
                (_escape_like(p),)
            )

            if exists:
                continue

            added += run("""
                INSERT INTO category_rules
                    (pattern, merchant_name, category_id, priority)
                SELECT %s, %s, category_id, %s
                FROM categories
                WHERE name = %s
            """, (
                _escape_like(p),
                p.title(),
                _PRIORITY.get(p, 50),
                cat
            ))

    return added


# ----------------------------------------------------------------
# ACCOUNT MANAGEMENT
# ----------------------------------------------------------------

def create_account(
    bank,
    acc_type,
    nickname,
    opening_balance,
    opening_date
):

    return scalar("""
        INSERT INTO accounts
            (bank_name, account_type, nickname,
             opening_balance, opening_date)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING account_id
    """, (
        bank,
        acc_type,
        nickname or None,
        float(opening_balance),
        opening_date
    ))


# ----------------------------------------------------------------
# TRANSACTION IMPORT
# ----------------------------------------------------------------

def insert_transactions(account_id, df):
    """
    Insert cleaned transactions.

    Duplicate account_id + ref_no combinations are skipped.
    """

    before = scalar(
        "SELECT count(*) FROM transactions WHERE account_id = %s",
        (account_id,)
    )

    rows = []

    for r in df.itertuples(index=False):

        bal = (
            None if pd.isna(r.bank_balance)
            else float(r.bank_balance)
        )

        rows.append((
            int(account_id),
            r.txn_date,
            r.narration,
            r.ref_no,
            r.direction,
            float(r.amount),
            bal,
            r.payment_mode,
            r.merchant
        ))

    with _Tx():

        cur = _conn.cursor()

        cur.executemany("""
            INSERT INTO transactions
                (account_id, txn_date, narration, ref_no,
                 direction, amount, bank_balance,
                 payment_mode, merchant)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (account_id, ref_no) DO NOTHING
        """, rows)

    after = scalar(
        "SELECT count(*) FROM transactions WHERE account_id = %s",
        (account_id,)
    )

    return after - before


# ----------------------------------------------------------------
# BALANCE RECONCILIATION
# ----------------------------------------------------------------

def reconcile(account_id=None):
    """
    Rebuild account balances and compare with statement balances.
    Returns account_id, checked and mismatches.
    """

    return q("""
        SELECT
            account_id,

            count(*) FILTER (
                WHERE bank_balance IS NOT NULL
            ) AS checked,

            count(*) FILTER (
                WHERE bank_balance IS NOT NULL
                AND abs(my_balance - bank_balance) > 0.01
            ) AS mismatches

        FROM (
            SELECT
                v.account_id,
                v.bank_balance,

                a.opening_balance +
                sum(v.signed_amount) OVER (
                    PARTITION BY v.account_id
                    ORDER BY v.txn_date, v.txn_id
                ) AS my_balance

            FROM v_txn v
            JOIN accounts a USING (account_id)

        ) x

        WHERE (%s::int IS NULL OR account_id = %s::int)

        GROUP BY account_id
        ORDER BY account_id
    """, (account_id, account_id))


# ----------------------------------------------------------------
# RESET SAMPLE DATA
# ----------------------------------------------------------------

def wipe_data():
    """
    Remove transactions, budgets and accounts.
    Categories and rules remain.
    """

    with _Tx():

        run("DELETE FROM budgets")
        run("DELETE FROM transactions")
        run("DELETE FROM accounts")
