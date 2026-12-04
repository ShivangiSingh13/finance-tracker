"""
Money tracker: a Streamlit front end for the finance database.

    streamlit run app.py

All the numbers come from SQL (the views in sql/04_views.sql plus queries in
this file); Python only draws them. Start with Import if you want to use your
own statements.
"""
import datetime as dt
import os
import re

import altair as alt
import pandas as pd
import streamlit as st

import db
import importer

st.set_page_config(page_title="Money tracker", layout="wide")

PAGES = ["Overview", "Spending", "Recurring & spikes", "Budgets",
         "Transactions", "Review & rules", "Import", "Settings"]
DATA_PAGES = {"Overview", "Spending", "Recurring & spikes", "Budgets", "Transactions"}


def inr(x):
    """Rupees with Indian digit grouping: 1234567 -> Rs 12,34,567."""
    if x is None or pd.isna(x):
        return "-"
    neg = x < 0
    s = str(int(round(abs(x))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if neg else "") + "Rs " + s


def money_col(label):
    return st.column_config.NumberColumn(label, format="%.0f")


def month_x(title=None):
    return alt.X("month:T", timeUnit="yearmonth", title=title)


# ------------------------------------------------------------------ connection

with st.sidebar:
    st.title("Money tracker")
    connected_before = st.session_state.get("connected", False)
    with st.expander("Database connection", expanded=not connected_before):
        host = st.text_input("Host", os.getenv("PGHOST", "localhost"))
        port = st.text_input("Port", os.getenv("PGPORT", "5432"))
        dbname = st.text_input("Database", os.getenv("PGDATABASE", "finance"))
        user = st.text_input("User", os.getenv("PGUSER", "postgres"))
        password = st.text_input("Password", os.getenv("PGPASSWORD", ""), type="password")

try:
    db.init(dict(host=host, port=int(port), dbname=dbname, user=user, password=password))
    st.session_state["connected"] = True
except Exception as e:
    st.session_state["connected"] = False
    st.error("Could not connect to PostgreSQL. Open 'Database connection' in the sidebar, "
             "check the port (5432 or 5433) and type your postgres password, then press Enter.")
    st.code(str(e))
    st.stop()

status = db.schema_status()
if status != "ok":
    if status == "missing":
        st.error("The tables or views are not there yet. In psql, run sql/01_schema.sql, 02_seed.sql, "
                 "03_load.sql (or skip it if you only want your own data) and 04_views.sql.")
    else:
        st.error("The views are from an older version. Run sql/04_views.sql again, then refresh this page.")
    st.stop()

n_txn = db.scalar("SELECT count(*) FROM transactions")

page = st.sidebar.radio("Go to", PAGES, index=PAGES.index("Import") if n_txn == 0 else 0,
                        label_visibility="collapsed")


# ------------------------------------------------------------------ filters

class Filters:
    def __init__(self, start, end, accts):
        self.start, self.end, self.accts = start, end, accts
        self.where = "txn_date BETWEEN %s AND %s AND account_id = ANY(%s)"
        self.p = (start, end, accts)


def sidebar_filters():
    b = db.q("SELECT min(txn_date) AS lo, max(txn_date) AS hi FROM transactions").iloc[0]
    lo, hi = b["lo"].date(), b["hi"].date()
    st.sidebar.divider()
    rng = st.sidebar.date_input("Date range", value=(lo, hi), min_value=lo, max_value=hi)
    if not isinstance(rng, (tuple, list)) or len(rng) != 2:
        st.info("Pick an end date in the sidebar.")
        st.stop()
    accts = db.q("SELECT account_id, bank_name, coalesce(nickname, '') AS nickname FROM accounts ORDER BY account_id")
    labels = {int(r.account_id): (f"{r.bank_name} - {r.nickname}" if r.nickname else r.bank_name)
              for r in accts.itertuples()}
    chosen = st.sidebar.multiselect("Accounts", options=list(labels), default=list(labels),
                                    format_func=labels.get)
    if not chosen:
        st.warning("Select at least one account in the sidebar.")
        st.stop()
    return Filters(rng[0], rng[1], [int(a) for a in chosen])


# ------------------------------------------------------------------ pages

def page_overview(f):
    st.header("Overview")

    monthly = db.q(f"""
        SELECT period_month AS month,
               coalesce(sum(amount) FILTER (WHERE kind = 'income' AND direction = 'credit'), 0) AS income,
               coalesce(sum(-signed_amount) FILTER (WHERE kind = 'expense'), 0)                 AS spend,
               coalesce(sum(amount) FILTER (WHERE kind = 'investment' AND direction = 'debit'), 0) AS invested
        FROM v_txn WHERE {f.where}
        GROUP BY 1 ORDER BY 1""", f.p)
    if monthly.empty:
        st.info("Nothing in this date range.")
        return

    income, spend, invested = monthly.income.sum(), monthly.spend.sum(), monthly.invested.sum()
    c = st.columns(4)
    c[0].metric("Income", inr(income))
    c[1].metric("Spending", inr(spend))
    c[2].metric("Invested (SIPs etc.)", inr(invested))
    c[3].metric("Saved", f"{100 * (income - spend) / income:.0f}%" if income > 0 else "-",
                help="(income - spending) / income. Money put into investments counts as saved.")

    unc = db.q(f"""SELECT count(*) AS n,
                          coalesce(sum(amount) FILTER (WHERE direction = 'credit'), 0) AS credits
                   FROM v_txn WHERE category = 'Uncategorized' AND {f.where}""", f.p).iloc[0]
    if unc.n > 0:
        extra = (f" Includes {inr(unc.credits)} of money received that is counted against spending until "
                 f"you categorise it." if unc.credits > 0 else "")
        st.warning(f"{int(unc.n)} transactions are uncategorised.{extra} Fix them on the Review & rules page.")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Income vs spending by month")
        base = alt.Chart(monthly).encode(x=month_x())
        bars = base.mark_bar(opacity=0.8).encode(
            y=alt.Y("spend:Q", title="Rs"),
            tooltip=[alt.Tooltip("month:T", timeUnit="yearmonth", title="Month"),
                     alt.Tooltip("spend:Q", format=",.0f", title="Spending"),
                     alt.Tooltip("income:Q", format=",.0f", title="Income")])
        line = base.mark_line(point=True, color="#2e7d32").encode(y="income:Q")
        st.altair_chart(bars + line, width="stretch")
        st.caption("Bars are spending, the green line is income.")
    with right:
        st.subheader("Where it went")
        cat = db.q(f"""SELECT category, sum(net_spend) AS spend FROM v_spend WHERE {f.where}
                       GROUP BY 1 HAVING sum(net_spend) > 0 ORDER BY 2 DESC""", f.p)
        if len(cat) > 8:
            other = cat.iloc[8:].spend.sum()
            cat = pd.concat([cat.iloc[:8], pd.DataFrame([{"category": "Other", "spend": other}])])
        cat["share"] = cat.spend / cat.spend.sum()
        donut = alt.Chart(cat).mark_arc(innerRadius=55).encode(
            theta="spend:Q", color=alt.Color("category:N", sort=list(cat.category), title=None),
            tooltip=["category:N", alt.Tooltip("spend:Q", format=",.0f"),
                     alt.Tooltip("share:Q", format=".0%")])
        st.altair_chart(donut, width="stretch")

    st.subheader("Month by month")
    t = monthly.copy()
    t["change_pct"] = t.spend.pct_change() * 100
    t["left_over"] = t.income - t.spend - t.invested
    t["month"] = t.month.dt.strftime("%b %Y")
    st.dataframe(t, hide_index=True, width="stretch", column_config={
        "month": "Month", "income": money_col("Income"), "spend": money_col("Spending"),
        "invested": money_col("Invested"), "left_over": money_col("Left in bank"),
        "change_pct": st.column_config.NumberColumn("Spending vs last month", format="%.1f%%")})

    bal = db.q("""
        WITH eom AS (
            SELECT DISTINCT ON (account_id, date_trunc('month', txn_date))
                   account_id, date_trunc('month', txn_date)::date AS month, bank_balance
            FROM transactions
            WHERE bank_balance IS NOT NULL AND txn_date BETWEEN %s AND %s AND account_id = ANY(%s)
            ORDER BY account_id, date_trunc('month', txn_date), txn_date DESC, txn_id DESC)
        SELECT month, sum(bank_balance) AS balance FROM eom GROUP BY 1 ORDER BY 1""", f.p)
    if len(bal) > 1:
        st.subheader("Balance at the end of each month")
        st.altair_chart(alt.Chart(bal).mark_area(opacity=0.5, line=True).encode(
            x=month_x(), y=alt.Y("balance:Q", title="Rs"),
            tooltip=[alt.Tooltip("month:T", timeUnit="yearmonth"), alt.Tooltip("balance:Q", format=",.0f")]),
            width="stretch")
        st.caption("Last balance printed on the statement each month, accounts added together. "
                   "Early-arriving salary can make a month end look higher than it 'should'.")


def page_spending(f):
    st.header("Spending")

    by_cat = db.q(f"""SELECT date_trunc('month', txn_date)::date AS month, category, sum(net_spend) AS spend
                      FROM v_spend WHERE {f.where} GROUP BY 1, 2 HAVING sum(net_spend) > 0 ORDER BY 1""", f.p)
    if by_cat.empty:
        st.info("No spending in this date range.")
        return
    st.subheader("Categories by month")
    st.altair_chart(alt.Chart(by_cat).mark_bar().encode(
        x=month_x(), y=alt.Y("spend:Q", title="Rs"), color=alt.Color("category:N", title=None),
        tooltip=[alt.Tooltip("month:T", timeUnit="yearmonth"), "category:N",
                 alt.Tooltip("spend:Q", format=",.0f")]), width="stretch")

    st.subheader("Look at one category")
    cats = list(by_cat.groupby("category").spend.sum().sort_values(ascending=False).index)
    pick = st.selectbox("Category", cats)
    one = by_cat[by_cat.category == pick]
    a, b = st.columns([2, 3])
    with a:
        st.altair_chart(alt.Chart(one).mark_bar().encode(
            x=month_x(), y=alt.Y("spend:Q", title="Rs"),
            tooltip=[alt.Tooltip("month:T", timeUnit="yearmonth"), alt.Tooltip("spend:Q", format=",.0f")]),
            width="stretch")
        st.metric("Average per month", inr(one.spend.mean()))
    with b:
        top = db.q(f"""SELECT merchant, count(*) AS txns, sum(net_spend) AS total, avg(net_spend) AS avg_per_txn
                       FROM v_spend WHERE category = %s AND {f.where}
                       GROUP BY 1 ORDER BY 3 DESC LIMIT 10""", (pick,) + f.p)
        st.dataframe(top, hide_index=True, width="stretch", column_config={
            "merchant": "Merchant", "txns": "Payments", "total": money_col("Total"),
            "avg_per_txn": money_col("Average")})

    st.subheader("Top merchants")
    incl_cash = st.checkbox("Include cash withdrawals", value=False)
    tm = db.q(f"""SELECT merchant, category, count(*) AS txns, sum(net_spend) AS total
                  FROM v_spend WHERE {f.where} AND (%s OR category <> 'Cash Withdrawal')
                  GROUP BY 1, 2 HAVING sum(net_spend) > 0 ORDER BY 4 DESC LIMIT 15""", f.p + (incl_cash,))
    tm["cumulative_pct"] = 100 * tm.total.cumsum() / tm.total.sum()
    st.dataframe(tm, hide_index=True, width="stretch", column_config={
        "merchant": "Merchant", "category": "Category", "txns": "Payments", "total": money_col("Total"),
        "cumulative_pct": st.column_config.NumberColumn("Cumulative % of this list", format="%.0f%%")})

    l, r = st.columns(2)
    with l:
        st.subheader("Which weekday costs most")
        all_cats = list(db.categories().name)
        skip = st.multiselect("Leave out lumpy categories", all_cats,
                              default=[c for c in ("Rent", "Travel") if c in all_cats])
        daily = db.q(f"""SELECT txn_date, sum(net_spend) AS spent FROM v_spend
                         WHERE {f.where} AND NOT (category = ANY(%s)) GROUP BY 1""", f.p + (skip,))
        cal = pd.DataFrame({"txn_date": pd.date_range(f.start, f.end)})
        daily = cal.merge(daily, on="txn_date", how="left").fillna({"spent": 0})
        daily["weekday"] = daily.txn_date.dt.day_name().str[:3]
        order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        wk = daily.groupby("weekday").spent.mean().reindex(order).reset_index()
        st.altair_chart(alt.Chart(wk).mark_bar().encode(
            x=alt.X("weekday:N", sort=order, title=None), y=alt.Y("spent:Q", title="Average Rs per day"),
            tooltip=["weekday:N", alt.Tooltip("spent:Q", format=",.0f")]), width="stretch")
        st.caption("Averaged over every calendar day, including days with no spending.")
    with r:
        st.subheader("How you pay")
        pm = db.q(f"""SELECT coalesce(payment_mode, 'Other') AS mode, count(*) AS txns, sum(amount) AS total
                      FROM v_txn WHERE direction = 'debit' AND kind <> 'transfer' AND {f.where}
                      GROUP BY 1 ORDER BY 3 DESC""", f.p)
        pm["pct"] = 100 * pm.total / pm.total.sum()
        st.altair_chart(alt.Chart(pm).mark_bar().encode(
            y=alt.Y("mode:N", sort="-x", title=None), x=alt.X("total:Q", title="Rs"),
            tooltip=["mode:N", alt.Tooltip("total:Q", format=",.0f"), alt.Tooltip("pct:Q", format=".1f")]),
            width="stretch")


FREQ = {"Monthly (26-35 days apart)": (26, 35), "Every ~3 months (80-100)": (80, 100),
        "Yearly (350-380)": (350, 380)}


def page_recurring(f):
    st.header("Recurring payments and unusual transactions")

    st.subheader("Recurring payments")
    st.caption("Payees you pay on a regular rhythm: several payments, similar gaps between them.")
    c = st.columns(3)
    freq = c[0].selectbox("How often", list(FREQ))
    min_n = c[1].number_input("At least this many payments", 3, 12, 4)
    max_sd = c[2].number_input("Gap can wobble by up to (days)", 1, 20, 6)
    lo, hi = FREQ[freq]
    rec = db.q(f"""
        WITH gaps AS (
            SELECT merchant, category, txn_date, amount,
                   txn_date - lag(txn_date) OVER (PARTITION BY merchant ORDER BY txn_date) AS gap_days
            FROM v_txn
            WHERE direction = 'debit' AND merchant IS NOT NULL AND kind <> 'transfer' AND {f.where})
        SELECT merchant, category, count(*) AS payments,
               round(avg(gap_days), 1) AS avg_gap_days,
               round(stddev_samp(gap_days), 1) AS gap_sd,
               round(avg(amount), 0) AS avg_amount,
               round(100 * stddev_samp(amount) / nullif(avg(amount), 0), 1) AS amount_variation_pct,
               min(txn_date) AS first_seen, max(txn_date) AS last_seen
        FROM gaps GROUP BY merchant, category
        HAVING count(*) >= %s AND avg(gap_days) BETWEEN %s AND %s AND stddev_samp(gap_days) <= %s
        ORDER BY avg(amount) DESC""", f.p + (int(min_n), lo, hi, float(max_sd)))
    if rec.empty:
        st.info("Nothing found with these settings.")
    else:
        if freq.startswith("Monthly"):
            avg_income = db.scalar(f"""SELECT avg(income) FROM (
                SELECT period_month, sum(amount) AS income FROM v_txn
                WHERE kind = 'income' AND direction = 'credit' AND {f.where} GROUP BY 1) x""", f.p)
            total = rec.avg_amount.sum()
            m = st.columns(3)
            m[0].metric("Payees found", len(rec))
            m[1].metric("Together, per month", inr(total))
            if avg_income:
                m[2].metric("Share of average monthly income", f"{100 * total / float(avg_income):.0f}%")
        st.dataframe(rec, hide_index=True, width="stretch", column_config={
            "merchant": "Payee", "category": "Category", "payments": "Payments",
            "avg_gap_days": "Avg gap (days)", "gap_sd": "Gap wobble",
            "avg_amount": money_col("Avg amount"),
            "amount_variation_pct": st.column_config.NumberColumn("Amount varies by", format="%.0f%%"),
            "first_seen": st.column_config.DateColumn("First"), "last_seen": st.column_config.DateColumn("Last")})
        unc = rec[rec.category == "Uncategorized"]
        if len(unc):
            st.info("Some of these are Uncategorized: " + ", ".join(unc.merchant) +
                    ". A regular payee with no category is usually worth a rule.")

    st.subheader("Unusual transactions")
    tab1, tab2 = st.tabs(["Far above the category average", "Many times the category median"])
    with tab1:
        st.caption("Flags payments more than N standard deviations above the average for their category. "
                   "One huge purchase inflates the standard deviation, so it can hide smaller oddities; "
                   "the next tab does not have that problem.")
        c = st.columns(2)
        z = c[0].slider("Standard deviations above average", 1.5, 4.0, 2.5, 0.1)
        min_cat = c[1].number_input("Only categories with at least this many payments", 4, 50, 8)
        spikes = db.q(f"""
            WITH base AS (SELECT * FROM v_txn
                          WHERE {f.where} AND direction = 'debit' AND kind = 'expense'
                                AND category <> 'Uncategorized'),
            stats AS (SELECT category, avg(amount) AS mu, stddev_samp(amount) AS sd
                      FROM base GROUP BY category HAVING count(*) >= %s)
            SELECT b.txn_date, b.merchant, b.category, b.amount,
                   round(s.mu, 0) AS category_avg,
                   round((b.amount - s.mu) / s.sd, 1) AS z_score
            FROM base b JOIN stats s USING (category)
            WHERE s.sd > 0 AND (b.amount - s.mu) / s.sd > %s
            ORDER BY z_score DESC""", f.p + (int(min_cat), float(z)))
        if spikes.empty:
            st.info("Nothing above that threshold.")
        else:
            st.dataframe(spikes, hide_index=True, width="stretch", column_config={
                "txn_date": st.column_config.DateColumn("Date"), "merchant": "Merchant",
                "category": "Category", "amount": money_col("Amount"),
                "category_avg": money_col("Category average"), "z_score": "Std devs above"})
    with tab2:
        st.caption("Flags payments that are many times the typical (median) payment in their category.")
        c = st.columns(2)
        mult = c[0].slider("Times the median", 2.0, 15.0, 5.0, 0.5)
        floor = c[1].number_input("Ignore anything under Rs", 0, 100000, 2000, step=500)
        med = db.q(f"""
            WITH base AS (SELECT * FROM v_txn
                          WHERE {f.where} AND direction = 'debit' AND kind = 'expense'
                                AND category <> 'Uncategorized'),
            med AS (SELECT category, percentile_cont(0.5) WITHIN GROUP (ORDER BY amount) AS median_amt
                    FROM base GROUP BY category)
            SELECT b.txn_date, b.merchant, b.category, b.amount,
                   round(m.median_amt::numeric, 0) AS category_median,
                   round((b.amount / m.median_amt)::numeric, 1) AS times_median
            FROM base b JOIN med m USING (category)
            WHERE b.amount >= %s * m.median_amt AND b.amount >= %s
            ORDER BY times_median DESC""", f.p + (float(mult), float(floor)))
        if med.empty:
            st.info("Nothing above that threshold.")
        else:
            st.dataframe(med, hide_index=True, width="stretch", column_config={
                "txn_date": st.column_config.DateColumn("Date"), "merchant": "Merchant",
                "category": "Category", "amount": money_col("Amount"),
                "category_median": money_col("Category median"), "times_median": "Times the median"})


def page_budgets(f):
    st.header("Budgets")
    months = db.q(f"""SELECT DISTINCT date_trunc('month', txn_date)::date AS month FROM transactions
                      WHERE {f.where} ORDER BY 1 DESC""", f.p).month.dt.date.tolist()
    if not months:
        st.info("No months in this range.")
        return
    month = st.selectbox("Month", months, format_func=lambda d: d.strftime("%B %Y"))
    nxt = (month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)

    df = db.q("""
        WITH actual AS (SELECT category_id, sum(net_spend) AS spent FROM v_spend
                        WHERE txn_date >= %s AND txn_date < %s AND account_id = ANY(%s) GROUP BY 1)
        SELECT c.name AS category, b.amount AS budget, coalesce(a.spent, 0) AS spent
        FROM budgets b JOIN categories c USING (category_id)
        LEFT JOIN actual a USING (category_id)
        WHERE b.month = %s""", (month, nxt, f.accts, month))
    if df.empty:
        st.info("No budgets set for this month yet. Set them in the section below.")
    else:
        df["over_by"] = df.spent - df.budget
        df["pct_used"] = 100 * df.spent / df.budget
        c = st.columns(3)
        c[0].metric("Budgeted", inr(df.budget.sum()))
        c[1].metric("Spent in those categories", inr(df.spent.sum()))
        c[2].metric("Categories over budget", int((df.over_by > 0).sum()))
        bars = alt.Chart(df).mark_bar().encode(
            y=alt.Y("category:N", sort="-x", title=None),
            x=alt.X("pct_used:Q", title="% of budget used"),
            color=alt.condition(alt.datum.pct_used > 100, alt.value("#d9534f"), alt.value("#4c78a8")),
            tooltip=["category:N", alt.Tooltip("budget:Q", format=",.0f"), alt.Tooltip("spent:Q", format=",.0f"),
                     alt.Tooltip("pct_used:Q", format=".0f")])
        rule = alt.Chart(pd.DataFrame({"x": [100]})).mark_rule(strokeDash=[4, 4]).encode(x="x:Q")
        st.altair_chart(bars + rule, width="stretch")
        st.dataframe(df.sort_values("over_by", ascending=False), hide_index=True, width="stretch",
                     column_config={"category": "Category", "budget": money_col("Budget"),
                                    "spent": money_col("Spent"), "over_by": money_col("Over (+) / under (-)"),
                                    "pct_used": st.column_config.NumberColumn("% used", format="%.0f%%")})

    with st.expander("Set or change budgets"):
        cur = db.q("""
            SELECT c.name AS category, coalesce(b.amount, 0) AS monthly_budget
            FROM categories c
            LEFT JOIN (SELECT DISTINCT ON (category_id) category_id, amount FROM budgets
                       ORDER BY category_id, month DESC) b USING (category_id)
            WHERE c.kind = 'expense' AND c.name <> 'Uncategorized' ORDER BY c.name""")
        edited = st.data_editor(cur, hide_index=True, width="stretch", disabled=["category"],
                                column_config={"category": "Category",
                                               "monthly_budget": st.column_config.NumberColumn(
                                                   "Monthly budget (Rs)", min_value=0, step=500)})
        first = db.scalar("SELECT date_trunc('month', min(txn_date))::date FROM transactions")
        last = db.scalar("SELECT date_trunc('month', max(txn_date))::date FROM transactions")
        c = st.columns(2)
        from_m = c[0].date_input("Apply from month", first)
        to_m = c[1].date_input("to month", last)
        st.caption("A blank or 0 budget removes that category's budget for those months.")
        if st.button("Save budgets"):
            span = pd.date_range(from_m.replace(day=1), to_m.replace(day=1), freq="MS")
            ids = dict(db.q("SELECT name, category_id FROM categories").itertuples(index=False))
            for r in edited.itertuples():
                cid = int(ids[r.category])
                for m in span:
                    if r.monthly_budget and r.monthly_budget > 0:
                        db.run("""INSERT INTO budgets (category_id, month, amount) VALUES (%s, %s, %s)
                                  ON CONFLICT (category_id, month) DO UPDATE SET amount = EXCLUDED.amount""",
                               (cid, m.date(), float(r.monthly_budget)))
                    else:
                        db.run("DELETE FROM budgets WHERE category_id = %s AND month = %s", (cid, m.date()))
            st.success(f"Saved budgets for {len(span)} months.")
            st.rerun()


def page_transactions(f):
    st.header("Transactions")
    cats = list(db.categories().name)
    c = st.columns([3, 3, 2, 2])
    text = c[0].text_input("Search narration or merchant")
    pick = c[1].multiselect("Category", cats)
    direction = c[2].radio("Direction", ["All", "Debit", "Credit"], horizontal=True)
    amin = c[3].number_input("Minimum amount", 0, value=0, step=100)

    conds, params = [f.where], list(f.p)
    if text:
        conds.append("(narration ILIKE %s OR merchant ILIKE %s)")
        params += [f"%{text}%", f"%{text}%"]
    if pick:
        conds.append("category = ANY(%s)")
        params.append(pick)
    if direction != "All":
        conds.append("direction = %s")
        params.append(direction.lower())
    if amin:
        conds.append("amount >= %s")
        params.append(float(amin))
    where = " AND ".join(conds)

    total = db.scalar(f"SELECT count(*) FROM v_txn WHERE {where}", params)
    df = db.q(f"""SELECT txn_id, txn_date, narration, merchant, category, payment_mode, direction, amount
                  FROM v_txn WHERE {where} ORDER BY txn_date DESC, txn_id DESC LIMIT 2000""", params)
    st.caption(f"{total:,} matching transactions" + (" (showing the latest 2,000)" if total > 2000 else ""))
    st.dataframe(df, hide_index=True, width="stretch", column_config={
        "txn_id": "ID", "txn_date": st.column_config.DateColumn("Date"), "narration": "Narration",
        "merchant": "Merchant", "category": "Category", "payment_mode": "Mode", "direction": "Dr/Cr",
        "amount": st.column_config.NumberColumn("Amount", format="%.2f")})
    st.download_button("Download these rows as CSV", df.to_csv(index=False).encode(),
                       "transactions.csv", "text/csv")

    with st.expander("Change the category of everything shown above"):
        new = st.selectbox("Move them to", cats, key="bulk_cat")
        sure = st.checkbox(f"Yes, move these {len(df):,} transactions to '{new}'")
        if st.button("Apply", disabled=not sure or df.empty):
            n = db.run("""UPDATE transactions SET category_id = (SELECT category_id FROM categories WHERE name = %s)
                          WHERE txn_id = ANY(%s)""", (new, [int(i) for i in df.txn_id]))
            st.success(f"Moved {n} transactions.")
            st.rerun()


def page_review():
    st.header("Review and rules")
    cats = db.categories()
    names = [n for n in cats.name if n != "Uncategorized"]

    st.subheader("Payees nothing recognised")
    st.caption("Pick a category for a payee and every payment matching its name is categorised, now and on future "
               "imports. Moving money between your own accounts? Choose Transfer so it does not count as spending.")
    unc = db.q("""SELECT coalesce(merchant, left(narration, 30)) AS payee, count(*) AS txns,
                         coalesce(sum(amount) FILTER (WHERE direction = 'debit'), 0)  AS paid,
                         coalesce(sum(amount) FILTER (WHERE direction = 'credit'), 0) AS received
                  FROM v_txn WHERE category = 'Uncategorized'
                  GROUP BY 1 ORDER BY sum(amount) DESC LIMIT 60""")
    if unc.empty:
        st.success("Nothing uncategorised.")
    else:
        unc["category"] = None
        unc["match_text"] = unc.payee
        edited = st.data_editor(
            unc, hide_index=True, width="stretch", key="review_editor",
            disabled=["payee", "txns", "paid", "received"],
            column_config={
                "payee": "Payee", "txns": "Payments", "paid": money_col("Paid"), "received": money_col("Received"),
                "category": st.column_config.SelectboxColumn("Category", options=names),
                "match_text": st.column_config.TextColumn(
                    "Match text", help="Narrations containing this text get the category. Shorten it to catch variations.")})
        todo = edited[edited.category.notna()]
        if st.button(f"Create {len(todo)} rule(s) and apply", disabled=todo.empty):
            before = db.scalar("""SELECT count(*) FROM transactions WHERE category_id =
                                  (SELECT category_id FROM categories WHERE name = 'Uncategorized')""")
            for r in todo.itertuples():
                db.add_rule(r.match_text or r.payee, r.payee, r.category)
            db.apply_rules()
            after = db.scalar("""SELECT count(*) FROM transactions WHERE category_id =
                                 (SELECT category_id FROM categories WHERE name = 'Uncategorized')""")
            st.success(f"Categorised {before - after} transactions.")
            st.rerun()

    st.subheader("All rules")
    rules = db.q("""SELECT r.rule_id, r.pattern, r.merchant_name, c.name AS category, r.priority
                    FROM category_rules r JOIN categories c USING (category_id)
                    ORDER BY c.name, r.pattern""")
    rules["delete"] = False
    ed = st.data_editor(rules, hide_index=True, width="stretch", key="rules_editor",
                        disabled=["rule_id", "pattern", "merchant_name", "category", "priority"],
                        column_config={"rule_id": None, "pattern": "Text to match", "merchant_name": "Shown as",
                                       "category": "Category", "priority": "Priority"})
    gone = ed[ed["delete"]]
    if st.button(f"Delete {len(gone)} selected rule(s)", disabled=gone.empty):
        db.run("DELETE FROM category_rules WHERE rule_id = ANY(%s)", ([int(i) for i in gone.rule_id],))
        st.rerun()

    with st.form("add_rule", clear_on_submit=True):
        st.write("Add a rule")
        c = st.columns([3, 3, 3, 1])
        p = c[0].text_input("Narration contains")
        mn = c[1].text_input("Show as (optional)")
        cat = c[2].selectbox("Category", names)
        prio = c[3].number_input("Priority", 1, 100, 60,
                                 help="Lower wins when several rules match. Starter rules use 50.")
        if st.form_submit_button("Add") and p.strip():
            db.add_rule(p, mn, cat, int(prio))
            st.rerun()

    c = st.columns(2)
    if c[0].button("Apply rules to uncategorised transactions"):
        st.success(f"Updated {db.apply_rules()} transactions.")
    if c[1].button("Re-run rules on everything (overwrites manual changes)"):
        st.success(f"Updated {db.apply_rules(everything=True)} transactions.")


def page_import():
    st.header("Import a bank statement")
    st.write("Download a statement as CSV or Excel from your bank's net banking and upload it here. "
             "The file stays on your computer. It is read by this app and written to your local PostgreSQL, "
             "nothing is sent anywhere. Uploading a second statement for the same account is fine: lines already "
             "in the database are skipped.")
    sample = db.scalar("SELECT count(*) FROM accounts WHERE nickname IN ('main salary account', 'backup / emergency')")
    if sample:
        st.warning("This database still has the sample data (made-up HDFC and SBI accounts). If you want the "
                   "dashboard to show only your own money, go to Settings and use 'Start fresh' before importing.")
    up = st.file_uploader("Statement file", type=["csv", "xlsx", "xlsm", "txt"])
    if up is None:
        st.info("Tip: most banks let you export 'Account statement' for a date range as CSV, XLS or PDF. "
                "Choose CSV or XLS (if you get .xls, open it in Excel and save as .xlsx). PDF will not work.")
        return
    fid = up.file_id

    try:
        raw = importer.read_raw(up.getvalue(), up.name)
    except Exception as e:
        st.error(str(e))
        return
    if raw.empty:
        st.error("That file looks empty.")
        return

    hdr = int(st.number_input("Which row has the column names?", 1, len(raw), importer.detect_header(raw) + 1,
                              key=f"hdr_{fid}")) - 1
    table = importer.build_table(raw, hdr)
    st.write("What I read from the file:")
    st.dataframe(table.head(8), hide_index=True, width="stretch")
    if table.empty:
        st.error("No rows below that header row.")
        return

    cols = list(table.columns)
    g, layout_guess = importer.guess_mapping(cols)
    none = "(none)"
    opts = [none] + cols

    def pick(label, key, required=False):
        guess = g.get(key)
        idx = opts.index(guess) if guess in opts else 0
        v = st.selectbox(label + (" *" if required else ""), opts, index=idx, key=f"{key}_{fid}")
        return None if v == none else v

    st.subheader("Tell me which column is which")
    layouts = {"Separate Withdrawal and Deposit columns": "split",
               "One Amount column plus a Dr/Cr column": "drcr",
               "One Amount column, negative = money out": "signed"}
    lay_label = st.radio("How are amounts laid out?", list(layouts),
                         index=list(layouts.values()).index(layout_guess), key=f"lay_{fid}")
    layout = layouts[lay_label]

    c = st.columns(3)
    with c[0]:
        m = {"date": pick("Date column", "date", True), "narr": pick("Description / narration column", "narr", True)}
    with c[1]:
        if layout == "split":
            m["debit"] = pick("Withdrawal / debit column", "debit")
            m["credit"] = pick("Deposit / credit column", "credit")
        else:
            m["amount"] = pick("Amount column", "amount", True)
            if layout == "drcr":
                m["type"] = pick("Dr/Cr column", "type", True)
    with c[2]:
        m["balance"] = pick("Balance column (recommended)", "balance")
        m["ref"] = pick("Reference number column (optional)", "ref")

    missing = [k for k in ("date", "narr", "amount", "type") if k in m and not m[k]]
    if layout == "split" and not (m["debit"] or m["credit"]):
        missing.append("withdrawal/deposit")
    if missing:
        st.warning("Choose the columns marked * above to continue.")
        return

    c = st.columns(3)
    fmt_label = c[0].selectbox("Date format", list(importer.DATE_FORMATS), key=f"fmt_{fid}")
    date_fmt = importer.DATE_FORMATS[fmt_label]
    try:
        auto_nf = importer.looks_newest_first(table, m["date"], date_fmt)
    except Exception:
        auto_nf = False
    newest_first = c[1].checkbox("File is newest-first (reverse it)", value=auto_nf, key=f"nf_{fid}",
                                 help="Balances only reconcile if rows are in the order they happened.")
    flip = c[2].checkbox("Flip the sign (credit card statements)", value=False, key=f"flip_{fid}",
                         disabled=layout != "signed")

    df, info = importer.normalize(table, m, layout, date_fmt, newest_first, flip)
    if df.empty:
        st.error("No usable transactions found. Check the date format and column choices above.")
        return

    st.subheader("Check it looks right")
    k = st.columns(4)
    k[0].metric("Transactions found", info["rows_ok"])
    k[1].metric("Dates", f"{info['date_min']:%d %b %Y} to {info['date_max']:%d %b %Y}")
    k[2].metric("Money out", inr(info["debits"]))
    k[3].metric("Money in", inr(info["credits"]))
    if info["dropped"]:
        st.caption(f"{info['dropped']} lines were skipped (no valid date or amount, e.g. totals and footers).")
    st.dataframe(df.head(12), hide_index=True, width="stretch", column_config={
        "txn_date": st.column_config.DateColumn("Date"), "amount": st.column_config.NumberColumn(format="%.2f")})

    st.subheader("Which account is this?")
    accts = db.q("SELECT account_id, bank_name, coalesce(nickname, '') AS nickname FROM accounts ORDER BY account_id")
    mode = st.radio("Account", ["New account", "Add to an existing account"],
                    index=1 if len(accts) and not accts.empty else 0, horizontal=True,
                    label_visibility="collapsed", key=f"acct_{fid}")
    if mode == "New account":
        c = st.columns(4)
        bank = c[0].text_input("Bank", key=f"bank_{fid}")
        kind = c[1].selectbox("Type", ["savings", "current", "credit_card", "wallet"], key=f"kind_{fid}")
        nick = c[2].text_input("Nickname (optional)", key=f"nick_{fid}")
        ob = c[3].number_input("Balance before the first transaction", value=float(info["opening_guess"] or 0),
                               step=100.0, key=f"ob_{fid}",
                               help="Worked out from the first balance in the file when there is one.")
        target = None
    else:
        labels = {int(r.account_id): (f"{r.bank_name} - {r.nickname}" if r.nickname else r.bank_name)
                  for r in accts.itertuples()}
        target = st.selectbox("Account", list(labels), format_func=labels.get, key=f"exist_{fid}")

    if st.button("Import", type="primary", disabled=(mode == "New account" and not bank.strip())):
        try:
            if mode == "New account":
                target = db.create_account(bank.strip(), kind, nick, ob, info["date_min"])
            added = db.insert_transactions(target, df)
            added_rules = db.ensure_starter_rules()
            db.apply_rules()
        except Exception as e:
            st.error(f"Import failed, nothing was saved for this file: {e}")
            return
        skipped = len(df) - added
        left = db.scalar("""SELECT count(*) FROM transactions WHERE account_id = %s AND category_id =
                            (SELECT category_id FROM categories WHERE name = 'Uncategorized')""", (target,))
        st.success(f"Imported {added} transactions" + (f", skipped {skipped} already in the database" if skipped else "") +
                   f". {left} are still uncategorised, you can sort them out on Review & rules.")
        if added_rules:
            st.caption(f"Added {added_rules} starter categorisation rules for common Indian merchants.")
        rec = db.reconcile(target)
        if not rec.empty and rec.iloc[0].checked > 0:
            r = rec.iloc[0]
            if r.mismatches == 0:
                st.success(f"Balance check passed: all {int(r.checked)} running balances match the statement.")
            else:
                st.warning(f"Balance check: {int(r.mismatches)} of {int(r.checked)} running balances differ from the "
                           "statement. Usually the opening balance is wrong, the file order is reversed, or some "
                           "lines are missing. Settings has the check for every account.")


def page_settings():
    st.header("Settings and checks")
    st.subheader("Does my data agree with the bank?")
    st.caption("Opening balance plus every transaction should equal the balance printed on the statement "
               "after each line.")
    rec = db.reconcile()
    accts = db.q("SELECT account_id, bank_name, coalesce(nickname, '') AS nickname, opening_balance FROM accounts")
    out = accts.merge(rec, on="account_id", how="left")
    st.dataframe(out, hide_index=True, width="stretch", column_config={
        "account_id": "ID", "bank_name": "Bank", "nickname": "Nickname",
        "opening_balance": money_col("Opening balance"), "checked": "Lines checked", "mismatches": "Mismatches"})

    st.subheader("Database")
    counts = db.q("""SELECT (SELECT count(*) FROM transactions) AS transactions,
                            (SELECT count(*) FROM accounts) AS accounts,
                            (SELECT count(*) FROM category_rules) AS rules,
                            (SELECT count(*) FROM budgets) AS budget_rows""")
    st.dataframe(counts, hide_index=True)
    if st.button("Add starter categorisation rules"):
        st.success(f"Added {db.ensure_starter_rules()} rules.")

    st.subheader("Start fresh with my own data")
    st.write("Deletes every transaction, account and budget so you can import your real statements. "
             "Categories and rules stay. This cannot be undone, but you can rebuild the sample data "
             "any time with the setup scripts.")
    ok = st.text_input("Type DELETE to enable the button")
    if st.button("Delete all transactions, accounts and budgets", disabled=ok != "DELETE"):
        db.wipe_data()
        st.success("Done. Go to Import.")
        st.rerun()


# ------------------------------------------------------------------ router

if page in DATA_PAGES:
    if n_txn == 0:
        st.info("No transactions yet. Go to Import and upload a statement.")
        st.stop()
    flt = sidebar_filters()
    {"Overview": page_overview, "Spending": page_spending, "Recurring & spikes": page_recurring,
     "Budgets": page_budgets, "Transactions": page_transactions}[page](flt)
elif page == "Review & rules":
    page_review()
elif page == "Import":
    page_import()
else:
    page_settings()
