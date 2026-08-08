# tele-SA
the separation of SA 
THE PROJECT STARTED DATE :- 16 MAY 2026 

BOOKKEEPING BOT — PROJECT CONTEXT
Read this entire file before touching any code.
Last updated:16 May 2026 | Version: 4.0
WHAT THIS IS
A Telegram-based bookkeeping bot for small Indian shop owners. Built in Python using python-telegram-bot v20+. Runs on Termux (development) and Oracle Cloud AMD free tier (production). No external AI/LLM dependency — pure Python logic only.

FILE STRUCTURE
arc/
├── bot.py          # Telegram interface — all user interaction, conversation flows
├── engine.py       # Business logic — parsing, accounting, reports
├── database.py     # All read/write operations — single source of truth for data
├── rules.json      # Keyword lists for expense/income categorization
├── messages.json   # All bot messages in 3 languages: en, hi, mr
├── config.py       # BOT_TOKEN only — no OWNER_ID (removed in v3)
└── data/
    ├── users.json          # All user accounts, passwords (hashed), language, telegram_id
    └── clients/
        └── username.json   # One file per user — their org, customers, transactions, inventory
HOW THE FILES CONNECT
bot.py
  ↓ calls
database.py  ←→  data/users.json
                 data/clients/username.json
  ↓ also calls
engine.py
  ↓ calls
database.py (for customer lookup, product lookup)
  ↓ reads
rules.json
messages.json
Critical rule: bot.py never reads JSON directly. All data goes through database.py. Never bypass this.

DATA MODEL
users.json
{
  "users": {
    "username": {
      "username": "shopowner",
      "phone": "9999999999",
      "email": "x@x.com",
      "password": "<sha256 hash>",
      "language": "mr",
      "created_at": "ISO datetime",
      "last_login": "ISO datetime",
      "telegram_id": 123456789
    }
  }
}
data/clients/username.json
{
  "organization": {
    "name": "Patil Store",
    "phone": "9999999999",
    "gstin": "",
    "setup_done": true
  },
  "customers": {
    "customer_id": {
      "name": "Rahul",
      "phone": "9000000001",
      "type": "buyer",
      "gstin": "",
      "balance": 500.0,
      "created_at": "ISO datetime"
    }
  },
  "transactions": [
    {
      "id": "TXN0001",
      "date": "2026-05-19",
      "amount": 500.0,
      "type": "income",
      "category": "sales",
      "description": "paracetamol",
      "product": "Paracetamol",
      "quantity": 10,
      "customer_id": "rahul",
      "customer_name": "Rahul",
      "is_udhaar": true,
      "status": "pending",
      "balance_delta": 500.0,
      "pl_impact": 0.0,
      "created_at": "ISO datetime"
    }
  ],
  "inventory": {
    "product_id": {
      "name": "Paracetamol",
      "stock": 90,
      "added_at": "ISO datetime"
    }
  }
}
ACCOUNTING LOGIC — DO NOT CHANGE WITHOUT UNDERSTANDING
Customer types:

buyer = they buy from the shop → transaction is INCOME
seller = shop buys from them → transaction is EXPENSE
Balance field on customer:

Positive = they owe the shop owner (udhaar receivable)
Negative = shop owner owes them (udhaar payable)
Transaction status:

settled = cash transaction, immediate P&L impact
pending = udhaar, P&L impact deferred until settled
Udhaar flow:

Transaction logged → status = pending, balance_delta applied to customer balance
Settle called → status = settled, balance_delta REVERSED from customer balance ⚠️ Known bug history: settle was doubling balance in v2/v3. Fixed in v4 by subtracting delta on settle instead of adding again.
P&L rule: Only settled transactions count toward income/expense totals. Pending udhaar shown separately as receivable/payable.

LANGUAGE SYSTEM
All bot messages live in messages.json with keys en, hi, mr. Language stored per user in users.json.

To get a message: db.msg(username, "key", param=value) NEVER hardcode message strings in bot.py. If adding a new message: add it to ALL THREE languages in messages.json.

⚠️ Critical: msg() parameter is uname not username to avoid conflict with format kwargs. Do not rename it back to username.

FREE-FORM TRANSACTION PARSER (engine.py)
Parses natural language like:

500rs udhar rahul paracetamol 20q
rahul 1000 paracetamol 10q cash
rokhd 300 rahul wheat 5q
Token detection order:

Amount — number + rs/₹ pattern
Quantity — number + q/qty/pcs/nos pattern
Payment type — keyword match (udhaar/udhar/cash/rokhd/nakad etc)
Customer — matched against existing customer list in DB
Product — matched against inventory list in DB
Missing field handling: If any of the 5 fields not found, missing list populated. bot.py asks for missing fields one at a time. Order of asking: amount → customer → product → qty → payment

CONVERSATION STATE NUMBERS — DO NOT REUSE
0         = LANG_SELECT
1,2,3     = AUTH_CHOICE, LOGIN_USER, LOGIN_PASS
4,5,6,7   = SU_USER, SU_PHONE, SU_EMAIL, SU_PASS
8,9,10    = SU_ORG, SU_GST, SU_GSTIN
20-24     = New Customer flow
30,31,32  = Transaction flow
40-43     = Settings flow
50,51,52  = Inventory flow
60        = Settle udhaar
If adding new flows, use state numbers above 70.

AUTH SYSTEM
Telegram ID bound to username after login/signup
get_username_by_telegram_id() called on every protected command
Re-auth triggered on 8th of every month (for future subscription gating)
auth_required decorator handles all auth checks — use it on every new command
OWNER_ID removed in v3 — do not add it back
KNOWN BUGS (as of v4)
Error handling missing — unexpected input mid-conversation can crash silently. Fix planned: global fallback MessageHandler + ConversationHandler timeout.

Rules.json Hinglish gaps — some Marathi/Hindi words not in expense keywords. Fix: expand rules.json vocabulary, not engine logic.

Product not in inventory — if user types a product name not in inventory, parser accepts it as description only (no stock tracking). This is intentional for v4.

WHAT'S PLANNED NEXT (DO NOT BUILD YET)
Error handler registration (global fallback)
Invoice PDF generation
Monthly auto-report on 1st of month
Subscription gating on 8th re-auth
Affiliate referral code at signup
Admin view of all users
RULES FOR ANY AI TOOL WORKING ON THIS PROJECT
Read this file first. Always.
Never bypass database.py to read/write JSON directly.
Never hardcode message strings — use db.msg().
Never reuse conversation state numbers.
Never change the balance_delta logic without reading the accounting section above.
When fixing a bug in one file, check if the same function is called in other files.
After any change, check that all 3 files (bot, engine, database) still agree on function signatures.
Test with: python3 -c "import ast; ast.parse(open('filename.py').read())" before declaring done.
