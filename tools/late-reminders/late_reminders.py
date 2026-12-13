"""Send a WhatsApp reminder to every late customer (الزبناء المتأخرين) of the
credit sheet, one message every 2 seconds, through WhatsApp Web.

Late = still owes money (column «المتبقي» > 0) and the next payment date
(«الدفعة المقبلة») is before today (Africa/Casablanca).

It reads the tab «الزبناء» written by the credit app (kridiBaseManager):
A id, B name, C phone, D instalment, E period, F next due date, J remaining.

Examples:
    python late_reminders.py --sheet-id <ID> --credentials service_account.json --dry-run
    python late_reminders.py --login-only
    python late_reminders.py --sheet-id <ID> --credentials service_account.json
    python late_reminders.py --csv zbna.csv            # the tab downloaded as CSV
    python late_reminders.py --xlsx backup.xlsx        # the Excel backup of the whole sheet

Before sending anything it shows the list (name, number, due date, amount left)
and asks «نصيفطو؟». --yes skips the question.
"""

import argparse
import csv
import json
import os
import random
import re
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Africa/Casablanca")
# The script's own folder: the list of sent messages and the WhatsApp login live here,
# whatever folder the script is started from.
HERE = os.path.dirname(os.path.abspath(__file__))
TAB = "الزبناء"
SHOP_NAME = "ELECTRO-LMESTOUR"
SHOP_PHONE = "0662275062"

# Columns of «الزبناء» (0-based).
COL_ID, COL_NAME, COL_PHONE, COL_INSTALLMENT, COL_PERIOD, COL_DUE, COL_REMAINING = 0, 1, 2, 3, 4, 5, 9
MANUAL_PERIODS = ("تحديد يدوي", "تحديث يدوي")


# ---------------------------------------------------------------- reading the sheet

def read_env_file(path):
    """KEY=value lines of a .env file (the same one as the web app), quotes removed."""
    values = {}
    if not os.path.exists(path):
        return values
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip()] = value
    return values


def google_client(args, env):
    """A service account from the JSON key file, or else from the .env values."""
    import gspread
    if os.path.exists(args.credentials):
        return gspread.service_account(filename=args.credentials)
    email, key = env.get("GOOGLE_SERVICE_ACCOUNT_EMAIL"), env.get("GOOGLE_PRIVATE_KEY")
    if not email or not key:
        raise SystemExit(f"❌ ما لقيناش {args.credentials} ولا GOOGLE_SERVICE_ACCOUNT_EMAIL / GOOGLE_PRIVATE_KEY فـ {args.env}")
    return gspread.service_account_from_dict({
        "type": "service_account",
        "client_email": email,
        # The .env keeps the key on one line with literal \n.
        "private_key": key.replace("\\n", "\n"),
        "token_uri": "https://oauth2.googleapis.com/token",
    })


def load_xlsx(path, tab):
    """Rows of one tab of an Excel file (the backup of the Google Sheet), header dropped."""
    from openpyxl import load_workbook
    if not os.path.isfile(path):
        raise SystemExit(f"❌ ما لقيناش الملف «{path}» فـ {os.getcwd()}. حط الملف حدا السكريبت، "
                         "ولا عطي الطريق كامل (مثلا ~/Downloads/الملف.xlsx).")
    wb = load_workbook(path, read_only=True, data_only=True)
    if tab not in wb.sheetnames:
        raise SystemExit(f"❌ ما لقيناش الورقة «{tab}» فـ {path}. الأوراق لي فيه: {', '.join(wb.sheetnames)}")
    rows = [["" if v is None else v for v in r] for r in wb[tab].iter_rows(values_only=True)]
    wb.close()
    return rows[1:]


def load_rows(args, env):
    if args.xlsx:
        return load_xlsx(args.xlsx, args.tab)
    if args.csv:
        with open(args.csv, newline="", encoding="utf-8-sig") as f:
            return list(csv.reader(f))[1:]
    ws = google_client(args, env).open_by_key(args.sheet_id).worksheet(args.tab)
    return ws.get_all_values()[1:]


