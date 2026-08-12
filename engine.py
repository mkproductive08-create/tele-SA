import re
from datetime import datetime
from database import load_rules, get_customer as _get_customer, find_product_by_name, list_customers


# ── Amount extraction ─────────────────────────────────────────────────────────

def extract_amount(text: str) -> float | None:
    text = text.replace(",", "")
    match = re.search(r'(\d+(?:\.\d+)?)\s*(?:rs|₹|/-)?', text.lower())
    return float(match.group(1)) if match else None


# ── Quantity extraction ───────────────────────────────────────────────────────

def extract_quantity(text: str) -> int | float | None:
    unit_pattern = r'(kg|g|mg|l|ml|liter|litre|q|qty|pcs|piece|pieces|nos|units|unit|नग|नगं|dozen|dz|bori|petti|bag|packet|pkt|box|m|cm|inch|ft)'
    match = re.search(r'(\d+(?:\.\d+)?)\s*(?:' + unit_pattern + r')', text.lower())
    if match:
        v = float(match.group(1))
        return int(v) if v.is_integer() else v
    return None


# ── Quantity and Unit extraction for bills ────────────────────────────────────

def extract_quantity_unit(text: str):
    unit_pattern = r'(kg|g|mg|l|ml|liter|litre|q|qty|pcs|piece|pieces|nos|units|unit|नग|नगं|dozen|dz|bori|petti|bag|packet|pkt|box|m|cm|inch|ft)'
    qty_match = re.search(r'(\d+(?:\.\d+)?)\s*' + unit_pattern, text.lower())
    if qty_match:
        return float(qty_match.group(1)), qty_match.group(2)
    return None, None


# ── Bill Line Parser ──────────────────────────────────────────────────────────

def parse_bill_line(text: str) -> dict:
    text = text.lower()

    price_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:rs|₹|/-|rupees|rp)', text)
    price = float(price_match.group(1)) if price_match else None
    if price_match:
        text = text[:price_match.start()] + " " + text[price_match.end():]

    qty, unit = extract_quantity_unit(text)
    if qty is not None and unit is not None:
        qty_match = re.search(r'(\d+(?:\.\d+)?)\s*' + unit, text)
        if qty_match:
            text = text[:qty_match.start()] + " " + text[qty_match.end():]

    if price is None:
        num_match = re.search(r'\b(\d+(?:\.\d+)?)\b', text)
        if num_match:
            price = float(num_match.group(1))
            text = text[:num_match.start()] + " " + text[num_match.end():]

    item_name = text.replace(',', ' ').strip()
    item_name = re.sub(r'\s+', ' ', item_name)

    result = {
        "item_name": item_name if item_name else None,
        "quantity": qty,
        "unit": unit,
        "price": price,
        "missing": []
    }

    if not result["item_name"]:
        result["missing"].append("item_name")
    if result["quantity"] is None:
        result["missing"].append("quantity")
    if not result["unit"]:
        result["missing"].append("unit")
    if result["price"] is None:
        result["missing"].append("price")

    return result


# ── Payment type detection ────────────────────────────────────────────────────

def detect_payment_type(text: str) -> str | None:
    lower = text.lower()
    cash_words   = ["cash", "rokhd", "rokad", "nakad", "नकद", "रोख", "रोखड"]
    udhaar_words = ["udhaar", "udhar", "उधार", "उधर", "baki", "बाकी", "credit"]
    for w in udhaar_words:
        if w in lower:
            return "udhaar"
    for w in cash_words:
        if w in lower:
            return "cash"
    return None


# ── Customer name extraction ──────────────────────────────────────────────────

def extract_customer(text: str, username: str) -> dict | None:
    """Match any word/phrase in text against existing customer names."""
    customers = list_customers(username)
    text_lower = text.lower()
    for c in customers:
        if c["name"].lower() in text_lower:
            return c
    return None


# ── Product extraction ────────────────────────────────────────────────────────

def extract_product(text: str, username: str) -> dict | None:
    """Match any word/phrase in text against inventory product names."""
    result = find_product_by_name(username, text)
    if result:
        return result
    # Try word by word
    for word in text.split():
        if len(word) > 2:
            result = find_product_by_name(username, word)
            if result:
                return result
    return None


# ── Free-form parser ──────────────────────────────────────────────────────────

def parse_free_form(text: str, username: str) -> dict:
    """
    Parse a free-form transaction string.
    Returns dict with found fields and missing fields list.

    Example inputs:
    "500rs udhar rahul paracetamol 20q"
    "rahul 500rs paracetamol 20q udhar"
    "rokhd 1000 suresh wheat 50q"
    """
    result = {
        "amount":       None,
        "quantity":     None,
        "customer":     None,
        "product":      None,
        "payment_type": None,
        "missing":      []
    }

    result["amount"]       = extract_amount(text)
    result["quantity"]     = extract_quantity(text)
    result["payment_type"] = detect_payment_type(text)
    result["customer"]     = extract_customer(text, username)
    result["product"]      = extract_product(text, username)

    # Determine missing required fields
    if not result["amount"]:
        result["missing"].append("amount")
    if not result["customer"]:
        result["missing"].append("customer")
    if not result["product"]:
        result["missing"].append("product")
    if not result["quantity"]:
        result["missing"].append("qty")
    if not result["payment_type"]:
        result["missing"].append("payment")

    return result


