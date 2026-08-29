import re
import sys, os
import psutil
from datetime import timedelta
import re
from config import ADMIN_KEY, ADMIN_TELEGRAM_ID
import string
import random

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ConversationHandler, filters, ContextTypes
)
from datetime import datetime
import database as db
import engine
from config import BOT_TOKEN

# ── States ────────────────────────────────────────────────────────────────────
CP_CURRENT, CP_NEW, CP_CONFIRM = 200, 201, 202
LANG_SELECT = 0
ADMIN_PANEL, ADMIN_ACTION = 80, 81
AUTH_CHOICE, LOGIN_USER, LOGIN_PASS = 1, 2, 3
SU_USER, SU_PHONE, SU_EMAIL, SU_PASS = 4, 5, 6, 7
SU_ORG, SU_GST, SU_GSTIN = 8, 9, 10
SU_STATE = 11
SU_CITY = 12
SU_CATEGORY = 13
NC_NAME, NC_PHONE, NC_TYPE, NC_GST = 20, 21, 22, 23
NC_UDHAR, NC_EXTRA_BALANCE, NC_UDHAR_LIMIT, NC_PREVIEW, NC_CANCEL_CONFIRM, NC_EDIT_CHOICE, NC_EDIT_FIELD = 90, 91, 92, 93, 94, 95, 96
TR_INPUT, TR_MISSING, TR_STOCK_CONFIRM = 30, 31, 32
TR_INLINE_CUST_PHONE, TR_INLINE_CUST_TYPE = 33, 34
ST_NAME, ST_PHONE, ST_GST, ST_GSTIN, ST_CATEGORY = 40, 41, 42, 43, 44
INV_CHOICE, INV_NAME, INV_STOCK = 50, 51, 52
SETTLE_ID = 60
NB_CUST_NAME, NB_NEW_PHONE, NB_NEW_TYPE, NB_INPUT, NB_MISSING, NB_DISCOUNT, NB_PAYMENT, NB_NOTES = 70, 71, 72, 73, 74, 75, 76, 77
LD_CUST_NAME = 80
CU_TYPE, CU_LIST, CU_DETAIL, CU_EDIT_CHOICE, CU_EDIT_FIELD = 100, 101, 102, 103, 104


# ── Helpers ───────────────────────────────────────────────────────────────────

async def send(update: Update, text: str, keyboard=None, parse_mode="Markdown"):
    markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True) if keyboard else ReplyKeyboardRemove()
    await update.message.reply_text(text, reply_markup=markup, parse_mode=parse_mode)

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = context.user_data.get("username")
    text     = db.msg(username, "cancelled") if username else "❌ Cancelled."
    safe_clear(context)
    await send(update, text)
    if username:
        await show_main_menu(update, context)
    return ConversationHandler.END

def safe_clear(context: ContextTypes.DEFAULT_TYPE):
    """Clears context.user_data but preserves essential state."""
    username = context.user_data.get("username")
    temp_lang = context.user_data.get("temp_lang")
    language = context.user_data.get("language")
    context.user_data.clear()
    if username:
        context.user_data["username"] = username
    if temp_lang:
        context.user_data["temp_lang"] = temp_lang
    if language:
        context.user_data["language"] = language


def get_user(context) -> str | None:
    return context.user_data.get("username")

async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    org      = db.get_org(username)
    name     = org["name"] or username

    menu_text = db.msg(username, "main_menu", name=name)
    lines = menu_text.split('\n')

    header = []
    keyboard = []
    current_row = []

    for line in lines:
        if line.strip().startswith('/'):
            btn_text = " ".join(line.strip().split())
            current_row.append(btn_text)
            if len(current_row) == 2:
                keyboard.append(current_row)
                current_row = []
        else:
            if not keyboard:  # Only add to header before we hit the buttons
                header.append(line)

    if current_row:
        keyboard.append(current_row)

    # fallback if header is empty somehow
    header_text = "\n".join(header) if header else "📒 *" + name + "*"

    await send(update, header_text, keyboard=keyboard)