def number(value):
    """«1 500,50» → 1500.5; empty or text → 0."""
    text = re.sub(r"[\s  ]", "", str(value or "")).replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group()) if m else 0.0


def parse_date(value):
    """yyyy-mm-dd, dd/mm/yyyy, an Excel date or a Sheets serial number → date, else None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(int(value))
    text = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", text):
            return date.fromisoformat("-".join(p.zfill(2) for p in text.split("-")))
        m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
        if re.fullmatch(r"\d{5}", text):
            return date(1899, 12, 30) + timedelta(days=int(text))
    except ValueError:
        pass
    return None


def text_cell(v):
    """A cell as text; Excel gives numbers (661234567.0 → «661234567»)."""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    return str(v).strip()


def intl_phone(phone):
    """0661234567 / +212 661… → 212661234567."""
    d = re.sub(r"\D", "", str(phone or ""))
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("212"):
        return d
    if d.startswith("0"):
        return "212" + d[1:]
    return "212" + d if len(d) == 9 else d


def amount(n):
    n = round(n, 2)
    return f"{int(n):,}".replace(",", ".") if n == int(n) else f"{n:.2f}"


@dataclass
class Late:
    row: int
    name: str
    phone: str
    due: date
    remaining: float
    installment: float
    period: str

    @property
    def message(self):
        lines = [f"السلام عليكم {self.name} 👋", f"تذكير من {SHOP_NAME}:",
                 f"📅 الدفعة ديالكم كانت نهار {self.due:%d/%m/%Y}.",
                 f"💰 الباقي: *{amount(self.remaining)} درهم*"]
        if self.installment > 0:
            every = f" (كل {self.period})" if self.period and self.period not in MANUAL_PERIODS else ""
            lines.append(f"🔁 الطريطة: {amount(self.installment)} درهم{every}")
        lines += ["", "المرجو تخلصو فأقرب وقت. شكراً 🙏", f"🏪 {SHOP_NAME}", f"📞 {SHOP_PHONE}"]
        return "\n".join(lines)


def late_customers(rows, today):
    out = []
    for i, r in enumerate(rows, start=2):
        cell = lambda c: text_cell(r[c]) if c < len(r) else ""
        if not cell(COL_ID) or not cell(COL_NAME):
            continue
        due = parse_date(cell(COL_DUE))
        remaining = number(cell(COL_REMAINING))
        if remaining <= 0 or not due or due >= today:
            continue
        out.append(Late(i, cell(COL_NAME), intl_phone(cell(COL_PHONE)), due, remaining,
                        number(cell(COL_INSTALLMENT)), cell(COL_PERIOD)))
    return sorted(out, key=lambda x: x.due)


# ---------------------------------------------------------------- log (no double message the same day)

LOG_FIELDS = ["sent_at", "row", "name", "phone", "due", "remaining", "result", "detail"]


def already_sent(log_path, today, days):
    """{phone: day it was last sent} for the reminders sent in the last `days` days (today included).
    A restart, today or within these days, never sends the same customer twice."""
    if not os.path.exists(log_path):
        return {}
    since = (today - timedelta(days=max(1, days) - 1)).isoformat()
    out = {}
    with open(log_path, newline="", encoding="utf-8") as f:
        for e in csv.DictReader(f):
            day = e["sent_at"][:10]
            if e["result"] == SENT and since <= day <= today.isoformat():
                out[e["phone"]] = max(day, out.get(e["phone"], ""))
    return out


def not_on_whatsapp(log_path):
    """Numbers found not on WhatsApp in earlier runs: skipped (--retry-no-whatsapp tries them again)."""
    if not os.path.exists(log_path):
        return set()
    with open(log_path, newline="", encoding="utf-8") as f:
        return {e["phone"] for e in csv.DictReader(f) if e["result"] == NO_WHATSAPP}


def write_log(log_path, c, result, detail):
    new = not os.path.exists(log_path)
    with open(log_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"sent_at": datetime.now(TIMEZONE).isoformat(timespec="seconds"), "row": c.row, "name": c.name,
                    "phone": c.phone, "due": c.due.isoformat(), "remaining": c.remaining, "result": result, "detail": detail})


# ---------------------------------------------------------------- the day's audio

AUDIO_TYPES = {".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".opus": "audio/ogg",
               ".aac": "audio/aac", ".wav": "audio/wav", ".amr": "audio/amr"}


def numbered_audios(folder):
    """{n: path} of the files named 1.m4a, 2.m4a… (or .mp3, .ogg…) in `folder`."""
    out = {}
    for name in os.listdir(folder):
        stem, ext = os.path.splitext(name)
        if stem.isdigit() and ext.lower() in AUDIO_TYPES:
            out.setdefault(int(stem), os.path.join(folder, name))
    return out


def audio_for_day(audios, day):
    """The audio of a day of the month: with 15 files, day 1 → 1 … day 15 → 15, day 16 → 1 again.
    Numbers missing from the folder are skipped (the list is taken in order)."""
    if not audios:
        return None
    nums = sorted(audios)
    return audios[nums[(day - 1) % len(nums)]]


# ---------------------------------------------------------------- WhatsApp Web

WHATSAPP_URL = "https://web.whatsapp.com"
SEL_CHAT_LIST = "#pane-side"
SEL_QR = "canvas[aria-label], div[data-ref]"
SEL_BOX = 'footer div[contenteditable="true"]'
SEL_DIALOG = 'div[role="dialog"]:has(button), div[data-animate-modal-popup="true"]:has(button)'
SEL_PENDING = 'span[data-icon="msg-time"]'
# The send button of the file preview (after dropping the audio), in its known forms.
SEL_MEDIA_SEND = ('div[role="button"][aria-label="Send"], div[role="button"][aria-label="Envoyer"], '
                  'div[role="button"][aria-label="إرسال"], span[data-icon="send"], span[data-icon="wds-ic-send-filled"]')

# What send() returns as its first value.
SENT, NO_WHATSAPP, FAILED = "sent", "no_whatsapp", "failed"

# Words of WhatsApp's popup «this number isn't on WhatsApp» (English, French, Arabic).
NOT_ON_WHATSAPP = ("invalid", "isn't on whatsapp", "not on whatsapp", "pas valide", "n'est pas sur whatsapp",
                   "n’est pas sur whatsapp", "غير صالح", "غير صحيح", "ليس على واتساب", "غير موجود على واتساب")
# Popup «WhatsApp is open in another window»: its button takes the session back.
USE_HERE = ("use here", "utiliser ici", "استخدم هنا", "الاستخدام هنا")


def dialog_kind(text):
    """What a WhatsApp popup is about, from its text: "no_whatsapp", "use_here" or None (anything else)."""
    t = " ".join(str(text or "").lower().split())
    if any(w in t for w in USE_HERE):
        return "use_here"
    if any(w in t for w in NOT_ON_WHATSAPP):
        return "no_whatsapp"
    return None


class WhatsApp:
    def __init__(self, profile_dir, headless=False, chrome=False):
        self.profile_dir, self.headless, self.chrome = profile_dir, headless, chrome

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        options = {"headless": self.headless, "viewport": {"width": 1280, "height": 900}}
        if self.chrome:
            # The Google Chrome installed on the PC instead of Playwright's Chromium.
            options["channel"] = "chrome"
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(self.profile_dir, **options)
        except Exception as e:
            self._pw.stop()
            if "already in use" in str(e) or "ProcessSingleton" in str(e):
                raise SystemExit("❌ هاد البروفيل محلول فـ Chrome آخر. سد Chrome كامل (حتى من جنب الساعة) وعاود.")
            raise
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self

    def __exit__(self, *exc):
        self._ctx.close()
        self._pw.stop()

    def login(self, timeout_s=180):
        self.page.goto(WHATSAPP_URL)
        deadline, asked = time.monotonic() + timeout_s, False
        while time.monotonic() < deadline:
            if self.page.locator(SEL_CHAT_LIST).count():
                return True
            if not asked and self.page.locator(SEL_QR).count():
                print("📱 سكاني الـ QR بالتيليفون ديال المحل: WhatsApp > الأجهزة المرتبطة > ربط جهاز")
                asked = True
            time.sleep(1)
        return False

    def send(self, phone, text, timeout_s=60):
        """Returns (SENT | NO_WHATSAPP | FAILED, detail)."""
        self.page.goto(f"{WHATSAPP_URL}/send?phone={phone}&text={quote(text)}")
        box, popup = self.page.locator(SEL_BOX).last, self.page.locator(SEL_DIALOG)
        deadline = time.monotonic() + timeout_s
        while True:
            if box.count() and box.is_visible() and box.inner_text().strip():
                break
            if popup.count() and popup.first.is_visible():
                kind = dialog_kind(popup.first.inner_text())
                if kind == "no_whatsapp":
                    return NO_WHATSAPP, "الرقم ماشي فواتساب"
                if kind == "use_here":
                    # WhatsApp was opened elsewhere (the phone's other window): take it back here.
                    popup.first.locator("button").last.click()
                    time.sleep(2)
                    self.page.goto(f"{WHATSAPP_URL}/send?phone={phone}&text={quote(text)}")
            if time.monotonic() > deadline:
                return FAILED, "الشات ما تحلش فالوقت"
            time.sleep(0.5)
        box.click()
        box.press("End")
        box.press("Enter")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not box.inner_text().strip() and not self.page.locator(SEL_PENDING).count():
                return SENT, "sent"
            time.sleep(0.5)
        return FAILED, "ما تأكدش الإرسال"

    def send_audio(self, path, timeout_s=90):
        """Send an audio file in the chat that is open (right after the text). Returns (ok, detail).
        The file is dropped on the chat, as when dragging it from the PC: WhatsApp then
        sends it as a playable audio. Not checked on every WhatsApp version: on a problem a
        screenshot is saved in logs/."""
        import base64
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        dropped = self.page.evaluate(
            """([data, name, type]) => {
                const target = document.querySelector('#main') || document.querySelector('footer');
                if (!target) return false;
                const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
                const dt = new DataTransfer();
                dt.items.add(new File([bytes], name, { type }));
                for (const kind of ['dragenter', 'dragover', 'drop']) {
                    target.dispatchEvent(new DragEvent(kind, { bubbles: true, cancelable: true, dataTransfer: dt }));
                }
                return true;
            }""",
            [data, os.path.basename(path), AUDIO_TYPES.get(ext, "audio/mp4")],
        )
        if not dropped:
            self.screenshot("audio_no_chat")
            return False, "ما لقيناش الشات باش نحطو الأوديو"
        send = self.page.locator(SEL_MEDIA_SEND).first
        deadline = time.monotonic() + 20
        while not (send.count() and send.is_visible()):
            if time.monotonic() > deadline:
                self.screenshot("audio_no_preview")
                return False, "ما بانش زر الإرسال ديال الأوديو"
            time.sleep(0.5)
        send.click()
        # Sent once the preview is gone and nothing is still uploading.
        deadline = time.monotonic() + timeout_s
        time.sleep(1)
        while time.monotonic() < deadline:
            if not send.count() and not self.page.locator(SEL_PENDING).count():
                return True, "audio sent"
            time.sleep(0.5)
        self.screenshot("audio_not_confirmed")
        return False, "ما تأكدش إرسال الأوديو"

    def screenshot(self, name):
        try:
            folder = os.path.join(HERE, "logs")
            os.makedirs(folder, exist_ok=True)
            self.page.screenshot(path=os.path.join(folder, f"{datetime.now():%Y%m%d_%H%M%S}_{name}.png"))
        except Exception:
            pass


# ---------------------------------------------------------------- the PC's Chrome profiles

def chrome_user_data():
    """Where Google Chrome keeps its profiles on this PC (CHROME_USER_DATA overrides it)."""
    if os.environ.get("CHROME_USER_DATA"):
        return os.environ["CHROME_USER_DATA"]
    if sys.platform.startswith("win"):
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Google/Chrome")
    return os.path.expanduser("~/.config/google-chrome")


def chrome_profiles():
    """[(folder, name, email)] of the Chrome profiles, from Chrome's «Local State» file."""
    with open(os.path.join(chrome_user_data(), "Local State"), encoding="utf-8") as f:
        cache = json.load(f).get("profile", {}).get("info_cache", {})
    return sorted(((d, i.get("name", ""), i.get("user_name", "")) for d, i in cache.items()), key=lambda x: x[0])


