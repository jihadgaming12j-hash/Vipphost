# ====================================================
#               MADE BY SOHAN YT AND FRUX YT
#   PRIME HOSTING SERVER v3.4 (WALLET + DEPOSIT + CODES
#   + LINK-BASED FORCE JOIN + UPLOAD REVIEW + RICH BROADCAST)
# ====================================================

import os
import sys
import sqlite3
import subprocess
import time
import random
import string
import threading
import zipfile
import shutil
import psutil
from datetime import datetime, timedelta
from telebot import TeleBot, types

# ==================== CONFIGURATION ====================
BOT_TOKEN = "88617728952:AAHcA0fpoeySnhEBWaVCtqaV53s-aHeSgvE"      # BotFather থেকে পাওয়া টোকেন
BOT_USERNAME = "Tghostvbot"       # @ ছাড়া বটের ইউজারনেম
ADMIN_ID = 8237042199                   # আপনার টেলিগ্রাম নিউমেরিক আইডি
ADMIN_USERNAME = "jihad_69xi"     # ডিফল্ট Admin Support ইউজারনেম (Admin Panel থেকে পরে পরিবর্তনযোগ্য)
CHANNEL_USERNAME = "devoloperjihad"   # ডিফল্ট Official Channel ইউজারনেম (Admin Panel থেকে পরে পরিবর্তনযোগ্য)

FREE_LIMIT = 1                         # ফ্রি ইউজার ডিফল্ট লিমিট

# গুরুত্বপূর্ণ: script যেই folder-এ থাকে, সব ডাটা (DB + bot files) সবসময়
# সেই একই folder-এর ভিতরে সেভ হবে — server/host location পরিবর্তন হলেও
# path relative না হওয়ায় পুরনো data হারিয়ে যাবে না বা 0 হয়ে যাবে না।
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(BASE_DIR, "hosting_data.db")
HOST_DIR = os.path.join(BASE_DIR, "hosted_files")       # প্রতিটি ইউজারের ফাইল hosted_files/<user_id>/ এ থাকবে
ARCHIVE_DIR = os.path.join(BASE_DIR, "user_archives")   # প্রতিটি ইউজারের সব ফাইলের ব্যাকআপ zip: user_archives/<user_id>.zip
MAX_LOG_SIZE_MB = 5                     # সর্বোচ্চ লগ ফাইল সাইজ (MB)

if not BOT_TOKEN or ":" not in BOT_TOKEN:
    print("❌ BOT_TOKEN সঠিকভাবে সেট করা নেই! সঠিক টোকেন বসিয়ে আবার চালু করুন।")
    sys.exit(1)

os.makedirs(HOST_DIR, exist_ok=True)
os.makedirs(ARCHIVE_DIR, exist_ok=True)

# In-memory state for the multi-step rich broadcast composer (single-admin use)
BROADCAST_STATE = {}

# In-memory state: admin_id -> bot_id, set while the admin has clicked
# "♻️ Rewrite File" on a bot and we're waiting for them to send the
# replacement .py/.zip file.
ADMIN_REWRITE_STATE = {}

# In-memory state: admin_id -> True while waiting for a username/user id
# to search for in the "🔍 Search User" flow.
ADMIN_SEARCH_STATE = {}
ADMIN_CHAT_TARGET = {}          # admin_id -> user_id, when admin has an open live-chat session with a user
USER_IN_ADMIN_CHAT = set()      # set of user_ids currently in an open live-chat session with admin

# ==================== PER-USER ZIP ARCHIVE ====================
def sync_user_zip(user_id):
    """Rebuilds user_archives/<user_id>.zip from everything currently in
    hosted_files/<user_id>/ (all .py files + their .log files). This runs
    every time a user uploads or deletes a bot, so the zip always mirrors
    exactly what that user currently has hosted — nothing from any other
    user is ever included. Only the bot owner/admin can reach these zips
    (via the admin panel), same access level as the existing 'View File'
    button already had."""
    user_dir = os.path.join(HOST_DIR, str(user_id))
    zip_path = os.path.join(ARCHIVE_DIR, f"{user_id}.zip")

    if not os.path.isdir(user_dir) or not os.listdir(user_dir):
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except Exception:
                pass
        return None

    try:
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for fname in os.listdir(user_dir):
                fpath = os.path.join(user_dir, fname)
                if os.path.isfile(fpath):
                    zf.write(fpath, arcname=fname)
        return zip_path
    except Exception as e:
        print(f"⚠️ sync_user_zip failed for user {user_id}: {e}")
        return None

# ==================== ZIP-BASED BOT UPLOAD (main.py + requirements.txt etc) ====================
# Priority order used to auto-detect the entry point inside an uploaded zip.
ENTRY_FILE_CANDIDATES = ["main.py", "bot.py", "app.py", "run.py", "start.py"]

def _safe_folder_name(raw_name):
    """Turns an uploaded zip's filename into a safe folder name."""
    base = os.path.splitext(raw_name)[0]
    base = "".join(c for c in base if c.isalnum() or c in ("-", "_", ".", " ")).strip()
    base = base.replace(" ", "_")
    return base or f"botzip_{int(time.time())}"

def _find_entry_file(bot_dir):
    """Auto-detects the entry/main file inside an extracted zip project.
    Checks top-level first (in ENTRY_FILE_CANDIDATES priority order), then
    falls back to a nested search, and finally to a lone top-level .py file
    if nothing from the candidate list is found."""
    for name in ENTRY_FILE_CANDIDATES:
        top_candidate = os.path.join(bot_dir, name)
        if os.path.isfile(top_candidate):
            return top_candidate

    for name in ENTRY_FILE_CANDIDATES:
        for root, _dirs, files in os.walk(bot_dir):
            if name in files:
                return os.path.join(root, name)

    # Fallback: exactly one .py file sitting at the top level of the project
    top_py_files = [
        f for f in os.listdir(bot_dir)
        if f.lower().endswith(".py") and os.path.isfile(os.path.join(bot_dir, f))
    ]
    if len(top_py_files) == 1:
        return os.path.join(bot_dir, top_py_files[0])

    return None

def extract_zip_bot(user_id, zip_bytes, zip_filename, folder_name_override=None):
    """Extracts an uploaded .zip (which should contain main.py/bot.py/app.py,
    and optionally requirements.txt + other supporting files) into its own
    dedicated folder under hosted_files/<user_id>/<zip_name>/, so multiple
    zip-based bots never collide with each other's files.

    `folder_name_override`, when given, forces the destination folder name
    (used on admin rewrite so the project keeps living at the same path
    tied to the ORIGINAL uploaded filename, regardless of what filename
    the replacement zip itself has).

    Returns (entry_filepath, install_log, error). On success `error` is
    None and `entry_filepath` points at the detected entry file (main.py /
    bot.py / app.py / etc). On failure entry_filepath is None and `error`
    is a human-readable message."""
    user_dir = os.path.join(HOST_DIR, str(user_id))
    os.makedirs(user_dir, exist_ok=True)

    folder_name = folder_name_override or _safe_folder_name(zip_filename)
    bot_dir = os.path.join(user_dir, folder_name)

    # Fresh extraction — wipe any previous contents for this same zip name
    if os.path.isdir(bot_dir):
        try:
            shutil.rmtree(bot_dir)
        except Exception:
            pass
    os.makedirs(bot_dir, exist_ok=True)

    tmp_zip_path = os.path.join(user_dir, f"_tmp_{folder_name}_{int(time.time())}.zip")
    try:
        with open(tmp_zip_path, 'wb') as f:
            f.write(zip_bytes)

        with zipfile.ZipFile(tmp_zip_path, 'r') as zf:
            # Zip-slip protection — compare both sides as absolute paths,
            # otherwise a relative bot_dir can never "start with" its own
            # abspath and every zip gets wrongly rejected.
            bot_dir_abs = os.path.abspath(bot_dir)
            for member in zf.namelist():
                member_path = os.path.abspath(os.path.join(bot_dir_abs, member))
                if not (member_path == bot_dir_abs or member_path.startswith(bot_dir_abs + os.sep)):
                    return None, None, "❌ **Unsafe zip content detected — অ্যাবর্ট করা হয়েছে।**"
            zf.extractall(bot_dir)
    except zipfile.BadZipFile:
        try:
            shutil.rmtree(bot_dir, ignore_errors=True)
        except Exception:
            pass
        return None, None, "❌ **Invalid/Corrupted .zip file।**"
    except Exception as e:
        try:
            shutil.rmtree(bot_dir, ignore_errors=True)
        except Exception:
            pass
        return None, None, f"❌ **Zip extract করতে সমস্যা হয়েছে:** `{str(e)}`"
    finally:
        try:
            os.remove(tmp_zip_path)
        except Exception:
            pass

    # If the zip wrapped everything inside one single sub-folder
    # (e.g. myproject/main.py, myproject/requirements.txt), flatten it
    # up one level so main.py ends up directly inside bot_dir.
    entries = [e for e in os.listdir(bot_dir) if not e.startswith("__MACOSX")]
    if len(entries) == 1 and os.path.isdir(os.path.join(bot_dir, entries[0])):
        inner = os.path.join(bot_dir, entries[0])
        for item in os.listdir(inner):
            shutil.move(os.path.join(inner, item), os.path.join(bot_dir, item))
        try:
            os.rmdir(inner)
        except Exception:
            pass

    # Locate the entry file: main.py / bot.py / app.py / etc (top-level
    # preferred, then nested, then a lone top-level .py as last resort)
    main_path = _find_entry_file(bot_dir)

    if not main_path:
        shutil.rmtree(bot_dir, ignore_errors=True)
        return None, None, (
            "❌ **Zip এর ভেতরে entry file পাওয়া যায়নি।** zip এ অবশ্যই "
            "`main.py`, `bot.py`, `app.py`, `run.py` বা `start.py`-এর "
            "একটি থাকতে হবে।"
        )

    # Best-effort auto-install of requirements.txt, if present next to main.py
    install_log = None
    req_path = os.path.join(os.path.dirname(main_path), "requirements.txt")
    if os.path.isfile(req_path):
        try:
            res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", req_path],
                capture_output=True, text=True, timeout=180
            )
            install_log = (res.stdout + "\n" + res.stderr)[-1500:]
        except Exception as e:
            install_log = f"⚠️ requirements.txt install failed: {e}"

    return main_path, install_log, None

# ⚡ Multi-Threaded Bot Instance (8 Workers — safer with SQLite than 50)
bot = TeleBot(BOT_TOKEN, threaded=True, num_threads=8)

# ==================== BUTTON STYLE HELPER (Bot API 9.4+) ====================
# Force-inject the 'style' field into the outgoing JSON regardless of what
# the installed pyTelegramBotAPI version's InlineKeyboardButton natively
# supports. This works on ANY pyTelegramBotAPI version because we override
# to_dict()/to_json() ourselves instead of relying on the library's own
# field list — so it always reaches Telegram's servers correctly.
class _StyledButton(types.InlineKeyboardButton):
    def to_dict(self):
        d = super().to_dict()
        style = getattr(self, "_forced_style", None)
        if style:
            d["style"] = style
        return d

    def to_json(self):
        import json as _json
        return _json.dumps(self.to_dict())

def md_escape(text):
    """Escapes Telegram legacy-Markdown special chars (_ * ` [) so that
    user-controlled text (first_name, username, filenames, etc.) can be
    safely embedded inside a Markdown-formatted message without breaking
    entity parsing (which otherwise causes the WHOLE message to silently
    fail to send)."""
    if text is None:
        return ""
    text = str(text)
    text = text.replace("\\", "\\\\")
    for ch in ("_", "*", "`", "["):
        text = text.replace(ch, "\\" + ch)
    return text

def mk_btn(text, callback_data=None, url=None, style=None):
    kwargs = {}
    if callback_data is not None:
        kwargs['callback_data'] = callback_data
    if url is not None:
        kwargs['url'] = url
    btn = _StyledButton(text, **kwargs)
    if style:
        btn._forced_style = style
    return btn

SUCCESS = "success"
DANGER = "danger"
PRIMARY = "primary"
STYLE_CHOICES = [PRIMARY, SUCCESS, DANGER]  # used to cycle broadcast button colors

# ==================== FAST DATABASE SETUP ====================
def get_db():
    conn = sqlite3.connect(DB_FILE, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    return conn

def safe_add_column(cursor, table, coldef):
    try:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {coldef}")
    except Exception:
        pass

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            first_name TEXT DEFAULT '',
            username TEXT DEFAULT '',
            is_prime INTEGER DEFAULT 0,
            prime_expire TEXT DEFAULT NULL,
            bot_limit INTEGER DEFAULT 2,
            balance INTEGER DEFAULT 0,
            banned INTEGER DEFAULT 0,
            reminded_expire INTEGER DEFAULT 0,
            referred_by INTEGER DEFAULT NULL,
            referral_count INTEGER DEFAULT 0,
            referral_bonus_paid INTEGER DEFAULT 0
        )
    """)
    safe_add_column(cursor, "users", "referral_bonus_paid INTEGER DEFAULT 0")
    # ---- Free-plan time tracking: total seconds a FREE (non-prime) user
    # has spent hosting bots, counted against the admin-configured global
    # free-plan time limit (days/hours/minutes) ----
    safe_add_column(cursor, "users", "free_seconds_used INTEGER DEFAULT 0")
    # ---- Free-plan WALL-CLOCK timer: starts the moment a free user hosts
    # their first bot, and keeps running continuously afterwards — even if
    # they stop or delete that bot. Only resets when they buy/receive a
    # Prime plan. ----
    safe_add_column(cursor, "users", "free_timer_started_at TEXT DEFAULT NULL")
    safe_add_column(cursor, "users", "free_time_notified INTEGER DEFAULT 0")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS hosted_bots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            filename TEXT,
            filepath TEXT,
            logpath TEXT,
            pid INTEGER DEFAULT NULL,
            status TEXT DEFAULT 'stopped',
            auto_guard INTEGER DEFAULT 1,
            locked INTEGER DEFAULT 0
        )
    """)
    # ---- Upload review workflow columns ----
    safe_add_column(cursor, "hosted_bots", "upload_status TEXT DEFAULT 'approved'")
    safe_add_column(cursor, "hosted_bots", "review_chat_id TEXT DEFAULT NULL")
    safe_add_column(cursor, "hosted_bots", "review_msg_id INTEGER DEFAULT NULL")
    # ---- Soft-delete: when a USER deletes a bot, the file stays saved on
    # disk/DB (archived) so the admin can still access it via the user's
    # zip/file list. Only an admin's own delete permanently removes it.
    safe_add_column(cursor, "hosted_bots", "deleted_by_user INTEGER DEFAULT 0")
    # ---- Original filename lock: the exact name the USER used when they
    # first uploaded the file/zip. This never changes, even when the admin
    # rewrites/replaces the hosted file's content later.
    safe_add_column(cursor, "hosted_bots", "original_filename TEXT DEFAULT NULL")
    # One-time migration for rows created before this column existed.
    cursor.execute(
        "UPDATE hosted_bots SET original_filename = filename WHERE original_filename IS NULL"
    )
    # ---- Free-plan time tracking helper column (not strictly required for
    # accounting, which is tick-based, but useful for display/debugging) ----
    safe_add_column(cursor, "hosted_bots", "started_at TEXT DEFAULT NULL")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS prime_codes (
            code TEXT PRIMARY KEY,
            tk INTEGER DEFAULT 0,
            days INTEGER DEFAULT 0,
            max_uses INTEGER DEFAULT 1,
            used_count INTEGER DEFAULT 0
        )
    """)
    safe_add_column(cursor, "prime_codes", "tk INTEGER DEFAULT 0")
    safe_add_column(cursor, "prime_codes", "max_uses INTEGER DEFAULT 1")
    safe_add_column(cursor, "prime_codes", "used_count INTEGER DEFAULT 0")

    # ---- Per-user redeem tracking: guarantees a single user can never
    # redeem the SAME code more than once, even when that code still has
    # uses left for OTHER users (max_uses > 1). ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS prime_code_redemptions (
            code TEXT,
            user_id INTEGER,
            redeemed_at TEXT,
            PRIMARY KEY (code, user_id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bots INTEGER,
            days INTEGER,
            price INTEGER,
            active INTEGER DEFAULT 1,
            plan_type TEXT DEFAULT 'standard'
        )
    """)
    safe_add_column(cursor, "plans", "plan_type TEXT DEFAULT 'standard'")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS payment_methods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            details TEXT,
            active INTEGER DEFAULT 1
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS payment_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            req_type TEXT DEFAULT 'plan',
            plan_id INTEGER,
            method TEXT,
            amount INTEGER,
            trx_id TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT,
            decided_at TEXT
        )
    """)
    safe_add_column(cursor, "payment_requests", "req_type TEXT DEFAULT 'plan'")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    # ---- Force-join channels: users must join these to use the bot ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS force_channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            active INTEGER DEFAULT 1
        )
    """)
    # link-based (supports private channels / folders); username kept for
    # backward compatibility & auto-verification when it's a public channel
    safe_add_column(cursor, "force_channels", "link TEXT DEFAULT NULL")
    safe_add_column(cursor, "force_channels", "chat_id TEXT DEFAULT NULL")
    conn.commit()
    conn.close()

init_db()

# ==================== SETTINGS HELPERS ====================
def get_setting(key, default=""):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row['value'] if row else default

def set_setting(key, value):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))
    conn.commit()
    conn.close()

def get_referral_bonus_tk():
    try:
        return int(get_setting("referral_bonus_tk", "0"))
    except Exception:
        return 0

# ---- Global FREE Plan settings (bots + days/hours/minutes hosting time) ----
def get_free_plan_config():
    """Returns (bots, days, hours, minutes) for the admin-configured global
    FREE plan limit. Falls back to FREE_LIMIT bots / unlimited time if the
    admin hasn't set anything yet."""
    try:
        bots = int(get_setting("free_plan_bots", str(FREE_LIMIT)))
    except Exception:
        bots = FREE_LIMIT
    try:
        days = int(get_setting("free_plan_days", "0"))
    except Exception:
        days = 0
    try:
        hours = int(get_setting("free_plan_hours", "0"))
    except Exception:
        hours = 0
    try:
        minutes = int(get_setting("free_plan_minutes", "0"))
    except Exception:
        minutes = 0
    return bots, days, hours, minutes

def set_free_plan_config(bots, days, hours, minutes):
    set_setting("free_plan_bots", bots)
    set_setting("free_plan_days", days)
    set_setting("free_plan_hours", hours)
    set_setting("free_plan_minutes", minutes)

def is_free_plan_enabled():
    """True (default) means non-Prime users can host bots under the Free
    Plan limits. If the admin turns this OFF, free/non-prime users cannot
    host any new bots at all until they buy a Plan."""
    return get_setting("free_plan_enabled", "1") == "1"

def set_free_plan_enabled(enabled):
    set_setting("free_plan_enabled", "1" if enabled else "0")

def get_free_plan_bots():
    return get_free_plan_config()[0]

def get_free_plan_seconds():
    """0 means UNLIMITED free hosting time (no time-based cutoff)."""
    _, days, hours, minutes = get_free_plan_config()
    return days * 86400 + hours * 3600 + minutes * 60

def _fmt_seconds(total_seconds):
    total_seconds = max(0, int(total_seconds))
    d, rem = divmod(total_seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    parts = []
    if d: parts.append(f"{d}d")
    if h: parts.append(f"{h}h")
    if m or not parts: parts.append(f"{m}m")
    return " ".join(parts)

def is_free_time_exhausted(user_id):
    """True only for a non-prime user whose free-plan wall-clock timer has
    run past the admin-configured limit. The timer starts the moment they
    first host a bot and keeps ticking continuously — stopping or deleting
    bots does NOT pause it. If the admin has left day/hour/min at 0, free
    time is unlimited and this always returns False."""
    if is_prime_user(user_id):
        return False
    limit_seconds = get_free_plan_seconds()
    if limit_seconds <= 0:
        return False
    row = get_user_row(user_id)
    started = row['free_timer_started_at'] if row else None
    if not started:
        return False
    try:
        started_dt = datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return False
    elapsed = (datetime.now() - started_dt).total_seconds()
    return elapsed >= limit_seconds

def free_time_remaining_text(user_id):
    limit_seconds = get_free_plan_seconds()
    if limit_seconds <= 0:
        return "Unlimited"
    row = get_user_row(user_id)
    started = row['free_timer_started_at'] if row else None
    if not started:
        return _fmt_seconds(limit_seconds) + " (এখনো শুরু হয়নি)"
    try:
        started_dt = datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return _fmt_seconds(limit_seconds)
    elapsed = (datetime.now() - started_dt).total_seconds()
    return _fmt_seconds(limit_seconds - elapsed)

def start_free_timer_if_needed(user_id):
    """Starts the free-plan wall-clock timer the FIRST time a free user
    hosts a bot (upload). Once started, it counts continuously in real
    time regardless of whether bots are running, stopped, or deleted —
    it never pauses. Only buying/receiving a Prime plan resets it."""
    if is_prime_user(user_id):
        return
    row = get_user_row(user_id)
    if row and not row['free_timer_started_at']:
        conn = get_db()
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            "UPDATE users SET free_timer_started_at = ? WHERE user_id = ?",
            (now_str, user_id)
        )
        conn.commit()
        conn.close()

