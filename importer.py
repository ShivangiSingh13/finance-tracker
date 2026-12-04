"""
Reads a bank statement (CSV or Excel) and turns it into rows the transactions
table understands.

Banks all export something slightly different: a few lines of account details
before the header, 'Withdrawal/Deposit' or 'Debit/Credit' or one signed Amount
column, dd/mm/yy or dd-Mon-yyyy dates, newest-first or oldest-first. So nothing
here assumes a layout. read_raw -> detect_header -> build_table gives a table
with the bank's own column names; the app lets the user confirm which column is
which, then normalize does the cleaning.
"""
import csv
import hashlib
import io
import re

import numpy as np
import pandas as pd

DESC_WORDS = ("narration", "description", "particulars", "remarks", "details")
MONEY_WORDS = ("withdrawal", "debit", "deposit", "credit", "amount", "balance")

DATE_FORMATS = {
    "Auto - day first (05/03/2026)": "auto_day",
    "Auto - month first (03/05/2026)": "auto_month",
    "05/03/26": "%d/%m/%y",
    "05/03/2026": "%d/%m/%Y",
    "05-03-2026": "%d-%m-%Y",
    "05-Mar-2026": "%d-%b-%Y",
    "05 Mar 2026": "%d %b %Y",
    "2026-03-05": "%Y-%m-%d",
}


# ---------------------------------------------------------------- reading