def find_chrome_profile(wanted):
    """A profile by its folder («Profile 3»), its name or its email."""
    w = wanted.strip().lower()
    for d, name, email in chrome_profiles():
        if w in (d.lower(), name.lower(), email.lower()):
            return d
    return None


# WhatsApp Web keeps its login in these folders of a profile.
WHATSAPP_DATA = [
    os.path.join("IndexedDB", "https_web.whatsapp.com_0.indexeddb.leveldb"),
    os.path.join("IndexedDB", "https_web.whatsapp.com_0.indexeddb.blob"),
    "Local Storage",
]


def copy_whatsapp_login(profile_folder, target_dir):
    """Copy the WhatsApp Web login of one Chrome profile into the script's own profile.
    Chrome refuses to be driven by a script on its everyday profiles, so the script
    works on a copy. Chrome must be closed, or the copy can be half written."""
    src = os.path.join(chrome_user_data(), profile_folder)
    dst = os.path.join(target_dir, "Default")
    copied = 0
    for part in WHATSAPP_DATA:
        a, b = os.path.join(src, part), os.path.join(dst, part)
        if not os.path.exists(a):
            continue
        if os.path.exists(b):
            shutil.rmtree(b)
        shutil.copytree(a, b, ignore=shutil.ignore_patterns("LOCK"))
        copied += 1
    return copied