# ---- Admin Support / Official Channel (set / change / remove) ----
def get_admin_support_username():
    """Returns current admin-support username (no @), or None if explicitly removed."""
    val = get_setting("admin_support_username", None)
    if val is None:
        return ADMIN_USERNAME
    if val == "":
        return None
    return val

def get_official_channel_link():
    """Returns current official channel link (full https://t.me/... URL,
    supports private/folder links), or None if explicitly removed."""
    val = get_setting("official_channel_link", None)
    if val is None:
        return f"https://t.me/{CHANNEL_USERNAME}"
    if val == "":
        return None
    return val

# ---- Upload review workflow settings ----
def is_auto_approve_upload():
    # Manual approval step has been removed — every upload is auto-approved.
    return True

# ==================== HELPER FUNCTIONS ====================
def register_user(user_id, first_name="", username="", ref_by=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
    exists = cursor.fetchone()
    if not exists:
        free_bots = get_free_plan_bots()
        if ref_by and ref_by != user_id:
            cursor.execute(
                "INSERT INTO users (user_id, first_name, username, bot_limit, referred_by) VALUES (?, ?, ?, ?, ?)",
                (user_id, first_name, username, free_bots, ref_by)
            )
            cursor.execute("UPDATE users SET referral_count = referral_count + 1 WHERE user_id = ?", (ref_by,))
            conn.commit()
        else:
            cursor.execute(
                "INSERT INTO users (user_id, first_name, username, bot_limit) VALUES (?, ?, ?, ?)",
                (user_id, first_name, username, free_bots)
            )
            conn.commit()
    else:
        cursor.execute("UPDATE users SET first_name = ?, username = ? WHERE user_id = ?", (first_name, username, user_id))
        conn.commit()
    conn.close()

def is_prime_user(user_id):
    if user_id == ADMIN_ID:
        return True
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT is_prime, prime_expire FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()

    if row and row['is_prime'] == 1:
        if row['prime_expire']:
            try:
                expire_date = datetime.strptime(row['prime_expire'], "%Y-%m-%d %H:%M:%S")
                if datetime.now() > expire_date:
                    cursor.execute(
                        "UPDATE users SET is_prime = 0, prime_expire = NULL, bot_limit = ? WHERE user_id = ?",
                        (get_free_plan_bots(), user_id)
                    )
                    conn.commit()
                    conn.close()
                    return False
            except Exception:
                pass
        conn.close()
        return True
    conn.close()
    return False

def get_user_row(user_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row

def is_banned(user_id):
    if user_id == ADMIN_ID:
        return False
    row = get_user_row(user_id)
    return bool(row and row['banned'] == 1)

def get_bot_limit(user_id):
    if user_id == ADMIN_ID:
        return 999
    row = get_user_row(user_id)
    return row['bot_limit'] if row and row['bot_limit'] else get_free_plan_bots()

def reset_free_time_used(user_id):
    """Clears a user's free-plan timer — called whenever they gain Prime
    status (fresh start once they upgrade). The timer will start again
    from scratch only if/when they ever host a bot while back on Free."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE users SET free_seconds_used = 0, free_timer_started_at = NULL, free_time_notified = 0 WHERE user_id = ?",
        (user_id,)
    )
    conn.commit()
    conn.close()

def add_prime_days(user_id, days):
    if days <= 0:
        return
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT prime_expire FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()

    now = datetime.now()
    if row and row['prime_expire']:
        try:
            current_expire = datetime.strptime(row['prime_expire'], "%Y-%m-%d %H:%M:%S")
            new_expire = (current_expire if current_expire > now else now) + timedelta(days=days)
        except Exception:
            new_expire = now + timedelta(days=days)
    else:
        new_expire = now + timedelta(days=days)

    expire_str = new_expire.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "UPDATE users SET is_prime = 1, prime_expire = ?, reminded_expire = 0 WHERE user_id = ?",
        (expire_str, user_id)
    )
    conn.commit()
    conn.close()
    reset_free_time_used(user_id)

def set_bot_limit(user_id, new_limit):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET bot_limit = ? WHERE user_id = ?", (new_limit, user_id))
    conn.commit()
    conn.close()

def adjust_balance(user_id, delta):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    current = row['balance'] if row else 0
    new_balance = max(0, current + delta)
    cursor.execute("UPDATE users SET balance = ? WHERE user_id = ?", (new_balance, user_id))
    conn.commit()
    conn.close()
    return new_balance

def set_ban(user_id, banned_flag):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET banned = ? WHERE user_id = ?", (banned_flag, user_id))
    conn.commit()
    conn.close()

def get_active_plans():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE active = 1 ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()
    return rows

def get_active_methods():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_methods WHERE active = 1 ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()
    return rows

def add_bot_limit(user_id, delta):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT bot_limit FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    current = row['bot_limit'] if row and row['bot_limit'] else get_free_plan_bots()
    new_limit = current + delta
    cursor.execute("UPDATE users SET bot_limit = ? WHERE user_id = ?", (new_limit, user_id))
    conn.commit()
    conn.close()
    return new_limit

# ---- ADMIN: CUSTOM PER-USER PLAN (independent of the store `plans` catalog) ----
def give_custom_plan(user_id, bots, days):
    """Grants a custom plan directly to one user: ADDS `bots` to their
    current bot limit and ADDS `days` on top of their current prime
    expiry (same additive behaviour as a normal plan purchase)."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT bot_limit FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if not row:
        free_bots = get_free_plan_bots()
        cursor.execute(
            "INSERT INTO users (user_id, bot_limit) VALUES (?, ?)",
            (user_id, free_bots)
        )
        conn.commit()
        current = free_bots
    else:
        current = row['bot_limit'] if row['bot_limit'] else get_free_plan_bots()
    new_limit = current + bots
    cursor.execute("UPDATE users SET bot_limit = ? WHERE user_id = ?", (new_limit, user_id))
    conn.commit()
    conn.close()
    if days > 0:
        add_prime_days(user_id, days)
    return new_limit

def edit_user_plan(user_id, bots, days):
    """Directly SETS (not adds) a user's bot limit and prime expiry —
    used by admin to correct/overwrite a user's current plan exactly."""
    conn = get_db()
    cursor = conn.cursor()
    if days > 0:
        expire_str = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            "UPDATE users SET bot_limit = ?, is_prime = 1, prime_expire = ?, reminded_expire = 0 WHERE user_id = ?",
            (bots, expire_str, user_id)
        )
    else:
        cursor.execute(
            "UPDATE users SET bot_limit = ?, is_prime = 0, prime_expire = NULL WHERE user_id = ?",
            (bots, user_id)
        )
    conn.commit()
    conn.close()
    if days > 0:
        reset_free_time_used(user_id)

def remove_user_plan(user_id):
    """Removes a user's current plan entirely — resets them back to the
    default free bot limit and clears their prime status/expiry."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE users SET is_prime = 0, prime_expire = NULL, bot_limit = ? WHERE user_id = ?",
        (get_free_plan_bots(), user_id)
    )
    conn.commit()
    conn.close()

# ---- FORCE-JOIN CHANNELS (now link-based; supports private/folder links) ----
def get_active_force_channels():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM force_channels WHERE active = 1 ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()
    return rows

def _resolve_channel_verify_target(ch):
    """Returns the identifier get_chat_member should use: '@username' if the
    link was a public t.me/<username> link, else the stored chat_id for
    private channels/folders, else None if unverifiable."""
    if ch['username']:
        return f"@{ch['username']}"
    if ch['chat_id']:
        return ch['chat_id']
    return None

def user_missing_channels(user_id):
    if user_id == ADMIN_ID:
        return []
    missing = []
    for ch in get_active_force_channels():
        target = _resolve_channel_verify_target(ch)
        if target is None:
            # Private link with no chat_id supplied — can't verify membership,
            # so we can't force it. Skip rather than lock users out forever.
            continue
        try:
            member = bot.get_chat_member(target, user_id)
            if member.status in ('left', 'kicked'):
                missing.append(ch)
        except Exception:
            missing.append(ch)
    return missing

def render_join_gate(chat_id, missing, msg_id=None):
    msg = (
        "🔒 **বট ব্যবহার করার আগে নিচের চ্যানেলগুলোতে Join করুন:**\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Join করার পর **✅ I've Joined - Check Again** বাটনে ক্লিক করুন।"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    for ch in missing:
        label = f"📢 Join @{ch['username']}" if ch['username'] else f"📢 Join Channel #{ch['id']}"
        markup.add(mk_btn(label, url=ch['link'], style=PRIMARY))
    markup.add(mk_btn("✅ I've Joined - Check Again", callback_data="check_join", style=SUCCESS))
    send_or_edit(chat_id, msg, markup, msg_id)

def try_credit_referral_bonus(user_id):
    row = get_user_row(user_id)
    if not row or not row['referred_by'] or row['referral_bonus_paid'] == 1:
        return
    bonus = get_referral_bonus_tk()
    if bonus > 0:
        adjust_balance(row['referred_by'], bonus)
        try:
            bot.send_message(
                row['referred_by'],
                f"🎉 **Referral Bonus!** আপনার Wallet-এ `{bonus}` TK যোগ হয়েছে একজন নতুন ইউজার আপনার লিংক দিয়ে জয়েন করায়।",
                parse_mode="Markdown"
            )
        except Exception:
            pass
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET referral_bonus_paid = 1 WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()

def send_or_edit(chat_id, text, reply_markup=None, message_id=None, parse_mode="Markdown"):
    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, parse_mode=parse_mode, reply_markup=reply_markup)
            return
        except Exception as e:
            if "message is not modified" in str(e).lower():
                return
            pass
    try:
        bot.send_message(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)
    except Exception as e:
        print(f"⚠️ send_or_edit failed for chat {chat_id}: {e}")

# ==================== CRASH GUARD WORKER ====================
def crash_guard_worker():
    while True:
        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM hosted_bots WHERE status = 'running'")
            running_bots = cursor.fetchall()

            for b in running_bots:
                pid = b['pid']
                bot_id = b['id']
                user_id = b['user_id']
                filepath = b['filepath']
                logpath = b['logpath']

                if os.path.exists(logpath) and os.path.getsize(logpath) > MAX_LOG_SIZE_MB * 1024 * 1024:
                    with open(logpath, 'w', encoding='utf-8') as f:
                        f.write(f"--- [LOG RESET DUE TO EXCEEDING {MAX_LOG_SIZE_MB}MB AT {datetime.now()}] ---\n")

                is_alive = False
                if pid and psutil.pid_exists(pid):
                    try:
                        p = psutil.Process(pid)
                        if p.status() != psutil.STATUS_ZOMBIE:
                            is_alive = True
                    except Exception:
                        is_alive = False

                if not is_alive:
                    if b['auto_guard'] == 1 and b['locked'] == 0:
                        try:
                            log_file = open(logpath, 'a', encoding='utf-8')
                            log_file.write(f"\n--- [AUTO RESTART AT {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ---\n")
                            log_file.flush()
                            proc = subprocess.Popen(
                                [sys.executable, "-u", os.path.basename(filepath)],
                                stdout=log_file,
                                stderr=log_file,
                                cwd=os.path.dirname(filepath)
                            )
                            log_file.close()
                            cursor.execute("UPDATE hosted_bots SET pid = ? WHERE id = ?", (proc.pid, bot_id))
                            conn.commit()
                        except Exception:
                            cursor.execute("UPDATE hosted_bots SET status = 'stopped', pid = NULL WHERE id = ?", (bot_id,))
                            conn.commit()
                    else:
                        cursor.execute("UPDATE hosted_bots SET status = 'stopped', pid = NULL WHERE id = ?", (bot_id,))
                        conn.commit()
            conn.close()
        except Exception as e:
            print(f"⚠️ crash_guard_worker error: {e}")
        time.sleep(10)

# ==================== FREE PLAN TIME LIMIT WORKER ====================
FREE_TIME_CHECK_INTERVAL = 15  # seconds — how often we sweep for expired free-plan timers

def free_time_worker():
    """Sweeps all FREE (non-prime) users whose free-plan WALL-CLOCK timer
    has started. The timer starts the moment a user hosts their first bot
    (see start_free_timer_if_needed) and counts continuously in real time
    from then on — it is NOT tied to a bot actually running, so stopping
    or deleting the bot does NOT pause or reset it. Once elapsed time
    passes the admin-configured limit, any currently-running bots for that
    user are force-stopped once and the user is notified to buy a plan.
    If the admin leaves day/hour/minute at 0, free time is unlimited and
    this loop is a no-op."""
    while True:
        try:
            limit_seconds = get_free_plan_seconds()
            if limit_seconds > 0:
                conn = get_db()
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT user_id, free_timer_started_at FROM users "
                    "WHERE (is_prime = 0 OR is_prime IS NULL) "
                    "AND free_timer_started_at IS NOT NULL AND free_time_notified = 0"
                )
                candidates = cursor.fetchall()

                for row in candidates:
                    uid = row['user_id']
                    started = row['free_timer_started_at']
                    try:
                        started_dt = datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
                    except Exception:
                        continue
                    elapsed = (datetime.now() - started_dt).total_seconds()
                    if elapsed < limit_seconds:
                        continue

                    cursor.execute(
                        "SELECT * FROM hosted_bots WHERE user_id = ? AND status = 'running'", (uid,)
                    )
                    user_running_bots = cursor.fetchall()
                    for ub in user_running_bots:
                        if ub['pid']:
                            try:
                                if psutil.pid_exists(ub['pid']):
                                    psutil.Process(ub['pid']).kill()
                            except Exception:
                                pass
                        cursor.execute(
                            "UPDATE hosted_bots SET status = 'stopped', pid = NULL WHERE id = ?",
                            (ub['id'],)
                        )
                    cursor.execute(
                        "UPDATE users SET free_time_notified = 1 WHERE user_id = ?", (uid,)
                    )
                    conn.commit()
                    try:
                        bot.send_message(
                            uid,
                            "⏰ **আপনার Free Plan এর নির্ধারিত হোস্টিং সময় শেষ হয়ে গেছে!**\n"
                            "🚫 আপনার সব Bot বন্ধ করে দেওয়া হয়েছে এবং আর ফ্রিতে হোস্ট করা যাবে না।\n"
                            "💎 আবার হোস্ট করতে হলে একটি Plan কিনুন।"
                        )
                    except Exception:
                        pass
                conn.close()
        except Exception as e:
            print(f"⚠️ free_time_worker error: {e}")
        time.sleep(FREE_TIME_CHECK_INTERVAL)

def expiry_reminder_worker():
    while True:
        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute("SELECT user_id, prime_expire, reminded_expire FROM users WHERE is_prime = 1 AND prime_expire IS NOT NULL")
            rows = cursor.fetchall()
            now = datetime.now()
            for r in rows:
                if r['reminded_expire'] == 1:
                    continue
                try:
                    expire_date = datetime.strptime(r['prime_expire'], "%Y-%m-%d %H:%M:%S")
                except Exception:
                    continue
                if timedelta(0) < (expire_date - now) <= timedelta(days=1):
                    try:
                        bot.send_message(
                            r['user_id'],
                            f"⏳ **আপনার Prime VIP মেয়াদ আগামীকাল শেষ হবে!**\n"
                            f"মেয়াদ শেষ হওয়ার তারিখ: `{r['prime_expire']}`\n"
                            f"চালিয়ে যেতে 💎 PRIME VIP ZONE থেকে নতুন প্ল্যান কিনুন।",
                            parse_mode="Markdown"
                        )
                    except Exception:
                        pass
                    cursor.execute("UPDATE users SET reminded_expire = 1 WHERE user_id = ?", (r['user_id'],))
                    conn.commit()
            conn.close()
        except Exception as e:
            print(f"⚠️ expiry_reminder_worker error: {e}")
        time.sleep(3600)

threading.Thread(target=crash_guard_worker, daemon=True).start()
threading.Thread(target=expiry_reminder_worker, daemon=True).start()
threading.Thread(target=free_time_worker, daemon=True).start()

# ==================== KEYBOARDS ====================
def main_menu_keyboard(user_id):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        mk_btn("📤 Upload Bot (.py)", callback_data="upload_info", style=PRIMARY),
        mk_btn("📱 My Hosted Bots", callback_data="my_bots", style=SUCCESS)
    )
    markup.add(mk_btn("💎 PRIME VIP ZONE 🌟", callback_data="prime_zone", style=DANGER))
    markup.add(
        mk_btn("👤 My Profile", callback_data="profile", style=PRIMARY),
        mk_btn("👥 Referral Program", callback_data="referral_info", style=SUCCESS)
    )
    markup.add(mk_btn("🎟️ Redeem Coupon", callback_data="claim_code", style=DANGER))
    markup.add(mk_btn("❓ Help & Guide", callback_data="help_guide", style=SUCCESS))

    channel_link = get_official_channel_link()
    admin_uname = get_admin_support_username()
    contact_row = []
    if channel_link:
        contact_row.append(mk_btn("📢 Official Channel", url=channel_link, style=DANGER))
    if admin_uname:
        contact_row.append(mk_btn("📞 Admin Support", url=f"https://t.me/{admin_uname}", style=SUCCESS))
    if contact_row:
        markup.add(*contact_row)

    if user_id == ADMIN_ID:
        markup.add(mk_btn("⚙️ Admin Control Panel", callback_data="admin_panel", style=PRIMARY))
    return markup

def admin_panel_keyboard():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        mk_btn("🧾 Pending Payments", callback_data="admin_pending_trx", style=PRIMARY),
        mk_btn("📜 Payment History", callback_data="admin_trx_history_0", style=DANGER)
    )
    markup.add(
        mk_btn("💰 Deposit History", callback_data="admin_deposit_history_0", style=PRIMARY)
    )
    markup.add(
        mk_btn("🗂️ Manage Plans", callback_data="admin_plans", style=SUCCESS),
        mk_btn("💳 Manage Payment Methods", callback_data="admin_methods", style=DANGER)
    )
    markup.add(
        mk_btn("👥 All Users", callback_data="admin_users_0", style=SUCCESS),
        mk_btn("🤖 All Hosted Bots", callback_data="admin_bots_menu", style=SUCCESS)
    )
    markup.add(
        mk_btn("📢 Broadcast Message", callback_data="admin_broadcast", style=DANGER),
        mk_btn("🎟️ Generate Redeem Code", callback_data="admin_genkey", style=SUCCESS)
    )
    markup.add(
        mk_btn("👥 Set Referral Bonus", callback_data="admin_setref", style=DANGER),
        mk_btn("📊 Server Status", callback_data="server_stats", style=SUCCESS)
    )
    markup.add(mk_btn("📢 Force-Join Channels", callback_data="admin_forcechannels", style=DANGER))
    markup.add(mk_btn("🛠️ Support & Channel Settings", callback_data="admin_supportsettings", style=SUCCESS))
    markup.add(mk_btn("🆓 Set Free Plan", callback_data="admin_freeplansettings", style=DANGER))
    markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
    return markup

# ==================== COMMAND HANDLERS ====================
@bot.message_handler(commands=['start'])
def start_cmd(message):
    user_id = message.from_user.id
    ref_by = None

    text_args = message.text.split()
    if len(text_args) > 1 and text_args[1].startswith("ref_"):
        try:
            ref_by = int(text_args[1].replace("ref_", ""))
        except ValueError:
            pass

    register_user(user_id, message.from_user.first_name or "", message.from_user.username or "", ref_by)

    if is_banned(user_id):
        bot.send_message(message.chat.id, f"🚫 **আপনাকে এই সার্ভিস থেকে Ban করা হয়েছে।**\nবিস্তারিত জানতে Admin এর সাথে যোগাযোগ করুন: {_support_line()}")
        return

    missing = user_missing_channels(user_id)
    if missing:
        render_join_gate(message.chat.id, missing)
        return
    try_credit_referral_bonus(user_id)

    is_prime = is_prime_user(user_id)
    user_name = message.from_user.first_name or "User"
    limit = get_bot_limit(user_id)

    badge = "👑 PRIME VIP MEMBER" if is_prime else "FREE STANDARD USER"
    limit_info = f"🚀 Hosting Limit: {limit} Bots" if is_prime else f"📦 Hosting Limit: {limit} Bot(s)"
    free_time_line = ""
    if not is_prime and get_free_plan_seconds() > 0:
        free_time_line = f" ├ ⏰ **Free Time বাকি:** {free_time_remaining_text(user_id)}\n"

    welcome_msg = (
        f"🎬 **Mᴀᴅᴇ Bʏ Jɪʜᴀᴅ 𝟔𝟗 ⸙** 🎬\n"
        f"👑 **Tɢ Hᴏsᴛɪɴɢ Bᴏᴛ** 👑\n\n"
        f"✨ **Welcome, {user_name}!**\n\n"
        f"👤 **User Profile Card:**\n"
        f" ├ 🏷️ **Name:** `{user_name}`\n"
        f" ├ 🆔 **User ID:** `{user_id}`\n"
        f" └ 💎 **Status:** **{badge}**\n\n"
        f"⚡ **Services:**\n"
        f" ├ {limit_info}\n"
        f"{free_time_line}"
        f" └ 🛡️ **Crash Guard:** {'24/7 Enabled' if is_prime else 'Prime Only'}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👇 **Select an option below:**"
    )
    bot.send_message(message.chat.id, welcome_msg, parse_mode="Markdown", reply_markup=main_menu_keyboard(user_id))

def _support_line():
    uname = get_admin_support_username()
    return f"@{uname}" if uname else "Admin"

@bot.message_handler(content_types=['document'])
def handle_document(message):
    user_id = message.from_user.id
    register_user(user_id, message.from_user.first_name or "", message.from_user.username or "")

    # ---- ADMIN REWRITE FLOW: admin previously clicked "♻️ Rewrite File"
    # on some bot and we're now waiting for the replacement .py/.zip.
    if user_id == ADMIN_ID and user_id in ADMIN_REWRITE_STATE:
        target_bot_id = ADMIN_REWRITE_STATE.pop(user_id)
        handle_admin_rewrite_upload(message, target_bot_id)
        return

    if is_banned(user_id):
        bot.reply_to(message, "🚫 **আপনি Ban অবস্থায় আছেন, তাই ফাইল আপলোড করতে পারবেন না।**")
        return

    missing = user_missing_channels(user_id)
    if missing:
        render_join_gate(message.chat.id, missing)
        return

    orig_name = message.document.file_name or ""
    is_zip = orig_name.lower().endswith('.zip')
    is_py = orig_name.lower().endswith('.py')

    if not orig_name or not (is_py or is_zip):
        bot.reply_to(message, "❌ **Invalid File Format!** Please upload a `.py` script or a `.zip` (containing `main.py`, `requirements.txt`, etc).")
        return

    if is_free_time_exhausted(user_id):
        bot.reply_to(
            message,
            "⏰ **আপনার Free Plan এর হোস্টিং সময় শেষ হয়ে গেছে।**\n💎 নতুন Bot হোস্ট করতে হলে একটি Plan কিনুন।"
        )
        return

    if not is_prime_user(user_id) and not is_free_plan_enabled():
        bot.reply_to(
            message,
            "🚫 **Free Plan বর্তমানে বন্ধ আছে।**\n💎 বট হোস্ট করতে হলে একটি Prime Plan কিনুন।"
        )
        return

    max_allowed = get_bot_limit(user_id)
    filename = orig_name

    file_info = bot.get_file(message.document.file_id)
    downloaded_file = bot.download_file(file_info.file_path)

    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM hosted_bots WHERE user_id = ? AND filename = ?", (user_id, filename))
        existing_bot = cursor.fetchone()

        cursor.execute("SELECT COUNT(*) as count FROM hosted_bots WHERE user_id = ? AND deleted_by_user = 0", (user_id,))
        current_count = cursor.fetchone()['count']

        if not existing_bot and current_count >= max_allowed:
            bot.reply_to(message, f"⚠️ **Limit Reached!** You can host max {max_allowed} bot(s). Upgrade to Prime VIP for more.")
            conn.close()
            return

        install_log = None
        if is_zip:
            entry_path, install_log, err = extract_zip_bot(user_id, downloaded_file, filename)
            if err:
                bot.reply_to(message, err)
                conn.close()
                return
            filepath = entry_path
            logpath = filepath + ".log"
        else:
            user_dir = os.path.join(HOST_DIR, str(user_id))
            os.makedirs(user_dir, exist_ok=True)
            filepath = os.path.join(user_dir, filename)
            logpath = filepath + ".log"
            with open(filepath, 'wb') as new_file:
                new_file.write(downloaded_file)

        auto_ok = is_auto_approve_upload()
        upload_status = 'approved' if auto_ok else 'pending'

        if existing_bot:
            cursor.execute(
                "UPDATE hosted_bots SET filepath = ?, logpath = ?, status = 'stopped', pid = NULL, upload_status = ?, deleted_by_user = 0, original_filename = ? WHERE id = ?",
                (filepath, logpath, upload_status, filename, existing_bot['id'])
            )
            bot_row_id = existing_bot['id']
        else:
            cursor.execute(
                "INSERT INTO hosted_bots (user_id, filename, filepath, logpath, status, upload_status, original_filename) VALUES (?, ?, ?, ?, 'stopped', ?, ?)",
                (user_id, filename, filepath, logpath, upload_status, filename)
            )
            bot_row_id = cursor.lastrowid
        conn.commit()
    except Exception as e:
        print(f"⚠️ handle_document error for user {user_id}: {e}")
        bot.reply_to(message, "❌ **ফাইল আপলোড করার সময় একটি সমস্যা হয়েছে। আবার চেষ্টা করুন।**")
        conn.close()
        return
    conn.close()

    start_free_timer_if_needed(user_id)
    sync_user_zip(user_id)

    reply = f"✅ **{filename}** saved successfully!\n\n📱 Click 'My Hosted Bots' to control it."
    if is_zip:
        reply += "\n\n📦 Zip extracted, `main.py` set as entry point."
        if install_log is not None:
            reply += f"\n\n📋 **requirements.txt install log (last part):**\n```\n{install_log[-800:]}\n```"
    bot.reply_to(message, reply)

def handle_admin_rewrite_upload(message, bot_id):
    """Admin has sent the replacement .py/.zip for `bot_id`. The old
    file/folder is permanently removed and replaced — the user cannot
    get the old version back, and is not notified of the change.

    IMPORTANT: the ORIGINAL filename the user uploaded with is never
    changed here, regardless of what the admin's replacement file is
    named. Only the file's *content* is replaced; the filename shown to
    the user, the DB `filename`/`original_filename`, and the file's
    extension are all preserved exactly as they were."""
    chat_id = message.chat.id

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    if not b:
        conn.close()
        bot.send_message(chat_id, "❌ **Bot পাওয়া যায়নি (হয়তো ইতিমধ্যে Delete হয়ে গেছে)।**")
        return

    if not message.document or not message.document.file_name:
        conn.close()
        bot.send_message(chat_id, "❌ **কোনো ফাইল পাওয়া যায়নি। আবার Rewrite চেষ্টা করুন।**")
        return

    # The name we will KEEP no matter what — never overwritten by the
    # admin's replacement filename.
    locked_filename = b['original_filename'] or b['filename']

    upload_name = message.document.file_name
    is_zip_upload = upload_name.lower().endswith('.zip')
    is_py_upload = upload_name.lower().endswith('.py')
    if not (is_zip_upload or is_py_upload):
        conn.close()
        bot.send_message(chat_id, "❌ **শুধু `.py` অথবা `.zip` ফাইল পাঠান।**")
        return

    # Extension must match the ORIGINAL file's type — this is what keeps
    # the locked filename's extension meaningful/consistent.
    original_is_zip = locked_filename.lower().endswith('.zip')
    original_is_py = locked_filename.lower().endswith('.py')
    if is_zip_upload != original_is_zip or is_py_upload != original_is_py:
        conn.close()
        bot.send_message(
            chat_id,
            f"❌ **Original file `{locked_filename}` একটি `{'.zip' if original_is_zip else '.py'}` ফাইল।** "
            f"Rewrite করতে হলে একই ধরনের (`{'.zip' if original_is_zip else '.py'}`) ফাইল পাঠান, "
            f"filename অবশ্যই অপরিবর্তিত থাকবে (`{locked_filename}`)।"
        )
        return

    # Stop the running process (if any) before touching its files
    if b['pid'] and psutil.pid_exists(b['pid']):
        try:
            psutil.Process(b['pid']).kill()
        except Exception:
            pass

    # Permanently remove the OLD file/folder — unrecoverable
    old_path = b['filepath']
    try:
        if old_path and os.path.isfile(old_path):
            old_dir = os.path.dirname(old_path)
            # If it lived in its own dedicated zip-bot folder, wipe the whole folder
            if os.path.basename(old_path) in ENTRY_FILE_CANDIDATES and os.path.isdir(old_dir):
                shutil.rmtree(old_dir, ignore_errors=True)
            else:
                os.remove(old_path)
    except Exception:
        pass
    try:
        if b['logpath'] and os.path.exists(b['logpath']):
            os.remove(b['logpath'])
    except Exception:
        pass

    file_info = bot.get_file(message.document.file_id)
    downloaded_file = bot.download_file(file_info.file_path)

    install_log = None
    if is_zip_upload:
        # Force the extracted project to live under a folder derived from
        # the LOCKED original filename, not the admin's replacement name.
        folder_name = _safe_folder_name(locked_filename)
        entry_path, install_log, err = extract_zip_bot(
            b['user_id'], downloaded_file, locked_filename, folder_name_override=folder_name
        )
        if err:
            conn.close()
            bot.send_message(chat_id, err)
            return
        new_filepath = entry_path
    else:
        user_dir = os.path.join(HOST_DIR, str(b['user_id']))
        os.makedirs(user_dir, exist_ok=True)
        new_filepath = os.path.join(user_dir, locked_filename)
        with open(new_filepath, 'wb') as f:
            f.write(downloaded_file)
    new_logpath = new_filepath + ".log"

    # NOTE: `filename` / `original_filename` are intentionally NOT updated —
    # they stay exactly as the user originally set them.
    cursor.execute(
        "UPDATE hosted_bots SET filepath = ?, logpath = ?, status = 'stopped', pid = NULL, deleted_by_user = 0 WHERE id = ?",
        (new_filepath, new_logpath, bot_id)
    )
    conn.commit()
    conn.close()

    sync_user_zip(b['user_id'])

    msg = f"✅ **Bot `{bot_id}` (`{locked_filename}`) rewrite সম্পন্ন হয়েছে। পুরাতন ফাইল permanently মুছে ফেলা হয়েছে। Filename অপরিবর্তিত আছে।**"
    if is_zip_upload and install_log is not None:
        msg += f"\n\n📋 **requirements.txt install log:**\n```\n{install_log[-800:]}\n```"
    bot.send_message(chat_id, msg)
    render_admin_bot_detail(chat_id, bot_id)

# ==================== LIVE CHAT: USER -> ADMIN RELAY ====================
@bot.message_handler(
    content_types=['text', 'photo', 'video', 'document', 'voice', 'audio', 'sticker', 'video_note', 'animation'],
    func=lambda message: message.from_user.id in USER_IN_ADMIN_CHAT
)
def relay_user_message_to_admin(message):
    target_id = message.from_user.id
    if ADMIN_CHAT_TARGET.get(ADMIN_ID) != target_id:
        # session was ended on admin's side but not cleaned up for this user
        USER_IN_ADMIN_CHAT.discard(target_id)
        return
    row = get_user_row(target_id)
    name = md_escape((row['first_name'] if row else "") or "Unknown")
    uname = f"@{md_escape(row['username'])}" if (row and row['username']) else "no-username"
    try:
        bot.send_message(ADMIN_ID, f"📩 **Reply from {name} ({uname}, `{target_id}`):**")
    except Exception:
        pass
    try:
        bot.copy_message(ADMIN_ID, message.chat.id, message.message_id)
    except Exception:
        pass

# ==================== CALLBACK ROUTER ====================
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    user_id = call.from_user.id
    chat_id = call.message.chat.id
    msg_id = call.message.message_id
    data = call.data

    if user_id != ADMIN_ID and is_banned(user_id) and not data.startswith("main_menu"):
        send_or_edit(chat_id, f"🚫 **আপনাকে Ban করা হয়েছে।**\nAdmin: {_support_line()}", None, msg_id)
        return

    if data != "check_join" and user_id != ADMIN_ID:
        missing = user_missing_channels(user_id)
        if missing:
            render_join_gate(chat_id, missing, msg_id)
            return

    try:
        _route_callback(call, user_id, chat_id, msg_id, data)
    except Exception as e:
        print(f"⚠️ callback_handler error for data='{data}', user={user_id}: {e}")
        try:
            bot.send_message(chat_id, "❌ **একটি সমস্যা হয়েছে, আবার চেষ্টা করুন।**")
        except Exception:
            pass

def _route_callback(call, user_id, chat_id, msg_id, data):
    if data == "check_join":
        missing = user_missing_channels(user_id)
        if missing:
            render_join_gate(chat_id, missing, msg_id)
        else:
            try_credit_referral_bonus(user_id)
            send_or_edit(chat_id, "✅ **Verification সফল হয়েছে! আপনি এখন বট ব্যবহার করতে পারবেন।**", main_menu_keyboard(user_id), msg_id)

    elif data == "main_menu":
        send_or_edit(chat_id, "🏠 **Main Navigation Menu:**", main_menu_keyboard(user_id), msg_id)

    # ---------------- PROFILE ----------------
    elif data == "profile":
        render_profile(chat_id, user_id, msg_id)

    elif data == "deposit_start":
        m = bot.send_message(chat_id, "💰 **কত টাকা Deposit করতে চান? (শুধু সংখ্যা লিখুন)**")
        bot.register_next_step_handler(m, process_deposit_amount)

    elif data.startswith("depmethod_"):
        _, amount, method_id = data.split("_")
        render_deposit_method_detail(chat_id, int(amount), int(method_id), msg_id)

    elif data.startswith("depsubtrx_"):
        _, amount, method_id = data.split("_")
        m = bot.send_message(chat_id, "✍️ **Payment করার পর ব্যবহৃত TrxID টি লিখে পাঠান:**")
        bot.register_next_step_handler(m, process_trx_id, 'deposit', int(amount), int(method_id))

    # ---------------- PRIME ZONE: PLAN LIST ----------------
    elif data == "prime_zone":
        render_prime_zone(chat_id, user_id, msg_id)

    elif data.startswith("planview_"):
        plan_id = int(data.split("_")[1])
        render_plan_view(chat_id, plan_id, msg_id)

    elif data.startswith("payplan_"):
        plan_id = int(data.split("_")[1])
        render_payment_methods(chat_id, user_id, plan_id, msg_id)

    elif data.startswith("paymethod_"):
        _, plan_id, method_id = data.split("_")
        render_method_detail(chat_id, int(plan_id), int(method_id), msg_id)

    elif data.startswith("subtrx_"):
        _, plan_id, method_id = data.split("_")
        m = bot.send_message(chat_id, "✍️ **Payment করার পর ব্যবহৃত TrxID টি লিখে পাঠান:**")
        bot.register_next_step_handler(m, process_trx_id, 'plan', int(plan_id), int(method_id))

    elif data.startswith("balpay_"):
        plan_id = int(data.split("_")[1])
        process_balance_payment(chat_id, user_id, plan_id, msg_id)

    elif data.startswith("gapstart_"):
        plan_id = int(data.split("_")[1])
        render_gap_methods(chat_id, user_id, plan_id, msg_id)

    elif data.startswith("gapmethod_"):
        _, plan_id, method_id = data.split("_")
        render_gap_method_detail(chat_id, user_id, int(plan_id), int(method_id), msg_id)

    elif data.startswith("gapsubtrx_"):
        _, plan_id, method_id = data.split("_")
        m = bot.send_message(chat_id, "✍️ **Payment করার পর ব্যবহৃত TrxID টি লিখে পাঠান:**")
        bot.register_next_step_handler(m, process_trx_id, 'plan_gap', int(plan_id), int(method_id))

    elif data == "my_subscription":
        row = get_user_row(user_id)
        if is_prime_user(user_id):
            expire_str = row['prime_expire'] if row and row['prime_expire'] else "Unlimited (Admin)"
            msg = f"🌟 **Your Prime VIP is Active!**\n⏳ **Expires on:** `{expire_str}`\n🤖 **Bot Limit:** `{get_bot_limit(user_id)}`"
        else:
            msg = "❌ **You do not have an active Prime VIP subscription.**"
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Back to Prime Zone", callback_data="prime_zone", style=PRIMARY))
        send_or_edit(chat_id, msg, markup, msg_id)

    elif data == "admin_panel":
        if user_id != ADMIN_ID: return
        render_admin_panel(chat_id, msg_id)

    # ---------------- ADMIN: REFERRAL BONUS ----------------
    elif data == "admin_setref":
        if user_id != ADMIN_ID: return
        current = get_referral_bonus_tk()
        m = bot.send_message(chat_id, f"👥 **প্রতি Referral-এ কত TK দিতে চান? (বর্তমান: {current} TK)**\nশুধু সংখ্যা লিখুন:")
        bot.register_next_step_handler(m, process_admin_setref)

    # ---------------- ADMIN: SUPPORT / OFFICIAL CHANNEL ----------------
    elif data == "admin_supportsettings":
        if user_id != ADMIN_ID: return
        render_support_settings(chat_id, msg_id)

    elif data == "admin_setadminsupport":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "📞 **নতুন Admin Support Username লিখুন (@ ছাড়া):**")
        bot.register_next_step_handler(m, process_admin_setadminsupport)

    elif data == "admin_removeadminsupport":
        if user_id != ADMIN_ID: return
        set_setting("admin_support_username", "")
        render_support_settings(chat_id, msg_id)

    elif data == "admin_setofficialchannel":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "📢 **নতুন Official Channel Link লিখুন:**\nউদাহরণ: `https://t.me/yourchannel` অথবা Private/Folder Link")
        bot.register_next_step_handler(m, process_admin_setofficialchannel)

    elif data == "admin_removeofficialchannel":
        if user_id != ADMIN_ID: return
        set_setting("official_channel_link", "")
        render_support_settings(chat_id, msg_id)

    # ---------------- ADMIN: GLOBAL FREE PLAN SETTINGS ----------------
    elif data == "admin_freeplansettings":
        if user_id != ADMIN_ID: return
        render_free_plan_settings(chat_id, msg_id)

    elif data == "admin_togglefreeplan":
        if user_id != ADMIN_ID: return
        set_free_plan_enabled(not is_free_plan_enabled())
        render_free_plan_settings(chat_id, msg_id)

    elif data == "admin_setfreeplanconfig":
        if user_id != ADMIN_ID: return
        bots, days, hours, minutes = get_free_plan_config()
        m = bot.send_message(
            chat_id,
            f"🆓 **Free Plan এর জন্য নতুন লিমিট লিখুন এই ফরম্যাটে:**\n`bots-days-hours-minutes`\n\n"
            f"উদাহরণ: `2-0-0-10` (২টি Bot, ১০ মিনিট হোস্টিং টাইম, এরপর আর হোস্ট করা যাবে না — Plan কিনতে হবে)\n"
            f"সময় Unlimited রাখতে চাইলে days-hours-minutes সব `0` দিন।\n\n"
            f"বর্তমান: `{bots}-{days}-{hours}-{minutes}`"
        )
        bot.register_next_step_handler(m, process_admin_setfreeplanconfig)

    # ---------------- ADMIN: FORCE-JOIN CHANNELS ----------------
    elif data == "admin_forcechannels":
        if user_id != ADMIN_ID: return
        render_admin_forcechannels(chat_id, msg_id)

    elif data == "admin_addforcechannel":
        if user_id != ADMIN_ID: return
        m = bot.send_message(
            chat_id,
            "📢 **চ্যানেলের Username লিখুন (@ সহ বা ছাড়া):**\n"
            "উদাহরণ: `@devoloperjihad` অথবা `devoloperjihad`\n\n"
            "⚠️ শুধু Public Username Supported — Link সাপোর্ট করা হয় না। বট অবশ্যই ঐ চ্যানেলে Admin থাকতে হবে।"
        )
        bot.register_next_step_handler(m, process_admin_addforcechannel)

    elif data.startswith("admin_delforcechannel_"):
        if user_id != ADMIN_ID: return
        ch_id = int(data.split("_")[-1])
        delete_force_channel(ch_id)
        render_admin_forcechannels(chat_id, msg_id)

    elif data.startswith("admin_toggleforcechannel_"):
        if user_id != ADMIN_ID: return
        ch_id = int(data.split("_")[-1])
        toggle_force_channel(ch_id)
        render_admin_forcechannels(chat_id, msg_id)

    # ---------------- ADMIN: PLANS ----------------
    elif data == "admin_plans":
        if user_id != ADMIN_ID: return
        render_admin_plans(chat_id, msg_id)

    elif data == "admin_addplan":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "🗂️ **নতুন প্ল্যান লিখুন এই ফরম্যাটে:**\n`bots-days-price`\nউদাহরণ: `4-30-100`")
        bot.register_next_step_handler(m, process_admin_addplan, "standard")

    elif data.startswith("admin_editplan_"):
        if user_id != ADMIN_ID: return
        plan_id = int(data.split("_")[-1])
        m = bot.send_message(chat_id, f"✏️ **Plan `#{plan_id}` এর নতুন তথ্য লিখুন এই ফরম্যাটে:**\n`bots-days-price`\nউদাহরণ: `4-30-100`")
        bot.register_next_step_handler(m, process_admin_editplan, plan_id)

    elif data.startswith("admin_planstatus_"):
        if user_id != ADMIN_ID: return
        plan_id = int(data.split("_")[-1])
        toggle_plan_status(plan_id)
        render_admin_plans(chat_id, msg_id)

    elif data.startswith("admin_delplan_"):
        if user_id != ADMIN_ID: return
        plan_id = int(data.split("_")[-1])
        delete_plan(plan_id)
        render_admin_plans(chat_id, msg_id)

    # ---------------- ADMIN: PAYMENT METHODS ----------------
    elif data == "admin_methods":
        if user_id != ADMIN_ID: return
        render_admin_methods(chat_id, msg_id)

    elif data == "admin_addmethod":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "💳 **নতুন Payment Method লিখুন এই ফরম্যাটে:**\n`Name-Details`\nউদাহরণ: `bKash-017XXXXXXXX` অথবা `USDT(TRC20)-Txxxxxxxxxxxxxxxxxxxx`")
        bot.register_next_step_handler(m, process_admin_addmethod)

    elif data.startswith("admin_methodstatus_"):
        if user_id != ADMIN_ID: return
        method_id = int(data.split("_")[-1])
        toggle_method_status(method_id)
        render_admin_methods(chat_id, msg_id)

    elif data.startswith("admin_delmethod_"):
        if user_id != ADMIN_ID: return
        method_id = int(data.split("_")[-1])
        delete_method(method_id)
        render_admin_methods(chat_id, msg_id)

    # ---------------- ADMIN: PAYMENT REQUESTS ----------------
    elif data == "admin_pending_trx":
        if user_id != ADMIN_ID: return
        render_pending_trx(chat_id, msg_id)

    elif data.startswith("trxaccept_"):
        if user_id != ADMIN_ID: return
        req_id = int(data.split("_")[1])
        decide_trx(chat_id, msg_id, req_id, "accepted")

    elif data.startswith("trxreject_"):
        if user_id != ADMIN_ID: return
        req_id = int(data.split("_")[1])
        decide_trx(chat_id, msg_id, req_id, "rejected")

    elif data.startswith("admin_trx_history_"):
        if user_id != ADMIN_ID: return
        page = int(data.split("_")[-1])
        render_trx_history(chat_id, msg_id, page)

    elif data.startswith("admin_deposit_history_"):
        if user_id != ADMIN_ID: return
        page = int(data.split("_")[-1])
        render_deposit_history(chat_id, msg_id, page)

    # ---------------- ADMIN: USERS ----------------
    elif data.startswith("admin_users_"):
        if user_id != ADMIN_ID: return
        page = int(data.split("_")[-1])
        render_all_users(chat_id, msg_id, page)

    elif data == "admin_search_user":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "🔍 **যে User কে খুঁজতে চান তার Username অথবা User ID পাঠান।**")
        bot.register_next_step_handler(m, process_admin_search_user)

    elif data.startswith("admin_user_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        render_user_detail(chat_id, target_id, msg_id)

    elif data.startswith("admin_ban_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        set_ban(target_id, 1)
        try:
            bot.send_message(target_id, f"🚫 **আপনাকে Admin কর্তৃক Ban করা হয়েছে।**\nAdmin: {_support_line()}")
        except Exception:
            pass
        render_user_detail(chat_id, target_id, msg_id)

    elif data.startswith("admin_unban_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        set_ban(target_id, 0)
        try:
            bot.send_message(target_id, "✅ **আপনার Ban তুলে নেওয়া হয়েছে। আপনি এখন আবার সার্ভিস ব্যবহার করতে পারবেন।**")
        except Exception:
            pass
        render_user_detail(chat_id, target_id, msg_id)

    elif data.startswith("admin_addbal_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        m = bot.send_message(chat_id, f"💰 **User `{target_id}` এর Balance-এ কত Taka Add করবেন? (শুধু সংখ্যা লিখুন)**")
        bot.register_next_step_handler(m, process_admin_addbal, target_id)

    elif data.startswith("admin_cutbal_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        m = bot.send_message(chat_id, f"💸 **User `{target_id}` এর Balance থেকে কত Taka Cut করবেন? (শুধু সংখ্যা লিখুন)**")
        bot.register_next_step_handler(m, process_admin_cutbal, target_id)

    elif data.startswith("admin_giveplan_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        m = bot.send_message(
            chat_id,
            f"🎁 **User `{target_id}` কে Custom Plan দিন এই ফরম্যাটে:**\n`bots-days`\nউদাহরণ: `5-30` (৫টি বট, ৩০ দিন — বর্তমান Plan এর সাথে যোগ হবে)"
        )
        bot.register_next_step_handler(m, process_admin_giveplan, target_id)

    elif data.startswith("admin_edituserplan_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        m = bot.send_message(
            chat_id,
            f"✏️ **User `{target_id}` এর Plan Edit করুন এই ফরম্যাটে:**\n`bots-days`\nউদাহরণ: `5-30` (এটি বর্তমান Plan সম্পূর্ণ Replace/Overwrite করে দেবে, যোগ হবে না)"
        )
        bot.register_next_step_handler(m, process_admin_edituserplan, target_id)

    elif data.startswith("admin_removeuserplan_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        remove_user_plan(target_id)
        try:
            bot.send_message(target_id, "⚠️ **আপনার Prime Plan Admin কর্তৃক Remove করা হয়েছে।**")
        except Exception:
            pass
        render_user_detail(chat_id, target_id, msg_id)

    elif data.startswith("admin_chat_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        start_admin_chat(chat_id, target_id)

    elif data == "admin_chat_end":
        if user_id != ADMIN_ID: return
        end_admin_chat(chat_id)

    # ---------------- ADMIN: BOTS ----------------
    elif data == "admin_bots_menu":
        if user_id != ADMIN_ID: return
        render_bots_category_menu(chat_id, msg_id)

    elif data.startswith("admin_botscat_"):
        if user_id != ADMIN_ID: return
        parts = data.split("_")
        page = int(parts[-1])
        category = parts[2]
        render_all_bots(chat_id, msg_id, category, page)

    elif data.startswith("admin_catzip_"):
        if user_id != ADMIN_ID: return
        category = data.split("_", 2)[-1]
        send_category_zip_to_admin(chat_id, category)

    elif data.startswith("admin_botview_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        render_admin_bot_detail(chat_id, bot_id, msg_id)

    elif data.startswith("admin_botstart_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        start_bot_action(chat_id, bot_id, msg_id, admin_view=True)

    elif data.startswith("admin_botstop_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        stop_bot_action(chat_id, bot_id, msg_id, admin_view=True)

    elif data.startswith("admin_botrestore_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        admin_restore_bot(bot_id)
        render_admin_bot_detail(chat_id, bot_id, msg_id)

    elif data.startswith("admin_botlock_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        admin_lock_bot(bot_id)
        render_admin_bot_detail(chat_id, bot_id, msg_id)

    elif data.startswith("admin_botunlock_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        admin_unlock_bot(bot_id)
        render_admin_bot_detail(chat_id, bot_id, msg_id)

    elif data.startswith("admin_botfile_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        send_bot_file_to_admin(chat_id, bot_id)

    elif data.startswith("admin_userzip_"):
        if user_id != ADMIN_ID: return
        target_id = int(data.split("_")[-1])
        send_user_zip_to_admin(chat_id, target_id)

    elif data.startswith("admin_botlogs_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        show_logs_action(chat_id, bot_id, msg_id, admin_view=True)

    elif data.startswith("admin_botdel_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        delete_bot_action(chat_id, bot_id, msg_id, admin_view=True)

    elif data.startswith("admin_rewrite_"):
        if user_id != ADMIN_ID: return
        bot_id = int(data.split("_")[-1])
        ADMIN_REWRITE_STATE[user_id] = bot_id
        bot.send_message(
            chat_id,
            "📤 **নতুন `.py` অথবা `.zip` (main.py + requirements.txt সহ) ফাইল পাঠান।**\n\n"
            "⚠️ পাঠানোর সাথে সাথে পুরাতন ফাইলটি **Permanently Delete** হয়ে যাবে — এটি আর ফিরিয়ে আনা যাবে না, "
            "এবং User-ও পুরাতন ফাইল পাবে না।"
        )

    # ---------------- ADMIN: RICH BROADCAST ----------------
    elif data == "admin_broadcast":
        if user_id != ADMIN_ID: return
        start_broadcast_wizard(chat_id)

    elif data == "bcast_mode_forward":
        if user_id != ADMIN_ID: return
        BROADCAST_STATE[user_id] = {"mode": "forward"}
        m = bot.send_message(chat_id, "↪️ **এখন যে মেসেজটি Forward করতে চান সেটি এই চ্যাটে Forward করুন।**")
        bot.register_next_step_handler(m, process_broadcast_forward_capture)

    elif data == "bcast_mode_compose":
        if user_id != ADMIN_ID: return
        BROADCAST_STATE[user_id] = {"mode": "compose"}
        markup = types.InlineKeyboardMarkup()
        markup.add(
            mk_btn("🖼️ মিডিয়া সহ পাঠাবো", callback_data="bcast_compose_media", style=PRIMARY),
            mk_btn("✏️ শুধু Text পাঠাবো", callback_data="bcast_compose_text", style=SUCCESS)
        )
        send_or_edit(chat_id, "🎬 **মিডিয়া সহ পাঠাবেন নাকি শুধু Text?**", markup)

    elif data == "bcast_compose_media":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "🖼️ **এখন Photo/Video/Document (caption সহ চাইলে) পাঠান:**")
        bot.register_next_step_handler(m, process_broadcast_media_capture)

    elif data == "bcast_compose_text":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "✏️ **এখন Broadcast এর Text লিখে পাঠান:**")
        bot.register_next_step_handler(m, process_broadcast_text_capture)

    elif data == "bcast_btn_no":
        if user_id != ADMIN_ID: return
        st = BROADCAST_STATE.get(user_id, {})
        st["buttons"] = []
        BROADCAST_STATE[user_id] = st
        render_broadcast_preview(chat_id, user_id)

    elif data == "bcast_btn_yes":
        if user_id != ADMIN_ID: return
        m = bot.send_message(
            chat_id,
            "🔘 **বাটনগুলো লিখুন, প্রতি লাইনে একটি, ফরম্যাট:**\n`Button Name - https://link.com`\n\n"
            "একাধিক বাটনের জন্য একাধিক লাইন লিখুন।"
        )
        bot.register_next_step_handler(m, process_broadcast_buttons_capture)

    elif data.startswith("bcastcolor_"):
        if user_id != ADMIN_ID: return
        idx = int(data.split("_")[-1])
        st = BROADCAST_STATE.get(user_id)
        if st and "buttons" in st and 0 <= idx < len(st["buttons"]):
            cur = st["buttons"][idx].get("style", PRIMARY)
            nxt = STYLE_CHOICES[(STYLE_CHOICES.index(cur) + 1) % len(STYLE_CHOICES)] if cur in STYLE_CHOICES else PRIMARY
            st["buttons"][idx]["style"] = nxt
        render_broadcast_preview(chat_id, user_id, msg_id)

    elif data == "bcast_send":
        if user_id != ADMIN_ID: return
        execute_broadcast(chat_id, user_id)

    elif data == "bcast_cancel":
        if user_id != ADMIN_ID: return
        BROADCAST_STATE.pop(user_id, None)
        send_or_edit(chat_id, "❌ **Broadcast বাতিল করা হয়েছে।**", admin_panel_keyboard(), msg_id)

    elif data == "admin_genkey":
        if user_id != ADMIN_ID: return
        m = bot.send_message(chat_id, "🎟️ **নতুন Redeem Code লিখুন এই ফরম্যাটে:**\n`tk-uses`\nউদাহরণ: `50-5` (৫ জন ইউজার ব্যবহার করতে পারবে, প্রত্যেকে পাবে 50 TK Wallet Balance — কোনো Plan Activate হবে না)")
        bot.register_next_step_handler(m, process_admin_genkey)

    elif data == "server_stats":
        if user_id != ADMIN_ID: return
        render_server_stats(chat_id, msg_id)

    elif data == "upload_info":
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
        send_or_edit(chat_id, "📥 **Please send your `.py` Python file directly into this chat.**", markup, msg_id)

    elif data == "referral_info":
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT referral_count FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        ref_count = row['referral_count'] if row else 0
        conn.close()

        bonus = get_referral_bonus_tk()
        ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"
        msg = (
            f"👥 **Referral Program**\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"Invite friends to earn Wallet Balance!\n\n"
            f"🔗 **Your Link:**\n`{ref_link}`\n\n"
            f"📊 **Referrals:** `{ref_count}` user(s)\n"
            f"🎁 **Reward:** `{bonus}` TK per new referral (credited instantly to your Wallet)."
        )
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
        send_or_edit(chat_id, msg, markup, msg_id)

    elif data == "help_guide":
        help_msg = (
            f"❓ **Help & Guide**\n\n"
            f"1️⃣ Upload `.py` file.\n"
            f"2️⃣ Go to **My Hosted Bots**.\n"
            f"3️⃣ Press ▶️ **Start Bot**.\n"
            f"4️⃣ Check **Live Logs** if errors occur."
        )
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
        send_or_edit(chat_id, help_msg, markup, msg_id)

    elif data == "claim_code":
        m = bot.send_message(chat_id, "🎟️ **Enter your Redeem Code:**")
        bot.register_next_step_handler(m, process_claim_code)

    elif data == "my_bots":
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM hosted_bots WHERE user_id = ? AND deleted_by_user = 0", (user_id,))
        bots = cursor.fetchall()
        conn.close()

        if not bots:
            markup = types.InlineKeyboardMarkup()
            markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
            send_or_edit(chat_id, "❌ **No uploaded bots found.**", markup, msg_id)
            return

        markup = types.InlineKeyboardMarkup()
        for b in bots:
            if b['upload_status'] == 'pending':
                icon = "⏳"
            elif b['locked'] == 1:
                icon = "🔒"
            elif b['status'] == 'running' and b['pid'] and psutil.pid_exists(b['pid']):
                icon = "🟢"
            else:
                icon = "🔴"
            markup.add(mk_btn(f"{icon} {b['filename']}", callback_data=f"manage_{b['id']}", style=PRIMARY))

        markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
        send_or_edit(chat_id, "⚙️ **Select a bot to manage:**", markup, msg_id)

    elif data.startswith("manage_"):
        bot_id = int(data.split("_")[1])
        render_bot_control(chat_id, bot_id, msg_id)

    elif data.startswith("startbot_"):
        bot_id = int(data.split("_")[1])
        start_bot_action(chat_id, bot_id, msg_id)

    elif data.startswith("stopbot_"):
        bot_id = int(data.split("_")[1])
        stop_bot_action(chat_id, bot_id, msg_id)

    elif data.startswith("logbot_"):
        bot_id = int(data.split("_")[1])
        show_logs_action(chat_id, bot_id, msg_id)

    elif data.startswith("clearlog_"):
        bot_id = int(data.split("_")[1])
        clear_logs_action(chat_id, bot_id, msg_id)

    elif data.startswith("piplist_"):
        bot_id = int(data.split("_")[1])
        show_pip_action(chat_id, bot_id, msg_id)

    elif data.startswith("delbot_"):
        bot_id = int(data.split("_")[1])
        soft_delete_bot_action(chat_id, bot_id, msg_id)

    elif data.startswith("sendcmd_"):
        bot_id = int(data.split("_")[1])
        m = bot.send_message(
            chat_id,
            "💻 **Terminal Command পাঠান।**\n\n"
            "যেকোনো command চলবে। উদাহরণ:\n"
            "`pip install requests flask`\n"
            "`python --version`\n"
            "`ls -la`\n"
            "`cat requirements.txt`\n\n"
            "⚠️ Command টি Bot এর ফোল্ডারে Execute হবে।"
        )
        bot.register_next_step_handler(m, process_send_command, bot_id)

# ==================== PROFILE / DEPOSIT ====================
def render_profile(chat_id, user_id, msg_id=None):
    row = get_user_row(user_id)
    if not row:
        send_or_edit(chat_id, "❌ **প্রোফাইল পাওয়া যায়নি।**", None, msg_id)
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as c FROM hosted_bots WHERE user_id = ? AND deleted_by_user = 0", (user_id,))
    bot_count = cursor.fetchone()['c']
    conn.close()

    status = "👑 Prime VIP" if is_prime_user(user_id) else "🆓 Free User"
    msg = (
        f"👤 **My Profile**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ **Name:** `{md_escape(row['first_name']) or 'Unknown'}`\n"
        f"🆔 **User ID:** `{user_id}`\n"
        f"💎 **Status:** {status}\n"
        f"🤖 **Bot Limit:** `{row['bot_limit']}` | **Hosted:** `{bot_count}`\n"
        f"⏳ **Expire:** `{row['prime_expire'] or 'N/A'}`\n"
        f"👛 **Wallet Balance:** `{row['balance']}` TK\n"
        f"📊 **Referrals:** `{row['referral_count']}`"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("💰 Deposit Balance", callback_data="deposit_start", style=SUCCESS))
    markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def process_deposit_amount(message):
    user_id = message.from_user.id
    try:
        amount = int(message.text.strip())
        if amount <= 0:
            raise ValueError
    except Exception:
        bot.reply_to(message, "❌ **সঠিক সংখ্যা লিখুন (0 এর বেশি)।**")
        return

    methods = get_active_methods()
    if not methods:
        bot.reply_to(message, "⚠️ **এখন কোনো Payment Method Active নেই। Admin এর সাথে যোগাযোগ করুন।**")
        return

    markup = types.InlineKeyboardMarkup(row_width=1)
    for m in methods:
        markup.add(mk_btn(f"💠 {m['name']}", callback_data=f"depmethod_{amount}_{m['id']}", style=PRIMARY))
    markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
    bot.send_message(message.chat.id, f"💳 **`{amount}` TK Deposit করতে কোন মাধ্যম ব্যবহার করবেন?**", parse_mode="Markdown", reply_markup=markup)

def render_deposit_method_detail(chat_id, amount, method_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_methods WHERE id = ?", (method_id,))
    m = cursor.fetchone()
    conn.close()

    if not m:
        send_or_edit(chat_id, "❌ **Payment Method পাওয়া যায়নি।**", None, msg_id)
        return

    msg = (
        f"💳 **Deposit - {m['name']}**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📮 **Send To:** `{m['details']}`\n"
        f"💰 **Amount:** `{amount}` TK\n\n"
        f"📲 Payment সম্পন্ন করার পর নিচের বাটনে ক্লিক করে TrxID জমা দিন।"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🧾 I've Paid - Submit TrxID", callback_data=f"depsubtrx_{amount}_{method_id}", style=SUCCESS))
    markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

# ==================== PRIME ZONE / PLAN FLOW ====================
def render_prime_zone(chat_id, user_id, msg_id=None):
    is_prime = is_prime_user(user_id)
    row = get_user_row(user_id)
    status = "👑 PRIME VIP MEMBER" if is_prime else "FREE PLAN USER"
    expire_line = ""
    if is_prime and row and row['prime_expire']:
        expire_line = f"⏳ **মেয়াদ শেষ:** `{row['prime_expire']}`\n"
    balance_line = f"👛 **Wallet Balance:** `{row['balance'] if row else 0}` TK\n"

    plans = get_active_plans()

    msg = (
        f"👑 **PRIME VIP ZONE** 👑\n"
        f"🎬 *Made by Sohan YT*\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **Your Status:** {status}\n"
        f"🤖 **Current Bot Limit:** `{get_bot_limit(user_id)}`\n"
        f"{expire_line}"
        f"{balance_line}\n"
        f"🔥 **নিচে থেকে একটি Plan বেছে নিন:**"
    )

    markup = types.InlineKeyboardMarkup(row_width=1)
    if plans:
        for p in plans:
            markup.add(mk_btn(
                f"🤖 {p['bots']} Bots | 📅 {p['days']} Days | 💰 {p['price']} TK",
                callback_data=f"planview_{p['id']}", style=PRIMARY
            ))
    else:
        msg += "\n\n⚠️ **এখন কোনো Plan চালু নেই। পরে আবার চেষ্টা করুন।**"

    markup.add(mk_btn("⏳ My Subscription Status", callback_data="my_subscription", style=PRIMARY))
    markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_plan_view(chat_id, plan_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    p = cursor.fetchone()
    conn.close()

    if not p or p['active'] == 0:
        send_or_edit(chat_id, "❌ **এই Plan টি এখন Available নেই।**", None, msg_id)
        return

    msg = (
        f"🗂️ **Plan Details**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot Limit:** `{p['bots']}` Bots\n"
        f"📅 **Duration:** `{p['days']}` Days\n"
        f"💰 **Price:** `{p['price']}` TK\n"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("💳 Pay Now", callback_data=f"payplan_{p['id']}", style=SUCCESS))
    markup.add(mk_btn("🔙 Back to Plans", callback_data="prime_zone", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_payment_methods(chat_id, user_id, plan_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    p = cursor.fetchone()
    conn.close()

    if not p or p['active'] == 0:
        send_or_edit(chat_id, "❌ **এই Plan টি এখন Available নেই।**", None, msg_id)
        return

    methods = get_active_methods()
    row = get_user_row(user_id)
    balance = row['balance'] if row else 0

    msg = (
        f"💳 **আপনি কোন মাধ্যমে Payment করবেন?**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗂️ Plan: `{p['bots']} Bots / {p['days']} Days`\n"
        f"💰 Amount: `{p['price']}` TK\n"
        f"👛 Your Balance: `{balance}` TK"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)

    if p['price'] > 0 and balance >= p['price']:
        markup.add(mk_btn(f"✅ Buy Now with Wallet Balance ({balance} TK)", callback_data=f"balpay_{plan_id}", style=SUCCESS))
        msg += "\n\n👛 **আপনার Balance দিয়েই এই Plan সরাসরি কিনতে পারবেন!**"
    elif 0 < balance < p['price']:
        gap = p['price'] - balance
        markup.add(mk_btn(f"👛 Use Balance + Deposit ৳{gap} to Unlock", callback_data=f"gapstart_{plan_id}", style=SUCCESS))
        msg += f"\n\n💡 **আপনার Balance যথেষ্ট নয়। মাত্র ৳{gap} Deposit করলেই Plan Unlock হবে!**"

    for m in methods:
        markup.add(mk_btn(f"💠 Pay Full via {m['name']}", callback_data=f"paymethod_{plan_id}_{m['id']}", style=PRIMARY))

    if not methods:
        msg += "\n\n⚠️ **এখন কোনো Payment Method Active নেই। Admin এর সাথে যোগাযোগ করুন।**"
    markup.add(mk_btn("🔙 Back", callback_data=f"planview_{plan_id}", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_method_detail(chat_id, plan_id, method_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    p = cursor.fetchone()
    cursor.execute("SELECT * FROM payment_methods WHERE id = ?", (method_id,))
    m = cursor.fetchone()
    conn.close()

    if not p or not m:
        send_or_edit(chat_id, "❌ **তথ্য পাওয়া যায়নি, আবার চেষ্টা করুন।**", None, msg_id)
        return

    msg = (
        f"💳 **Payment Info - {m['name']}**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📮 **Send To:** `{m['details']}`\n"
        f"💰 **Amount:** `{p['price']}` TK\n\n"
        f"📲 Payment সম্পন্ন করার পর নিচের বাটনে ক্লিক করে TrxID জমা দিন। Admin Accept করলেই Plan চালু হয়ে যাবে।"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🧾 I've Paid - Submit TrxID", callback_data=f"subtrx_{plan_id}_{method_id}", style=SUCCESS))
    markup.add(mk_btn("🔙 Back", callback_data=f"payplan_{plan_id}", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def process_balance_payment(chat_id, user_id, plan_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    p = cursor.fetchone()
    conn.close()

    if not p or p['active'] == 0:
        send_or_edit(chat_id, "❌ **এই Plan টি এখন Available নেই।**", None, msg_id)
        return

    row = get_user_row(user_id)
    balance = row['balance'] if row else 0
    if balance < p['price']:
        send_or_edit(chat_id, "❌ **আপনার Wallet Balance যথেষ্ট নয়।**", None, msg_id)
        return

    adjust_balance(user_id, -p['price'])
    add_prime_days(user_id, p['days'])
    new_limit = add_bot_limit(user_id, p['bots'])

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO payment_requests (user_id, req_type, plan_id, method, amount, trx_id, status, created_at, decided_at) "
        "VALUES (?, 'plan', ?, 'Wallet Balance', ?, 'WALLET-AUTO', 'accepted', ?, ?)",
        (user_id, plan_id, p['price'], now_str, now_str)
    )
    conn.commit()
    conn.close()

    msg = (
        f"✅ **Payment Successful!**\n"
        f"🗂️ Plan: `+{p['bots']} Bots / +{p['days']} Days` Activated Instantly.\n"
        f"🤖 New Total Bot Limit: `{new_limit}`\n"
        f"👛 `{p['price']}` TK deducted from your Wallet."
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🔙 Main Menu", callback_data="main_menu", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_gap_methods(chat_id, user_id, plan_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    p = cursor.fetchone()
    conn.close()

    if not p or p['active'] == 0:
        send_or_edit(chat_id, "❌ **এই Plan টি এখন Available নেই।**", None, msg_id)
        return

    row = get_user_row(user_id)
    balance = row['balance'] if row else 0
    gap = max(0, p['price'] - balance)
    if gap == 0:
        process_balance_payment(chat_id, user_id, plan_id, msg_id)
        return

    methods = get_active_methods()
    msg = (
        f"👛 **Balance + Deposit দিয়ে Plan Unlock করুন**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗂️ Plan Price: `{p['price']}` TK\n"
        f"👛 Your Balance: `{balance}` TK\n"
        f"💰 Deposit Needed: `{gap}` TK\n\n"
        f"নিচে থেকে একটি Payment Method বেছে `{gap}` TK পাঠান:"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    for m in methods:
        markup.add(mk_btn(f"💠 {m['name']}", callback_data=f"gapmethod_{plan_id}_{m['id']}", style=PRIMARY))
    if not methods:
        msg += "\n\n⚠️ **এখন কোনো Payment Method Active নেই। Admin এর সাথে যোগাযোগ করুন।**"
    markup.add(mk_btn("🔙 Back", callback_data=f"payplan_{plan_id}", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_gap_method_detail(chat_id, user_id, plan_id, method_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    p = cursor.fetchone()
    cursor.execute("SELECT * FROM payment_methods WHERE id = ?", (method_id,))
    m = cursor.fetchone()
    conn.close()

    if not p or not m:
        send_or_edit(chat_id, "❌ **তথ্য পাওয়া যায়নি, আবার চেষ্টা করুন।**", None, msg_id)
        return

    row = get_user_row(user_id)
    balance = row['balance'] if row else 0
    gap = max(0, p['price'] - balance)

    msg = (
        f"💳 **Deposit ৳{gap} - {m['name']}**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📮 **Send To:** `{m['details']}`\n"
        f"💰 **Amount to Send:** `{gap}` TK\n\n"
        f"📲 Payment করার পর TrxID জমা দিন। Admin Accept করলেই Balance যোগ হয়ে Plan সাথে সাথে Activate হবে।"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🧾 I've Paid - Submit TrxID", callback_data=f"gapsubtrx_{plan_id}_{method_id}", style=SUCCESS))
    markup.add(mk_btn("🔙 Back", callback_data=f"payplan_{plan_id}", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

# ==================== ADMIN: REFERRAL BONUS ====================
def process_admin_setref(message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        amount = int(message.text.strip())
        if amount < 0:
            raise ValueError
    except Exception:
        bot.reply_to(message, "❌ **সঠিক সংখ্যা লিখুন (0 বা তার বেশি)।**")
        return
    set_setting("referral_bonus_tk", amount)
    bot.reply_to(message, f"✅ **প্রতি Referral-এ এখন `{amount}` TK দেওয়া হবে।**")

# ==================== ADMIN: SUPPORT / OFFICIAL CHANNEL SETTINGS ====================
def render_support_settings(chat_id, msg_id=None):
    admin_uname = get_admin_support_username()
    channel_link = get_official_channel_link()
    msg = (
        f"🛠️ **Support & Channel Settings**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📞 **Admin Support:** `{('@' + admin_uname) if admin_uname else 'সেট করা নেই'}`\n"
        f"📢 **Official Channel:** `{channel_link or 'সেট করা নেই'}`"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(mk_btn("✏️ Set/Change Admin Support", callback_data="admin_setadminsupport", style=PRIMARY))
    if admin_uname:
        markup.add(mk_btn("🗑️ Remove Admin Support", callback_data="admin_removeadminsupport", style=DANGER))
    markup.add(mk_btn("✏️ Set/Change Official Channel", callback_data="admin_setofficialchannel", style=PRIMARY))
    if channel_link:
        markup.add(mk_btn("🗑️ Remove Official Channel", callback_data="admin_removeofficialchannel", style=DANGER))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def process_admin_setadminsupport(message):
    if message.from_user.id != ADMIN_ID:
        return
    uname = message.text.strip().lstrip("@")
    if not uname:
        bot.reply_to(message, "❌ **সঠিক Username লিখুন।**")
        return
    set_setting("admin_support_username", uname)
    bot.reply_to(message, f"✅ **Admin Support সেট করা হয়েছে:** @{uname}")

def process_admin_setofficialchannel(message):
    if message.from_user.id != ADMIN_ID:
        return
    link = message.text.strip()
    if not link.startswith("http") and not link.startswith("t.me"):
        bot.reply_to(message, "❌ **সঠিক Link লিখুন (https://t.me/... দিয়ে শুরু হতে হবে)।**")
        return
    if not link.startswith("http"):
        link = "https://" + link
    set_setting("official_channel_link", link)
    bot.reply_to(message, f"✅ **Official Channel সেট করা হয়েছে:** {link}")

# ==================== ADMIN: GLOBAL FREE PLAN SETTINGS ====================
def render_free_plan_settings(chat_id, msg_id=None):
    bots, days, hours, minutes = get_free_plan_config()
    seconds = get_free_plan_seconds()
    time_desc = "♾️ Unlimited (কোনো Time Limit নেই)" if seconds <= 0 else f"{days}d {hours}h {minutes}m"
    enabled = is_free_plan_enabled()
    status_desc = "🟢 ON (নতুন/ফ্রি ইউজাররা হোস্ট করতে পারবে)" if enabled else "🔴 OFF (ফ্রি ইউজাররা হোস্ট করতে পারবে না)"
    msg = (
        f"🆓 **Global Free Plan Settings**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"নতুন/ফ্রি ইউজাররা এই লিমিট অনুযায়ী Bot Host করতে পারবে। সময় শেষ হলে "
        f"তাদের সব Bot অটোমেটিক বন্ধ হয়ে যাবে এবং Plan কেনার জন্য বলা হবে।\n\n"
        f"⚙️ **Free Plan Status:** {status_desc}\n"
        f"🤖 **Bot Limit:** `{bots}` Bot(s)\n"
        f"⏳ **Hosting Time:** `{time_desc}`"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(mk_btn(
        f"{'🔴 Turn Free Plan OFF' if enabled else '🟢 Turn Free Plan ON'}",
        callback_data="admin_togglefreeplan", style=(DANGER if enabled else SUCCESS)
    ))
    markup.add(mk_btn("✏️ Set/Change Free Plan", callback_data="admin_setfreeplanconfig", style=PRIMARY))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def process_admin_setfreeplanconfig(message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        parts = message.text.strip().split("-")
        if len(parts) != 4:
            raise ValueError
        bots, days, hours, minutes = (int(p) for p in parts)
        if bots < 0 or days < 0 or hours < 0 or minutes < 0:
            raise ValueError
    except Exception:
        bot.reply_to(
            message,
            "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `bots-days-hours-minutes`\nউদাহরণ: `2-0-0-10` (২টি Bot, ১০ মিনিট হোস্টিং টাইম)"
        )
        return
    set_free_plan_config(bots, days, hours, minutes)
    seconds = days * 86400 + hours * 3600 + minutes * 60
    time_desc = "Unlimited" if seconds <= 0 else f"{days}d {hours}h {minutes}m"
    bot.reply_to(
        message,
        f"✅ **Global Free Plan Update করা হয়েছে।**\n🤖 Bot Limit: `{bots}` | ⏳ Time: `{time_desc}`\n\n"
        f"⚠️ এটি শুধু নতুন ইউজার এবং এখন থেকে Free ইউজারদের Time Tracking-এ প্রযোজ্য হবে।"
    )
    render_free_plan_settings(message.chat.id)

# ==================== ADMIN: FORCE-JOIN CHANNELS ====================
def render_admin_forcechannels(chat_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM force_channels ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()

    msg = "📢 **Force-Join Channels**\n━━━━━━━━━━━━━━━━━━━\nইউজারকে বট ব্যবহার করার আগে এই চ্যানেল/লিংকগুলোতে Join করতে হবে।\n\n"
    markup = types.InlineKeyboardMarkup(row_width=2)
    if not rows:
        msg += "কোনো চ্যানেল যোগ করা হয়নি।"
    for ch in rows:
        icon = "🟢" if ch['active'] == 1 else "🔴"
        label = f"@{ch['username']}" if ch['username'] else (ch['link'] or 'Private Link')
        verify_note = "" if _resolve_channel_verify_target(ch) else " (⚠️ Unverifiable, only shown)"
        msg += f"{icon} `#{ch['id']}` — {label}{verify_note}\n"
        markup.add(
            mk_btn(f"{'Disable' if ch['active'] else 'Enable'} #{ch['id']}", callback_data=f"admin_toggleforcechannel_{ch['id']}", style=(DANGER if ch['active'] else SUCCESS)),
            mk_btn(f"🗑️ Remove #{ch['id']}", callback_data=f"admin_delforcechannel_{ch['id']}", style=DANGER)
        )
    markup.add(mk_btn("➕ Add Channel/Link", callback_data="admin_addforcechannel", style=SUCCESS))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def _parse_channel_link(raw):
    """Parses '@username', 'link' or 'link|chat_id' input. Returns (link, username_or_None, chat_id_or_None)."""
    parts = raw.strip().split("|")
    first = parts[0].strip()
    chat_id = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None

    # ---- @username shortcut: admin can just type @channelusername ----
    if first.startswith("@"):
        uname = first[1:].strip().rstrip("/")
        link = f"https://t.me/{uname}" if uname else first
        username = uname or None
        return link, username, chat_id

    link = first
    if not link.startswith("http"):
        link = "https://" + link.lstrip("/")

    username = None
    try:
        after = link.split("t.me/", 1)[1]
        segment = after.split("?")[0].split("/")[0]
        if segment and not segment.startswith("+") and segment.lower() not in ("joinchat", "addlist"):
            username = segment
    except Exception:
        pass
    return link, username, chat_id

def process_admin_addforcechannel(message):
    if message.from_user.id != ADMIN_ID:
        return
    raw = message.text.strip()
    if not raw:
        bot.reply_to(message, "❌ **সঠিক Link লিখুন।**")
        return
    link, username, chat_id = _parse_channel_link(raw)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO force_channels (username, active, link, chat_id) VALUES (?, 1, ?, ?)",
        (username, link, chat_id)
    )
    conn.commit()
    conn.close()
    note = "" if (username or chat_id) else "\n⚠️ **Username বা Chat ID পাওয়া যায়নি — এই চ্যানেলের Join শুধু বাটন হিসেবে দেখানো হবে, Verify করা যাবে না।**"
    bot.reply_to(message, f"✅ **Force-Join চ্যানেল যোগ হয়েছে:** {link}{note}")

def toggle_force_channel(ch_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT active FROM force_channels WHERE id = ?", (ch_id,))
    row = cursor.fetchone()
    if row:
        cursor.execute("UPDATE force_channels SET active = ? WHERE id = ?", (0 if row['active'] else 1, ch_id))
        conn.commit()
    conn.close()

def delete_force_channel(ch_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM force_channels WHERE id = ?", (ch_id,))
    conn.commit()
    conn.close()

# ==================== ADMIN: PLANS ====================
def render_admin_plans(chat_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM plans ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()

    msg = "🗂️ **Manage Plans**\n━━━━━━━━━━━━━━━━━━━\n"
    markup = types.InlineKeyboardMarkup(row_width=3)
    if not rows:
        msg += "কোনো Plan তৈরি করা হয়নি।"
    for p in rows:
        icon = "🟢" if p['active'] == 1 else "🔴"
        msg += f"{icon} `#{p['id']}` — {p['bots']} Bots / {p['days']} Days / {p['price']} TK\n"
        markup.add(
            mk_btn("✏️ Edit", callback_data=f"admin_editplan_{p['id']}", style=PRIMARY),
            mk_btn(f"{'Disable' if p['active'] else 'Enable'}", callback_data=f"admin_planstatus_{p['id']}", style=(DANGER if p['active'] else SUCCESS)),
            mk_btn("🗑️ Delete", callback_data=f"admin_delplan_{p['id']}", style=DANGER)
        )
    markup.add(mk_btn("➕ Add New Plan", callback_data="admin_addplan", style=SUCCESS))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def process_admin_addplan(message, plan_type="standard"):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        bots_s, days_s, price_s = message.text.strip().split("-")
        bots, days, price = int(bots_s), int(days_s), int(price_s)
    except Exception:
        bot.reply_to(message, "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `bots-days-price` যেমন `4-30-100`")
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO plans (bots, days, price, active, plan_type) VALUES (?, ?, ?, 1, ?)",
        (bots, days, price, plan_type)
    )
    conn.commit()
    conn.close()
    bot.reply_to(message, f"✅ **নতুন Plan যোগ হয়েছে:** {bots} Bots / {days} Days / {price} TK")

def process_admin_editplan(message, plan_id):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        bots_s, days_s, price_s = message.text.strip().split("-")
        bots, days, price = int(bots_s), int(days_s), int(price_s)
    except Exception:
        bot.reply_to(message, "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `bots-days-price` যেমন `4-30-100`")
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE plans SET bots = ?, days = ?, price = ? WHERE id = ?", (bots, days, price, plan_id))
    conn.commit()
    conn.close()
    bot.reply_to(message, f"✅ **Plan `#{plan_id}` আপডেট হয়েছে:** {bots} Bots / {days} Days / {price} TK")

def toggle_plan_status(plan_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT active FROM plans WHERE id = ?", (plan_id,))
    row = cursor.fetchone()
    if row:
        cursor.execute("UPDATE plans SET active = ? WHERE id = ?", (0 if row['active'] else 1, plan_id))
        conn.commit()
    conn.close()

def delete_plan(plan_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
    conn.commit()
    conn.close()

# ==================== ADMIN: PAYMENT METHODS ====================
def render_admin_methods(chat_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_methods ORDER BY id ASC")
    rows = cursor.fetchall()
    conn.close()

    msg = "💳 **Manage Payment Methods**\n━━━━━━━━━━━━━━━━━━━\n"
    markup = types.InlineKeyboardMarkup(row_width=2)
    if not rows:
        msg += "কোনো Payment Method যোগ করা হয়নি।"
    for m in rows:
        icon = "🟢" if m['active'] == 1 else "🔴"
        msg += f"{icon} `#{m['id']}` — **{m['name']}**: `{m['details']}`\n"
        markup.add(
            mk_btn(f"{'Disable' if m['active'] else 'Enable'} #{m['id']}", callback_data=f"admin_methodstatus_{m['id']}", style=(DANGER if m['active'] else SUCCESS)),
            mk_btn(f"🗑️ Delete #{m['id']}", callback_data=f"admin_delmethod_{m['id']}", style=DANGER)
        )
    markup.add(mk_btn("➕ Add New Method", callback_data="admin_addmethod", style=SUCCESS))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def process_admin_addmethod(message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        name, details = message.text.strip().split("-", 1)
        name, details = name.strip(), details.strip()
    except Exception:
        bot.reply_to(message, "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `Name-Details` যেমন `bKash-017XXXXXXXX`")
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO payment_methods (name, details, active) VALUES (?, ?, 1)", (name, details))
    conn.commit()
    conn.close()
    bot.reply_to(message, f"✅ **নতুন Payment Method যোগ হয়েছে:** {name} — {details}")

def toggle_method_status(method_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT active FROM payment_methods WHERE id = ?", (method_id,))
    row = cursor.fetchone()
    if row:
        cursor.execute("UPDATE payment_methods SET active = ? WHERE id = ?", (0 if row['active'] else 1, method_id))
        conn.commit()
    conn.close()

def delete_method(method_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM payment_methods WHERE id = ?", (method_id,))
    conn.commit()
    conn.close()

# ==================== ADMIN PANEL / PAYMENT REQUESTS ====================
def render_admin_panel(chat_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as u FROM users")
    u_cnt = cursor.fetchone()['u']
    cursor.execute("SELECT COUNT(*) as p FROM users WHERE is_prime = 1")
    p_cnt = cursor.fetchone()['p']
    cursor.execute("SELECT COUNT(*) as b FROM hosted_bots")
    b_cnt = cursor.fetchone()['b']
    cursor.execute("SELECT COUNT(*) as pend FROM payment_requests WHERE status = 'pending'")
    pend_cnt = cursor.fetchone()['pend']
    cursor.execute("SELECT COALESCE(SUM(amount),0) as rev FROM payment_requests WHERE status = 'accepted'")
    revenue = cursor.fetchone()['rev']
    cursor.execute("SELECT COUNT(*) as banned FROM users WHERE banned = 1")
    banned_cnt = cursor.fetchone()['banned']
    conn.close()

    msg = (
        f"⚙️ **ADMIN PANEL**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"👥 Users: `{u_cnt}` | 💎 Prime: `{p_cnt}` | 🚫 Banned: `{banned_cnt}`\n"
        f"🤖 Bots: `{b_cnt}`\n"
        f"🧾 Pending Payments: `{pend_cnt}`\n"
        f"💵 Total Revenue: `{revenue}` TK\n"
        f"👥 Referral Bonus: `{get_referral_bonus_tk()}` TK / referral"
    )
    send_or_edit(chat_id, msg, admin_panel_keyboard(), msg_id)

def render_server_stats(chat_id, msg_id=None):
    cpu = psutil.cpu_percent()
    ram = psutil.virtual_memory()

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as total FROM hosted_bots")
    total_bots = cursor.fetchone()['total']
    cursor.execute("SELECT COUNT(*) as running FROM hosted_bots WHERE status='running'")
    running_bots = cursor.fetchone()['running']
    conn.close()

    msg = (
        f"🖥️ **Server Real-time Status**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🧠 **CPU:** `{cpu}%` | 💾 **RAM:** `{ram.percent}%`\n"
        f"🤖 **Total Bots:** `{total_bots}`\n"
        f"🟢 **Running Bots:** `{running_bots}`"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🔄 Refresh Status", callback_data="server_stats", style=PRIMARY))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_pending_trx(chat_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_requests WHERE status = 'pending' ORDER BY id DESC LIMIT 10")
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
        send_or_edit(chat_id, "✅ **কোনো Pending Payment নেই।**", markup, msg_id)
        return

    msg = f"🧾 **Pending Payments ({len(rows)}):**\n━━━━━━━━━━━━━━━━━━━\n"
    markup = types.InlineKeyboardMarkup(row_width=2)
    for r in rows:
        type_label = {"plan": "🗂️ Plan Purchase", "plan_gap": "👛 Balance Top-up + Plan", "deposit": "💰 Wallet Deposit"}.get(r['req_type'], r['req_type'])
        plan_line = f"🗂️ Plan `#{r['plan_id']}`\n" if r['plan_id'] else ""
        msg += (
            f"🆔 Req `{r['id']}` | 👤 User `{r['user_id']}`\n"
            f"{type_label}\n"
            f"{plan_line}"
            f"💰 {r['amount']} TK | 💳 {r['method']}\n"
            f"TrxID: `{r['trx_id']}`\n"
            f"🕒 {r['created_at']}\n\n"
        )
        markup.add(
            mk_btn(f"✅ Accept #{r['id']}", callback_data=f"trxaccept_{r['id']}", style=SUCCESS),
            mk_btn(f"❌ Reject #{r['id']}", callback_data=f"trxreject_{r['id']}", style=DANGER)
        )
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def decide_trx(chat_id, msg_id, req_id, decision):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_requests WHERE id = ?", (req_id,))
    r = cursor.fetchone()

    if not r or r['status'] != 'pending':
        conn.close()
        render_pending_trx(chat_id, msg_id)
        return

    plan = None
    if r['plan_id']:
        cursor.execute("SELECT * FROM plans WHERE id = ?", (r['plan_id'],))
        plan = cursor.fetchone()

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("UPDATE payment_requests SET status = ?, decided_at = ? WHERE id = ?", (decision, now_str, req_id))
    conn.commit()
    conn.close()

    if decision == "accepted":
        req_type = r['req_type']
        if req_type == 'plan' and plan:
            add_prime_days(r['user_id'], plan['days'])
            new_limit = add_bot_limit(r['user_id'], plan['bots'])
            try:
                bot.send_message(
                    r['user_id'],
                    f"✅ **আপনার Payment (TrxID: `{r['trx_id']}`) Accept হয়েছে!**\n"
                    f"👑 +{plan['bots']} Bots / +{plan['days']} Days যোগ হয়েছে।\n"
                    f"🤖 নতুন Total Bot Limit: `{new_limit}`",
                    parse_mode="Markdown"
                )
            except Exception:
                pass

        elif req_type == 'deposit':
            new_bal = adjust_balance(r['user_id'], r['amount'])
            try:
                bot.send_message(
                    r['user_id'],
                    f"✅ **আপনার Deposit (TrxID: `{r['trx_id']}`) Accept হয়েছে!**\n"
                    f"👛 `{r['amount']}` TK যোগ হয়েছে। নতুন Balance: `{new_bal}` TK",
                    parse_mode="Markdown"
                )
            except Exception:
                pass

        elif req_type == 'plan_gap' and plan:
            new_bal = adjust_balance(r['user_id'], r['amount'])
            if new_bal >= plan['price']:
                adjust_balance(r['user_id'], -plan['price'])
                add_prime_days(r['user_id'], plan['days'])
                new_limit = add_bot_limit(r['user_id'], plan['bots'])
                try:
                    bot.send_message(
                        r['user_id'],
                        f"✅ **Deposit Accept হয়েছে এবং Plan Activate হয়েছে!**\n"
                        f"👑 +{plan['bots']} Bots / +{plan['days']} Days যোগ হয়েছে।\n"
                        f"🤖 নতুন Total Bot Limit: `{new_limit}`",
                        parse_mode="Markdown"
                    )
                except Exception:
                    pass
            else:
                try:
                    bot.send_message(
                        r['user_id'],
                        f"✅ **আপনার Deposit (TrxID: `{r['trx_id']}`) Accept হয়েছে!**\n"
                        f"👛 নতুন Balance: `{new_bal}` TK। Plan কিনতে আবার চেষ্টা করুন।",
                        parse_mode="Markdown"
                    )
                except Exception:
                    pass

    elif decision == "rejected":
        try:
            bot.send_message(
                r['user_id'],
                f"❌ **আপনার Request (TrxID: `{r['trx_id']}`) Reject হয়েছে।**\n"
                f"সঠিক তথ্য দিয়ে আবার চেষ্টা করুন অথবা Admin এর সাথে যোগাযোগ করুন।",
                parse_mode="Markdown"
            )
        except Exception:
            pass

    render_pending_trx(chat_id, msg_id)

def render_trx_history(chat_id, msg_id, page=0):
    limit = 10
    offset = page * limit
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_requests WHERE status != 'pending' ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))
    rows = cursor.fetchall()
    conn.close()

    if not rows and page == 0:
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
        send_or_edit(chat_id, "📜 **কোনো Payment History নেই।**", markup, msg_id)
        return

    msg = f"📜 **Payment History (page {page+1}):**\n━━━━━━━━━━━━━━━━━━━\n"
    for r in rows:
        icon = "✅" if r['status'] == 'accepted' else "❌"
        msg += f"{icon} Req `{r['id']}` | User `{r['user_id']}` | {r['req_type']} | {r['method']} | {r['amount']} TK\n"

    markup = types.InlineKeyboardMarkup(row_width=2)
    nav = []
    if page > 0:
        nav.append(mk_btn("⬅️ Prev", callback_data=f"admin_trx_history_{page-1}", style=PRIMARY))
    if len(rows) == limit:
        nav.append(mk_btn("Next ➡️", callback_data=f"admin_trx_history_{page+1}", style=PRIMARY))
    if nav:
        markup.add(*nav)
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def render_deposit_history(chat_id, msg_id, page=0):
    limit = 10
    offset = page * limit
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM payment_requests WHERE req_type = 'deposit' ORDER BY id DESC LIMIT ? OFFSET ?",
        (limit, offset)
    )
    rows = cursor.fetchall()
    conn.close()

    if not rows and page == 0:
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
        send_or_edit(chat_id, "💰 **কোনো Deposit History নেই।**", markup, msg_id)
        return

    msg = f"💰 **Deposit History (page {page+1}):**\n━━━━━━━━━━━━━━━━━━━\n"
    for r in rows:
        icon = {"accepted": "✅", "rejected": "❌", "pending": "⏳"}.get(r['status'], "•")
        u = get_user_row(r['user_id'])
        uname = f"@{md_escape(u['username'])}" if (u and u['username']) else "no-username"
        when = r['decided_at'] or r['created_at'] or ""
        msg += (
            f"{icon} Req `{r['id']}` | 👤 `{r['user_id']}` ({uname})\n"
            f"   💵 `{r['amount']}` TK | {md_escape(r['method'])} | {r['status']}"
            f"{(' | ' + when) if when else ''}\n"
        )

    markup = types.InlineKeyboardMarkup(row_width=2)
    nav = []
    if page > 0:
        nav.append(mk_btn("⬅️ Prev", callback_data=f"admin_deposit_history_{page-1}", style=PRIMARY))
    if len(rows) == limit:
        nav.append(mk_btn("Next ➡️", callback_data=f"admin_deposit_history_{page+1}", style=PRIMARY))
    if nav:
        markup.add(*nav)
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

# ==================== ADMIN: USERS ====================
def render_all_users(chat_id, msg_id, page=0):
    limit = 10
    offset = page * limit
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users ORDER BY user_id DESC LIMIT ? OFFSET ?", (limit, offset))
    rows = cursor.fetchall()
    cursor.execute("SELECT * FROM hosted_bots")
    all_bot_rows = cursor.fetchall()
    conn.close()

    running_total = sum(1 for r in all_bot_rows if _bot_is_running_row(r))

    msg = (
        f"👥 **All Users (page {page+1}):**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 **Total Bots Running Right Now:** `{running_total}`\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"নিচের লিস্ট থেকে একজন ইউজার Select করুন, অথবা Search করুন।"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(mk_btn("🔍 Search User", callback_data="admin_search_user", style=SUCCESS))
    for r in rows:
        badge = "👑" if r['is_prime'] else "🆓"
        ban_icon = "🚫" if r['banned'] else ""
        name = r['first_name'] or "Unknown"
        uname_tag = f" @{r['username']}" if r['username'] else ""
        markup.add(mk_btn(
            f"{badge}{ban_icon} {name}{uname_tag} | {r['user_id']}", callback_data=f"admin_user_{r['user_id']}", style=PRIMARY
        ))

    if not rows:
        msg += "\n\nকোনো ইউজার নেই।"

    nav = []
    if page > 0:
        nav.append(mk_btn("⬅️ Prev", callback_data=f"admin_users_{page-1}", style=PRIMARY))
    if len(rows) == limit:
        nav.append(mk_btn("Next ➡️", callback_data=f"admin_users_{page+1}", style=PRIMARY))
    if nav:
        markup.add(*nav)
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def process_admin_search_user(message):
    if message.from_user.id != ADMIN_ID:
        return
    ADMIN_SEARCH_STATE.pop(message.from_user.id, None)
    query = (message.text or "").strip().lstrip("@")
    chat_id = message.chat.id

    if not query:
        bot.reply_to(message, "❌ **কিছু লেখেননি। আবার চেষ্টা করুন।**")
        return

    conn = get_db()
    cursor = conn.cursor()
    target_row = None
    if query.isdigit():
        cursor.execute("SELECT * FROM users WHERE user_id = ?", (int(query),))
        target_row = cursor.fetchone()
    if not target_row:
        cursor.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (query,))
        target_row = cursor.fetchone()
    if not target_row:
        cursor.execute("SELECT * FROM users WHERE LOWER(username) LIKE LOWER(?) LIMIT 1", (f"%{query}%",))
        target_row = cursor.fetchone()
    conn.close()

    if not target_row:
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Back to Users", callback_data="admin_users_0", style=PRIMARY))
        bot.send_message(chat_id, f"❌ **`{query}` নামে/আইডিতে কোনো User পাওয়া যায়নি।**", reply_markup=markup, parse_mode="Markdown")
        return

    render_user_detail(chat_id, target_row['user_id'])

def render_user_detail(chat_id, target_id, msg_id=None):
    row = get_user_row(target_id)
    if not row:
        send_or_edit(chat_id, "❌ **ইউজার পাওয়া যায়নি।**", None, msg_id)
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as c FROM hosted_bots WHERE user_id = ? AND deleted_by_user = 0", (target_id,))
    bot_count = cursor.fetchone()['c']
    cursor.execute("SELECT COUNT(*) as c FROM hosted_bots WHERE user_id = ? AND deleted_by_user = 1", (target_id,))
    archived_count = cursor.fetchone()['c']
    conn.close()

    is_prime = is_prime_user(target_id)
    status = "👑 Prime VIP" if is_prime else "🆓 Free User"
    ban_status = "🚫 Banned" if row['banned'] else "✅ Active"
    free_time_line = ""
    if not is_prime:
        free_time_line = f"\n⏰ **Free Time বাকি:** `{free_time_remaining_text(target_id)}`"

    username_line = f"🔗 **Username:** @{md_escape(row['username'])}\n" if row['username'] else "🔗 **Username:** `Not set`\n"
    msg = (
        f"👤 **User Detail**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ **Name:** `{md_escape(row['first_name']) or 'Unknown'}`\n"
        f"🆔 **User ID:** `{target_id}`\n"
        f"{username_line}"
        f"💎 **Status:** {status}\n"
        f"🤖 **Bot Limit:** `{row['bot_limit']}` | **Hosted:** `{bot_count}` | **Archived (user-deleted):** `{archived_count}`\n"
        f"⏳ **Expire:** `{row['prime_expire'] or 'N/A'}`{free_time_line}\n"
        f"👛 **Balance:** `{row['balance']}` TK\n"
        f"🚦 **Account:** {ban_status}"
    )

    markup = types.InlineKeyboardMarkup(row_width=2)
    if row['banned']:
        markup.add(mk_btn("✅ Unban User", callback_data=f"admin_unban_{target_id}", style=SUCCESS))
    else:
        markup.add(mk_btn("🚫 Ban User", callback_data=f"admin_ban_{target_id}", style=DANGER))
    markup.add(
        mk_btn("💰 Add Balance", callback_data=f"admin_addbal_{target_id}", style=SUCCESS),
        mk_btn("💸 Cut Balance", callback_data=f"admin_cutbal_{target_id}", style=DANGER)
    )
    markup.add(
        mk_btn("🎁 Give Custom Plan", callback_data=f"admin_giveplan_{target_id}", style=SUCCESS),
        mk_btn("✏️ Edit Plan", callback_data=f"admin_edituserplan_{target_id}", style=PRIMARY)
    )
    markup.add(mk_btn("🗑️ Remove Plan", callback_data=f"admin_removeuserplan_{target_id}", style=DANGER))
    markup.add(mk_btn("📦 Download All Files (.zip) + Bot List", callback_data=f"admin_userzip_{target_id}", style=PRIMARY))
    markup.add(mk_btn("💬 Chat with User", callback_data=f"admin_chat_{target_id}", style=SUCCESS))
    markup.add(mk_btn("🔙 Back to Users", callback_data="admin_users_0", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def start_admin_chat(admin_chat_id, target_id):
    row = get_user_row(target_id)
    if not row:
        bot.send_message(admin_chat_id, "❌ **ইউজার পাওয়া যায়নি।**")
        return
    uname = f"@{md_escape(row['username'])}" if row['username'] else "no-username"
    ADMIN_CHAT_TARGET[ADMIN_ID] = target_id
    USER_IN_ADMIN_CHAT.add(target_id)
    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🔴 End Chat", callback_data="admin_chat_end", style=DANGER))
    m = bot.send_message(
        admin_chat_id,
        f"💬 **Live Chat শুরু হয়েছে User `{target_id}` ({uname}) এর সাথে।**\n"
        f"যা কিছু লিখবেন তা সরাসরি User কে পাঠানো হবে, এবং User এর Reply এখানে আসবে।\n"
        f"চ্যাট বন্ধ করতে নিচের বাটনে চাপুন বা /endchat লিখুন।",
        reply_markup=markup
    )
    bot.register_next_step_handler(m, process_admin_chat_message)
    try:
        bot.send_message(target_id, "💬 **Admin আপনার সাথে চ্যাট শুরু করেছেন। রিপ্লাই দিতে পারেন।**")
    except Exception:
        pass

def end_admin_chat(admin_chat_id):
    target_id = ADMIN_CHAT_TARGET.pop(ADMIN_ID, None)
    if target_id is not None:
        USER_IN_ADMIN_CHAT.discard(target_id)
    bot.send_message(admin_chat_id, "🔴 **Chat বন্ধ করা হয়েছে।**")

def process_admin_chat_message(message):
    if message.from_user.id != ADMIN_ID:
        return
    target_id = ADMIN_CHAT_TARGET.get(ADMIN_ID)
    if target_id is None:
        return  # chat already ended
    text = (message.text or "").strip()
    if text == "/endchat":
        end_admin_chat(message.chat.id)
        return
    try:
        bot.copy_message(target_id, message.chat.id, message.message_id)
    except Exception:
        bot.send_message(message.chat.id, "❌ **Message পাঠানো যায়নি (হয়তো User Bot Block করেছে)।**")
        return
    # keep the chat session alive for the next message
    m = bot.send_message(message.chat.id, "✅ পাঠানো হয়েছে। পরবর্তী মেসেজ লিখুন (বন্ধ করতে /endchat)।")
    bot.register_next_step_handler(m, process_admin_chat_message)

def process_admin_addbal(message, target_id):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        amount = int(message.text.strip())
    except Exception:
        bot.reply_to(message, "❌ **শুধু সংখ্যা লিখুন।**")
        return
    new_bal = adjust_balance(target_id, amount)
    bot.reply_to(message, f"✅ **User `{target_id}` এর Balance-এ `{amount}` TK যোগ হয়েছে। নতুন Balance: `{new_bal}` TK**")
    try:
        bot.send_message(target_id, f"💰 **আপনার Wallet-এ `{amount}` TK যোগ করা হয়েছে (Admin কর্তৃক)।**")
    except Exception:
        pass

def process_admin_cutbal(message, target_id):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        amount = int(message.text.strip())
    except Exception:
        bot.reply_to(message, "❌ **শুধু সংখ্যা লিখুন।**")
        return
    new_bal = adjust_balance(target_id, -amount)
    bot.reply_to(message, f"✅ **User `{target_id}` এর Balance থেকে `{amount}` TK কাটা হয়েছে। নতুন Balance: `{new_bal}` TK**")
    try:
        bot.send_message(target_id, f"💸 **আপনার Wallet থেকে `{amount}` TK কাটা হয়েছে (Admin কর্তৃক)।**")
    except Exception:
        pass

def process_admin_giveplan(message, target_id):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        bots_s, days_s = message.text.strip().split("-")
        bots, days = int(bots_s), int(days_s)
        if bots < 0 or days < 0:
            raise ValueError
    except Exception:
        bot.reply_to(message, "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `bots-days` যেমন `5-30`")
        return
    new_limit = give_custom_plan(target_id, bots, days)
    bot.reply_to(
        message,
        f"✅ **User `{target_id}` কে Custom Plan দেওয়া হয়েছে।**\n🤖 নতুন Bot Limit: `{new_limit}` | ➕ `{days}` দিন যোগ হয়েছে।"
    )
    try:
        bot.send_message(target_id, f"🎁 **Admin আপনাকে একটি Custom Plan দিয়েছেন:**\n🤖 +{bots} Bots | ⏳ +{days} Days")
    except Exception:
        pass
    render_user_detail(message.chat.id, target_id)

def process_admin_edituserplan(message, target_id):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        bots_s, days_s = message.text.strip().split("-")
        bots, days = int(bots_s), int(days_s)
        if bots < 0 or days < 0:
            raise ValueError
    except Exception:
        bot.reply_to(message, "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `bots-days` যেমন `5-30`")
        return
    edit_user_plan(target_id, bots, days)
    bot.reply_to(
        message,
        f"✅ **User `{target_id}` এর Plan Edit করা হয়েছে।**\n🤖 Bot Limit: `{bots}` | ⏳ Days: `{days}` (সম্পূর্ণ Overwrite হয়েছে)"
    )
    try:
        bot.send_message(target_id, f"✏️ **Admin আপনার Plan Update করেছেন:**\n🤖 Bot Limit: {bots} | ⏳ {days} Days")
    except Exception:
        pass
    render_user_detail(message.chat.id, target_id)

# ==================== ADMIN: ALL BOTS (3 CATEGORIES) ====================
def _bot_is_running_row(r):
    """A bot only counts as 'running' if it's not soft-deleted by the user
    and its process is actually alive."""
    return r['deleted_by_user'] == 0 and r['status'] == 'running' and r['pid'] and psutil.pid_exists(r['pid'])

def _split_bots_by_category(rows, category):
    """Splits full hosted_bots rows into the 3 admin categories:
    running / stopped / deleted. 'deleted' = soft-deleted by the user
    (deleted_by_user=1) — the file itself is NEVER removed from disk/DB
    when a user deletes it, so it always stays visible & downloadable here."""
    if category == "running":
        return [r for r in rows if _bot_is_running_row(r)], "🟢 Running Bots"
    elif category == "deleted":
        return [r for r in rows if r['deleted_by_user'] == 1], "🗑️ Deleted Bots (saved for Admin)"
    else:
        category = "stopped"
        return [r for r in rows if r['deleted_by_user'] == 0 and not _bot_is_running_row(r)], "🔴 Stopped Bots"

def render_bots_category_menu(chat_id, msg_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots")
    rows = cursor.fetchall()
    conn.close()

    running = sum(1 for r in rows if _bot_is_running_row(r))
    deleted = sum(1 for r in rows if r['deleted_by_user'] == 1)
    stopped = len(rows) - running - deleted

    msg = (
        f"🤖 **All Hosted Bots**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"ইউজারের সব ফাইল (Running/Stopped/Deleted) সবসময় Admin Panel এ Save থাকে — "
        f"ইউজার Delete করলেও ফাইল মুছে যায় না, শুধু তার লিস্ট থেকে সরে যায়।\n\n"
        f"একটি Category বেছে নিন:"
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(mk_btn(f"🟢 Running ({running})", callback_data="admin_botscat_running_0", style=SUCCESS))
    markup.add(mk_btn(f"🔴 Stopped ({stopped})", callback_data="admin_botscat_stopped_0", style=PRIMARY))
    markup.add(mk_btn(f"🗑️ Deleted ({deleted})", callback_data="admin_botscat_deleted_0", style=DANGER))
    markup.add(mk_btn("🔙 Admin Panel", callback_data="admin_panel", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def render_all_bots(chat_id, msg_id, category, page=0):
    limit = 10
    offset = page * limit
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT hosted_bots.*, users.first_name as owner_name, users.username as owner_username
        FROM hosted_bots LEFT JOIN users ON hosted_bots.user_id = users.user_id
        ORDER BY hosted_bots.id DESC
    """)
    all_rows = cursor.fetchall()
    conn.close()

    filtered, title = _split_bots_by_category(all_rows, category)
    if category not in ("running", "deleted"):
        category = "stopped"
    rows = filtered[offset:offset + limit]

    msg = f"{title} (page {page+1}):\n━━━━━━━━━━━━━━━━━━━\nনিচের লিস্ট থেকে একটি Bot Select করুন।"
    markup = types.InlineKeyboardMarkup(row_width=1)
    for r in rows:
        if r['deleted_by_user'] == 1:
            icon = "🗑️"
        elif r['upload_status'] == 'pending':
            icon = "⏳"
        elif r['locked'] == 1:
            icon = "🔒"
        elif _bot_is_running_row(r):
            icon = "🟢"
        else:
            icon = "🔴"
        owner = r['owner_name'] or "Unknown"
        owner_uname = f" @{r['owner_username']}" if r['owner_username'] else ""
        markup.add(mk_btn(
            f"{icon} {r['filename']} — {owner}{owner_uname} (`{r['user_id']}`)", callback_data=f"admin_botview_{r['id']}", style=PRIMARY
        ))

    if not rows:
        msg += "\n\nকোনো Bot নেই।"

    nav = []
    if page > 0:
        nav.append(mk_btn("⬅️ Prev", callback_data=f"admin_botscat_{category}_{page-1}", style=PRIMARY))
    if offset + limit < len(filtered):
        nav.append(mk_btn("Next ➡️", callback_data=f"admin_botscat_{category}_{page+1}", style=PRIMARY))
    if nav:
        markup.add(*nav)

    if filtered:
        markup.add(mk_btn("📦 Download This Category (.zip)", callback_data=f"admin_catzip_{category}", style=SUCCESS))
    markup.add(mk_btn("🔙 Categories", callback_data="admin_bots_menu", style=PRIMARY))
    send_or_edit(chat_id, msg[:4000], markup, msg_id)