def auth_required(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        tid      = update.effective_user.id
        username = db.get_username_by_telegram_id(tid)
        if not username:
            await send(update, "🔒 Please /start to login.")
            return ConversationHandler.END

        # Restore username into context if missing but they are logged in via DB
        if not context.user_data.get("username"):
            context.user_data["username"] = username

        if db.is_suspended(username):
            await send(update, "🚫 Your account has been suspended.")
            return ConversationHandler.END
        if db.should_reauth(username):
            db.logout_user(username)
            safe_clear(context)
            await send(update, db.msg(username, "monthly_reauth"))
            return ConversationHandler.END
        context.user_data["username"] = username
        return await func(update, context)
    return wrapper


# ── /start — Language → Auth ──────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tid      = update.effective_user.id
    username = db.get_username_by_telegram_id(tid)
    if username and not db.should_reauth(username):
        context.user_data["username"] = username
        await show_main_menu(update, context)
        return ConversationHandler.END
    await send(update,
        "🌐 Select Language / भाषा निवडा / भाषा चुनें:",
        [["English", "हिंदी", "मराठी"]]
    )
    return LANG_SELECT

async def lang_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = update.message.text.strip()
    lang_map = {"english": "en", "हिंदी": "hi", "मराठी": "mr"}
    lang = lang_map.get(raw.lower(), "en")
    context.user_data["temp_lang"] = lang

    messages = db.load_messages()
    m        = messages[lang]
    await send(update, m["login_or_signup"], [["Login", "Signup"]])
    return AUTH_CHOICE

async def auth_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    choice = update.message.text.strip().lower()
    if choice == "login":
        await send(update, m["enter_username"])
        return LOGIN_USER
    elif choice == "signup":
        await send(update, m["enter_state"])
        return SU_STATE
    await send(update, m["login_or_signup"], [["Login", "Signup"]])
    return AUTH_CHOICE


# ── Login ─────────────────────────────────────────────────────────────────────

async def login_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    username = update.message.text.strip()
    if not db.user_exists(username):
        await send(update, m["user_not_found"])
        return LOGIN_USER
    if db.is_suspended(username):
        await send(update, "🚫 Your account has been suspended.")
        return LOGIN_USER
    context.user_data["login_username"] = username.lower()
    await send(update, m["enter_password"])
    return LOGIN_PASS

async def login_pass(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang     = context.user_data.get("temp_lang", "en")
    m        = db.load_messages()[lang]
    username = context.user_data.get("login_username")
    if db.login(username, update.message.text.strip()):
        db.bind_telegram_id(username, update.effective_user.id)
        db.set_language(username, lang)
        context.user_data["username"] = username
        await send(update, db.msg(username, "login_success", username=username))
        await show_main_menu(update, context)
        return ConversationHandler.END
    await send(update, m["wrong_password"])
    return LOGIN_PASS


# ── Signup ────────────────────────────────────────────────────────────────────

async def su_state(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    context.user_data["su_state"] = update.message.text.strip()
    await send(update, m["enter_city"])
    return SU_CITY

async def su_city(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    city = update.message.text.strip()
    context.user_data["su_city"] = city

    state = context.user_data.get("su_state", "")
    username = db.generate_username(state, city)
    context.user_data["su_username"] = username

    text = m["your_username_is"].replace("{username}", username)
    await send(update, text)

    await send(update, m["enter_org_name"])
    return SU_ORG

async def su_org(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    context.user_data["su_org"] = update.message.text.strip()
    await send(update, m["enter_phone"])
    return SU_PHONE

async def su_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    context.user_data["su_phone"] = update.message.text.strip()
    await send(update, m["enter_email"])
    return SU_EMAIL

async def su_email(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = context.user_data.get("temp_lang", "en")
    m    = db.load_messages()[lang]
    context.user_data["su_email"] = update.message.text.strip()
    await send(update, m["create_password"])
    return SU_PASS

async def su_pass(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang     = context.user_data.get("temp_lang", "en")
    m        = db.load_messages()[lang]
    password = update.message.text.strip()

    if not (len(password) >= 8 and password.isalnum() and any(c.isalpha() for c in password) and any(c.isdigit() for c in password)):
        await send(update, m["password_invalid_format"])
        return SU_PASS

    username = context.user_data["su_username"]
    phone    = context.user_data["su_phone"]
    city     = context.user_data.get("su_city", "")
    db.signup(username, phone, context.user_data["su_email"], password, city, lang)
    # Save org with phone already filled (without category for now)
    db.save_org(username, context.user_data.get("su_org", ""), phone, "")
    db.bind_telegram_id(username, update.effective_user.id)
    context.user_data["username"] = username.lower()

    # Prompt for shop category
    await send(update, db.msg(username, "enter_shop_category"), [["Pharma", "Kirana"], ["Restaurant", "Retail Shop"], ["Other"]])
    return SU_CATEGORY

async def su_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    category = update.message.text.strip()
    org      = db.get_org(username)
    db.save_org(username, org["name"], org["phone"], org["gstin"], category)

    await send(update, db.msg(username, "signup_success", username=username))
    await show_main_menu(update, context)
    return ConversationHandler.END


# ── Logout ────────────────────────────────────────────────────────────────────

@auth_required
async def logout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    db.logout_user(username)
    text = db.msg(username, "logged_out")
    safe_clear(context)
    await send(update, text)


# ── Settings ──────────────────────────────────────────────────────────────────

# ── Settings UI Generators ───────────────────────────────────────────────────

def get_settings_main_keyboard(username: str):
    keyboard = [
        [InlineKeyboardButton("1. Business Profile", callback_data="settings_profile")],
        [InlineKeyboardButton("2. Form Customize", callback_data="settings_form_customize")],
        [InlineKeyboardButton("3. Notifications", callback_data="settings_notifications")],
        [InlineKeyboardButton("4. Language", callback_data="settings_language")],
        [InlineKeyboardButton("5. Security", callback_data="settings_security")],
        [InlineKeyboardButton("6. About", callback_data="settings_about")],
        [InlineKeyboardButton("❌ Exit", callback_data="settings_exit")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_form_customize_keyboard(username: str):
    keyboard = [
        [InlineKeyboardButton("📋 New Customer Form", callback_data="settings_nc_form")],
        [InlineKeyboardButton("🧾 New Bill Form", callback_data="settings_nb_form")],
        [InlineKeyboardButton("💸 Transaction Form", callback_data="settings_tr_form")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_back_main")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_nc_keyboard(username: str):
    settings = db.get_settings(username)
    keyboard = [
        [
            InlineKeyboardButton(f"{'✅' if settings['nc_phone'] else '❌'} Phone Number", callback_data="toggle_nc_phone"),
            InlineKeyboardButton(f"{'✅' if settings['nc_gst'] else '❌'} GST Number", callback_data="toggle_nc_gst")
        ],
        [
            InlineKeyboardButton(f"{'✅' if settings['nc_udhaar_limit'] else '❌'} Udhaar Limit", callback_data="toggle_nc_udhaar_limit"),
            InlineKeyboardButton(f"{'✅' if settings['nc_extra_balance'] else '❌'} Extra Balance", callback_data="toggle_nc_extra_balance")
        ],
        [
            InlineKeyboardButton("🔄 Restore Defaults", callback_data="restore_nc"),
            InlineKeyboardButton("💾 Save & Back", callback_data="save_nc")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_nb_keyboard(username: str):
    settings = db.get_settings(username)
    keyboard = [
        [
            InlineKeyboardButton(f"{'✅' if settings['nb_payment_type'] else '❌'} Payment Type", callback_data="toggle_nb_payment_type"),
            InlineKeyboardButton(f"{'✅' if settings['nb_notes'] else '❌'} Bill Notes", callback_data="toggle_nb_notes")
        ],
        [
            InlineKeyboardButton("🔄 Restore Defaults", callback_data="restore_nb"),
            InlineKeyboardButton("💾 Save & Back", callback_data="save_nb")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_tr_keyboard(username: str):
    settings = db.get_settings(username)
    keyboard = [
        [
            InlineKeyboardButton(f"{'✅' if settings['tr_customer'] else '❌'} Customer Name", callback_data="toggle_tr_customer"),
            InlineKeyboardButton(f"{'✅' if settings['tr_payment_type'] else '❌'} Payment Type", callback_data="toggle_tr_payment_type")
        ],
        [
            InlineKeyboardButton(f"{'✅' if settings['tr_category'] else '❌'} Category", callback_data="toggle_tr_category")
        ],
        [
            InlineKeyboardButton("🔄 Restore Defaults", callback_data="restore_tr"),
            InlineKeyboardButton("💾 Save & Back", callback_data="save_tr")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_notif_keyboard(username: str):
    settings = db.get_settings(username)
    keyboard = [
        [
            InlineKeyboardButton(f"{'✅' if settings['notif_daily'] else '❌'} Daily Summary 9PM", callback_data="toggle_notif_daily"),
            InlineKeyboardButton(f"{'✅' if settings['notif_weekly'] else '❌'} Weekly Monday", callback_data="toggle_notif_weekly")
        ],
        [
            InlineKeyboardButton(f"{'✅' if settings['notif_monthly'] else '❌'} Monthly Report 1st", callback_data="toggle_notif_monthly"),
            InlineKeyboardButton(f"{'✅' if settings['notif_low_stock'] else '❌'} Low Stock Alert", callback_data="toggle_notif_low_stock")
        ],
        [
            InlineKeyboardButton(f"{'✅' if settings['notif_udhaar_overdue'] else '❌'} Udhaar Overdue", callback_data="toggle_notif_udhaar_overdue"),
            InlineKeyboardButton(f"{'✅' if settings['notif_credit_limit'] else '❌'} Credit Limit Warning", callback_data="toggle_notif_credit_limit")
        ],
        [
            InlineKeyboardButton("🔄 Restore Defaults", callback_data="restore_notifications"),
            InlineKeyboardButton("💾 Save & Back", callback_data="save_notifications")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_language_keyboard(username: str):
    keyboard = [
        [InlineKeyboardButton("English", callback_data="lang_en"), InlineKeyboardButton("हिंदी", callback_data="lang_hi"), InlineKeyboardButton("मराठी", callback_data="lang_mr")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_back_main")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_security_keyboard(username: str):
    keyboard = [
        [InlineKeyboardButton("🔑 Change Password", callback_data="settings_change_password")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_back_main")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_profile_keyboard(username: str):
    keyboard = [
        [InlineKeyboardButton("✏️ Edit Profile", callback_data="settings_edit_profile")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_back_main")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_settings_about_keyboard(username: str):
    keyboard = [
        [InlineKeyboardButton("🔙 Back", callback_data="settings_back_main")]
    ]
    return InlineKeyboardMarkup(keyboard)

@auth_required
async def settings_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)

    keyboard = get_settings_main_keyboard(username)

    if update.message:
        await update.message.reply_text(
            db.msg(username, "settings_main_menu"),
            reply_markup=keyboard,
            parse_mode="Markdown"
        )
    else:
        await update.callback_query.message.reply_text(
            db.msg(username, "settings_main_menu"),
            reply_markup=keyboard,
            parse_mode="Markdown"
        )

    return ConversationHandler.END


async def st_edit_profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()
    username = get_user(context)
    org      = db.get_org(username)
    if org["setup_done"]:
        await send(update, db.msg(username, "current_settings",
            name=org["name"], phone=org["phone"], gstin=org["gstin"] or "—"))
    else:
        await send(update, db.msg(username, "enter_org_name"))
    return ST_NAME

async def st_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["st_name"] = update.message.text.strip()
    username = get_user(context)
    await send(update, db.msg(username, "enter_phone"))
    return ST_PHONE

async def st_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["st_phone"] = update.message.text.strip()
    username = get_user(context)
    await send(update, db.msg(username, "gst_registered"), [["Yes", "No"]])
    return ST_GST

async def st_gst(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    if update.message.text.strip().lower() == "yes":
        await send(update, db.msg(username, "enter_gstin"))
        return ST_GSTIN
    context.user_data["st_gstin"] = ""
    await send(update, db.msg(username, "enter_shop_category"), [["Pharma", "Kirana"], ["Restaurant", "Retail Shop"], ["Other"]])
    return ST_CATEGORY

async def st_gstin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    context.user_data["st_gstin"] = update.message.text.strip()
    await send(update, db.msg(username, "enter_shop_category"), [["Pharma", "Kirana"], ["Restaurant", "Retail Shop"], ["Other"]])
    return ST_CATEGORY

async def st_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    category = update.message.text.strip()
    db.save_org(username, context.user_data["st_name"], context.user_data["st_phone"], context.user_data["st_gstin"], category)
    await send(update, db.msg(username, "settings_saved"))
    await show_main_menu(update, context)
    return ConversationHandler.END


# ── New Customer ──────────────────────────────────────────────────────────────

@auth_required
async def nc_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    await send(update, db.msg(username, "enter_customer_name"))
    return NC_NAME

async def nc_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.strip()
    username = get_user(context)
    if db.find_customer_by_exact_name(username, name):
        await send(update, db.msg(username, "customer_name_exists_suffix"))
        return NC_NAME
    context.user_data["nc_name"] = name
    settings = db.get_settings(username)
    if settings.get("nc_phone", 1) == 0:
        context.user_data["nc_phone"] = ""
        # Proceed to next step: GST check
        if settings.get("nc_gst", 1) == 0:
            context.user_data["nc_gst"] = ""
            await send(update, db.msg(username, "customer_or_supplier"),
                       [[db.msg(username, "btn_customer"), db.msg(username, "btn_supplier")]])
            return NC_TYPE
        else:
            await send(update, db.msg(username, "enter_gst_number_with_skip"), [[db.msg(username, "btn_skip")]])
            return NC_GST
    else:
        await send(update, db.msg(username, "enter_customer_phone_with_skip"), [[db.msg(username, "btn_skip")]])
        return NC_PHONE

async def nc_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    phone = update.message.text.strip()
    skip_text = db.msg(username, "btn_skip")
    if phone.lower() == "none" or phone == skip_text:
        phone = ""
    context.user_data["nc_phone"] = phone
    settings = db.get_settings(username)
    if settings.get("nc_gst", 1) == 0:
        context.user_data["nc_gst"] = ""
        await send(update, db.msg(username, "customer_or_supplier"),
                   [[db.msg(username, "btn_customer"), db.msg(username, "btn_supplier")]])
        return NC_TYPE
    else:
        await send(update, db.msg(username, "enter_gst_number_with_skip"), [[db.msg(username, "btn_skip")]])
        return NC_GST

async def nc_gst(update: Update, context: ContextTypes.DEFAULT_TYPE):
    gst = update.message.text.strip()
    username = get_user(context)
    skip_text = db.msg(username, "btn_skip")
    if gst.lower() == "none" or gst == skip_text:
        gst = ""
    context.user_data["nc_gst"] = gst
    await send(update, db.msg(username, "customer_or_supplier"),
               [[db.msg(username, "btn_customer"), db.msg(username, "btn_supplier")]])
    return NC_TYPE

async def nc_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()

    # Verify input matches our buttons
    customer_text = db.msg(username, "btn_customer")
    supplier_text = db.msg(username, "btn_supplier")

    if raw == customer_text or raw.lower() == "customer":
        context.user_data["nc_type"] = "customer"
    elif raw == supplier_text or raw.lower() == "supplier":
        context.user_data["nc_type"] = "supplier"
    else:
        await send(update, db.msg(username, "invalid_type"),
                   [[customer_text, supplier_text]])
        return NC_TYPE

    settings = db.get_settings(username)
    await send(update, db.msg(username, "enter_customer_udhar"))
    return NC_UDHAR

async def nc_udhar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    try:
        udhar = float(update.message.text.strip())
        context.user_data["nc_udhar"] = udhar
    except ValueError:
        await send(update, db.msg(username, "invalid_amount"))
        return NC_UDHAR

    t = context.user_data["nc_type"]
    settings = db.get_settings(username)
    if settings.get("nc_extra_balance", 1) == 0:
        context.user_data["nc_extra_balance"] = 0.0
        # Check next: udhaar limit
        if settings.get("nc_udhaar_limit", 1) == 0:
            context.user_data["nc_udhaar_limit"] = 0.0
            return await show_nc_preview(update, context)
        else:
            await send(update, db.msg(username, "enter_udhar_limit"))
            return NC_UDHAR_LIMIT
    else:
        msg_key = "enter_extra_balance_customer" if t == "customer" else "enter_extra_balance_supplier"
        await send(update, db.msg(username, msg_key))
        return NC_EXTRA_BALANCE

async def nc_extra_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    try:
        extra_balance = float(update.message.text.strip())
        context.user_data["nc_extra_balance"] = extra_balance
    except ValueError:
        await send(update, db.msg(username, "invalid_amount"))
        return NC_EXTRA_BALANCE

    settings = db.get_settings(username)
    if settings.get("nc_udhaar_limit", 1) == 0:
        context.user_data["nc_udhaar_limit"] = 0.0
        return await show_nc_preview(update, context)
    else:
        await send(update, db.msg(username, "enter_udhar_limit"))
        return NC_UDHAR_LIMIT

async def nc_udhar_limit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    try:
        limit = float(update.message.text.strip())
        context.user_data["nc_udhar_limit"] = limit
    except ValueError:
        await send(update, db.msg(username, "invalid_amount"))
        return NC_UDHAR_LIMIT

    return await show_nc_preview(update, context)

async def show_nc_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    d = context.user_data
    text = db.msg(username, "customer_preview_format",
                  name=d.get("nc_name", ""),
                  type=d.get("nc_type", "").capitalize(),
                  phone=d.get("nc_phone", ""),
                  udhar=d.get("nc_udhar", 0.0),
                  udhar_limit=d.get("nc_udhar_limit", 0.0),
                  extra_balance=d.get("nc_extra_balance", 0.0),
                  gst=d.get("nc_gst", ""))

    keyboard = [[
        db.msg(username, "btn_save"),
        db.msg(username, "btn_edit"),
        db.msg(username, "btn_cancel")
    ]]
    await send(update, text, keyboard)
    return NC_PREVIEW



async def nc_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()

    save_text = db.msg(username, "btn_save")
    edit_text = db.msg(username, "btn_edit")
    cancel_text = db.msg(username, "btn_cancel")

    if raw == cancel_text:
        await send(update, db.msg(username, "cancel_confirm"),
                   [[db.msg(username, "btn_yes"), db.msg(username, "btn_no")]])
        return NC_CANCEL_CONFIRM
    elif raw == save_text:
        return await save_new_customer(update, context)
    elif raw == edit_text:
        return await show_edit_options(update, context)
    else:
        # Invalid option, reshow
        return await show_nc_preview(update, context)

async def nc_cancel_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()
    yes_text = db.msg(username, "btn_yes")
    no_text = db.msg(username, "btn_no")

    if raw == yes_text:
        await send(update, db.msg(username, "cancelled"))
        await show_main_menu(update, context)
        return ConversationHandler.END
    elif raw == no_text:
        return await show_nc_preview(update, context)
    else:
        await send(update, db.msg(username, "cancel_confirm"),
                   [[yes_text, no_text]])
        return NC_CANCEL_CONFIRM

async def show_edit_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    keyboard = [
        [db.msg(username, "edit_name"), db.msg(username, "edit_type"), db.msg(username, "edit_phone")],
        [db.msg(username, "edit_udhar"), db.msg(username, "edit_udhar_limit"), db.msg(username, "edit_extra_balance")],
        [db.msg(username, "edit_gst"), db.msg(username, "btn_back"), db.msg(username, "btn_save")]
    ]
    await send(update, db.msg(username, "edit_prompt"), keyboard)
    return NC_EDIT_CHOICE

async def nc_edit_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()

    back_text = db.msg(username, "btn_back")
    save_text = db.msg(username, "btn_save")

    if raw == back_text:
        return await show_nc_preview(update, context)
    elif raw == save_text:
        return await save_new_customer(update, context)

    field_map = {
        db.msg(username, "edit_name"): ("nc_name", "enter_customer_name"),
        db.msg(username, "edit_type"): ("nc_type", "customer_or_supplier"),
        db.msg(username, "edit_phone"): ("nc_phone", "enter_customer_phone_with_skip"),
        db.msg(username, "edit_udhar"): ("nc_udhar", "enter_customer_udhar"),
        db.msg(username, "edit_udhar_limit"): ("nc_udhar_limit", "enter_udhar_limit"),
        db.msg(username, "edit_extra_balance"): ("nc_extra_balance", "enter_extra_balance_edit"),
        db.msg(username, "edit_gst"): ("nc_gst", "enter_gst_number_with_skip"),
    }

    if raw in field_map:
        field_key, msg_key = field_map[raw]
        context.user_data["editing_field"] = field_key

        # If type, provide buttons
        if field_key == "nc_type":
            await send(update, db.msg(username, msg_key),
                       [[db.msg(username, "btn_customer"), db.msg(username, "btn_supplier")]])
        elif field_key == "nc_gst":
            await send(update, db.msg(username, msg_key), [[db.msg(username, "btn_skip")]])
        elif field_key == "nc_phone":
            await send(update, db.msg(username, msg_key), [[db.msg(username, "btn_skip")]])
        else:
            await send(update, db.msg(username, msg_key))
        return NC_EDIT_FIELD
    else:
        return await show_edit_options(update, context)

async def nc_edit_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    field = context.user_data.get("editing_field")
    raw = update.message.text.strip()

    if field in ("nc_udhar", "nc_udhar_limit", "nc_extra_balance"):
        try:
            val = float(raw)
            context.user_data[field] = val
        except ValueError:
            await send(update, db.msg(username, "invalid_amount"))
            return NC_EDIT_FIELD
    elif field == "nc_type":
        customer_text = db.msg(username, "btn_customer")
        supplier_text = db.msg(username, "btn_supplier")
        if raw == customer_text or raw.lower() == "customer":
            context.user_data["nc_type"] = "customer"
        elif raw == supplier_text or raw.lower() == "supplier":
            context.user_data["nc_type"] = "supplier"
        else:
            await send(update, db.msg(username, "invalid_type"),
                       [[customer_text, supplier_text]])
            return NC_EDIT_FIELD
    elif field == "nc_gst":
        skip_text = db.msg(username, "btn_skip")
        if raw.lower() == "none" or raw == skip_text:
            context.user_data["nc_gst"] = ""
        else:
            context.user_data["nc_gst"] = raw
    elif field == "nc_phone":
        skip_text = db.msg(username, "btn_skip")
        if raw.lower() == "none" or raw == skip_text:
            context.user_data["nc_phone"] = ""
        else:
            context.user_data["nc_phone"] = raw
    else:
        context.user_data[field] = raw

    return await show_edit_options(update, context)

async def save_new_customer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    d = context.user_data
    ctype = d.get("nc_type", "customer")

    cid = db.add_customer(
        username,
        d.get("nc_name", ""),
        d.get("nc_phone", ""),
        ctype,
        d.get("nc_gst", ""),
        balance=d.get("nc_udhar", 0.0),
        extra_balance=d.get("nc_extra_balance", 0.0),
        udhar_limit=d.get("nc_udhar_limit", 0.0)
    )

    if ctype == "supplier":
        await send(update, db.msg(username, "supplier_saved_msg"))
    else:
        await send(update, db.msg(username, "customer_saved_msg"))

    await show_main_menu(update, context)
    return ConversationHandler.END

# ── List Customers ────────────────────────────────────────────────────────────

@auth_required
async def customers_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    await send(update, "Choose type:", [["Supplier", "Customer"]])
    return CU_TYPE

async def cu_type_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()

    ctype = "supplier" if raw.lower() == "supplier" else "customer"
    context.user_data["cu_list_type"] = ctype

    customers = db.list_customers(username)
    # Filter by selected type (buyers are customers, sellers are suppliers for new logic)
    # The current DB stores type as "customer" / "supplier" based on nc_type in new customer
    filtered_customers = [c for c in customers if c["type"].lower() == ctype.lower()]

    count = len(filtered_customers)
    if count == 0:
        await send(update, f"No {ctype}s found.")
        await show_main_menu(update, context)
        return ConversationHandler.END

    lines = [f"Total no of {ctype}: {count}", "Tap on /name to view more\n"]

    # Store customer ids for matching later
    context.user_data["cu_list_ids"] = {}

    for i, c in enumerate(filtered_customers, 1):
        # Create a safe command string using enumerate
        cmd = f"/c_{i}"
        context.user_data["cu_list_ids"][cmd] = c['id']
        lines.append(f"{cmd} = {c['name']}")

    await send(update, "\n".join(lines))
    return CU_LIST

async def cu_list_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    cmd = update.message.text.strip()

    mapping = context.user_data.get("cu_list_ids", {})
    if cmd not in mapping:
        await send(update, "Invalid selection. Please tap one of the names above or /cancel.")
        return CU_LIST

    cid = mapping[cmd]
    context.user_data["cu_selected_id"] = cid
    return await show_cu_detail(update, context)

async def show_cu_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    cid = context.user_data.get("cu_selected_id")
    customer = db.get_customer(username, cid)

    if not customer:
        await send(update, "Customer not found.")
        await show_main_menu(update, context)
        return ConversationHandler.END

    context.user_data["cu_customer"] = customer

    text = f"Name: {customer['name']}\n"
    text += f"Ph no: {customer['phone']}\n"
    text += f"Gst no: {customer['gstin']}\n"
    text += f"Udhar: {customer['balance']}\n"
    text += f"Udhar limit: {customer.get('udhar_limit', 0.0)}\n"
    text += f"Extra balance: {customer.get('extra_balance', 0.0)}"

    keyboard = [["Edit", "Back", "Ledgar"]]
    await send(update, text, keyboard)
    return CU_DETAIL

async def cu_detail_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()

    if raw.lower() == "ledgar":
        # Pass directly to ledger view
        customer = context.user_data.get("cu_customer")
        txns  = db.get_transactions(username, customer_id=customer["id"])
        ld    = engine.customer_ledger(txns, customer)
        bal   = ld["current_balance"]
        label = db.msg(username, "they_owe_you") if bal > 0 else (db.msg(username, "you_owe_them") if bal < 0 else db.msg(username, "settled"))
        lines = [f"📒 *{customer['name']}*",
                 f"Balance : ₹{abs(bal):,.2f} — {label}",
                 f"Total   : ₹{ld['total_business']:,.2f}\n"]
        if ld["settled_txns"]:
            lines.append("*Settled:*")
            for t in ld["settled_txns"][-8:]:
                lines.append(f"{'↑' if t['type']=='income' else '↓'} {t['date']}  ₹{t['amount']:,.2f}  {t.get('product') or t['description']}")
        if ld["pending_txns"]:
            lines.append("\n*Pending:*")
            for t in ld["pending_txns"]:
                lines.append(f"[{t['id']}] {'↑' if t['type']=='income' else '↓'} ₹{t['amount']:,.2f}  {t.get('product') or t['description']}")
        await send(update, "\n".join(lines))
        await show_main_menu(update, context)
        return ConversationHandler.END
    elif raw.lower() == "back":
        await show_main_menu(update, context)
        return ConversationHandler.END
    elif raw.lower() == "edit":
        return await show_cu_edit_options(update, context)
    else:
        return await show_cu_detail(update, context)

async def show_cu_edit_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        ["Name", "Ph no", "Gst"],
        ["Udhar", "Udhar limit", "Extra balance"],
        ["Back", "Cancel", "Save"]
    ]
    await send(update, "Choose what to edit:", keyboard)
    return CU_EDIT_CHOICE

async def cu_edit_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip()

    if raw.lower() == "back":
        return await show_cu_detail(update, context)
    elif raw.lower() == "cancel":
        await send(update, "Editing cancelled.")
        await show_main_menu(update, context)
        return ConversationHandler.END
    elif raw.lower() == "save":
        customer = context.user_data["cu_customer"]
        db.update_customer_details(
            username=username,
            cid=customer["id"],
            name=customer["name"],
            phone=customer["phone"],
            gstin=customer["gstin"],
            balance=customer["balance"],
            udhar_limit=customer.get("udhar_limit", 0.0),
            extra_balance=customer.get("extra_balance", 0.0)
        )
        await send(update, "Changes saved successfully.")
        await show_main_menu(update, context)
        return ConversationHandler.END

    field_map = {
        "name": ("name", "Enter new Name:"),
        "ph no": ("phone", "Enter new Phone no:"),
        "gst": ("gstin", "Enter new Gst no:"),
        "udhar": ("balance", "Enter new Udhar:"),
        "udhar limit": ("udhar_limit", "Enter new Udhar limit:"),
        "extra balance": ("extra_balance", "Enter new Extra balance:")
    }

    if raw.lower() in field_map:
        field_key, msg_text = field_map[raw.lower()]
        context.user_data["cu_editing_field"] = field_key
        await send(update, msg_text)
        return CU_EDIT_FIELD
    else:
        return await show_cu_edit_options(update, context)

async def cu_edit_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    field = context.user_data.get("cu_editing_field")
    raw = update.message.text.strip()

    if field in ("balance", "udhar_limit", "extra_balance"):
        try:
            val = float(raw)
            context.user_data["cu_customer"][field] = val
        except ValueError:
            await send(update, "Invalid amount. Please try again.")
            return CU_EDIT_FIELD
    else:
        context.user_data["cu_customer"][field] = raw

    return await show_cu_edit_options(update, context)


# ── Transaction (free-form) ───────────────────────────────────────────────────

@auth_required
async def tr_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    await send(update,
        "📝 Type transaction freely:\n"
        "_Example: rahul 500rs paracetamol 20q udhaar_\n"
        "_or: 1000 rokhd suresh wheat 50q_"
    )
    return TR_INPUT

async def tr_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text     = update.message.text.strip()
    parsed   = engine.parse_free_form(text, username)
    context.user_data["tr_parsed"] = parsed
    context.user_data["tr_raw"]    = text
    return await _ask_missing(update, context, parsed)

async def _ask_missing(update, context, parsed):
    username = get_user(context)
    missing  = parsed.get("missing", [])
    settings = db.get_settings(username)

    # Pre-process missing fields based on settings
    if "customer" in missing and settings.get("tr_customer", 1) == 0:
        # Default to a generic cash customer or leave blank?
        # A simple approach: use a placeholder or None.
        # engine.build_transaction expects id and name.
        parsed["customer"] = {"id": "cash_customer", "name": "Cash Sale"}
        missing.remove("customer")

    if "payment" in missing and settings.get("tr_payment_type", 1) == 0:
        parsed["payment_type"] = "cash"
        missing.remove("payment")

    if not missing:
        if settings.get("tr_category", 1) == 0:
            context.user_data["tr_parsed"] = parsed
            return await _save_transaction(update, context)
        return await _confirm_transaction(update, context)

    next_missing = missing[0]
    key_map = {
        "amount":   "ask_missing_amount",
        "customer": "ask_missing_customer",
        "product":  "ask_missing_product",
        "qty":      "ask_missing_qty",
        "payment":  "ask_missing_payment"
    }
    context.user_data["tr_asking"] = next_missing

    if next_missing == "payment":
        await send(update, db.msg(username, key_map[next_missing]),
                   [["Cash / रोख / नकद", "Udhaar / उधार"]])
    else:
        await send(update, db.msg(username, key_map[next_missing]))
    return TR_MISSING

async def tr_missing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username  = get_user(context)
    parsed    = context.user_data.get("tr_parsed", {})
    asking    = context.user_data.get("tr_asking")
    text      = update.message.text.strip()

    if asking == "amount":
        parsed["amount"] = engine.extract_amount(text)
        if parsed["amount"]:
            parsed["missing"].remove("amount")

    elif asking == "customer":
        customer = db.find_customer_by_name(username, text)
        if customer:
            parsed["customer"] = customer
            parsed["missing"].remove("customer")
        else:
            context.user_data["tr_new_cust_name"] = text
            await send(update, db.msg(username, "enter_customer_phone"))
            return TR_INLINE_CUST_PHONE

    elif asking == "product":
        product = db.find_product_by_name(username, text)
        if product:
            parsed["product"] = product
            parsed["missing"].remove("product")
        else:
            # Product not in inventory — auto add it
            pid = db.add_product(username, text, 0)
            product = db.get_product(username, pid)
            product["id"] = pid
            parsed["product"] = product
            parsed["missing"].remove("product")
            await send(update, db.msg(username, "product_added", name=text, stock=0))

    elif asking == "qty":
        qty = engine.extract_quantity(text) or (int(text) if text.isdigit() else None)
        if qty:
            parsed["quantity"] = qty
            parsed["missing"].remove("qty")

    elif asking == "payment":
        ptype = engine.detect_payment_type(text)
        if not ptype:
            ptype = "cash" if "cash" in text.lower() or "rokhd" in text.lower() else "udhaar"
        parsed["payment_type"] = ptype
        parsed["missing"].remove("payment")

    context.user_data["tr_parsed"] = parsed
    return await _ask_missing(update, context, parsed)

async def tr_inline_cust_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    context.user_data["tr_new_cust_phone"] = update.message.text.strip()
    await send(update, db.msg(username, "buyer_or_seller"),
               [[db.msg(username, "buyer"), db.msg(username, "seller")]])
    return TR_INLINE_CUST_TYPE

async def tr_inline_cust_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip().lower()
    if raw in ("buyer", "खरीदार", "खरेदीदार"):
        cust_type = "buyer"
    elif raw in ("seller", "विक्रेता"):
        cust_type = "seller"
    else:
        await send(update, db.msg(username, "invalid_type"),
                   [[db.msg(username, "buyer"), db.msg(username, "seller")]])
        return TR_INLINE_CUST_TYPE

    cid = db.add_customer(username, context.user_data["tr_new_cust_name"],
                          context.user_data["tr_new_cust_phone"], cust_type, "")

    customer = db.get_customer(username, cid)
    customer["id"] = cid

    parsed = context.user_data["tr_parsed"]
    parsed["customer"] = customer
    parsed["missing"].remove("customer")

    await send(update, db.msg(username, "customer_added", cid=cid))
    return await _ask_missing(update, context, parsed)

async def _confirm_transaction(update, context):
    username  = get_user(context)
    parsed    = context.user_data["tr_parsed"]
    customer  = parsed["customer"]
    product   = parsed.get("product", {})
    amount    = parsed["amount"]
    qty       = parsed.get("quantity") or 0
    is_udhaar = parsed["payment_type"] == "udhaar"
    prod_name = product.get("name", "") if product else ""
    prod_id   = product.get("id") if product else None
    prod_stock = product.get("stock", 999) if product else 999

    # Stock warning
    if prod_id and prod_stock <= 0:
        context.user_data["tr_stock_confirm"] = True
        await send(update,
            db.msg(username, "zero_stock_warning", product=prod_name, stock=prod_stock),
            [["Yes / हो / हाँ", "No / नाही / नहीं"]]
        )
        return TR_STOCK_CONFIRM
    elif prod_id and qty > 0 and prod_stock < qty:
        context.user_data["tr_stock_confirm"] = True
        await send(update,
            db.msg(username, "low_stock_warning", product=prod_name, stock=prod_stock),
            [["Yes / हो / हाँ", "No / नाही / नहीं"]]
        )
        return TR_STOCK_CONFIRM

    return await _save_transaction(update, context)

async def tr_stock_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().lower()
    if "no" in text or "नाही" in text or "नहीं" in text:
        username = get_user(context)
        await send(update, db.msg(username, "cancelled"))
        await show_main_menu(update, context)
        return ConversationHandler.END
    return await _save_transaction(update, context)

async def _save_transaction(update, context):
    username  = get_user(context)
    parsed    = context.user_data["tr_parsed"]
    customer  = parsed["customer"]
    product   = parsed.get("product", {})
    amount    = parsed["amount"]
    qty       = parsed.get("quantity") or 0
    is_udhaar = parsed["payment_type"] == "udhaar"
    prod_name = product.get("name", "") if product else ""
    prod_id   = product.get("id") if product else None

    txn    = engine.build_transaction(
        username, amount, prod_name,
        customer["id"], customer["name"],
        is_udhaar, None, prod_name, qty
    )
    txn_id = db.add_transaction(username, txn)

    if is_udhaar:
        db.update_customer_balance(username, customer["id"], txn["balance_delta"])

    # Update stock based on transaction type (income = sale/decrease, expense = purchase/increase)
    if prod_id and qty > 0:
        if txn["type"] == "income":
            db.update_stock(username, prod_id, -qty)
        else:
            db.update_stock(username, prod_id, qty)

    status = "🟡 UDHAAR" if is_udhaar else "🟢 CASH"
    ttype  = "📈 " + db.msg(username, "income", amount="").split(":")[0].strip() if txn["type"] == "income" else "📉 Expense"

    await send(update, db.msg(username, "transaction_saved",
        txn_id=txn_id, type=ttype, amount=f"{amount:,.2f}",
        category=txn["category"], product=prod_name or "—",
        qty=qty or "—", status=status, customer=customer["name"]
    ))

    if is_udhaar:
        bal   = db.get_customer(username, customer["id"])["balance"]
        label = db.msg(username, "they_owe_you") if bal > 0 else db.msg(username, "you_owe_them")
        await send(update, db.msg(username, "udhaar_balance", amount=f"{abs(bal):,.2f}", label=label))

    safe_clear(context)
    await show_main_menu(update, context)
    return ConversationHandler.END


# ── Inventory ─────────────────────────────────────────────────────────────────

@auth_required
async def inventory_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username  = get_user(context)
    inventory = db.list_inventory(username)
    lines     = [db.msg(username, "inventory_header")]
    if not inventory:
        lines.append(db.msg(username, "no_inventory"))
    else:
        for p in inventory:
            lines.append(f"• *{p['name']}* — {p['stock']} units")
    lines.append("\nAdd new product or /cancel:")
    await send(update, "\n".join(lines), [["➕ Add Product", "/cancel"]])
    return INV_CHOICE

async def inv_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    if "add" in update.message.text.lower():
        await send(update, db.msg(username, "add_product_name"))
        return INV_NAME
    await show_main_menu(update, context)
    return ConversationHandler.END

async def inv_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["inv_name"] = update.message.text.strip()
    username = get_user(context)
    await send(update, db.msg(username, "add_product_stock"))
    return INV_STOCK

async def inv_stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text     = update.message.text.strip()
    match    = re.search(r'(\d+(?:\.\d+)?)', text)
    if match:
        v = float(match.group(1))
        stock = int(v) if v.is_integer() else v
    else:
        stock = 0
    name     = context.user_data["inv_name"]
    db.add_product(username, name, stock)
    await send(update, db.msg(username, "product_added", name=name, stock=stock))
    await show_main_menu(update, context)
    return ConversationHandler.END


# ── Reports ───────────────────────────────────────────────────────────────────

@auth_required
async def report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    month    = datetime.now().strftime("%Y-%m")
    txns     = db.get_transactions(username, month=month)
    if not txns:
        await send(update, db.msg(username, "no_transactions", month=month))
        await show_main_menu(update, context)
        return
    pl    = engine.profit_loss(txns)
    lines = [db.msg(username, "pl_header", month=month),
             db.msg(username, "income",  amount=f"{pl['income']:,.2f}"),
             db.msg(username, "expense", amount=f"{pl['expense']:,.2f}"),
             "──────────────────"]
    if pl["net"] >= 0:
        lines.append(db.msg(username, "net_profit", amount=f"{pl['net']:,.2f}"))
    else:
        lines.append(db.msg(username, "net_loss", amount=f"{abs(pl['net']):,.2f}"))

    if pl["pending_in"] or pl["pending_out"]:
        lines.append(db.msg(username, "pending_udhaar_header"))
        if pl["pending_in"]:  lines.append(db.msg(username, "to_receive", amount=f"{pl['pending_in']:,.2f}"))
        if pl["pending_out"]: lines.append(db.msg(username, "to_pay",     amount=f"{pl['pending_out']:,.2f}"))

    if pl["breakdown"]:
        lines.append(db.msg(username, "breakdown_header"))
        for key, amt in sorted(pl["breakdown"].items()):
            t, cat = key.split(":")
            lines.append(f"{'↑' if t=='income' else '↓'} {cat:<18} ₹{amt:,.2f}")

    # General entry — last 10
    lines.append(db.msg(username, "general_entry_header"))
    for t in txns[-10:]:
        tag = "↑" if t["type"] == "income" else "↓"
        lines.append(f"{tag} {t['date']}  ₹{t['amount']:,.2f}  {t.get('product') or t['category']}")

    # Product ranking
    ranking = engine.product_ranking(txns)
    if ranking:
        lines.append(db.msg(username, "product_ranking_header"))
        for i, p in enumerate(ranking[:5], 1):
            lines.append(f"{i}. *{p['name']}* — {p['qty']} units — ₹{p['revenue']:,.2f}")

    await send(update, "\n".join(lines))
    await show_main_menu(update, context)

@auth_required
async def ledger_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    await send(update, db.msg(username, "enter_customer_name"))
    return LD_CUST_NAME

async def ledger_customer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text = update.message.text.strip()

    customer = db.find_customer_by_name(username, text)
    if not customer:
        await send(update, db.msg(username, "customer_not_found"))
        await show_main_menu(update, context)
        return ConversationHandler.END

    txns  = db.get_transactions(username, customer_id=customer["id"])
    ld    = engine.customer_ledger(txns, customer)
    bal   = ld["current_balance"]
    label = db.msg(username, "they_owe_you") if bal > 0 else (db.msg(username, "you_owe_them") if bal < 0 else db.msg(username, "settled"))
    lines = [f"📒 *{customer['name']}*",
             f"Balance : ₹{abs(bal):,.2f} — {label}",
             f"Total   : ₹{ld['total_business']:,.2f}\n"]
    if ld["settled_txns"]:
        lines.append("*Settled:*")
        for t in ld["settled_txns"][-8:]:
            lines.append(f"{'↑' if t['type']=='income' else '↓'} {t['date']}  ₹{t['amount']:,.2f}  {t.get('product') or t['description']}")
    if ld["pending_txns"]:
        lines.append("\n*Pending:*")
        for t in ld["pending_txns"]:
            lines.append(f"[{t['id']}] {'↑' if t['type']=='income' else '↓'} ₹{t['amount']:,.2f}  {t.get('product') or t['description']}")
    await send(update, "\n".join(lines))
    await show_main_menu(update, context)
    return ConversationHandler.END

@auth_required
async def udhaar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    pending  = db.get_pending_udhaar(username)
    if not pending:
        await send(update, db.msg(username, "no_pending_udhaar"))
        await show_main_menu(update, context)
        return
    lines = [db.msg(username, "pending_udhaar_header") + "\n"]
    for t in pending:
        tag = "↑" if t["type"] == "income" else "↓"
        lines.append(f"[{t['id']}] {tag} ₹{t['amount']:,.2f} — {t['customer_name']}\n  {t.get('product') or t['description']}")
    await send(update, "\n".join(lines))
    await show_main_menu(update, context)

@auth_required
async def settle_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    pending  = db.get_pending_udhaar(username)
    if not pending:
        await send(update, db.msg(username, "no_pending_udhaar"))
        await show_main_menu(update, context)
        return ConversationHandler.END
    lines = [db.msg(username, "settle_prompt")]
    for t in pending:
        tag = "↑" if t["type"] == "income" else "↓"
        lines.append(f"`{t['id']}` {tag} ₹{t['amount']:,.2f} — {t['customer_name']}")
    await send(update, "\n".join(lines))
    return SETTLE_ID

async def settle_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    txn_id   = update.message.text.strip().upper()
    if db.settle_udhaar(username, txn_id):
        await send(update, db.msg(username, "settle_success", txn_id=txn_id))
    else:
        await send(update, db.msg(username, "settle_fail"))
    await show_main_menu(update, context)
    return ConversationHandler.END


# ── New Bill Flow ─────────────────────────────────────────────────────────────

async def nb_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    context.user_data["nb_items"] = []
    context.user_data["nb_customer"] = None
    await send(update, db.msg(username, "nb_ask_customer"))
    return NB_CUST_NAME

async def nb_cust_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text = update.message.text.strip()
    customer = engine.extract_customer(text, username)
    if customer:
        context.user_data["nb_customer"] = customer
        await send(update, db.msg(username, "nb_enter_items"))
        return NB_INPUT
    else:
        context.user_data["nb_new_cust_name"] = text
        await send(update, db.msg(username, "enter_customer_phone"))
        return NB_NEW_PHONE

async def nb_new_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text = update.message.text.strip()
    context.user_data["nb_new_cust_phone"] = "" if text.lower() == "none" else text
    await send(update, db.msg(username, "buyer_or_seller"),
               [["Buyer / खरीदार / खरेदीदार", "Seller / विक्रेता"]])
    return NB_NEW_TYPE

async def nb_new_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    raw = update.message.text.strip().lower()
    if raw in ("buyer", "खरीदार", "खरेदीदार"):
        cust_type = "buyer"
    elif raw in ("seller", "विक्रेता"):
        cust_type = "seller"
    else:
        await send(update, db.msg(username, "invalid_type"),
                   [["Buyer / खरीदार / खरेदीदार", "Seller / विक्रेता"]])
        return NB_NEW_TYPE

    cid = db.add_customer(username, context.user_data["nb_new_cust_name"],
                          context.user_data["nb_new_cust_phone"], cust_type, "")

    customer = db.get_customer(username, cid)
    customer["id"] = cid
    context.user_data["nb_customer"] = customer

    await send(update, db.msg(username, "customer_added", cid=cid))
    await send(update, db.msg(username, "nb_enter_items"))
    return NB_INPUT

async def nb_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text = update.message.text.strip()

    if text == "🛑 Stop":
        return await nb_stop(update, context)
    if text == "✏️ Edit List":
        return await nb_edit(update, context)
    if text == "Remove Last Item":
        if context.user_data["nb_items"]:
            context.user_data["nb_items"].pop()
            await send(update, db.msg(username, "nb_item_removed"), [["🛑 Stop", "✏️ Edit List"]])
        return NB_INPUT
    if text == "Clear List":
        context.user_data["nb_items"] = []
        await send(update, db.msg(username, "nb_list_cleared"), [["🛑 Stop", "✏️ Edit List"]])
        return NB_INPUT
    if text == "Cancel Edit":
        await send(update, "Edit cancelled.", [["🛑 Stop", "✏️ Edit List"]])
        return NB_INPUT

    lines = [line.strip() for line in text.split("\n") if line.strip()]

    # Process lines
    for line in lines:
        parsed = engine.parse_bill_line(line)
        if parsed["missing"]:
            context.user_data["nb_current_parsed"] = parsed
            context.user_data["nb_pending_lines"] = lines[lines.index(line)+1:]
            return await _nb_ask_missing(update, context, parsed)
        else:
            context.user_data["nb_items"].append(parsed)
            await send(update, db.msg(username, "nb_added",
                                      item_name=parsed["item_name"],
                                      qty=parsed["quantity"],
                                      unit=parsed["unit"],
                                      price=parsed["price"]),
                       [["🛑 Stop", "✏️ Edit List"]])

    return NB_INPUT

async def _nb_ask_missing(update, context, parsed):
    username = get_user(context)
    missing = parsed.get("missing", [])

    if "item_name" in missing:
        context.user_data["nb_asking"] = "item_name"
        await send(update, db.msg(username, "nb_missing_item_name"))
        return NB_MISSING
    if "quantity" in missing:
        context.user_data["nb_asking"] = "quantity"
        await send(update, db.msg(username, "nb_missing_quantity"))
        return NB_MISSING
    if "unit" in missing:
        context.user_data["nb_asking"] = "unit"
        await send(update, db.msg(username, "nb_missing_unit"))
        return NB_MISSING
    if "price" in missing:
        context.user_data["nb_asking"] = "price"
        await send(update, db.msg(username, "nb_missing_price"))
        return NB_MISSING

    context.user_data["nb_items"].append(parsed)
    await send(update, db.msg(username, "nb_added",
                              item_name=parsed["item_name"],
                              qty=parsed["quantity"],
                              unit=parsed["unit"],
                              price=parsed["price"]),
               [["🛑 Stop", "✏️ Edit List"]])

    pending_lines = context.user_data.get("nb_pending_lines", [])
    while pending_lines:
        line = pending_lines.pop(0)
        parsed = engine.parse_bill_line(line)
        if parsed["missing"]:
            context.user_data["nb_current_parsed"] = parsed
            context.user_data["nb_pending_lines"] = pending_lines
            return await _nb_ask_missing(update, context, parsed)
        else:
            context.user_data["nb_items"].append(parsed)
            await send(update, db.msg(username, "nb_added",
                                      item_name=parsed["item_name"],
                                      qty=parsed["quantity"],
                                      unit=parsed["unit"],
                                      price=parsed["price"]),
                       [["🛑 Stop", "✏️ Edit List"]])

    return NB_INPUT

async def nb_missing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    text = update.message.text.strip()
    parsed = context.user_data.get("nb_current_parsed", {})
    asking = context.user_data.get("nb_asking")

    if text == "🛑 Stop":
        return await nb_stop(update, context)

    if asking == "item_name":
        parsed["item_name"] = text
        parsed["missing"].remove("item_name")
    elif asking == "quantity":
        import re
        num_match = re.search(r'(\d+(?:\.\d+)?)', text)
        if num_match:
            parsed["quantity"] = float(num_match.group(1))
            parsed["missing"].remove("quantity")
    elif asking == "unit":
        parsed["unit"] = text.lower()
        parsed["missing"].remove("unit")
    elif asking == "price":
        import re
        price_match = re.search(r'(\d+(?:\.\d+)?)', text)
        if price_match:
            parsed["price"] = float(price_match.group(1))
            parsed["missing"].remove("price")

    return await _nb_ask_missing(update, context, parsed)

async def nb_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    await send(update, db.msg(username, "nb_edit_prompt"),
               [["Remove Last Item", "Clear List", "Cancel Edit"]])
    # Using NB_INPUT to catch the edit commands as regular text for simplicity
    return NB_INPUT

async def nb_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    items = context.user_data.get("nb_items", [])

    if not items:
        await send(update, "No items added.")
        await show_main_menu(update, context)
        return ConversationHandler.END

    await send(update, "Enter discount AMOUNT (and show physical button to skip):", [["Skip"]])
    return NB_DISCOUNT

async def nb_discount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    discount = 0.0
    if text.lower() != "skip":
        try:
            discount = float(text)
        except ValueError:
            discount = 0.0

    context.user_data["nb_discount"] = discount
    customer = context.user_data.get("nb_customer", {})
    context.user_data["nb_old_extra_balance"] = customer.get("extra_balance", 0.0)

    await send(update, "Select payment type:", [["Cash", "Online", "Udhaar"]])
    return NB_PAYMENT

async def nb_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().lower()

    if "udhaar" in text or "उधार" in text:
        context.user_data["nb_payment_type"] = "udhaar"
    elif "online" in text:
        context.user_data["nb_payment_type"] = "online"
    else:
        context.user_data["nb_payment_type"] = "cash"

    return await _nb_check_notes(update, context)

async def _nb_check_notes(update, context):
    username = get_user(context)
    settings = db.get_settings(username)

    if settings.get("nb_notes", 1) == 1:
        await send(update, "Enter bill notes (or 'None' to skip):", [["None"]])
        return NB_NOTES
    else:
        context.user_data["nb_notes_text"] = ""
        return await _nb_save(update, context)

async def nb_notes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text.lower() == "none":
        text = ""
    context.user_data["nb_notes_text"] = text
    return await _nb_save(update, context)

async def _nb_save(update, context):
    username = get_user(context)
    items = context.user_data.get("nb_items", [])
    customer = context.user_data.get("nb_customer")
    discount = context.user_data.get("nb_discount", 0.0)
    old_extra_balance = context.user_data.get("nb_old_extra_balance", 0.0)
    payment_type = context.user_data.get("nb_payment_type", "cash")
    is_udhaar = "udhaar" in payment_type
    notes = context.user_data.get("nb_notes_text", "")

    total_amount = 0.0

    # 1. Update stock and calculate subtotal
    direction = engine.resolve_direction(username, customer["id"])
    txn_type = direction["txn_type"]

    for item in items:
        product_name = item["item_name"]
        product = db.find_product_by_name(username, product_name)
        if not product:
            pid = db.add_product(username, product_name, 0)
            product = db.get_product(username, pid)

        qty = item["quantity"]
        price_per_unit = item["price"]
        item_total = float(qty) * float(price_per_unit)
        total_amount += item_total

        if txn_type == "income":
            db.update_stock(username, product["id"], -float(qty))
        else:
            db.update_stock(username, product["id"], float(qty))

    # 2. Apply discount and extra balance
    after_discount = max(0.0, total_amount - discount)
    total_to_pay = max(0.0, after_discount - old_extra_balance)

    discount_applied = total_amount - after_discount
    extra_balance_used = after_discount - total_to_pay

    # 3. Save a single summarized transaction
    description = ", ".join(f"{item['item_name']} {item['quantity']}{item.get('unit', '')}" for item in items)
    description += f" | Discount: {discount_applied} | Extra Bal Used: {extra_balance_used} | Payment: {payment_type.title()}"
    if notes:
        description += f" | Notes: {notes}"

    txn = engine.build_transaction(
        username=username,
        amount=total_to_pay,
        description=description,
        customer_id=customer["id"],
        customer_name=customer["name"],
        is_udhaar=is_udhaar,
        product_name="Bill",
        quantity=1
    )
    db.add_transaction(username, txn)

    # 4. Update Udhaar and Extra Balance
    if is_udhaar:
        db.update_customer_balance(username, customer["id"], txn["balance_delta"])

    if extra_balance_used > 0:
        db.update_customer_extra_balance(username, customer["id"], -extra_balance_used)
        offset_txn = engine.build_transaction(
            username=username,
            amount=extra_balance_used,
            description="Extra Balance Offset",
            customer_id=customer["id"],
            customer_name=customer["name"],
            is_udhaar=False,
            product_name="Offset",
            quantity=0
        )
        db.add_transaction(username, offset_txn)

    # 5. Format Bill
    org = db.get_org(username)
    org_name = org.get("name")
    if not org_name:
        org_name = username
    org_name = org_name.upper()

    bill_text = f"*{org_name}*\n"
    bill_text += f"Billed to :- {customer['name']}\n"
    bill_text += f"Date :- {datetime.now().strftime('%d-%m-%Y')}\n\n"

    for i, item in enumerate(items, 1):
        item_total = float(item['quantity']) * float(item['price'])
        unit = item.get('unit')
        qty_str = f"{item['quantity']}{unit}" if unit else f"{item['quantity']}"
        bill_text += f"{i}. {item['item_name']}    {qty_str}    ₹{float(item['price']):.2f}    ₹{item_total:.2f}\n"

    bill_text += f"\nDiscounted Amount :- ₹{discount_applied}\n"
    bill_text += f"Old Extra Balance :- ₹{extra_balance_used}\n"
    bill_text += "────────────────────────────────\n"
    bill_text += f"Total to Pay :- ₹{total_to_pay}"

    await send(update, bill_text)

    safe_clear(context)
    await show_main_menu(update, context)
    return ConversationHandler.END

# ── App ───────────────────────────────────────────────────────────────────────



async def settings_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    username = get_user(context)
    if not username:
        return

    if data == "settings_exit":
        await query.message.delete()
        await show_main_menu(update, context)
        return

    elif data == "settings_back_main":
        await query.message.edit_text(
            db.msg(username, "settings_main_menu"),
            reply_markup=get_settings_main_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_form_customize":
        await query.message.edit_text(
            db.msg(username, "settings_form_customize"),
            reply_markup=get_settings_form_customize_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_nc_form":
        await query.message.edit_text(
            db.msg(username, "settings_nc_form"),
            reply_markup=get_settings_nc_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_nb_form":
        await query.message.edit_text(
            db.msg(username, "settings_nb_form"),
            reply_markup=get_settings_nb_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_tr_form":
        await query.message.edit_text(
            db.msg(username, "settings_tr_form"),
            reply_markup=get_settings_tr_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_notifications":
        await query.message.edit_text(
            db.msg(username, "settings_notifications"),
            reply_markup=get_settings_notif_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_language":
        current_lang = db.get_language(username)
        lang_display = {"en": "English", "hi": "हिंदी", "mr": "मराठी"}.get(current_lang, current_lang)
        await query.message.edit_text(
            db.msg(username, "settings_language", current_language=lang_display),
            reply_markup=get_settings_language_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_security":
        await query.message.edit_text(
            db.msg(username, "settings_security"),
            reply_markup=get_settings_security_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_profile":
        org = db.get_org(username)
        text = "⚙️ *Business Profile*\n\nName  : {}\nPhone : {}\nGSTIN : {}".format(
            org.get("name", ""), org.get("phone", ""), org.get("gstin", "") or "Not set"
        )
        await query.message.edit_text(
            text,
            reply_markup=get_settings_profile_keyboard(username),
            parse_mode="Markdown"
        )

    elif data == "settings_about":
        u_record = None
        with db.get_db() as conn:
            c = conn.cursor()
            c.execute("SELECT created_at FROM users WHERE username = ?", (username,))
            u_record = c.fetchone()

        created_at = "Unknown"
        if u_record and u_record["created_at"]:
            try:
                from datetime import datetime
                dt = datetime.fromisoformat(u_record["created_at"])
                created_at = dt.strftime("%B %Y")
            except:
                created_at = u_record["created_at"]

        await query.message.edit_text(
            db.msg(username, "settings_about", username=username, created_at=created_at),
            reply_markup=get_settings_about_keyboard(username),
            parse_mode="Markdown"
        )

    elif data.startswith("toggle_"):
        key = data.replace("toggle_", "")
        settings = db.get_settings(username)
        new_val = 0 if settings.get(key, 1) else 1
        db.update_setting(username, key, new_val)

        # Determine which keyboard to refresh
        if key.startswith("nc_"):
            keyboard = get_settings_nc_keyboard(username)
        elif key.startswith("nb_"):
            keyboard = get_settings_nb_keyboard(username)
        elif key.startswith("tr_"):
            keyboard = get_settings_tr_keyboard(username)
        elif key.startswith("notif_"):
            keyboard = get_settings_notif_keyboard(username)

        await query.edit_message_reply_markup(reply_markup=keyboard)

    elif data.startswith("restore_"):
        section = data.replace("restore_", "")
        if section == "nc": db.reset_section_defaults(username, "newcustomer")
        elif section == "nb": db.reset_section_defaults(username, "newbill")
        elif section == "tr": db.reset_section_defaults(username, "transaction")
        elif section == "notifications": db.reset_section_defaults(username, "notifications")

        # Refresh UI
        if section == "nc":
            keyboard = get_settings_nc_keyboard(username)
        elif section == "nb":
            keyboard = get_settings_nb_keyboard(username)
        elif section == "tr":
            keyboard = get_settings_tr_keyboard(username)
        elif section == "notifications":
            keyboard = get_settings_notif_keyboard(username)

        await query.edit_message_reply_markup(reply_markup=keyboard)

    elif data.startswith("save_"):
        section = data.replace("save_", "")
        await query.message.edit_text(
            db.msg(username, "settings_saved") + "\n\n" + db.msg(username, "settings_form_customize"),
            reply_markup=get_settings_form_customize_keyboard(username) if section != "notifications" else get_settings_main_keyboard(username),
            parse_mode="Markdown"
        )

    elif data.startswith("lang_"):
        lang = data.replace("lang_", "")
        db.set_language(username, lang)

        current_lang = db.get_language(username)
        lang_display = {"en": "English", "hi": "हिंदी", "mr": "मराठी"}.get(current_lang, current_lang)

        await query.message.edit_text(
            db.msg(username, "settings_saved") + f"\n\n" + db.msg(username, "settings_language", current_language=lang_display),
            reply_markup=get_settings_language_keyboard(username),
            parse_mode="Markdown"
        )


# ── Change Password ──────────────────────────────────────────────────────────

async def cp_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()
    username = get_user(context)
    await update.callback_query.message.reply_text(db.msg(username, "enter_current_password"))
    return CP_CURRENT

async def cp_current(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    password = update.message.text.strip()
    if not db.login(username, password):
        await send(update, db.msg(username, "password_wrong_current"))
        await show_main_menu(update, context)
        return ConversationHandler.END
    await send(update, db.msg(username, "enter_new_password"))
    return CP_NEW

async def cp_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    password = update.message.text.strip()

    # Validate password: 8 chars, min 1 letter, min 1 number, no special chars
    import re
    if len(password) < 8 or not re.match(r"^[a-zA-Z0-9]+$", password) or not re.search(r"[a-zA-Z]", password) or not re.search(r"[0-9]", password):
        await send(update, db.msg(username, "invalid_new_password"))
        return CP_NEW

    context.user_data["cp_new"] = password
    await send(update, db.msg(username, "confirm_new_password"))
    return CP_CONFIRM

async def cp_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    confirm = update.message.text.strip()

    if confirm != context.user_data["cp_new"]:
        await send(update, db.msg(username, "password_mismatch"))
        return CP_NEW

    # Update password in DB
    import hashlib
    with db.get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET password = ? WHERE username = ?", (hashlib.sha256(confirm.encode()).hexdigest(), username.lower()))
        conn.commit()

    await send(update, db.msg(username, "password_changed"))

    keyboard = get_settings_security_keyboard(username)
    await send(update, db.msg(username, "settings_security"), [[]]) # remove reply keyboard if any
    await update.message.reply_text(db.msg(username, "settings_security"), reply_markup=keyboard, parse_mode="Markdown")

    return ConversationHandler.END

async def interrupt_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = context.user_data.get("username")
    safe_clear(context)

    cmd_text = update.message.text.split()[0]
    await send(update, f"⚠️ Interrupted. Your previous action was cancelled and data was wiped. Please tap {cmd_text} again to proceed.")

    if username:
        await show_main_menu(update, context)

    return ConversationHandler.END


async def unknown_text_fallback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = get_user(context)
    if username:
        await send(update, "Invalid input. Please use the menu options.")
        await show_main_menu(update, context)
    else:
        await send(update, "Invalid input. Please /start to begin.")


# ── Scheduled Jobs ───────────────────────────────────────────────────────────

async def job_daily_summary(context: ContextTypes.DEFAULT_TYPE):
    # This is a placeholder job logic that checks settings before sending notification
    pass
    # In a real impl, we'd loop users:
    # username = ...
    # settings = db.get_settings(username)
    # if settings.get("notif_daily", 1) == 1:
    #     send(..., "Daily summary...")

async def job_weekly_summary(context: ContextTypes.DEFAULT_TYPE):
    pass

async def job_monthly_summary(context: ContextTypes.DEFAULT_TYPE):
    pass

async def job_low_stock(context: ContextTypes.DEFAULT_TYPE):
    pass

async def job_udhaar_overdue(context: ContextTypes.DEFAULT_TYPE):
    pass

async def job_credit_limit(context: ContextTypes.DEFAULT_TYPE):
    pass


# ── Admin Panel ─────────────────────────────────────────────────────────────

async def admin_trigger(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text == ADMIN_KEY:
        if update.effective_user.id != ADMIN_TELEGRAM_ID:
            return ConversationHandler.END  # Ignore completely
        return await show_admin_panel(update, context)
    return ConversationHandler.END

async def show_admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("System Status", callback_data="admin_system_status")],
        [InlineKeyboardButton("User Management", callback_data="admin_user_management")],
        [InlineKeyboardButton("Password Reset", callback_data="admin_password_reset")],
        [InlineKeyboardButton("Analytics", callback_data="admin_analytics")],
        [InlineKeyboardButton("System Actions", callback_data="admin_system_actions")],
        [InlineKeyboardButton("Whitelist", callback_data="admin_whitelist")],
        [InlineKeyboardButton("Suspend User", callback_data="admin_suspend_user")],
        [InlineKeyboardButton("Exit Admin", callback_data="admin_exit")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    msg = "🔐 *Admin Panel*"
    if update.callback_query:
        await update.callback_query.message.edit_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    else:
        await update.message.reply_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    return ADMIN_PANEL

async def admin_panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "admin_exit":
        await query.message.delete()
        if get_user(context):
            await show_main_menu(update, context)
        return ConversationHandler.END

    elif data == "admin_system_status":
        mem = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.1)

        # Calculate uptime
        global START_TIME
        try:
            uptime = datetime.now() - START_TIME
        except NameError:
            START_TIME = datetime.now()
            uptime = timedelta(0)

        status_msg = f"🖥 *System Status*\n\nRAM: {mem.percent}%\nCPU: {cpu}%\nUptime: {str(uptime).split('.')[0]}"
        keyboard = [[InlineKeyboardButton("Back", callback_data="admin_back")]]
        await query.message.edit_text(status_msg, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
        return ADMIN_PANEL

    elif data == "admin_user_management":
        total_users = db.get_total_users()
        active_users = db.get_active_users_count()
        all_users = db.get_all_users()

        lines = [f"👥 *User Management*\n",
                 f"Total Users: {total_users}",
                 f"Active Users (have logged in): {active_users}\n",
                 "User List:"]
        for u in all_users:
            lines.append(f"• {u['username']} (ID: {u['telegram_id']})")

        text = "\n".join(lines)
        if len(text) > 4000:
            text = text[:4000] + "... (truncated)"

        keyboard = [[InlineKeyboardButton("Back", callback_data="admin_back")]]
        await query.message.edit_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
        return ADMIN_PANEL

    elif data == "admin_password_reset":
        context.user_data["admin_action"] = "password_reset"
        keyboard = [[InlineKeyboardButton("Cancel", callback_data="admin_back")]]
        await query.message.edit_text("Enter username for password reset:", reply_markup=InlineKeyboardMarkup(keyboard))
        return ADMIN_ACTION

    elif data == "admin_whitelist":
        context.user_data["admin_action"] = "whitelist"
        keyboard = [[InlineKeyboardButton("Cancel", callback_data="admin_back")]]
        await query.message.edit_text("Enter username to toggle whitelist status:", reply_markup=InlineKeyboardMarkup(keyboard))
        return ADMIN_ACTION

    elif data == "admin_suspend_user":
        context.user_data["admin_action"] = "suspend_user"
        keyboard = [[InlineKeyboardButton("Cancel", callback_data="admin_back")]]
        await query.message.edit_text("Enter username to toggle suspend status:", reply_markup=InlineKeyboardMarkup(keyboard))
        return ADMIN_ACTION

    elif data == "admin_back":
        return await show_admin_panel(update, context)

    else:
        keyboard = [[InlineKeyboardButton("Back", callback_data="admin_back")]]
        await query.message.edit_text("Feature not implemented yet.", reply_markup=InlineKeyboardMarkup(keyboard))
        return ADMIN_PANEL

async def admin_action_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    action = context.user_data.get("admin_action")

    if text.lower() == "/cancel" or text.lower() == "cancel":
        return await show_admin_panel(update, context)

    if action == "password_reset":
        if not db.user_exists(text):
            await send(update, "User not found. Try again or /cancel.")
            return ADMIN_ACTION

        # Generate 8 char password
        chars = string.ascii_letters + string.digits
        temp_pwd = ''.join(random.choice(chars) for _ in range(8))
        expiry = (datetime.now() + timedelta(minutes=20)).isoformat()

        db.set_temp_password(text, temp_pwd, expiry)
        await send(update, f"✅ Temporary password set for {text}:\n`{temp_pwd}`\n\nValid for 20 minutes.", parse_mode="Markdown")
        return await show_admin_panel(update, context)

    elif action == "whitelist":
        if not db.user_exists(text):
            await send(update, "User not found. Try again or /cancel.")
            return ADMIN_ACTION

        current = db.is_whitelisted(text)
        db.set_whitelisted(text, 0 if current else 1)
        status = "removed from" if current else "added to"
        await send(update, f"✅ User {text} {status} whitelist.")
        return await show_admin_panel(update, context)

    elif action == "suspend_user":
        if not db.user_exists(text):
            await send(update, "User not found. Try again or /cancel.")
            return ADMIN_ACTION

        current = db.is_suspended(text)
        db.set_suspended(text, 0 if current else 1)
        status = "unsuspended" if current else "suspended"
        await send(update, f"✅ User {text} has been {status}.")
        return await show_admin_panel(update, context)

    return ADMIN_ACTION

START_TIME = datetime.now()

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("start", start), MessageHandler(filters.Regex(f"^{re.escape(ADMIN_KEY)}$"), admin_trigger)],
        states={
            LANG_SELECT: [MessageHandler(filters.TEXT & ~filters.COMMAND, lang_select)],
            AUTH_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, auth_choice)],
            LOGIN_USER:  [MessageHandler(filters.TEXT & ~filters.COMMAND, login_user)],
            LOGIN_PASS:  [MessageHandler(filters.TEXT & ~filters.COMMAND, login_pass)],
            SU_PHONE:    [MessageHandler(filters.TEXT & ~filters.COMMAND, su_phone)],
            SU_EMAIL:    [MessageHandler(filters.TEXT & ~filters.COMMAND, su_email)],
            SU_ORG:      [MessageHandler(filters.TEXT & ~filters.COMMAND, su_org)],
            SU_STATE:    [MessageHandler(filters.TEXT & ~filters.COMMAND, su_state)],
            SU_CITY:     [MessageHandler(filters.TEXT & ~filters.COMMAND, su_city)],
            SU_PASS:     [MessageHandler(filters.TEXT & ~filters.COMMAND, su_pass)],
            SU_CATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, su_category)],
            ADMIN_PANEL: [CallbackQueryHandler(admin_panel_callback)],
            ADMIN_ACTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_action_input)]
        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[CallbackQueryHandler(cp_start, pattern="^settings_change_password$")],
        states={
            CP_CURRENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, cp_current)],
            CP_NEW: [MessageHandler(filters.TEXT & ~filters.COMMAND, cp_new)],
            CP_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, cp_confirm)]

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(CallbackQueryHandler(settings_callback_handler, pattern="^(settings_(?!edit_profile$|change_password$)|toggle_|restore_|save_|lang_)"))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("settings", settings_start),
            MessageHandler(filters.Regex(r"^/settings(\s|$)"), settings_start),
            CallbackQueryHandler(st_edit_profile, pattern="^settings_edit_profile$")
        ],
        states={
            ST_NAME:     [MessageHandler(filters.TEXT & ~filters.COMMAND, st_name)],
            ST_PHONE:    [MessageHandler(filters.TEXT & ~filters.COMMAND, st_phone)],
            ST_GST:      [MessageHandler(filters.TEXT & ~filters.COMMAND, st_gst)],
            ST_GSTIN:    [MessageHandler(filters.TEXT & ~filters.COMMAND, st_gstin)],
            ST_CATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, st_category)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("newcustomer", nc_start),
            MessageHandler(filters.Regex(r"^/newcustomer(\s|$)"), nc_start)
        ],
        states={
            NC_NAME:  [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_name)],
            NC_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_phone)],
            NC_TYPE:  [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_type)],
            NC_GST:   [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_gst)],
            NC_UDHAR: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_udhar)],
            NC_EXTRA_BALANCE: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_extra_balance)],
            NC_UDHAR_LIMIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_udhar_limit)],
            NC_PREVIEW: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_preview)],
            NC_CANCEL_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_cancel_confirm)],
            NC_EDIT_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_edit_choice)],
            NC_EDIT_FIELD: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_edit_field)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("transaction", tr_start),
            MessageHandler(filters.Regex(r"^/transaction(\s|$)"), tr_start)
        ],
        states={
            TR_INPUT:             [MessageHandler(filters.TEXT & ~filters.COMMAND, tr_input)],
            TR_MISSING:           [MessageHandler(filters.TEXT & ~filters.COMMAND, tr_missing)],
            TR_INLINE_CUST_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, tr_inline_cust_phone)],
            TR_INLINE_CUST_TYPE:  [MessageHandler(filters.TEXT & ~filters.COMMAND, tr_inline_cust_type)],
            TR_STOCK_CONFIRM:     [MessageHandler(filters.TEXT & ~filters.COMMAND, tr_stock_confirm)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("newbill", nb_start),
            MessageHandler(filters.Regex(r"^/newbill(\s|$)"), nb_start)
        ],
        states={
            NB_CUST_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_cust_name)],
            NB_NEW_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_new_phone)],
            NB_NEW_TYPE:  [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_new_type)],
            NB_INPUT:     [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_input)],
            NB_MISSING:   [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_missing)],
            NB_DISCOUNT:  [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_discount)],
            NB_PAYMENT:   [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_payment)],
            NB_NOTES:     [MessageHandler(filters.TEXT & ~filters.COMMAND, nb_notes)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("inventory", inventory_start),
            MessageHandler(filters.Regex(r"^/inventory(\s|$)"), inventory_start)
        ],
        states={
            INV_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, inv_choice)],
            INV_NAME:   [MessageHandler(filters.TEXT & ~filters.COMMAND, inv_name)],
            INV_STOCK:  [MessageHandler(filters.TEXT & ~filters.COMMAND, inv_stock)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("settle", settle_start),
            MessageHandler(filters.Regex(r"^/settle(\s|$)"), settle_start)
        ],
        states={
            SETTLE_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, settle_id)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("customers", customers_start),
            CommandHandler("customer", customers_start),
            MessageHandler(filters.Regex(r"^/customers(\s|$)"), customers_start),
            MessageHandler(filters.Regex(r"^/customer(\s|$)"), customers_start)
        ],
        states={
            CU_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, cu_type_choice)],
            CU_LIST: [MessageHandler(filters.Regex(r"^/(?!(cancel|start|settings|newcustomer|transaction|newbill|inventory|settle|customers|customer|report|ledger|udhaar|logout)(?:\s|$)).*$"), cu_list_select)],
            CU_DETAIL: [MessageHandler(filters.TEXT & ~filters.COMMAND, cu_detail_action)],
            CU_EDIT_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, cu_edit_choice)],
            CU_EDIT_FIELD: [MessageHandler(filters.TEXT & ~filters.COMMAND, cu_edit_field)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(CommandHandler("report",      report))
    app.add_handler(MessageHandler(filters.Regex(r"^/report(\s|$)"), report))

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("ledger", ledger_start),
            MessageHandler(filters.Regex(r"^/ledger(\s|$)"), ledger_start)
        ],
        states={
            LD_CUST_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, ledger_customer)],

        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.COMMAND, interrupt_handler)],
        allow_reentry=True
    ))

    app.add_handler(CommandHandler("udhaar",      udhaar))
    app.add_handler(MessageHandler(filters.Regex(r"^/udhaar(\s|$)"), udhaar))

    app.add_handler(CommandHandler("logout",      logout))
    app.add_handler(MessageHandler(filters.Regex(r"^/logout(\s|$)"), logout))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown_text_fallback))


    # Setup job queue
    jq = app.job_queue
    if jq:
        # Placeholder schedules just to show the feature checks work
        # In reality, python-telegram-bot job_queue scheduling would go here:
        from datetime import time
        import pytz

        # We define them inline or mock them so they exist
        # jq.run_daily(job_daily_summary, time=time(21, 0, tzinfo=pytz.timezone('Asia/Kolkata')))
        pass

    print("🤖 Bot running... Press Ctrl+C to stop.")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
