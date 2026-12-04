#!/usr/bin/env python3
"""
Builds two fake bank statements (a main savings account and a small backup
account) in roughly the layout Indian banks export:

    Date, Narration, Chq./Ref.No., Value Dt, Withdrawal Amt., Deposit Amt., Closing Balance

Nothing in here is real. The seed is fixed so you get the same files each run.
If you have your own statement, skip this and drop your CSV into statements/
(you will probably have to adjust the column order in sql/03_load.sql).

    python3 generate_statements.py
"""
import calendar
import csv
import datetime as dt
import random
from pathlib import Path

random.seed(2611)

OUT = Path(__file__).parent / "statements"
OUT.mkdir(exist_ok=True)

# Dec 2025 .. Nov 2026
MONTHS = []
_y, _m = 2025, 12
while (_y, _m) <= (2026, 11):
    MONTHS.append((_y, _m))
    _y, _m = (_y + 1, 1) if _m == 12 else (_y, _m + 1)

IFSC = ["HDFC0000124", "ICIC0000047", "SBIN0001234", "UTIB0000302", "YESB0000011", "PUNB0123400"]
_used_refs = set()


def new_ref():
    while True:
        r = "000" + str(random.randint(10**12, 10**13 - 1))
        if r not in _used_refs:
            _used_refs.add(r)
            return r


def utr():
    return str(random.randint(10**11, 10**12 - 1))


def upi(name, vpa, note=""):
    return f"UPI-{name}-{vpa}-{random.choice(IFSC)}-{utr()}-{note}".rstrip("-")


def pos(merchant):
    return f"POS 489376XXXXXX1234 {merchant}"


def amt(lo, hi):
    """Skewed towards the low end, which is how most spending looks."""
    return round(random.triangular(lo, hi, lo + (hi - lo) * 0.3), 2)


def rupees(lo, hi, step=10):
    return float(round(random.triangular(lo, hi, lo + (hi - lo) * 0.3) / step) * step)


class Ledger:
    def __init__(self, opening):
        self.opening = opening
        self.rows = []

    def add(self, d, narration, debit=0.0, credit=0.0):
        self.rows.append((d, len(self.rows), narration, round(debit, 2), round(credit, 2)))

    def write(self, path, dupes=0):
        rows = sorted(self.rows, key=lambda r: (r[0], r[1]))
        bal = self.opening
        out = []
        for d, _, narr, debit, credit in rows:
            bal = round(bal - debit + credit, 2)
            out.append([
                d.strftime("%d/%m/%y"), narr, new_ref(), d.strftime("%d/%m/%y"),
                f"{debit:.2f}" if debit else "",
                f"{credit:.2f}" if credit else "",
                f"{bal:.2f}",
            ])
        # Downloading overlapping date ranges from net banking gives you the
        # same line twice. Put a few in so the loader has something to deal with.
        for idx in sorted(random.sample(range(5, len(out) - 5), dupes), reverse=True):
            out.insert(idx + 1, list(out[idx]))
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Date", "Narration", "Chq./Ref.No.", "Value Dt",
                        "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"])
            w.writerows(out)
        low = min(float(r[6]) for r in out)
        print(f"{path.name}: {len(out)} lines, lowest balance {low:,.2f}, closing {out[-1][6]}")


main = Ledger(90000.00)
sbi = Ledger(20000.00)

ELECTRICITY_BASE = {12: 900, 1: 850, 2: 800, 3: 950, 4: 1500, 5: 2300,
                    6: 3100, 7: 2900, 8: 2700, 9: 2200, 10: 1200, 11: 950}

GROCERY = [  # name, vpa, lo, hi, weight
    ("BIGBASKET", "bigbasket@icici", 350, 1900, 2),
    ("BLINKIT", "blinkit@paytm", 120, 700, 4),
    ("ZEPTO", "zepto@ybl", 150, 750, 3),
    ("GUPTA KIRANA STORE", "paytmqr2810050501@paytm", 60, 520, 4),
]
FRIENDS = [("AMIT SHARMA", "amit.sharma21@okicici"),
           ("NEHA VERMA", "nehaverma@oksbi"),
           ("ROHAN GILL", "rohangill98@ybl")]
OTHERS = [("RAMESH KUMAR", "9876501234@paytm"), ("MOHD ARIF", "arif.mech@ybl")]
VENDORS = ["SHARMA CHAI CORNER", "SAINI FRUIT VENDOR", "BALAJI PHOTOSTAT",
           "JAI MATA STATIONERS", "NEW STAR TAILORS"]
NOTES = ["", "Payment from Phone", "split", "dinner", "chai", "Sent using Paytm"]


def days_in(y, m, n):
    last = calendar.monthrange(y, m)[1]
    return sorted(random.randint(1, last) for _ in range(n))