# ---------------------------------------------------------------- pacing

def next_wait(now, until, left, minimum):
    """Seconds to wait before the next message so the `left` messages end by `until`,
    ±30% at random (WhatsApp is less suspicious of an irregular rhythm). Never below `minimum`."""
    base = max(minimum, (until - now).total_seconds() / max(1, left))
    return max(minimum, base * random.uniform(0.7, 1.3))


def batch_wait(sent, delay, batch, pause):
    """In groups: after every `batch` messages a long `pause`, else the short `delay`;
    both ±15% at random so the rhythm isn't machine-regular."""
    base = pause if sent % batch == 0 else delay
    return base * random.uniform(0.85, 1.15)


def batch_duration(count, delay, batch, pause):
    """Rough total time in seconds for `count` messages sent in groups (without the sending itself)."""
    waits = max(0, count - 1)
    pauses = (count - 1) // batch if count else 0
    return pauses * pause + (waits - pauses) * delay


# ---------------------------------------------------------------- the list shown before sending

def show_list(todo, today):
    """One line per customer: number in the list, name, phone, due date, days late, amount left."""
    width = min(30, max(len("الاسم"), *(len(c.name) for c in todo)))
    print(f"{'#':>4}  {'الاسم':<{width}}  {'الهاتف':<14}  {'الدفعة':<10}  {'فات بـ':>7}  {'الباقي':>10}")
    print("-" * (width + 54))
    for i, c in enumerate(todo, start=1):
        name = c.name if len(c.name) <= width else c.name[:width - 1] + "…"
        print(f"{i:>4}  {name:<{width}}  +{c.phone:<13}  {c.due:%d/%m/%Y}  {(today - c.due).days:>4} يوم  {amount(c.remaining):>10}")
    total = sum(c.remaining for c in todo)
    print("-" * (width + 54))
    print(f"      {len(todo)} زبون · المجموع الباقي {amount(total)} درهم")