# ── Category detection ────────────────────────────────────────────────────────

def detect_category(text: str, txn_type: str) -> str:
    rules = load_rules()
    lower = text.lower()
    keyword_map = rules["expense_keywords"] if txn_type == "expense" else rules["income_keywords"]
    for category, keywords in keyword_map.items():
        for word in keywords:
            if word in lower:
                return category
    return "miscellaneous"


# ── Accounting direction ──────────────────────────────────────────────────────

def resolve_direction(username: str, customer_id: str, override: str = None) -> dict:
    if override == "in":
        return {"txn_type": "income",  "sign": +1, "label": "Money IN"}
    if override == "out":
        return {"txn_type": "expense", "sign": -1, "label": "Money OUT"}
    customer = _get_customer(username, customer_id)
    if not customer:
        return {"txn_type": "expense", "sign": -1, "label": "Money OUT"}
    if customer["type"] == "buyer":
        return {"txn_type": "income",  "sign": +1, "label": "Sale (Buyer)"}
    else:
        return {"txn_type": "expense", "sign": -1, "label": "Purchase (Seller)"}


# ── Build transaction ─────────────────────────────────────────────────────────

def build_transaction(
    username: str,
    amount: float,
    description: str,
    customer_id: str,
    customer_name: str,
    is_udhaar: bool,
    override: str = None,
    product_name: str = "",
    quantity: int = 0
) -> dict:
    direction     = resolve_direction(username, customer_id, override)
    txn_type      = direction["txn_type"]
    sign          = direction["sign"]
    category      = detect_category(description, txn_type)
    balance_delta = amount * sign

    return {
        "date":          datetime.now().strftime("%Y-%m-%d"),
        "amount":        amount,
        "type":          txn_type,
        "category":      category,
        "description":   description,
        "product":       product_name,
        "quantity":      quantity,
        "customer_id":   customer_id,
        "customer_name": customer_name,
        "is_udhaar":     is_udhaar,
        "status":        "pending" if is_udhaar else "settled",
        "balance_delta": balance_delta if is_udhaar else 0,
        "pl_impact":     0.0 if is_udhaar else amount * sign
    }


# ── P&L ──────────────────────────────────────────────────────────────────────

def profit_loss(transactions: list) -> dict:
    settled     = [t for t in transactions if t["status"] == "settled"]
    income      = sum(t["amount"] for t in settled if t["type"] == "income")
    expense     = sum(t["amount"] for t in settled if t["type"] == "expense")
    breakdown   = {}
    for t in settled:
        key = f"{t['type']}:{t['category']}"
        breakdown[key] = round(breakdown.get(key, 0) + t["amount"], 2)
    pending_in  = sum(t["amount"] for t in transactions if t["status"] == "pending" and t["type"] == "income")
    pending_out = sum(t["amount"] for t in transactions if t["status"] == "pending" and t["type"] == "expense")
    return {
        "income":      round(income, 2),
        "expense":     round(expense, 2),
        "net":         round(income - expense, 2),
        "pending_in":  round(pending_in, 2),
        "pending_out": round(pending_out, 2),
        "breakdown":   breakdown,
        "count":       len(transactions)
    }


# ── Product ranking ───────────────────────────────────────────────────────────

def product_ranking(transactions: list) -> list:
    """Returns products sorted by quantity sold."""
    products = {}
    for t in transactions:
        if t.get("product") and t["type"] == "income":
            name = t["product"]
            if name not in products:
                products[name] = {"name": name, "qty": 0, "revenue": 0}
            products[name]["qty"]     += t.get("quantity", 0)
            products[name]["revenue"] += t["amount"]
    return sorted(products.values(), key=lambda x: x["qty"], reverse=True)


# ── Customer ledger ───────────────────────────────────────────────────────────

def customer_ledger(transactions: list, customer: dict) -> dict:
    balance = customer.get("balance", 0.0)
    settled = [t for t in transactions if t["status"] == "settled"]
    pending = [t for t in transactions if t["status"] == "pending"]
    return {
        "name":            customer["name"],
        "type":            customer["type"],
        "current_balance": balance,
        "balance_label":   "They owe you" if balance > 0 else ("You owe them" if balance < 0 else "Settled"),
        "settled_txns":    settled,
        "pending_txns":    pending,
        "total_business":  sum(t["amount"] for t in transactions)
    }