for i, (y, m) in enumerate(MONTHS):
    last = calendar.monthrange(y, m)[1]
    mon = dt.date(y, m, 1).strftime("%b").upper()

    def D(day, y=y, m=m, last=last):
        return dt.date(y, m, min(day, last))

    # --- salary: 1st of the month, or the Friday before if the 1st is a weekend
    pay = D(1)
    while pay.weekday() >= 5:
        pay -= dt.timedelta(days=1)
    salary = 62000 if (y, m) < (2026, 6) else 68000
    main.add(pay, f"NEFT CR-HDFC0000001-NORTHWIND SOFTWARE PVT LTD-SALARY {mon} {y}", credit=salary)

    # --- fixed-ish monthly stuff
    rent = 12000 if (y, m) < (2026, 7) else 13000
    main.add(D(random.choice([5, 5, 5, 6, 7])), upi("RAJINDER SINGH", "rajindersingh44@oksbi", "RENT"), debit=rent)
    main.add(D(2 + random.randint(0, 1)), upi("SUNITA DEVI", "9815522110@paytm"),
             debit=2500 if (y, m) < (2026, 9) else 3000)
    sip = 5000 if (y, m) < (2026, 8) else 6000
    main.add(D(7), f"ACH D- INDIAN CLEARING CORP-{utr()[:8]}", debit=sip)
    main.add(D(8), "NEFT DR-SBIN0004321-SELF TRANSFER", debit=3000)
    sbi.add(D(8), "NEFT CR-HDFC0000124-SELF TRANSFER", credit=3000)
    main.add(D(random.randint(2, 4)), upi("ACT FIBERNET", "actcorp@icici", "BROADBAND"), debit=799)
    main.add(D(12), f"ACH D- BHARTI AIRTEL LTD-{utr()[:8]}", debit=599)
    main.add(D(14), upi("NETFLIX", "netflix.upi@hdfcbank", "UPIAUTOPAY"), debit=649)
    main.add(D(random.randint(20, 22)), upi("SPOTIFY INDIA", "spotify@icici", "UPIAUTOPAY"), debit=119)
    bill = ELECTRICITY_BASE[m] * random.uniform(0.9, 1.12)
    main.add(D(random.randint(9, 14)), upi("ELECTRICITY BOARD", "billdesk@hdfcbank", "BILL PAYMENT"), debit=round(bill))
    if m in (12, 3, 6, 9):
        main.add(D(2), upi("CULT FIT", "cultfit@ybl", "MEMBERSHIP"), debit=4500)

    # --- groceries
    weights = [g[4] for g in GROCERY]
    for day in days_in(y, m, random.randint(8, 12)):
        name, vpa, lo, hi, _ = random.choices(GROCERY, weights)[0]
        main.add(D(day), upi(name, vpa, "GROCERY" if "KIRANA" not in name else ""), debit=amt(lo, hi))
    main.add(D(random.randint(1, 28)), pos("DMART AVENUE SUPERMARTS"), debit=amt(1200, 3200))

    # --- food. Swiggy orders creep up over the year, on purpose.
    for day in days_in(y, m, 6 + i // 2 + random.randint(0, 4)):
        main.add(D(day), upi("SWIGGY", "swiggy@icici", "ORDER"), debit=amt(160, 620))
    for day in days_in(y, m, random.randint(2, 5)):
        main.add(D(day), upi("ZOMATO", "zomato@hdfcbank", "ORDER"), debit=amt(180, 700))
    for day in days_in(y, m, random.randint(1, 3)):
        kind = random.choice(["bbq", "dominos", "ccd"])
        if kind == "bbq":
            main.add(D(day), pos("BARBEQUE NATION"), debit=amt(900, 2200))
        elif kind == "dominos":
            main.add(D(day), upi("DOMINOS PIZZA", "dominos@hdfcbank"), debit=amt(250, 900))
        else:
            main.add(D(day), upi("CAFE COFFEE DAY", "ccd@ybl"), debit=amt(180, 650))

    # --- getting around
    for day in days_in(y, m, random.randint(4, 9)):
        name, vpa = random.choice([("UBER INDIA", "uber@axisbank"), ("OLACABS", "olacabs@axl"),
                                   ("RAPIDO", "rapido@ybl")])
        main.add(D(day), upi(name, vpa, "TRIP"), debit=amt(70, 420))
    for day in days_in(y, m, random.randint(2, 3)):
        if random.random() < 0.5:
            main.add(D(day), pos("INDIAN OIL FUEL STATION"), debit=rupees(450, 1200))
        else:
            main.add(D(day), upi("HP PETROL PUMP", "hppump@icici"), debit=rupees(450, 1200))

    # --- shopping, health, fun
    for day in days_in(y, m, random.randint(1, 3)):
        main.add(D(day), upi("AMAZON PAY INDIA", "amazonpay@apl", "ORDER"), debit=amt(250, 3200))
    for day in days_in(y, m, random.randint(0, 2)):
        main.add(D(day), upi("FLIPKART", "flipkart@axisbank", "ORDER"), debit=amt(300, 2500))
    if random.random() < 0.5:
        main.add(D(random.randint(1, 28)), upi("MYNTRA DESIGNS", "myntra@icici", "ORDER"), debit=amt(600, 2400))
    for day in days_in(y, m, random.randint(1, 2)):
        main.add(D(day), upi("APOLLO PHARMACY", "apollopharm@ybl"), debit=amt(120, 950))
    if random.random() < 0.7:
        main.add(D(random.randint(1, 28)), upi("BOOKMYSHOW", "bookmyshow@icici", "MOVIE"), debit=amt(380, 1100))

    # --- people and the long tail
    for day in days_in(y, m, random.randint(3, 6)):
        pool = FRIENDS if random.random() < 0.75 else OTHERS
        name, vpa = random.choice(pool)
        note = "service" if name == "MOHD ARIF" else random.choice(NOTES)
        main.add(D(day), upi(name, vpa, note), debit=rupees(150, 2000))
    for day in days_in(y, m, random.randint(2, 4)):
        name, vpa = random.choice(FRIENDS)
        main.add(D(day), upi(name, vpa, random.choice(NOTES)), credit=rupees(100, 1400))
    for day in days_in(y, m, random.randint(3, 6)):
        v = random.choice(VENDORS)
        main.add(D(day), upi(v, f"paytmqr{random.randint(10**9, 10**10 - 1)}@paytm"), debit=rupees(20, 250))
    for day in days_in(y, m, random.randint(1, 3)):
        atm = random.choice(["HDFC BANK ATM-MG ROAD", "SBI ATM-RAILWAY RD", "AXIS BANK ATM-CIVIL LINES"])
        main.add(D(day), f"ATM WDL-{atm}", debit=float(random.choice([1000, 2000, 3000, 5000])))

# --- one-offs
main.add(dt.date(2026, 1, 9), upi("MAKEMYTRIP INDIA", "makemytrip@icici", "FLIGHT"), debit=9800)
main.add(dt.date(2026, 1, 10), upi("OYO HOTELS", "oyo@axisbank", "BOOKING"), debit=7200)
main.add(dt.date(2026, 3, 14), pos("CROMA ELECTRONICS"), debit=54990)
main.add(dt.date(2026, 4, 18), upi("SMILE DENTAL CLINIC", "smiledental@ybl", "TREATMENT"), debit=3500)
main.add(dt.date(2026, 8, 22), upi("MAKEMYTRIP INDIA", "makemytrip@icici", "FLIGHT"), debit=12400)
main.add(dt.date(2026, 9, 5), upi("AMAZON PRIME", "amazonprime@apl", "ANNUAL"), debit=1499)
# Diwali week
main.add(dt.date(2026, 11, 3), pos("TANISHQ JEWELLERY"), debit=18500)
main.add(dt.date(2026, 11, 4), upi("MYNTRA DESIGNS", "myntra@icici", "ORDER"), debit=3800)
main.add(dt.date(2026, 11, 5), upi("HALDIRAM", "haldiram@ybl", "SWEETS"), debit=1640)
main.add(dt.date(2026, 11, 6), upi("AMAZON PAY INDIA", "amazonpay@apl", "ORDER"), debit=4200)
main.add(dt.date(2026, 11, 5), upi("IRCTC", "irctc@sbi", "TICKET"), debit=1250)
main.add(dt.date(2026, 11, 12), upi("IRCTC", "irctc@sbi", "TICKET"), debit=1250)

# --- other money coming in
main.add(dt.date(2026, 2, 18), f"IMPS-{utr()}-PRIYA DESIGN STUDIO-INV014", credit=8500)
main.add(dt.date(2026, 6, 9), "NEFT CR-ICIC0000047-BRIGHTLEAF MEDIA LLP-INV 021", credit=12000)
main.add(dt.date(2026, 9, 22), f"IMPS-{utr()}-PRIYA DESIGN STUDIO-INV019", credit=6000)
main.add(dt.date(2026, 8, 12), "NEFT CR-CPC0000001-INCOME TAX DEPT REFUND AY 2026-27", credit=7340)
main.add(dt.date(2026, 6, 25), upi("MYNTRA DESIGNS", "myntra@icici", "REFUND"), credit=1299)
for end, start in [(dt.date(2025, 12, 31), "01-10-2025"), (dt.date(2026, 3, 31), "01-01-2026"),
                   (dt.date(2026, 6, 30), "01-04-2026"), (dt.date(2026, 9, 30), "01-07-2026")]:
    main.add(end, f"INT.PD:{start} TO {end.strftime('%d-%m-%Y')}", credit=round(random.uniform(380, 520), 2))
    sbi.add(end, f"INT.PD:{start} TO {end.strftime('%d-%m-%Y')}", credit=round(random.uniform(70, 95), 2))

# money moved back from the backup account before the August flights
sbi.add(dt.date(2026, 8, 20), "NEFT DR-HDFC0000124-SELF TRANSFER", debit=10000)
main.add(dt.date(2026, 8, 20), "NEFT CR-SBIN0004321-SELF TRANSFER", credit=10000)
sbi.add(dt.date(2026, 7, 11), "ATM WDL-SBI ATM-RAILWAY RD", debit=5000)

main.write(OUT / "hdfc_savings.csv", dupes=3)
sbi.write(OUT / "sbi_backup.csv", dupes=0)
