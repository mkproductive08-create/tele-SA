import json
import os
import hashlib
import sqlite3
import config
import shutil
from datetime import datetime
from contextlib import contextmanager

# ── Paths ─────────────────────────────────────────────────────────────────────

BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
DATA_DIR    = os.path.join(BASE_DIR, "data")
DB_FILE     = os.path.join(DATA_DIR, "bookkeeping.db")
RULES_FILE  = os.path.join(BASE_DIR, "rules.json")

os.makedirs(DATA_DIR, exist_ok=True)

# ── Database Setup & Migration ────────────────────────────────────────────────

@contextmanager
def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def _init_db():
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS user_settings (
                username TEXT PRIMARY KEY,
                nc_phone INTEGER DEFAULT 1,
                nc_gst INTEGER DEFAULT 1,
                nc_udhaar_limit INTEGER DEFAULT 1,
                nc_extra_balance INTEGER DEFAULT 1,
                nb_payment_type INTEGER DEFAULT 1,
                nb_notes INTEGER DEFAULT 1,
                tr_customer INTEGER DEFAULT 1,
                tr_payment_type INTEGER DEFAULT 1,
                tr_category INTEGER DEFAULT 1,
                notif_daily INTEGER DEFAULT 1,
                notif_weekly INTEGER DEFAULT 1,
                notif_monthly INTEGER DEFAULT 1,
                notif_low_stock INTEGER DEFAULT 1,
                notif_udhaar_overdue INTEGER DEFAULT 1,
                notif_credit_limit INTEGER DEFAULT 1,
                FOREIGN KEY (username) REFERENCES users(username)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                phone TEXT,
                email TEXT,
                password TEXT,
                language TEXT,
                city TEXT,
                created_at TEXT,
                last_login TEXT,
                telegram_id INTEGER
            )
        """)
        try:
            c.execute("ALTER TABLE users ADD COLUMN is_suspended INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE users ADD COLUMN is_whitelisted INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE users ADD COLUMN temp_password TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE users ADD COLUMN temp_password_expiry TEXT")
        except sqlite3.OperationalError:
            pass

        c.execute("""
            CREATE TABLE IF NOT EXISTS clients (
                username TEXT PRIMARY KEY,
                name TEXT,
                phone TEXT,
                gstin TEXT,
                category TEXT,
                setup_done INTEGER,
                FOREIGN KEY (username) REFERENCES users(username)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS customers (
                id TEXT,
                username TEXT,
                name TEXT,
                phone TEXT,
                type TEXT,
                gstin TEXT,
                balance REAL,
                udhar_limit REAL,
                extra_balance REAL,
                created_at TEXT,
                PRIMARY KEY (username, id),
                FOREIGN KEY (username) REFERENCES users(username)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id TEXT,
                username TEXT,
                date TEXT,
                amount REAL,
                type TEXT,
                category TEXT,
                description TEXT,
                product TEXT,
                quantity INTEGER,
                customer_id TEXT,
                customer_name TEXT,
                is_udhaar INTEGER,
                status TEXT,
                balance_delta REAL,
                pl_impact REAL,
                created_at TEXT,
                settled_at TEXT,
                PRIMARY KEY (username, id),
                FOREIGN KEY (username) REFERENCES users(username)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                id TEXT,
                username TEXT,
                name TEXT,
                stock INTEGER,
                added_at TEXT,
                PRIMARY KEY (username, id),
                FOREIGN KEY (username) REFERENCES users(username)
            )
        """)
        try:
            c.execute("ALTER TABLE customers ADD COLUMN udhar_limit REAL DEFAULT 0.0")
        except:
            pass
        try:
            c.execute("ALTER TABLE customers ADD COLUMN extra_balance REAL DEFAULT 0.0")
        except:
            pass
        try:
            c.execute("ALTER TABLE clients ADD COLUMN category TEXT DEFAULT ''")
        except:
            pass


def _migrate_json_to_sqlite():
    users_file = os.path.join(DATA_DIR, "users.json")
    clients_dir = os.path.join(DATA_DIR, "clients")

    if not os.path.exists(users_file):
        return

    try:
        with open(users_file, "r") as f:
            users_data = json.load(f).get("users", {})
    except json.JSONDecodeError:
        users_data = {}

    with get_db() as conn:
        c = conn.cursor()

        # Ensure we don't migrate if data already exists in sqlite
        c.execute("SELECT COUNT(*) FROM users")
        if c.fetchone()[0] > 0:
            return

        for uname, u in users_data.items():
            uname = uname.lower()
            c.execute("""
                INSERT INTO users (username, phone, email, password, language, city, created_at, last_login, telegram_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (uname, u.get("phone"), u.get("email"), u.get("password"), u.get("language", "en"),
                  u.get("city", ""), u.get("created_at"), u.get("last_login"), u.get("telegram_id")))

            # Default empty client record
            c.execute("""
                INSERT INTO clients (username, name, phone, gstin, setup_done)
                VALUES (?, ?, ?, ?, ?)
            """, (uname, "", "", "", 0))

            client_file = os.path.join(clients_dir, f"{uname}.json")
            if os.path.exists(client_file):
                try:
                    with open(client_file, "r") as f:
                        c_data = json.load(f)
                except json.JSONDecodeError:
                    continue

                org = c_data.get("organization", {})
                c.execute("""
                    UPDATE clients SET name=?, phone=?, gstin=?, setup_done=?
                    WHERE username=?
                """, (org.get("name", ""), org.get("phone", ""), org.get("gstin", ""), 1 if org.get("setup_done") else 0, uname))

                for cust_id, cust in c_data.get("customers", {}).items():
                    c.execute("""
                        INSERT INTO customers (id, username, name, phone, type, gstin, balance, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (cust_id, uname, cust.get("name"), cust.get("phone"), cust.get("type"), cust.get("gstin", ""), float(cust.get("balance", 0.0)), cust.get("created_at")))

                for txn in c_data.get("transactions", []):
                    def safe_float(val):
                        try:
                            return float(val) if val is not None else 0.0
                        except ValueError:
                            return 0.0

                    float_amount = safe_float(txn.get("amount", 0.0))
                    float_balance_delta = safe_float(txn.get("balance_delta", 0.0))
                    float_pl_impact = safe_float(txn.get("pl_impact", 0.0))

                    c.execute("""
                        INSERT INTO transactions (id, username, date, amount, type, category, description, product, quantity, customer_id, customer_name, is_udhaar, status, balance_delta, pl_impact, created_at, settled_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (txn.get("id"), uname, txn.get("date"), float_amount, txn.get("type"), txn.get("category"), txn.get("description"), txn.get("product"), txn.get("quantity"), txn.get("customer_id"), txn.get("customer_name"), 1 if txn.get("is_udhaar") else 0, txn.get("status"), float_balance_delta, float_pl_impact, txn.get("created_at"), txn.get("settled_at")))

                for pid, p in c_data.get("inventory", {}).items():
                    c.execute("""
                        INSERT INTO inventory (id, username, name, stock, added_at)
                        VALUES (?, ?, ?, ?, ?)
                    """, (pid, uname, p.get("name"), int(p.get("stock", 0)), p.get("added_at")))

    # Backup/delete JSON files after successful migration
    os.remove(users_file)
    if os.path.exists(clients_dir):
        shutil.rmtree(clients_dir)

_init_db()
_migrate_json_to_sqlite()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _hash(password: str) -> str:
    return hashlib.sha256(password.strip().encode()).hexdigest()

def load_messages() -> dict:
    path = os.path.join(BASE_DIR, "messages.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def msg(uname: str, key: str, **kwargs) -> str:
    """Get a message string in the user's language."""
    lang     = get_language(uname)
    messages = load_messages()
    text     = messages.get(lang, messages["en"]).get(key, messages["en"].get(key, key))
    return text.format(**kwargs) if kwargs else text

def get_language(username: str) -> str:
    if not username:
        return "en"
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT language FROM users WHERE username = ?", (username.lower(),))
        row = c.fetchone()
        return row["language"] if row else "en"

def load_rules() -> dict:
    with open(RULES_FILE, "r") as f:
        return json.load(f)


# ── Auth ──────────────────────────────────────────────────────────────────────

def user_exists(username: str) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT 1 FROM users WHERE username = ?", (username.lower(),))
        return c.fetchone() is not None


def generate_username(state: str, city: str) -> str:
    state_prefix = state.replace(" ", "")[:3].upper().ljust(3, 'X')
    city_prefix = city.replace(" ", "")[:3].upper().ljust(3, 'X')
    prefix = state_prefix + city_prefix

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT username FROM users
            WHERE username LIKE ?
            ORDER BY username DESC
            LIMIT 1
        """, (f"{prefix.lower()}%",))
        row = c.fetchone()

        if not row:
            return f"{prefix}AA01"

        last_username = row["username"].upper()
        # Parse the sequence part
        seq_part = last_username[6:]
        if len(seq_part) == 4:
            letters = seq_part[:2]
            try:
                digits = int(seq_part[2:])
            except ValueError:
                return f"{prefix}AA01"

            if digits < 99:
                digits += 1
            else:
                digits = 0
                l2 = ord(letters[1]) + 1
                l1 = ord(letters[0])
                if l2 > ord('Z'):
                    l2 = ord('A')
                    l1 += 1
                if l1 > ord('Z'):
                    l1 = ord('A') # Wrap around if we somehow exceed ZZ
                letters = chr(l1) + chr(l2)

            return f"{prefix}{letters}{digits:02d}"
        else:
            return f"{prefix}AA01"

def signup(username: str, phone: str, email: str, password: str, city: str, language: str = "en") -> bool:

    key = username.lower()
    if user_exists(key):
        return False

    with get_db() as conn:
        c = conn.cursor()
        try:
            c.execute("""
                INSERT INTO users (username, phone, email, password, language, city, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (key, phone, email, _hash(password), language, city, datetime.now().isoformat()))

            c.execute("""
                INSERT INTO clients (username, name, phone, gstin, category, setup_done)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (key, "", "", "", "", 0))
        except sqlite3.IntegrityError:
            return False
    return True

def set_language(username: str, language: str) -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET language = ? WHERE username = ?", (language, username.lower()))

def login(username: str, password: str) -> bool:
    key = username.lower()
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT password, temp_password, temp_password_expiry FROM users WHERE username = ?", (key,))
        row = c.fetchone()

        if not row:
            return False

        is_valid = False
        hashed_pwd = _hash(password)

        if row["password"] == hashed_pwd:
            is_valid = True
        elif row["temp_password"] == hashed_pwd:
            expiry = row["temp_password_expiry"]
            if expiry and datetime.fromisoformat(expiry) > datetime.now():
                is_valid = True

        if not is_valid:
            return False


        c.execute("UPDATE users SET last_login = ? WHERE username = ?", (datetime.now().isoformat(), key))
    return True

def bind_telegram_id(username: str, telegram_id: int) -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET telegram_id = ? WHERE username = ?", (telegram_id, username.lower()))

def get_username_by_telegram_id(telegram_id: int) -> str | None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT username FROM users WHERE telegram_id = ?", (telegram_id,))
        row = c.fetchone()
        return row["username"] if row else None

def logout_user(username: str) -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET telegram_id = NULL WHERE username = ?", (username.lower(),))

def should_reauth(username: str) -> bool:
    if is_whitelisted(username):
        return False
    today = datetime.now()
    if today.day != 8:
        return False

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT last_login FROM users WHERE username = ?", (username.lower(),))
        row = c.fetchone()
        if not row:
            return False

        last = row["last_login"]
        if not last:
            return True

        last_dt = datetime.fromisoformat(last)
        if last_dt.year == today.year and last_dt.month == today.month and last_dt.day >= 8:
            return False

        return True


# ── Organization ──────────────────────────────────────────────────────────────

def get_org(username: str) -> dict:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT name, phone, gstin, category, setup_done FROM clients WHERE username = ?", (username.lower(),))
        row = c.fetchone()
        if row:
            return {
                "name": row["name"],
                "phone": row["phone"],
                "gstin": row["gstin"],
                "category": row["category"] if "category" in row.keys() else "",
                "setup_done": bool(row["setup_done"])
            }
        return {"name": "", "phone": "", "gstin": "", "setup_done": False}

def save_org(username: str, name: str, phone: str, gstin: str, category: str = "") -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            UPDATE clients
            SET name = ?, phone = ?, gstin = ?, category = ?, setup_done = 1
            WHERE username = ?
        """, (name, phone, gstin, category, username.lower()))

def is_setup_done(username: str) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT setup_done FROM clients WHERE username = ?", (username.lower(),))
        row = c.fetchone()
        return bool(row["setup_done"]) if row else False


# ── Customers ─────────────────────────────────────────────────────────────────

def list_customers(username: str) -> list:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, phone, type, gstin, balance FROM customers WHERE username = ?", (username.lower(),))
        return [dict(row) for row in c.fetchall()]

def get_customer(username: str, cid: str) -> dict | None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, phone, type, gstin, balance, extra_balance, created_at FROM customers WHERE username = ? AND id = ?", (username.lower(), cid))
        row = c.fetchone()
        return dict(row) if row else None

import re

def add_customer(username: str, name: str, phone: str, ctype: str, gstin: str = "", balance: float = 0.0, extra_balance: float = 0.0, udhar_limit: float = 0.0) -> str:
    uname = username.lower()
    base = re.sub(r'[^a-z0-9_]', '', name.lower().replace(" ", "_"))
    if not base:
        base = "cust"
    cid = base
    i = 1

    with get_db() as conn:
        c = conn.cursor()
        while True:
            c.execute("SELECT 1 FROM customers WHERE username = ? AND id = ?", (uname, cid))
            if not c.fetchone():
                break
            cid = f"{base}_{i}"
            i += 1

        c.execute("""
            INSERT INTO customers (id, username, name, phone, type, gstin, balance, udhar_limit, extra_balance, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (cid, uname, name, phone, ctype, gstin, balance, udhar_limit, extra_balance, datetime.now().isoformat()))
    return cid

def update_customer_balance(username: str, cid: str, delta: float) -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            UPDATE customers
            SET balance = ROUND(balance + ?, 2)
            WHERE username = ? AND id = ?
        """, (delta, username.lower(), cid))

def update_customer_extra_balance(username: str, cid: str, delta: float) -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            UPDATE customers
            SET extra_balance = ROUND(extra_balance + ?, 2)
            WHERE username = ? AND id = ?
        """, (delta, username.lower(), cid))

def update_customer_details(username: str, cid: str, name: str, phone: str, gstin: str, balance: float, udhar_limit: float, extra_balance: float) -> None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            UPDATE customers
            SET name = ?, phone = ?, gstin = ?, balance = ROUND(?, 2), udhar_limit = ROUND(?, 2), extra_balance = ROUND(?, 2)
            WHERE username = ? AND id = ?
        """, (name, phone, gstin, balance, udhar_limit, extra_balance, username.lower(), cid))

def find_customer_by_name(username: str, name: str) -> dict | None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, phone, type, gstin, balance, extra_balance, created_at FROM customers WHERE username = ? AND LOWER(name) LIKE ?", (username.lower(), f"%{name.lower()}%"))
        row = c.fetchone()
        return dict(row) if row else None

def find_customer_by_exact_name(username: str, name: str) -> dict | None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, phone, type, gstin, balance, extra_balance, created_at FROM customers WHERE username = ? AND LOWER(name) = ?", (username, name.lower()))
        row = c.fetchone()
        return dict(row) if row else None


# ── Transactions ──────────────────────────────────────────────────────────────

def add_transaction(username: str, txn: dict) -> str:
    uname = username.lower()
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM transactions WHERE username = ?", (uname,))
        count = c.fetchone()[0]
        txn_id = f"TXN{count+1:04d}"

        txn["id"] = txn_id
        txn["created_at"] = datetime.now().isoformat()

        c.execute("""
            INSERT INTO transactions (id, username, date, amount, type, category, description, product, quantity, customer_id, customer_name, is_udhaar, status, balance_delta, pl_impact, created_at, settled_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            txn_id, uname, txn.get("date"), float(txn.get("amount", 0.0)), txn.get("type"),
            txn.get("category"), txn.get("description"), txn.get("product"), txn.get("quantity"),
            txn.get("customer_id"), txn.get("customer_name"), 1 if txn.get("is_udhaar") else 0,
            txn.get("status"), float(txn.get("balance_delta", 0.0)), float(txn.get("pl_impact", 0.0)),
            txn["created_at"], txn.get("settled_at")
        ))
    return txn_id

def get_transactions(username: str, month: str = None, customer_id: str = None) -> list:
    query = "SELECT * FROM transactions WHERE username = ?"
    params = [username.lower()]

    if month:
        query += " AND date LIKE ?"
        params.append(f"{month}%")
    if customer_id:
        query += " AND customer_id = ?"
        params.append(customer_id)

    with get_db() as conn:
        c = conn.cursor()
        c.execute(query, params)
        return [dict(row) for row in c.fetchall()]

def get_pending_udhaar(username: str, customer_id: str = None) -> list:
    query = "SELECT * FROM transactions WHERE username = ? AND status = 'pending'"
    params = [username.lower()]

    if customer_id:
        query += " AND customer_id = ?"
        params.append(customer_id)

    with get_db() as conn:
        c = conn.cursor()
        c.execute(query, params)
        return [dict(row) for row in c.fetchall()]

def settle_udhaar(username: str, txn_id: str) -> bool:
    uname = username.lower()
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT customer_id, balance_delta, status FROM transactions WHERE username = ? AND id = ?", (uname, txn_id))
        row = c.fetchone()

        if not row or row["status"] != "pending":
            return False

        c.execute("""
            UPDATE transactions
            SET status = 'settled', settled_at = ?
            WHERE username = ? AND id = ?
        """, (datetime.now().isoformat(), uname, txn_id))

        cid = row["customer_id"]
        delta = row["balance_delta"]

        if cid:
            c.execute("""
                UPDATE customers
                SET balance = ROUND(balance - ?, 2)
                WHERE username = ? AND id = ?
            """, (delta, uname, cid))

    return True


# ── Inventory ─────────────────────────────────────────────────────────────────

def list_inventory(username: str) -> list:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, stock FROM inventory WHERE username = ?", (username.lower(),))
        return [dict(row) for row in c.fetchall()]

def get_product(username: str, pid: str) -> dict | None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, stock, added_at FROM inventory WHERE username = ? AND id = ?", (username.lower(), pid))
        row = c.fetchone()
        return dict(row) if row else None

def find_product_by_name(username: str, name: str) -> dict | None:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, name, stock, added_at FROM inventory WHERE username = ? AND LOWER(name) LIKE ?", (username.lower(), f"%{name.lower()}%"))
        row = c.fetchone()
        return dict(row) if row else None

def add_product(username: str, name: str, stock: int | float) -> str:
    uname = username.lower()
    base = name.lower().replace(" ", "_")
    pid = base
    i = 1

    with get_db() as conn:
        c = conn.cursor()
        while True:
            c.execute("SELECT 1 FROM inventory WHERE username = ? AND id = ?", (uname, pid))
            if not c.fetchone():
                break
            pid = f"{base}_{i}"
            i += 1

        c.execute("""
            INSERT INTO inventory (id, username, name, stock, added_at)
            VALUES (?, ?, ?, ?, ?)
        """, (pid, uname, name, stock, datetime.now().isoformat()))
    return pid

def update_stock(username: str, pid: str, delta: int | float) -> int | float:
    """delta negative = sold/used. Returns new stock level."""
    uname = username.lower()
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT stock FROM inventory WHERE username = ? AND id = ?", (uname, pid))
        row = c.fetchone()
        if not row:
            return 0

        current = row["stock"]
        new_stock = max(0, current + delta)

        c.execute("UPDATE inventory SET stock = ? WHERE username = ? AND id = ?", (new_stock, uname, pid))
        return new_stock


# ── Settings ──────────────────────────────────────────────────────────────────

def get_settings(username: str) -> dict:
    uname = username.lower()
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM user_settings WHERE username = ?", (uname,))
        row = c.fetchone()
        if not row:
            # Create default settings
            c.execute("INSERT INTO user_settings (username) VALUES (?)", (uname,))
            conn.commit()
            c.execute("SELECT * FROM user_settings WHERE username = ?", (uname,))
            row = c.fetchone()
        return dict(row)

def update_setting(username: str, key: str, value: int) -> None:
    uname = username.lower()
    # Ensure row exists
    get_settings(uname)
    # Validate key to prevent SQL injection
    valid_keys = [
        "nc_phone", "nc_gst", "nc_udhaar_limit", "nc_extra_balance",
        "nb_payment_type", "nb_notes",
        "tr_customer", "tr_payment_type", "tr_category",
        "notif_daily", "notif_weekly", "notif_monthly",
        "notif_low_stock", "notif_udhaar_overdue", "notif_credit_limit"
    ]
    if key in valid_keys:
        with get_db() as conn:
            c = conn.cursor()
            c.execute(f"UPDATE user_settings SET {key} = ? WHERE username = ?", (value, uname))
            conn.commit()

def reset_section_defaults(username: str, section: str) -> None:
    uname = username.lower()
    get_settings(uname)

    sections = {
        "newcustomer": ["nc_phone", "nc_gst", "nc_udhaar_limit", "nc_extra_balance"],
        "newbill": ["nb_payment_type", "nb_notes"],
        "transaction": ["tr_customer", "tr_payment_type", "tr_category"],
        "notifications": ["notif_daily", "notif_weekly", "notif_monthly", "notif_low_stock", "notif_udhaar_overdue", "notif_credit_limit"]
    }

    keys_to_reset = sections.get(section, [])
    if keys_to_reset:
        updates = ", ".join([f"{k} = 1" for k in keys_to_reset])
        with get_db() as conn:
            c = conn.cursor()
            c.execute(f"UPDATE user_settings SET {updates} WHERE username = ?", (uname,))
            conn.commit()


def is_suspended(username: str) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT is_suspended FROM users WHERE username = ?", (username.lower(),))
        row = c.fetchone()
        return bool(row["is_suspended"]) if row else False

def set_suspended(username: str, status: int) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET is_suspended = ? WHERE username = ?", (status, username.lower()))
        return c.rowcount > 0

def is_whitelisted(username: str) -> bool:
    if username.lower() in [u.lower() for u in getattr(config, "WHITELISTED_USERS", [])]:
        return True
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT is_whitelisted FROM users WHERE username = ?", (username.lower(),))
        row = c.fetchone()
        return bool(row["is_whitelisted"]) if row else False

def set_whitelisted(username: str, status: int) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET is_whitelisted = ? WHERE username = ?", (status, username.lower()))
        return c.rowcount > 0

def set_temp_password(username: str, password: str, expiry_iso: str) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET temp_password = ?, temp_password_expiry = ? WHERE username = ?",
                  (_hash(password), expiry_iso, username.lower()))
        return c.rowcount > 0

def get_total_users() -> int:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) as count FROM users")
        row = c.fetchone()
        return row["count"] if row else 0

def get_active_users_count() -> int:
    today = datetime.now()
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) as count FROM users WHERE last_login IS NOT NULL")
        return c.fetchone()["count"]

def get_all_users() -> list:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT username, telegram_id FROM users")
        return [{"username": row["username"], "telegram_id": row["telegram_id"]} for row in c.fetchall()]