# ---------------------------------------------------------------- main

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group()
    src.add_argument("--sheet-id", help="Google Sheet ID (the long code in the sheet URL)")
    src.add_argument("--csv", help="the «الزبناء» tab downloaded as CSV")
    src.add_argument("--xlsx", help="Excel backup of the sheet (.xlsx), the «الزبناء» tab is read")
    p.add_argument("--yes", action="store_true", help="send without asking (the list is still shown)")
    p.add_argument("--credentials", default="service_account.json", help="service account JSON key")
    p.add_argument("--env", default=".env", help="or read GOOGLE_SHEET_ID, GOOGLE_SERVICE_ACCOUNT_EMAIL and "
                                                 "GOOGLE_PRIVATE_KEY from this file (default: %(default)s)")
    p.add_argument("--tab", default=TAB, help="tab name (default: %(default)s)")
    p.add_argument("--delay", type=float, default=30, help="seconds between two messages (default: %(default)s)")
    p.add_argument("--until", help="spread the messages until this time today, e.g. 20:00 (the wait is "
                                    "worked out from the time left; --delay is then the shortest wait)")
    p.add_argument("--batch", type=int, default=10, help="send in groups of this many messages, with --delay between "
                                                        "them and --pause after each group (default: %(default)s; 0 = no groups)")
    p.add_argument("--pause", type=float, default=180, help="seconds to wait after each group (default: %(default)s)")
    p.add_argument("--max", type=int, default=0, help="stop after this many messages (0 = all)")
    p.add_argument("--audio-dir", help="folder with 1.m4a, 2.m4a… : after the text, each customer also gets "
                                       "the audio of today's day of the month (day 16 → 1.m4a again with 15 files)")
    p.add_argument("--audio", help="one audio file sent after the text to everyone (instead of --audio-dir)")
    p.add_argument("--retry-no-whatsapp", action="store_true",
                   help="also try the numbers found not on WhatsApp in earlier runs")
    p.add_argument("--dry-run", action="store_true", help="only print who would get which message")
    p.add_argument("--login-only", action="store_true", help="open WhatsApp Web to scan the QR code, then exit")
    p.add_argument("--headless", action="store_true", help="hide the browser (after the QR code was scanned)")
    p.add_argument("--profile-dir", default=os.path.join(HERE, ".wa-profile"), help="keeps the WhatsApp login (next to the script)")
    p.add_argument("--chrome", action="store_true", help="use the Google Chrome installed on the PC")
    p.add_argument("--list-chrome-profiles", action="store_true", help="show the PC's Chrome profiles, then exit")
    p.add_argument("--from-chrome-profile", metavar="PROFILE",
                   help="copy the WhatsApp login of this Chrome profile (folder, name or email; "
                        "see --list-chrome-profiles). Close Chrome first.")
    p.add_argument("--log", default=os.path.join(HERE, "sent_log.csv"),
                   help="list of the messages sent, next to the script (who is in it is skipped, see --skip-days)")
    p.add_argument("--skip-days", type=int, default=7,
                   help="skip customers already reminded in the last N days (default: %(default)s; 1 = today only)")
    p.add_argument("--today", help="pretend today is YYYY-MM-DD (tests)")
    args = p.parse_args(argv)

    if args.list_chrome_profiles:
        try:
            profiles = chrome_profiles()
        except OSError:
            print(f"❌ ما لقيناش Chrome فـ {chrome_user_data()}")
            return 1
        print("البروفيلات ديال Chrome (استعمل الاسم ولا الإيميل مع --from-chrome-profile):\n")
        for d, name, email in profiles:
            print(f"  {d:<12} | {name:<20} | {email}")
        return 0
    if args.from_chrome_profile:
        folder = find_chrome_profile(args.from_chrome_profile)
        if not folder:
            print(f"❌ ما كاينش بروفيل «{args.from_chrome_profile}». شوف --list-chrome-profiles")
            return 1
        n = copy_whatsapp_login(folder, args.profile_dir)
        if not n:
            print(f"❌ البروفيل «{folder}» ما فيهش واتساب ويب. حل واتساب ويب فيه الأول، ولا سكاني الـ QR بـ --login-only")
            return 1
        print(f"✅ تنقل الدخول ديال واتساب من «{folder}». إلا طلب منك الـ QR، سكانيه مرة وحدة.")
        args.chrome = True

    if args.login_only:
        with WhatsApp(args.profile_dir, chrome=args.chrome) as wa:
            ok = wa.login()
        print("✅ دخلتي، الجلسة تحفظات." if ok else "❌ ما تكملش الدخول.")
        return 0 if ok else 1
    if not (args.sheet_id or args.csv or args.xlsx):
        env = read_env_file(args.env)
        args.sheet_id = os.environ.get("GOOGLE_SHEET_ID") or env.get("GOOGLE_SHEET_ID")
        if not args.sheet_id:
            p.error(f"give --xlsx, --csv or --sheet-id, or put GOOGLE_SHEET_ID in {args.env}")

    today = date.fromisoformat(args.today) if args.today else datetime.now(TIMEZONE).date()
    late = late_customers(load_rows(args, {**read_env_file(args.env), **os.environ}), today)
    done = already_sent(args.log, today, args.skip_days)
    no_wa = set() if args.retry_no_whatsapp else not_on_whatsapp(args.log)
    todo, skipped_sent, skipped_no_wa = [], [], []
    for c in late:
        if not re.fullmatch(r"\d{11,15}", c.phone):
            print(f"⚠️  سطر {c.row} {c.name}: الرقم غالط، تخطيناه")
        elif c.phone in no_wa:
            skipped_no_wa.append(c)
        elif c.phone in done:
            skipped_sent.append(c)
        else:
            todo.append(c)
    print(f"\n📒 لائحة الرسائل لي تصيفطو: {args.log}")
    if skipped_sent:
        print(f"⏭️  {len(skipped_sent)} زبون توصلو بتذكير فآخر {args.skip_days} أيام، تخطيناهم (ما غاديش يتعاود ليهم)")
    if skipped_no_wa:
        print(f"🚫 {len(skipped_no_wa)} رقم ماشي فواتساب (من قبل)، تخطيناهم")
    if args.max:
        todo = todo[:args.max]

    if args.until:
        args.batch = 0  # --until spreads the messages by itself
    if args.batch < 0:
        p.error("--batch must be a positive number")
    until = None
    if args.until:
        h, m = map(int, args.until.split(":"))
        until = datetime.now(TIMEZONE).replace(hour=h, minute=m, second=0, microsecond=0)
        if until <= datetime.now(TIMEZONE):
            p.error(f"--until {args.until} has already passed today")
    print(f"\n📋 {len(todo)} زبون متأخر غادي يتصيفط ليهم (اليوم {today:%d/%m/%Y})")
    if until and todo:
        every = (until - datetime.now(TIMEZONE)).total_seconds() / len(todo)
        print(f"⏱️  تقريبا رسالة كل {every / 60:.1f} دقيقة حتى {args.until}")
    if args.batch and todo:
        total = batch_duration(len(todo), args.delay, args.batch, args.pause)
        end = datetime.now(TIMEZONE) + timedelta(seconds=total + 5 * len(todo))
        print(f"⏱️  مجموعات ديال {args.batch}: رسالة كل {args.delay:.0f} ثانية، و {args.pause / 60:.1f} دقيقة راحة بين كل مجموعة. "
              f"غادي يسالي تقريبا مع {end:%H:%M}")
    print()
    if not todo:
        return 0
    show_list(todo, today)
    audio = None
    if args.audio:
        if not os.path.isfile(args.audio):
            p.error(f"no audio file «{args.audio}»")
        audio = args.audio
    elif args.audio_dir:
        if not os.path.isdir(args.audio_dir):
            p.error(f"no folder «{args.audio_dir}»")
        audios = numbered_audios(args.audio_dir)
        if not audios:
            p.error(f"no audio named 1.m4a, 2.m4a… in «{args.audio_dir}»")
        audio = audio_for_day(audios, today.day)
    if audio:
        print(f"\n🎤 الأوديو ديال اليوم ({today.day} فالشهر): {os.path.basename(audio)} · كيتصيفط من بعد الرسالة")
    if args.dry_run:
        print("\nمثال ديال الرسالة (الأول فاللائحة):\n")
        print(todo[0].message)
        return 0
    if not args.yes:
        print("\nمثال ديال الرسالة:\n")
        print(todo[0].message)
        try:
            answer = input(f"\nنصيفطو لهاد {len(todo)} زبون؟ كتب «نعم» ولا y باش تبدا، أي حاجة أخرى كتوقف: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("نعم", "y", "yes", "o", "oui"):
            print("🛑 تحبس، ما تصيفط والو.")
            return 0

    sent = failed = skipped = audio_failed = 0
    with WhatsApp(args.profile_dir, headless=args.headless, chrome=args.chrome) as wa:
        if not wa.login():
            print("❌ ماشي داخل لواتساب ويب. شغل --login-only الأول.")
            return 1
        for i, c in enumerate(todo, start=1):
            result, detail = wa.send(c.phone, c.message)
            if result == SENT and audio:
                # The text counts as sent whatever happens to the audio (never send the text twice).
                ok, audio_detail = wa.send_audio(audio)
                detail = f"{detail} · {os.path.basename(audio)} {'✓' if ok else '✗ ' + audio_detail}"
                if not ok:
                    audio_failed += 1
            write_log(args.log, c, result, detail)
            mark = {SENT: "✅", NO_WHATSAPP: "🚫", FAILED: "❌"}[result]
            print(f"{mark} [{i}/{len(todo)}] {c.name} +{c.phone}: {detail}")
            if result == NO_WHATSAPP:
                # Nothing was sent: straight to the next number, no wait, not counted in the group.
                skipped += 1
                continue
            sent += result == SENT
            failed += result == FAILED
            if i < len(todo):
                if until:
                    wait = next_wait(datetime.now(TIMEZONE), until, len(todo) - i, args.delay)
                elif args.batch:
                    tried = sent + failed
                    wait = batch_wait(tried, args.delay, args.batch, args.pause)
                    if tried % args.batch == 0:
                        print(f"☕ سالات مجموعة ديال {args.batch} ({i}/{len(todo)}). راحة…")
                else:
                    wait = args.delay
                print(f"⏳ كنتسناو {wait / 60:.1f} دقيقة…" if wait >= 60 else f"⏳ كنتسناو {wait:.0f} ثانية…")
                time.sleep(wait)
    print(f"\n🎉 سالينا: {sent} تصيفطو، {skipped} ماشي فواتساب، {failed} ما تصيفطوش. السجل: {args.log}")
    if audio and audio_failed:
        print(f"⚠️  الأوديو ما تصيفطش لـ {audio_failed} زبون (الرسالة وصلات). شوف الصور فـ {os.path.join(HERE, 'logs')}")
    return 0 if not failed else 2


if __name__ == "__main__":
    sys.exit(main())