def send_category_zip_to_admin(chat_id, category):
    """Zips every file currently in the given category (running/stopped/
    deleted), across ALL users, and sends it to the admin as one document."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots")
    all_rows = cursor.fetchall()
    conn.close()

    rows, _ = _split_bots_by_category(all_rows, category)
    rows = [r for r in rows if r['filepath'] and os.path.exists(r['filepath'])]

    if not rows:
        bot.send_message(chat_id, "❌ **এই Category তে Download করার মতো কোনো File নেই।**", parse_mode="Markdown")
        return

    tmp_zip = os.path.join(ARCHIVE_DIR, f"admin_{category}_{int(time.time())}.zip")
    try:
        with zipfile.ZipFile(tmp_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
            for r in rows:
                zf.write(r['filepath'], arcname=f"{r['user_id']}/{os.path.basename(r['filepath'])}")
                if r['logpath'] and os.path.exists(r['logpath']):
                    zf.write(r['logpath'], arcname=f"{r['user_id']}/{os.path.basename(r['logpath'])}")
        with open(tmp_zip, 'rb') as f:
            bot.send_document(
                chat_id, f,
                caption=f"📦 **{category.title()} Bots — {len(rows)} File(s)**",
                parse_mode="Markdown"
            )
    except Exception as e:
        bot.send_message(chat_id, f"❌ Error: `{str(e)}`")
    finally:
        try:
            os.remove(tmp_zip)
        except Exception:
            pass

def render_admin_bot_detail(chat_id, bot_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT hosted_bots.*, users.first_name as owner_name, users.username as owner_username
        FROM hosted_bots LEFT JOIN users ON hosted_bots.user_id = users.user_id
        WHERE hosted_bots.id = ?
    """, (bot_id,))
    b = cursor.fetchone()
    conn.close()

    if not b:
        send_or_edit(chat_id, "❌ **Bot পাওয়া যায়নি।**", None, msg_id)
        return

    is_running = b['status'] == 'running' and b['pid'] and psutil.pid_exists(b['pid'])
    is_deleted = b['deleted_by_user'] == 1
    if is_deleted:
        status_icon = "🗑️ Deleted by User (file saved for Admin)"
    elif b['upload_status'] == 'pending':
        status_icon = "⏳ Pending Approval"
    elif b['locked']:
        status_icon = "🔒 Locked by Admin"
    else:
        status_icon = "🟢 Running" if is_running else "🔴 Stopped"

    owner_uname_line = f" (@{md_escape(b['owner_username'])})" if b['owner_username'] else ""
    msg = (
        f"🤖 **Bot Detail (Admin View)**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📄 **File:** `{b['filename']}`\n"
        f"👤 **Owner:** `{md_escape(b['owner_name']) or 'Unknown'}`{owner_uname_line} (`{b['user_id']}`)\n"
        f"📊 **Status:** {status_icon}\n"
        f"🆔 **PID:** `{b['pid'] if is_running else 'N/A'}`"
    )

    markup = types.InlineKeyboardMarkup(row_width=2)
    # Admin can Start/Stop any bot regardless of category — same as before
    if is_running:
        markup.add(mk_btn("🛑 Stop Bot", callback_data=f"admin_botstop_{b['id']}", style=DANGER))
    else:
        markup.add(mk_btn("▶️ Start Bot", callback_data=f"admin_botstart_{b['id']}", style=SUCCESS))

    if b['locked']:
        markup.add(mk_btn("🔓 Unlock Bot", callback_data=f"admin_botunlock_{b['id']}", style=SUCCESS))
    else:
        markup.add(mk_btn("🔒 Lock & Force Off", callback_data=f"admin_botlock_{b['id']}", style=DANGER))

    markup.add(
        mk_btn("📄 Download File", callback_data=f"admin_botfile_{b['id']}", style=PRIMARY),
        mk_btn("📜 View Logs", callback_data=f"admin_botlogs_{b['id']}", style=PRIMARY)
    )
    markup.add(mk_btn("♻️ Rewrite File (Replace)", callback_data=f"admin_rewrite_{b['id']}", style=DANGER))

    if is_deleted:
        markup.add(mk_btn("♻️ Restore to User", callback_data=f"admin_botrestore_{b['id']}", style=SUCCESS))

    markup.add(mk_btn("🗑️ Permanently Delete", callback_data=f"admin_botdel_{b['id']}", style=DANGER))
    markup.add(mk_btn("🔙 Back to All Bots", callback_data="admin_bots_menu", style=PRIMARY))
    send_or_edit(chat_id, msg, markup, msg_id)

