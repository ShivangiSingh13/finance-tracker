-- 02_seed.sql
-- Accounts, categories, categorisation rules, budgets.

INSERT INTO accounts (bank_name, account_type, nickname, opening_balance, opening_date) VALUES
    ('HDFC Bank', 'savings', 'main salary account', 90000.00, '2025-12-01'),
    ('SBI',       'savings', 'backup / emergency',   20000.00, '2025-12-01');

INSERT INTO categories (name, kind) VALUES
    ('Salary',            'income'),
    ('Freelance',         'income'),
    ('Interest',          'income'),
    ('Other Income',      'income'),
    ('Rent',              'expense'),
    ('Groceries',         'expense'),
    ('Food Delivery',     'expense'),
    ('Dining Out',        'expense'),
    ('Transport',         'expense'),
    ('Fuel',              'expense'),
    ('Utilities',         'expense'),
    ('Mobile & Internet', 'expense'),
    ('Subscriptions',     'expense'),
    ('Shopping',          'expense'),
    ('Health',            'expense'),
    ('Entertainment',     'expense'),
    ('Travel',            'expense'),
    ('Cash Withdrawal',   'expense'),
    ('Friends & Family',  'expense'),
    ('Uncategorized',     'expense'),
    ('Investments',       'investment'),
    ('Transfer',          'transfer');

-- pattern, clean merchant name, category, priority
INSERT INTO category_rules (pattern, merchant_name, category_id, priority)
SELECT r.pattern, r.merchant, c.category_id, r.prio
FROM (VALUES
    ('SELF TRANSFER',      'Self transfer',       'Transfer',          10),
    ('NORTHWIND',          'Northwind Software',  'Salary',            10),
    ('INCOME TAX',         'Income Tax Dept',     'Other Income',      10),
    ('INT.PD',             'Bank interest',       'Interest',          10),
    ('PRIYA DESIGN',       'Priya Design Studio', 'Freelance',         10),
    ('BRIGHTLEAF',         'Brightleaf Media',    'Freelance',         10),
    ('INDIAN CLEARING',    'Mutual fund SIP',     'Investments',       10),
    ('RAJINDER SINGH',     'Landlord',            'Rent',              10),
    ('AMAZON PRIME',       'Amazon Prime',        'Subscriptions',     20),
    ('NETFLIX',            'Netflix',             'Subscriptions',     50),
    ('SPOTIFY',            'Spotify',             'Subscriptions',     50),
    ('BIGBASKET',          'BigBasket',           'Groceries',         50),
    ('BLINKIT',            'Blinkit',             'Groceries',         50),
    ('ZEPTO',              'Zepto',               'Groceries',         50),
    ('KIRANA',             'Gupta Kirana',        'Groceries',         50),
    ('DMART',              'DMart',               'Groceries',         50),
    ('SWIGGY',             'Swiggy',              'Food Delivery',     50),
    ('ZOMATO',             'Zomato',              'Food Delivery',     50),
    ('BARBEQUE NATION',    'Barbeque Nation',     'Dining Out',        50),
    ('DOMINOS',            'Dominos',             'Dining Out',        50),
    ('CAFE COFFEE DAY',    'Cafe Coffee Day',     'Dining Out',        50),
    ('HALDIRAM',           'Haldiram',            'Dining Out',        50),
    ('UBER',               'Uber',                'Transport',         50),
    ('OLACABS',            'Ola',                 'Transport',         50),
    ('RAPIDO',             'Rapido',              'Transport',         50),
    ('INDIAN OIL',         'Indian Oil',          'Fuel',              50),
    ('HP PETROL',          'HP Petrol Pump',      'Fuel',              50),
    ('ELECTRICITY BOARD',  'Electricity board',   'Utilities',         50),
    ('AIRTEL',             'Airtel',              'Mobile & Internet', 50),
    ('ACT FIBERNET',       'ACT Fibernet',        'Mobile & Internet', 50),
    ('AMAZON',             'Amazon',              'Shopping',          80),
    ('FLIPKART',           'Flipkart',            'Shopping',          50),
    ('MYNTRA',             'Myntra',              'Shopping',          50),
    ('CROMA',              'Croma',               'Shopping',          50),
    ('TANISHQ',            'Tanishq',             'Shopping',          50),
    ('APOLLO',             'Apollo Pharmacy',     'Health',            50),
    ('CULT FIT',           'Cult.fit',            'Health',            50),
    ('DENTAL',             'Dental clinic',       'Health',            50),
    ('BOOKMYSHOW',         'BookMyShow',          'Entertainment',     50),
    ('MAKEMYTRIP',         'MakeMyTrip',          'Travel',            50),
    ('OYO',                'OYO',                 'Travel',            50),
    ('IRCTC',              'IRCTC',               'Travel',            50),
    ('ATM WDL',            'ATM cash',            'Cash Withdrawal',   50),
    ('AMIT SHARMA',        'Amit Sharma',         'Friends & Family',  50),
    ('NEHA VERMA',         'Neha Verma',          'Friends & Family',  50),
    ('ROHAN GILL',         'Rohan Gill',          'Friends & Family',  50)
) AS r(pattern, merchant, cat, prio)
JOIN categories c ON c.name = r.cat;

-- Budgets: one row per expense category per month.
-- Rent goes up in July when the landlord raised it.
INSERT INTO budgets (category_id, month, amount)
SELECT c.category_id,
       m::date,
       CASE WHEN c.name = 'Rent' AND m >= DATE '2026-07-01' THEN 13000 ELSE b.amt END
FROM (VALUES
    ('Rent',              12000),
    ('Groceries',          7000),
    ('Food Delivery',      5000),
    ('Dining Out',         3000),
    ('Transport',          2000),
    ('Fuel',               2000),
    ('Utilities',          2500),
    ('Mobile & Internet',  1500),
    ('Subscriptions',       800),
    ('Shopping',           5000),
    ('Health',             1500),
    ('Entertainment',      1000),
    ('Travel',             3000),
    ('Cash Withdrawal',    4000),
    ('Friends & Family',   2500)
) AS b(cat, amt)
JOIN categories c ON c.name = b.cat
CROSS JOIN generate_series(DATE '2025-12-01', DATE '2026-11-01', INTERVAL '1 month') AS m;