def read_raw(data: bytes, filename: str) -> pd.DataFrame:
    """Everything in the file as text, no header assumptions."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        return pd.read_excel(io.BytesIO(data), header=None, dtype=str).fillna("")
    if name.endswith(".xls"):
        raise ValueError("Old .xls files are not supported. Open it in Excel, "
                         "save as .xlsx or .csv, and upload that instead.")
    text = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:5000]
    delim = max(",;\t|", key=sample.count)
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    width = max((len(r) for r in rows), default=0)
    rows = [r + [""] * (width - len(r)) for r in rows]
    return pd.DataFrame(rows, dtype=str)


def detect_header(raw: pd.DataFrame, limit: int = 60) -> int:
    """Index of the row that looks like column names (has a date column and a description or amounts)."""
    for i in range(min(limit, len(raw))):
        cells = [str(c).strip().lower() for c in raw.iloc[i]]
        filled = [c for c in cells if c]
        if len(filled) < 3:
            continue
        has_date = any("date" in c for c in cells)
        has_desc = any(any(w in c for w in DESC_WORDS) for c in cells)
        money = sum(any(w in c for w in MONEY_WORDS) for c in cells)
        if has_date and (has_desc or money >= 2):
            return i
    return 0


def build_table(raw: pd.DataFrame, header_idx: int) -> pd.DataFrame:
    header = [str(c).strip() for c in raw.iloc[header_idx]]
    names, seen = [], {}
    for i, h in enumerate(header):
        h = h or f"column {i + 1}"
        if h in seen:
            seen[h] += 1
            h = f"{h} ({seen[h]})"
        else:
            seen[h] = 1
        names.append(h)
    body = raw.iloc[header_idx + 1:].copy()
    body.columns = names
    keep = body.apply(lambda r: any(str(v).strip() for v in r), axis=1)
    return body[keep].reset_index(drop=True)


def guess(cols, keywords, avoid=()):
    for kw in keywords:
        for c in cols:
            low = c.lower()
            if kw in low and not any(a in low for a in avoid):
                return c
    return None


def guess_mapping(cols):
    m = {
        "date": guess(cols, ["transaction date", "txn date", "tran date", "posting date", "date"], avoid=["value"]),
        "narr": guess(cols, ["narration", "description", "particulars", "remarks", "details"]),
        "debit": guess(cols, ["withdrawal", "debit"], avoid=["dr/cr", "cr/dr"]),
        "credit": guess(cols, ["deposit", "credit"], avoid=["dr/cr", "cr/dr"]),
        "balance": guess(cols, ["closing balance", "balance"]),
        "ref": guess(cols, ["chq", "ref", "utr", "transaction id", "txn id"]),
        "amount": guess(cols, ["amount"], avoid=["balance", "withdrawal", "deposit"]),
        "type": guess(cols, ["dr/cr", "cr/dr", "indicator", "type"]),
    }
    if m["debit"] and m["credit"]:
        layout = "split"
    elif m["amount"] and m["type"]:
        layout = "drcr"
    elif m["amount"]:
        layout = "signed"
    else:
        layout = "split"
    return m, layout


# ---------------------------------------------------------------- cleaning

def to_num(v):
    """'1,23,456.78', '(500.00)', '1,000.00 Dr', 'Rs. 99' -> float, or None if there is no number."""
    s = "" if v is None else str(v).strip()
    if s == "" or s.lower() in ("nan", "none", "-", "--"):
        return None
    s = re.sub(r"(?i)\b(rs|inr)\b\.?|\u20b9", "", s).strip()   # "Rs. 99", "INR 99", rupee sign
    up = s.upper()
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-") or up.endswith(" DR") or up.endswith("DR")
    cleaned = re.sub(r"[^0-9.]", "", s)
    if cleaned in ("", "."):
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return -val if neg else val


def _num(series):
    return pd.to_numeric(series.map(to_num), errors="coerce")


def _parse_dates(series, date_fmt):
    s = series.astype(str).str.strip()
    if date_fmt == "auto_day":
        return pd.to_datetime(s, dayfirst=True, errors="coerce", format="mixed")
    if date_fmt == "auto_month":
        return pd.to_datetime(s, dayfirst=False, errors="coerce", format="mixed")
    return pd.to_datetime(s, format=date_fmt, errors="coerce")


def looks_newest_first(table, date_col, date_fmt="auto_day"):
    d = _parse_dates(table[date_col], date_fmt).dropna()
    return len(d) > 1 and d.iloc[0] > d.iloc[-1]


def infer_mode(narr):
    n = narr.upper()
    if "UPI" in n:
        return "UPI"
    if "NEFT" in n:
        return "NEFT"
    if "IMPS" in n:
        return "IMPS"
    if "RTGS" in n:
        return "RTGS"
    if re.search(r"\bATM\b|NWD|CASH WDL|CASH WITHDRAWAL", n):
        return "ATM"
    if n.startswith("POS") or " POS " in n or "ECOM" in n or "PUR/" in n:
        return "Card"
    if re.search(r"\bACH\b|NACH|\bECS\b|AUTOPAY|\bSI-", n):
        return "Auto-debit"
    if "INT.PD" in n or "INTEREST" in n or n.startswith("INT "):
        return "Interest"
    if "CHQ" in n or "CHEQUE" in n:
        return "Cheque"
    return "Other"


def guess_merchant(narr):
    """Best-effort payee name from a bank narration. Rules overwrite this with a clean name when they match."""
    up = narr.strip().upper()
    m = re.match(r"^UPI-([^-]+)-", up)                               # HDFC style: UPI-NAME-vpa-...
    if not m:
        m = re.search(r"UPI/(?:[A-Z0-9]{2,4}/)?\d{6,}/([^/]+)/", up)  # SBI/Axis style: UPI/DR/123456789012/NAME/...
    if not m:
        m = re.match(r"^POS \S+ (.+)$", up)                          # POS 489376XXXXXX1234 SHOP NAME
    if m:
        name = m.group(1).strip()
    else:
        name = re.sub(r"[0-9X]{4,}", " ", up)
        name = re.sub(r"[^A-Z &.\-]", " ", name)
    name = re.sub(r"\s+", " ", name).strip()[:30]
    return name.title() or "Unknown"


def normalize(table, m, layout, date_fmt="auto_day", newest_first=False, flip_sign=False):
    """
    Turn the bank's table into clean rows. Returns (df, info).
    df columns: txn_date, narration, direction, amount, bank_balance, payment_mode, merchant, ref_no
    Rows with no usable date or amount (footers, opening-balance lines) are dropped and counted.
    """
    n = len(table)

    def col(name):
        return table[name] if name else pd.Series([""] * n, index=table.index)

    dates = _parse_dates(col(m["date"]), date_fmt)

    if layout == "split":
        deb = _num(col(m["debit"])).abs()
        cred = _num(col(m["credit"])).abs()
        has_d, has_c = deb.fillna(0) > 0, cred.fillna(0) > 0
        direction = pd.Series(np.where(has_d & ~has_c, "debit", np.where(has_c & ~has_d, "credit", None)),
                              index=table.index, dtype=object)
        amount = deb.where(has_d, cred)
    elif layout == "drcr":
        amount = _num(col(m["amount"])).abs()
        ind = col(m["type"]).astype(str).str.upper().str.strip()
        is_c = ind.str.match(r"^(C|DEP)")
        is_d = ind.str.match(r"^(D|W)") & ~is_c
        direction = pd.Series(np.where(is_d, "debit", np.where(is_c, "credit", None)),
                              index=table.index, dtype=object)
    else:  # signed amount, negative = money out
        a = _num(col(m["amount"]))
        if flip_sign:
            a = -a
        direction = pd.Series(np.where(a < 0, "debit", np.where(a > 0, "credit", None)),
                              index=table.index, dtype=object)
        amount = a.abs()

    balance = _num(col(m["balance"])) if m.get("balance") else pd.Series(np.nan, index=table.index)
    narr = col(m["narr"]).astype(str).str.replace(r"\s+", " ", regex=True).str.strip()
    ref_raw = col(m.get("ref")).astype(str).str.strip()

    df = pd.DataFrame({
        "txn_date": dates, "narration": narr, "ref_raw": ref_raw,
        "direction": direction, "amount": amount, "bank_balance": balance,
    })
    ok = df["txn_date"].notna() & df["direction"].notna() & df["amount"].notna() & (df["amount"] > 0) \
        & (df["narration"] != "")
    dropped = int((~ok).sum())
    df = df[ok].copy()
    df["txn_date"] = df["txn_date"].dt.date
    if newest_first:
        df = df.iloc[::-1]
    df = df.reset_index(drop=True)

    df["payment_mode"] = df["narration"].map(infer_mode)
    df["merchant"] = df["narration"].map(guess_merchant)

    # No bank gives a reliable unique id on every line, so build one. Identical
    # lines inside a file (two real Rs 20 chai payments on one day) get an
    # occurrence number; the same line in two overlapping downloads gets the
    # same id both times, which is what lets the loader skip it the second time.
    seen, refs = {}, []
    for d, narr_, ref_, dirn, amt, bal in zip(df["txn_date"], df["narration"], df["ref_raw"], df["direction"],
                                              df["amount"], df["bank_balance"]):
        bal_s = "" if pd.isna(bal) else f"{bal:.2f}"
        key = f"{d}|{narr_}|{ref_}|{dirn}|{amt:.2f}|{bal_s}"
        occ = seen.get(key, 0)
        seen[key] = occ + 1
        refs.append(hashlib.md5(f"{key}|{occ}".encode()).hexdigest()[:20])
    df["ref_no"] = refs
    df = df.drop(columns=["ref_raw"])

    opening = None
    with_bal = df[df["bank_balance"].notna()]
    if len(with_bal):
        r = with_bal.iloc[0]
        opening = r.bank_balance + r.amount if r.direction == "debit" else r.bank_balance - r.amount

    info = {
        "rows_in": n,
        "rows_ok": len(df),
        "dropped": dropped,
        "date_min": df["txn_date"].min() if len(df) else None,
        "date_max": df["txn_date"].max() if len(df) else None,
        "debits": float(df.loc[df.direction == "debit", "amount"].sum()),
        "credits": float(df.loc[df.direction == "credit", "amount"].sum()),
        "opening_guess": None if opening is None else round(float(opening), 2),
    }
    return df, info