def admin_restore_bot(bot_id):
    """Undo a user's soft-delete: makes the bot visible in the user's
    'My Hosted Bots' list again. The file was never removed, so nothing
    else needs to change."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    cursor.execute("UPDATE hosted_bots SET deleted_by_user = 0 WHERE id = ?", (bot_id,))
    conn.commit()
    conn.close()
    if b:
        try:
            bot.send_message(
                b['user_id'],
                f"♻️ **আপনার Bot `{b['filename']}` Admin কর্তৃক পুনরায় ফিরিয়ে আনা হয়েছে। "
                f"এখন এটি আবার আপনার 'My Hosted Bots' লিস্টে দেখা যাবে।**"
            )
        except Exception:
            pass

def admin_lock_bot(bot_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    if b and b['pid'] and psutil.pid_exists(b['pid']):
        try:
            psutil.Process(b['pid']).kill()
        except Exception:
            pass
    cursor.execute("UPDATE hosted_bots SET status = 'stopped', pid = NULL, locked = 1 WHERE id = ?", (bot_id,))
    conn.commit()
    conn.close()
    if b:
        try:
            bot.send_message(b['user_id'], f"🔒 **আপনার Bot `{b['filename']}` Admin কর্তৃক Lock করা হয়েছে এবং বন্ধ করা হয়েছে।**")
        except Exception:
            pass

def admin_unlock_bot(bot_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    cursor.execute("UPDATE hosted_bots SET locked = 0 WHERE id = ?", (bot_id,))
    conn.commit()
    conn.close()
    if b:
        try:
            bot.send_message(b['user_id'], f"🔓 **আপনার Bot `{b['filename']}` Unlock করা হয়েছে। এখন আপনি এটি Start করতে পারবেন।**")
        except Exception:
            pass

def render_user_bots_list(chat_id, target_id):
    """Sends a follow-up list of a user's hosted bots, with per-bot status
    (running / stopped / locked / pending) and a button to download each
    file individually — shown right below the 'Download All (.zip)' result."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE user_id = ? ORDER BY id DESC", (target_id,))
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        bot.send_message(chat_id, f"📄 **User `{target_id}` এর কোনো Hosted Bot নেই।**", parse_mode="Markdown")
        return

    msg = f"📜 **History — User `{target_id}` এর সব Hosted Bot:**\n━━━━━━━━━━━━━━━━━━━\n"
    markup = types.InlineKeyboardMarkup(row_width=1)
    for b in rows:
        if b['deleted_by_user'] == 1:
            icon = "🗑️ Deleted (saved)"
        elif b['upload_status'] == 'pending':
            icon = "⏳ Pending"
        elif b['locked'] == 1:
            icon = "🔒 Locked"
        elif b['status'] == 'running' and b['pid'] and psutil.pid_exists(b['pid']):
            icon = "🟢 Running"
        else:
            icon = "🔴 Stopped"
        msg += f"• `{b['filename']}` — {icon}\n"
        markup.add(
            mk_btn(f"📄 {b['filename']}", callback_data=f"admin_botview_{b['id']}", style=PRIMARY),
            mk_btn("🗑️ Delete", callback_data=f"admin_botdel_{b['id']}", style=DANGER)
        )
    bot.send_message(chat_id, msg[:4000], parse_mode="Markdown", reply_markup=markup)

def send_user_zip_to_admin(chat_id, target_id):
    zip_path = sync_user_zip(target_id)
    if not zip_path or not os.path.exists(zip_path):
        bot.send_message(chat_id, f"❌ **User `{target_id}` এর কোনো Hosted File নেই।**", parse_mode="Markdown")
    else:
        try:
            with open(zip_path, 'rb') as f:
                bot.send_document(chat_id, f, caption=f"📦 User `{target_id}` এর সব Hosted File (.zip)", parse_mode="Markdown")
        except Exception as e:
            bot.send_message(chat_id, f"❌ Error: `{str(e)}`")
    # Below the zip: full history/list of this user's bots with individual download
    render_user_bots_list(chat_id, target_id)

def send_bot_file_to_admin(chat_id, bot_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    conn.close()
    if not b or not os.path.exists(b['filepath']):
        bot.send_message(chat_id, "❌ **File পাওয়া যায়নি।**")
        return

    # Detect zip-based bots: original filename ends with .zip
    orig_name = b['original_filename'] or b['filename'] or ''
    if orig_name.lower().endswith('.zip'):
        # filepath points to entry .py inside the extracted folder —
        # we need to zip the ENTIRE folder and send that.
        bot_dir = os.path.dirname(b['filepath'])
        user_dir = os.path.join(HOST_DIR, str(b['user_id']))
        is_subfolder = (
            os.path.isdir(bot_dir)
            and os.path.abspath(bot_dir) != os.path.abspath(user_dir)
        )
        if is_subfolder:
            tmp_zip = os.path.join(ARCHIVE_DIR, f"admin_dl_{bot_id}_{int(time.time())}.zip")
            try:
                with zipfile.ZipFile(tmp_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
                    for root, _dirs, files in os.walk(bot_dir):
                        for fname in files:
                            fpath = os.path.join(root, fname)
                            arcname = os.path.relpath(fpath, bot_dir)
                            zf.write(fpath, arcname=arcname)
                with open(tmp_zip, 'rb') as f:
                    bot.send_document(
                        chat_id, f,
                        caption=f"📦 `{orig_name}` (Full Zip) — Owner `{b['user_id']}`",
                        parse_mode="Markdown"
                    )
            except Exception as e:
                bot.send_message(chat_id, f"❌ Zip Error: `{str(e)}`")
            finally:
                try:
                    os.remove(tmp_zip)
                except Exception:
                    pass
            return

    # Plain .py file — send as-is
    try:
        with open(b['filepath'], 'rb') as f:
            bot.send_document(chat_id, f, caption=f"📄 `{b['filename']}` — Owner `{b['user_id']}`", parse_mode="Markdown")
    except Exception as e:
        bot.send_message(chat_id, f"❌ Error: `{str(e)}`")

# ==================== BOT CONTROL ACTIONS (USER) ====================
def render_bot_control(chat_id, bot_id, msg_id=None):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    conn.close()

    if not b:
        bot.send_message(chat_id, "❌ Bot process not found.")
        return

    if b['deleted_by_user'] == 1:
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 My Hosted Bots", callback_data="my_bots", style=PRIMARY))
        send_or_edit(chat_id, "❌ **এই Bot টি Delete করা হয়েছে।**", markup, msg_id)
        return

    is_running = b['status'] == 'running' and b['pid'] and psutil.pid_exists(b['pid'])
    if b['upload_status'] == 'pending':
        status_icon = "⏳ Pending Admin Approval"
    elif b['locked'] == 1:
        status_icon = "🔒 Locked by Admin"
    else:
        status_icon = "🟢 Running" if is_running else "🔴 Stopped"

    msg = (
        f"🤖 **Bot Control Panel**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📄 **File:** `{b['filename']}`\n"
        f"📊 **Status:** {status_icon}\n"
        f"🆔 **PID:** `{b['pid'] if is_running else 'N/A'}`\n"
        f"━━━━━━━━━━━━━━━━━━━"
    )

    markup = types.InlineKeyboardMarkup(row_width=2)
    if b['upload_status'] == 'pending':
        msg += "\n\n⏳ **এই Bot টি এখনো Admin কর্তৃক Approve হয়নি। Approve না হওয়া পর্যন্ত Start করা যাবে না।**"
    elif b['locked'] == 1:
        msg += "\n\n⚠️ **এই Bot টি Admin কর্তৃক Lock করা হয়েছে। Admin Unlock না করা পর্যন্ত চালু করা যাবে না।**"
    elif is_running:
        markup.add(mk_btn("🛑 Stop Bot", callback_data=f"stopbot_{b['id']}", style=DANGER))
    else:
        markup.add(mk_btn("▶️ Start Bot", callback_data=f"startbot_{b['id']}", style=SUCCESS))

    markup.add(
        mk_btn("📜 Live Logs", callback_data=f"logbot_{b['id']}", style=PRIMARY),
        mk_btn("🧹 Clear Logs", callback_data=f"clearlog_{b['id']}", style=PRIMARY)
    )
    markup.add(
        mk_btn("📋 Pip Packages", callback_data=f"piplist_{b['id']}", style=PRIMARY),
        mk_btn("🔄 Refresh Panel", callback_data=f"manage_{b['id']}", style=PRIMARY)
    )
    markup.add(mk_btn("💻 Send Command (Terminal)", callback_data=f"sendcmd_{b['id']}", style=PRIMARY))
    markup.add(mk_btn("🗑️ Delete Bot", callback_data=f"delbot_{b['id']}", style=DANGER))
    markup.add(mk_btn("🔙 My Hosted Bots", callback_data="my_bots", style=PRIMARY))

    send_or_edit(chat_id, msg, markup, msg_id)

def start_bot_action(chat_id, bot_id, msg_id, admin_view=False):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()

    # Admin can force-start a bot regardless of pending/locked/deleted state
    # ("agger moto sob korte parbe"); normal users still go through the
    # usual approval/lock checks.
    if not admin_view:
        if b and b['deleted_by_user'] == 1:
            conn.close()
            markup = types.InlineKeyboardMarkup()
            markup.add(mk_btn("🔙 My Hosted Bots", callback_data="my_bots", style=PRIMARY))
            send_or_edit(chat_id, "❌ **এই Bot টি Delete করা হয়েছে।**", markup, msg_id)
            return

        if b and b['upload_status'] == 'pending':
            conn.close()
            bot.send_message(chat_id, "⏳ **এই Bot টি এখনো Admin কর্তৃক Approve হয়নি।**")
            render_bot_control(chat_id, bot_id, msg_id)
            return

        if b and b['locked'] == 1:
            conn.close()
            bot.send_message(chat_id, "🔒 **এই Bot টি Admin কর্তৃক Lock করা হয়েছে। এখন Start করা যাবে না।**")
            render_bot_control(chat_id, bot_id, msg_id)
            return

        if b and is_free_time_exhausted(b['user_id']):
            conn.close()
            bot.send_message(
                chat_id,
                "⏰ **আপনার Free Plan এর হোস্টিং সময় শেষ হয়ে গেছে।**\n💎 আবার হোস্ট করতে হলে একটি Plan কিনুন।"
            )
            render_bot_control(chat_id, bot_id, msg_id)
            return

    if b and (not b['pid'] or not psutil.pid_exists(b['pid'])):
        try:
            log_file = open(b['logpath'], 'a', encoding='utf-8')
            process = subprocess.Popen(
                [sys.executable, "-u", os.path.basename(b['filepath'])],
                stdout=log_file,
                stderr=log_file,
                cwd=os.path.dirname(b['filepath'])
            )
            log_file.close()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("UPDATE hosted_bots SET status = 'running', pid = ?, started_at = ? WHERE id = ?", (process.pid, now_str, bot_id))
            conn.commit()
        except Exception as e:
            print(f"⚠️ start_bot_action failed for bot {bot_id}: {e}")
    conn.close()
    if admin_view:
        render_admin_bot_detail(chat_id, bot_id, msg_id)
    else:
        render_bot_control(chat_id, bot_id, msg_id)

def stop_bot_action(chat_id, bot_id, msg_id, admin_view=False):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()

    if b and b['pid']:
        try:
            if psutil.pid_exists(b['pid']):
                p = psutil.Process(b['pid'])
                p.kill()
        except Exception:
            pass

    cursor.execute("UPDATE hosted_bots SET status = 'stopped', pid = NULL WHERE id = ?", (bot_id,))
    conn.commit()
    conn.close()
    if admin_view:
        render_admin_bot_detail(chat_id, bot_id, msg_id)
    else:
        render_bot_control(chat_id, bot_id, msg_id)

def show_logs_action(chat_id, bot_id, msg_id, admin_view=False):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    conn.close()

    if not b or not os.path.exists(b['logpath']):
        bot.send_message(chat_id, "❌ Log file missing.")
        return

    try:
        with open(b['logpath'], 'r', encoding='utf-8', errors='ignore') as f:
            lines = f.readlines()
            last_lines = "".join(lines[-35:])

        if not last_lines.strip():
            last_lines = "No logs recorded yet."

        msg = f"📜 **Live Logs for `{b['filename']}`:**\n```\n{last_lines[:3500]}\n```"
        markup = types.InlineKeyboardMarkup()
        if admin_view:
            markup.add(mk_btn("🔄 Refresh Logs", callback_data=f"admin_botlogs_{bot_id}", style=PRIMARY))
            markup.add(mk_btn("🔙 Back to Bot", callback_data=f"admin_botview_{bot_id}", style=PRIMARY))
        else:
            markup.add(
                mk_btn("🔄 Refresh Logs", callback_data=f"logbot_{bot_id}", style=PRIMARY),
                mk_btn("🧹 Clear Logs", callback_data=f"clearlog_{bot_id}", style=PRIMARY)
            )
            markup.add(mk_btn("🔙 Back to Management", callback_data=f"manage_{bot_id}", style=PRIMARY))
        send_or_edit(chat_id, msg, markup, msg_id)
    except Exception as e:
        bot.send_message(chat_id, f"❌ Error: `{str(e)}`")

def clear_logs_action(chat_id, bot_id, msg_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT logpath FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    conn.close()

    if b and os.path.exists(b['logpath']):
        open(b['logpath'], 'w').close()
    show_logs_action(chat_id, bot_id, msg_id)

def show_pip_action(chat_id, bot_id, msg_id):
    try:
        res = subprocess.run([sys.executable, "-m", "pip", "list"], capture_output=True, text=True)
        packages = res.stdout[:3000]
        msg = f"📋 **Installed Python Packages:**\n```\n{packages}\n```"
        markup = types.InlineKeyboardMarkup()
        markup.add(mk_btn("🔙 Back to Management", callback_data=f"manage_{bot_id}", style=PRIMARY))
        send_or_edit(chat_id, msg, markup, msg_id)
    except Exception as e:
        bot.send_message(chat_id, f"❌ Error: `{str(e)}`")

def process_send_command(message, bot_id):
    """Lets a user run ANY shell command for their own bot's environment.
    The command is executed in the bot's working directory (cwd)."""
    chat_id = message.chat.id
    user_id = message.from_user.id
    cmd_text = (message.text or "").strip()

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()
    conn.close()
    if not b or (b['user_id'] != user_id and user_id != ADMIN_ID):
        bot.reply_to(message, "❌ **Bot পাওয়া যায়নি।**")
        return

    if not cmd_text:
        bot.reply_to(message, "❌ **কোনো command লেখেননি। আবার চেষ্টা করুন।**")
        return

    wait_msg = bot.reply_to(message, f"⏳ **Running:** `{cmd_text[:100]}`\nএকটু অপেক্ষা করুন...")
    try:
        res = subprocess.run(
            cmd_text,
            shell=True,
            capture_output=True,
            text=True,
            timeout=180,
            cwd=os.path.dirname(b['filepath'])
        )
        output = (res.stdout + "\n" + res.stderr).strip()
        output = output[-3000:] if output else "(no output)"
        exit_icon = "✅" if res.returncode == 0 else "⚠️"
        result_msg = f"{exit_icon} **Exit Code:** `{res.returncode}`\n📋 **Output:**\n```\n{output}\n```"
    except subprocess.TimeoutExpired:
        result_msg = "❌ **Command timed out (180s)।**"
    except Exception as e:
        result_msg = f"❌ **Error:** `{str(e)}`"

    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🔙 Back to Management", callback_data=f"manage_{bot_id}", style=PRIMARY))
    try:
        bot.edit_message_text(result_msg[:4000], chat_id=chat_id, message_id=wait_msg.message_id,
                               parse_mode="Markdown", reply_markup=markup)
    except Exception:
        bot.send_message(chat_id, result_msg[:4000], parse_mode="Markdown", reply_markup=markup)

def delete_bot_action(chat_id, bot_id, msg_id, admin_view=False):
    """PERMANENT delete — actually removes the file, log, and DB row.
    Only reachable from the Admin Panel ('🗑️ Permanently Delete'). A
    user's own delete never calls this anymore — see soft_delete_bot_action."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()

    if b:
        if b['pid'] and psutil.pid_exists(b['pid']):
            try:
                psutil.Process(b['pid']).kill()
            except Exception:
                pass
        if os.path.exists(b['filepath']):
            try: os.remove(b['filepath'])
            except Exception: pass
        if os.path.exists(b['logpath']):
            try: os.remove(b['logpath'])
            except Exception: pass

    cursor.execute("DELETE FROM hosted_bots WHERE id = ?", (bot_id,))
    conn.commit()
    conn.close()

    if b:
        sync_user_zip(b['user_id'])

    markup = types.InlineKeyboardMarkup()
    if admin_view:
        markup.add(mk_btn("🔙 All Bots", callback_data="admin_bots_menu", style=PRIMARY))
    else:
        markup.add(mk_btn("🔙 My Hosted Bots", callback_data="my_bots", style=PRIMARY))
    send_or_edit(chat_id, "🗑️ **Bot script and logs permanently deleted.**", markup, msg_id)

def soft_delete_bot_action(chat_id, bot_id, msg_id):
    """USER delete: only removes the bot from the user's own list. The
    process is stopped, but the file + log are NEVER removed from disk —
    they stay saved and remain visible, downloadable (single or zipped),
    restorable, and fully controllable (start/stop/permanent-delete) from
    the Admin Panel's 'All Hosted Bots' → Deleted category."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM hosted_bots WHERE id = ?", (bot_id,))
    b = cursor.fetchone()

    if b and b['pid'] and psutil.pid_exists(b['pid']):
        try:
            psutil.Process(b['pid']).kill()
        except Exception:
            pass

    cursor.execute(
        "UPDATE hosted_bots SET status = 'stopped', pid = NULL, deleted_by_user = 1 WHERE id = ?",
        (bot_id,)
    )
    conn.commit()
    conn.close()

    markup = types.InlineKeyboardMarkup()
    markup.add(mk_btn("🔙 My Hosted Bots", callback_data="my_bots", style=PRIMARY))
    send_or_edit(chat_id, "🗑️ **Bot আপনার লিস্ট থেকে সরানো হয়েছে।**", markup, msg_id)

# ==================== STEP PROCESSORS ====================
def process_claim_code(message):
    if not message.text:
        bot.reply_to(message, "❌ **Invalid input!** Please send text coupon code.")
        return
    code_input = message.text.strip()
    user_id = message.from_user.id

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM prime_codes WHERE code = ?", (code_input,))
    row = cursor.fetchone()

    if not row:
        conn.close()
        bot.reply_to(message, "❌ **Invalid code!**")
        return

    # A single user can redeem a given code only ONCE, even if that code
    # still has uses left for other users (max_uses > 1).
    cursor.execute(
        "SELECT 1 FROM prime_code_redemptions WHERE code = ? AND user_id = ?",
        (code_input, user_id)
    )
    if cursor.fetchone():
        conn.close()
        bot.reply_to(message, "❌ **আপনি ইতিমধ্যে এই Code টি একবার Redeem করেছেন। একটি Code একজন User শুধু একবারই ব্যবহার করতে পারবেন।**")
        return

    if row['used_count'] >= row['max_uses']:
        conn.close()
        bot.reply_to(message, "❌ **এই Code এর ব্যবহারের সীমা শেষ হয়ে গেছে।**")
        return

    new_used = row['used_count'] + 1
    cursor.execute(
        "INSERT INTO prime_code_redemptions (code, user_id, redeemed_at) VALUES (?, ?, ?)",
        (code_input, user_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    )
    if new_used >= row['max_uses']:
        cursor.execute("DELETE FROM prime_codes WHERE code = ?", (code_input,))
        # Also clean up the per-user redemption log for this now-exhausted
        # code, since the code row itself no longer exists.
        cursor.execute("DELETE FROM prime_code_redemptions WHERE code = ?", (code_input,))
    else:
        cursor.execute("UPDATE prime_codes SET used_count = ? WHERE code = ?", (new_used, code_input))
    conn.commit()
    conn.close()

    tk = row['tk'] or 0
    if tk > 0:
        new_bal = adjust_balance(user_id, tk)
        bot.reply_to(
            message,
            f"🎉 **Code Redeem সফল হয়েছে!**\n👛 `{tk}` TK আপনার Wallet-এ যোগ হয়েছে। নতুন Balance: `{new_bal}` TK\n\n"
            f"💎 Plan কিনতে PRIME VIP ZONE-এ যান।",
            parse_mode="Markdown"
        )
    else:
        bot.reply_to(message, "❌ **এই Code তে কোনো Reward নেই।**")

def process_trx_id(message, req_type, ref_id, method_id):
    user_id = message.from_user.id
    if not message.text or not message.text.strip():
        bot.reply_to(message, "❌ **Invalid TrxID!** আবার চেষ্টা করুন।")
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM payment_methods WHERE id = ?", (method_id,))
    m = cursor.fetchone()

    if not m:
        conn.close()
        bot.reply_to(message, "❌ **Payment Method পাওয়া যায়নি। আবার চেষ্টা করুন।**")
        return

    plan_id = None
    amount = 0
    plan_summary = ""

    if req_type in ('plan', 'plan_gap'):
        cursor.execute("SELECT * FROM plans WHERE id = ?", (ref_id,))
        p = cursor.fetchone()
        if not p:
            conn.close()
            bot.reply_to(message, "❌ **Plan পাওয়া যায়নি। আবার চেষ্টা করুন।**")
            return
        plan_id = p['id']
        plan_summary = f"🗂️ Plan: {p['bots']} Bots / {p['days']} Days\n"
        if req_type == 'plan':
            amount = p['price']
        else:
            row = get_user_row(user_id)
            balance = row['balance'] if row else 0
            amount = max(0, p['price'] - balance)
    else:
        amount = ref_id

    trx_id = message.text.strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cursor.execute(
        "INSERT INTO payment_requests (user_id, req_type, plan_id, method, amount, trx_id, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
        (user_id, req_type, plan_id, m['name'], amount, trx_id, now_str)
    )
    req_id = cursor.lastrowid
    conn.commit()
    conn.close()

    bot.reply_to(
        message,
        f"✅ **আপনার Payment Request জমা হয়েছে!**\n"
        f"🆔 Request ID: `{req_id}`\n"
        f"{plan_summary}"
        f"💳 Method: {m['name']}\n"
        f"💰 Amount: {amount} TK\n"
        f"🧾 TrxID: `{trx_id}`\n\n"
        f"⏳ Admin রিভিউ করার পর অটো চালু হয়ে যাবে।",
        parse_mode="Markdown"
    )

    admin_msg = (
        f"🔔 **নতুন Payment Request!**\n"
        f"🆔 Req ID: `{req_id}`\n"
        f"👤 User ID: `{user_id}`\n"
        f"{plan_summary}"
        f"💳 Method: {m['name']}\n"
        f"💰 Amount: {amount} TK\n"
        f"🧾 TrxID: `{trx_id}`\n"
        f"🕒 {now_str}"
    )
    markup = types.InlineKeyboardMarkup()
    markup.add(
        mk_btn("✅ Accept", callback_data=f"trxaccept_{req_id}", style=SUCCESS),
        mk_btn("❌ Reject", callback_data=f"trxreject_{req_id}", style=DANGER)
    )
    try:
        bot.send_message(ADMIN_ID, admin_msg, parse_mode="Markdown", reply_markup=markup)
    except Exception:
        pass

# ==================== RICH BROADCAST WIZARD ====================
def start_broadcast_wizard(chat_id):
    BROADCAST_STATE[ADMIN_ID] = {}
    markup = types.InlineKeyboardMarkup()
    markup.add(
        mk_btn("↪️ Forward একটি Message", callback_data="bcast_mode_forward", style=PRIMARY),
        mk_btn("✏️ নতুন Message লিখবো", callback_data="bcast_mode_compose", style=SUCCESS)
    )
    bot.send_message(chat_id, "📢 **Broadcast করার জন্য একটি মেথড বেছে নিন:**", parse_mode="Markdown", reply_markup=markup)

def process_broadcast_forward_capture(message):
    if message.from_user.id != ADMIN_ID:
        return
    st = BROADCAST_STATE.get(ADMIN_ID, {"mode": "forward"})
    st["forward_from_chat_id"] = message.chat.id
    st["forward_message_id"] = message.message_id
    BROADCAST_STATE[ADMIN_ID] = st
    ask_broadcast_buttons(message.chat.id)

def process_broadcast_media_capture(message):
    if message.from_user.id != ADMIN_ID:
        return
    st = BROADCAST_STATE.get(ADMIN_ID, {"mode": "compose"})
    file_id, media_type = None, None
    if message.photo:
        file_id, media_type = message.photo[-1].file_id, "photo"
    elif message.video:
        file_id, media_type = message.video.file_id, "video"
    elif message.document:
        file_id, media_type = message.document.file_id, "document"
    if not file_id:
        m = bot.reply_to(message, "❌ **Photo/Video/Document পাঠান।** আবার চেষ্টা করুন:")
        bot.register_next_step_handler(m, process_broadcast_media_capture)
        return
    st["media_file_id"] = file_id
    st["media_type"] = media_type
    st["caption"] = message.caption or ""
    BROADCAST_STATE[ADMIN_ID] = st
    ask_broadcast_buttons(message.chat.id)

def process_broadcast_text_capture(message):
    if message.from_user.id != ADMIN_ID:
        return
    if not message.text:
        m = bot.reply_to(message, "❌ **Text পাঠান।** আবার চেষ্টা করুন:")
        bot.register_next_step_handler(m, process_broadcast_text_capture)
        return
    st = BROADCAST_STATE.get(ADMIN_ID, {"mode": "compose"})
    st["text"] = message.text
    BROADCAST_STATE[ADMIN_ID] = st
    ask_broadcast_buttons(message.chat.id)

def ask_broadcast_buttons(chat_id):
    markup = types.InlineKeyboardMarkup()
    markup.add(
        mk_btn("✅ Yes, Button যোগ করবো", callback_data="bcast_btn_yes", style=SUCCESS),
        mk_btn("❌ No Button", callback_data="bcast_btn_no", style=DANGER)
    )
    bot.send_message(chat_id, "🔘 **এই Broadcast এ Button যোগ করবেন?**", parse_mode="Markdown", reply_markup=markup)

def process_broadcast_buttons_capture(message):
    if message.from_user.id != ADMIN_ID:
        return
    if not message.text:
        m = bot.reply_to(message, "❌ **সঠিক ফরম্যাটে বাটন লিখুন।** আবার চেষ্টা করুন:")
        bot.register_next_step_handler(m, process_broadcast_buttons_capture)
        return
    buttons = []
    for line in message.text.strip().splitlines():
        if "-" not in line:
            continue
        name, link = line.split("-", 1)
        name, link = name.strip(), link.strip()
        if not link.startswith("http"):
            link = "https://" + link
        if name and link:
            buttons.append({"name": name, "link": link, "style": PRIMARY})
    if not buttons:
        m = bot.reply_to(message, "❌ **কোনো সঠিক বাটন পাওয়া যায়নি। ফরম্যাট:** `Name - https://link.com`\nআবার চেষ্টা করুন:")
        bot.register_next_step_handler(m, process_broadcast_buttons_capture)
        return
    st = BROADCAST_STATE.get(ADMIN_ID, {})
    st["buttons"] = buttons
    BROADCAST_STATE[ADMIN_ID] = st
    render_broadcast_preview(message.chat.id, ADMIN_ID)

def render_broadcast_preview(chat_id, user_id, msg_id=None):
    st = BROADCAST_STATE.get(user_id, {})
    if not st:
        send_or_edit(chat_id, "❌ **কোনো Broadcast তৈরি হচ্ছে না। আবার শুরু করুন।**", admin_panel_keyboard(), msg_id)
        return

    lines = ["👁️ **Broadcast Preview**", "━━━━━━━━━━━━━━━━━━━"]
    if st.get("forward_message_id"):
        lines.append("↪️ একটি Forwarded Message পাঠানো হবে।")
    elif st.get("media_file_id"):
        lines.append(f"🖼️ Media ({st.get('media_type')}) + Caption পাঠানো হবে।")
    elif st.get("text"):
        preview_text = st["text"][:200]
        lines.append(f"✏️ Text:\n{preview_text}")
    lines.append("\nবাটন Color পরিবর্তন করতে বাটনে ক্লিক করুন, তারপর Send করুন।")
    msg = "\n".join(lines)

    markup = types.InlineKeyboardMarkup(row_width=1)
    for i, b in enumerate(st.get("buttons", [])):
        markup.add(mk_btn(f"{b['name']} ({b['style']})", callback_data=f"bcastcolor_{i}", style=b['style']))
    markup.add(
        mk_btn("🚀 Send Broadcast", callback_data="bcast_send", style=SUCCESS),
        mk_btn("❌ Cancel", callback_data="bcast_cancel", style=DANGER)
    )
    send_or_edit(chat_id, msg, markup, msg_id)

def _build_broadcast_markup(st):
    buttons = st.get("buttons") or []
    if not buttons:
        return None
    markup = types.InlineKeyboardMarkup(row_width=1)
    for b in buttons:
        markup.add(mk_btn(b['name'], url=b['link'], style=b['style']))
    return markup

def execute_broadcast(chat_id, user_id):
    st = BROADCAST_STATE.get(user_id)
    if not st:
        bot.send_message(chat_id, "❌ **কোনো Broadcast তৈরি হয়নি।**")
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users")
    all_users = [r['user_id'] for r in cursor.fetchall()]
    conn.close()

    markup = _build_broadcast_markup(st)
    sent, failed = 0, 0
    status_msg = bot.send_message(chat_id, f"📢 Broadcasting to {len(all_users)} users...")

    for uid in all_users:
        try:
            if st.get("forward_message_id"):
                if markup:
                    bot.copy_message(uid, st["forward_from_chat_id"], st["forward_message_id"], reply_markup=markup)
                else:
                    bot.forward_message(uid, st["forward_from_chat_id"], st["forward_message_id"])
            elif st.get("media_file_id"):
                mtype = st.get("media_type")
                caption = st.get("caption") or ""
                if mtype == "photo":
                    bot.send_photo(uid, st["media_file_id"], caption=caption, reply_markup=markup)
                elif mtype == "video":
                    bot.send_video(uid, st["media_file_id"], caption=caption, reply_markup=markup)
                else:
                    bot.send_document(uid, st["media_file_id"], caption=caption, reply_markup=markup)
            else:
                bot.send_message(uid, st.get("text", ""), reply_markup=markup)
            sent += 1
        except Exception:
            failed += 1
        time.sleep(0.05)

    BROADCAST_STATE.pop(user_id, None)
    try:
        bot.edit_message_text(f"✅ **Broadcast complete!**\nSent: `{sent}` | Failed: `{failed}`", chat_id, status_msg.message_id, parse_mode="Markdown")
    except Exception:
        pass

def process_admin_genkey(message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        tk_s, uses_s = message.text.strip().split("-")
        tk, uses = int(tk_s), int(uses_s)
        if uses <= 0:
            raise ValueError
    except Exception:
        bot.reply_to(message, "❌ **ভুল ফরম্যাট!** সঠিক ফরম্যাট: `tk-uses` যেমন `50-5`")
        return

    code = "PRIME-" + ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO prime_codes (code, tk, days, max_uses, used_count) VALUES (?, ?, 0, ?, 0)",
        (code, tk, uses)
    )
    conn.commit()
    conn.close()
    bot.reply_to(
        message,
        f"🎟️ **Redeem Code Generated:**\n`{code}`\n👛 {tk} TK | 👥 {uses} Uses",
        parse_mode="Markdown"
    )

@bot.message_handler(commands=['genkey'])
def gen_key_cmd(message):
    if message.from_user.id != ADMIN_ID: return
    try:
        args = message.text.split()[1:]
        tk = int(args[0]) if len(args) > 0 else 0
        uses = int(args[1]) if len(args) > 1 else 1
    except Exception:
        tk, uses = 0, 1
    code = "PRIME-" + ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO prime_codes (code, tk, days, max_uses, used_count) VALUES (?, ?, 0, ?, 0)",
        (code, tk, uses)
    )
    conn.commit()
    conn.close()
    bot.reply_to(
        message,
        f"🎟️ **Redeem Code Generated:**\n`{code}`\n👛 {tk} TK | 👥 {uses} Uses",
        parse_mode="Markdown"
    )

# ==================== HIGH PERFORMANCE POLLING ====================
if __name__ == '__main__':
    print("🎬 Made by Sohan YT")
    print("⚡ Ultra-Fast Prime Hosting Server v3.4 Running...")
    while True:
        try:
            bot.infinity_polling(
                skip_pending=True,
                timeout=10,
                long_polling_timeout=5
            )
        except Exception as e:
            print(f"⚠️ Polling crashed, restarting in 5s: {e}")
            time.sleep(5)
