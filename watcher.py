"""
AICA Level-1 Pune Batch Watcher
Turtle Trail Wealth Private Limited

Checks the ICAI AICA Level-1 (aica.php) and Level-2 (aica_level2.php) pages for batches whose venue
matches the configured city keywords (default: Pune) and emails a list when:
  1. a new matching batch is listed, or
  2. a matching batch that was "Registration Closed" becomes open again.
It also sends a daily heartbeat to the admin only, and an alert to the admin
if the page cannot be read or its layout changes.

All settings come from environment variables (GitHub Actions secrets).
"""

import json
import os
import re
import smtplib
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import requests
from bs4 import BeautifulSoup

PAGE_URL = "https://ai.icai.org/aica.php"
LEVELS = [  # (label, url)
    ("AICA Level-1", os.getenv("AICA_L1_URL", "https://ai.icai.org/aica.php")),
    ("AICA Level-2", os.getenv("AICA_L2_URL", "https://ai.icai.org/aica_level2.php")),
]
STATE_FILE = Path(os.getenv("STATE_FILE", "state.json"))
CITY_KEYWORDS = [k.strip().lower() for k in os.getenv("CITY_KEYWORDS", "pune").split(",") if k.strip()]
EXCLUDE_KEYWORDS = [k.strip().lower() for k in os.getenv("EXCLUDE_KEYWORDS", "pimpri,chinchwad,pcmc").split(",") if k.strip()]

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")            # aaditya@turtletrailwealth.com
SMTP_PASSWORD = os.getenv("SMTP_APP_PASSWORD", "")  # Google app password (secret)
SENDER_NAME = os.getenv("SENDER_NAME", "AICA Pune Alert | Turtle Trail Wealth")
RECIPIENTS = [r.strip() for r in re.split(r"[,;\n]", os.getenv("RECIPIENTS", "")) if r.strip()]
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", SMTP_USER)

HEARTBEAT = os.getenv("HEARTBEAT", "0") == "1"
EXPIRY_DATE = os.getenv("EXPIRY_DATE", "2027-12-20")  # service stops automatically after this date (IST)
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"
LOCAL_HTML = os.getenv("LOCAL_HTML", "")  # offline testing: "l1.html,l2.html"

IST = timezone(timedelta(hours=5, minutes=30))
HEADING_RE = re.compile(r"Batch\s*-?\s*(\d{2,5})\s*[-\u2013\u2014:]+\s*(.+)", re.IGNORECASE)
COUNT_RE = re.compile(r"Batch\s*-?\s*\d{2,5}", re.IGNORECASE)
CLOSED_MARKERS = ("reg_close", "regclose", "registration closed", "registration_closed", "closed.png")


# ---------------------------------------------------------------- scraping
def fetch_html(url: str, idx: int) -> str:
    if LOCAL_HTML:
        files = LOCAL_HTML.split(",")
        return Path(files[idx]).read_text(encoding="utf-8") if idx < len(files) and files[idx] else "<html></html>"
    headers = {"User-Agent": "Mozilla/5.0 (compatible; AICA-Pune-Alert/1.0; +batch watcher)"}
    resp = requests.get(url, headers=headers, timeout=45)
    resp.raise_for_status()
    return resp.text


def _card_container(node):
    """Walk up from the heading to the smallest ancestor that holds exactly one batch heading."""
    best = node.parent
    cur = node.parent
    for _ in range(8):
        if cur is None or cur.parent is None:
            break
        parent = cur.parent
        if len(COUNT_RE.findall(parent.get_text(" ", strip=True))) > 1:
            break
        cur = parent
        best = cur
    return best


def parse_batches(html: str, level: str, url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    batches = {}
    for text_node in soup.find_all(string=HEADING_RE):
        heading = " ".join(text_node.strip().split())
        m = HEADING_RE.search(heading)
        if not m:
            continue
        batch_no = m.group(1)
        rest = m.group(2)
        parts = re.split(r"\s+[-\u2013\u2014]\s+|\s*[-\u2013\u2014]\s*(?=\d)", rest, maxsplit=1)
        city = parts[0].strip(" -")
        dates = parts[1].strip() if len(parts) > 1 else ""

        card = _card_container(text_node)
        if not dates:
            body = card.get_text(" ", strip=True).replace(text_node.strip(), " ")
            dm = re.search(r"((?:Online|Offline)\b.{0,140}20\d\d|\d{1,2}(?:st|nd|rd|th)?[ ,&\d\w]{0,60}?20\d\d)", body)
            dates = " ".join(dm.group(1).split()) if dm else ""
        card_html = str(card).lower()
        closed = any(mk in card_html for mk in CLOSED_MARKERS)

        link = ""
        for a in card.find_all("a", href=True):
            if "detail" in a.get_text(" ", strip=True).lower() or "batch" in a["href"].lower():
                link = requests.compat.urljoin(url, a["href"])
                break

        batches[f"{level}|{batch_no}"] = {
            "level": level,
            "batch": batch_no,
            "heading": heading,
            "city": city,
            "dates": dates,
            "status": "Closed" if closed else "Open",
            "link": link or url,
            "card_text": card.get_text(" ", strip=True)[:400],
        }
    return batches


def is_target(b: dict) -> bool:
    hay = (b["heading"] + " " + b["card_text"]).lower()
    city_hay = b["heading"].lower()
    if any(x in city_hay for x in EXCLUDE_KEYWORDS):
        return False
    return any(k in hay for k in CITY_KEYWORDS)


# ---------------------------------------------------------------- state
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"initialised_levels": [], "batches": {}, "last_error_alert": None, "last_heartbeat": None}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- email
def send_email(to_list, subject, html_body, bcc=True):
    if not to_list:
        print(f"[email] skipped (no recipients): {subject}")
        return
    if DRY_RUN:
        print(f"[DRY RUN] would email {len(to_list)} recipient(s): {subject}")
        return
    if not (SMTP_USER and SMTP_PASSWORD):
        raise RuntimeError("SMTP_USER / SMTP_APP_PASSWORD secrets are not set.")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"{SENDER_NAME} <{SMTP_USER}>"
    msg["To"] = SMTP_USER if bcc else ", ".join(to_list)  # recipients hidden in BCC
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ctx, timeout=60) as s:
        s.login(SMTP_USER, SMTP_PASSWORD)
        s.sendmail(SMTP_USER, list(set(to_list + ([SMTP_USER] if bcc else []))), msg.as_string())
    print(f"[email] sent to {len(to_list)} recipient(s): {subject}")


def batch_table(rows) -> str:
    tr = "".join(
        f"<tr><td style='padding:6px 10px;border:1px solid #d9e2ec'>{b['level']}</td>"
        f"<td style='padding:6px 10px;border:1px solid #d9e2ec'>{b['batch']}</td>"
        f"<td style='padding:6px 10px;border:1px solid #d9e2ec'>{b['city']}</td>"
        f"<td style='padding:6px 10px;border:1px solid #d9e2ec'>{b['dates']}</td>"
        f"<td style='padding:6px 10px;border:1px solid #d9e2ec'>{b['status']}</td>"
        f"<td style='padding:6px 10px;border:1px solid #d9e2ec'><a href='{b['link']}'>Details</a></td></tr>"
        for b in rows
    )
    return (
        "<table style='border-collapse:collapse;font-family:Arial,sans-serif;font-size:13px'>"
        "<tr style='background:#eef4fb'><th style='padding:6px 10px;border:1px solid #d9e2ec'>Course</th>"
        "<th style='padding:6px 10px;border:1px solid #d9e2ec'>Batch</th>"
        "<th style='padding:6px 10px;border:1px solid #d9e2ec'>Venue</th>"
        "<th style='padding:6px 10px;border:1px solid #d9e2ec'>Dates</th>"
        "<th style='padding:6px 10px;border:1px solid #d9e2ec'>Status*</th>"
        "<th style='padding:6px 10px;border:1px solid #d9e2ec'>Link</th></tr>"
        f"{tr}</table>"
    )


def wrap(body: str) -> str:
    now = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")
    return (
        "<div style='font-family:Arial,sans-serif;font-size:14px;color:#1f2933'>"
        f"{body}"
        "<p>Register here: Level-1 <a href='https://ai.icai.org/aica.php'>ai.icai.org/aica.php</a> | "
        "Level-2 <a href='https://ai.icai.org/aica_level2.php'>ai.icai.org/aica_level2.php</a>. Seats are limited.</p>"
        "<p style='font-size:12px;color:#616e7c'>*Status is read from the 'Registration Closed' stamp on the batch "
        "banner. Always confirm on the ICAI site before paying.<br>"
        f"Checked: {now}. This is an automated, non-commercial alert shared among CA friends. "
        "Reply 'STOP' to be removed.<br>Sent by Aaditya Chhajed, Turtle Trail Wealth Private Limited.</p></div>"
    )


# ---------------------------------------------------------------- main
def main() -> int:
    state = load_state()
    now_utc = datetime.now(timezone.utc)

    # ---- automatic end of service after one year
    if datetime.now(IST).date() > datetime.fromisoformat(EXPIRY_DATE).date():
        if not state.get("expired_notice_sent"):
            send_email(RECIPIENTS + [ADMIN_EMAIL], "AICA Pune batch alert service has ended",
                       wrap(f"<p>Dear friends,</p><p>The AICA Pune batch alert was set up for one year and ended on "
                            f"{EXPIRY_DATE}. You will not receive further alerts. Please check the ICAI AI portal directly.</p>"))
            state["expired_notice_sent"] = True
            save_state(state)
        Path("EXPIRED").write_text("expired\n")
        print("[info] service expired; workflow will disable itself")
        return 0
    batches, errors = {}, []
    for idx, (level, url) in enumerate(LEVELS):
        try:
            got = parse_batches(fetch_html(url, idx), level, url)
            if not got:
                raise ValueError("page loaded but no 'BatchNN - City' headings found (layout may have changed)")
            batches.update(got)
            print(f"[info] {level}: {len(got)} batches on page")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{level} ({url}): {exc}")
            print(f"[error] {level}: {exc}")

    if errors:
        last = state.get("last_error_alert")
        if not last or now_utc - datetime.fromisoformat(last) > timedelta(hours=12):
            send_email([ADMIN_EMAIL], "AICA watcher: could not read an ICAI page",
                       wrap("<p>The watcher could not read:</p><ul>" + "".join(f"<li><code>{e}</code></li>" for e in errors) + "</ul>"),
                       bcc=False)
            state["last_error_alert"] = now_utc.isoformat()
    failed_levels = {e.split(" (")[0] for e in errors}

    targets = {k: v for k, v in batches.items() if is_target(v)}
    print(f"[info] {len(targets)} batches match {CITY_KEYWORDS}")
    known = state.get("batches", {})
    done_levels = set(state.get("initialised_levels", []))
    ok_levels = [lv for lv, _ in LEVELS if lv not in failed_levels]
    baseline_levels = [lv for lv in ok_levels if lv not in done_levels]

    new_rows, reopened_rows, baseline_open = [], [], []
    for k, b in targets.items():
        prev = known.get(k)
        if b["level"] in baseline_levels:
            if b["status"] == "Open":
                baseline_open.append(b)
        elif prev is None:
            new_rows.append(b)
        elif prev.get("status") == "Closed" and b["status"] == "Open":
            reopened_rows.append(b)

    city = ", ".join(CITY_KEYWORDS).title()
    if baseline_levels:
        rows = [b for b in targets.values() if b["level"] in baseline_levels]
        body = f"<p><b>AICA Pune watcher is now live</b> for: {', '.join(baseline_levels)}.</p>"
        body += (f"<p>Batches currently listed for {city}:</p>" + batch_table(rows)) if rows else \
            f"<p>No {city} batch is listed right now on these pages.</p>"
        send_email([ADMIN_EMAIL], "AICA watcher started (baseline)", wrap(body), bcc=False)
        if not state.get("welcome_sent"):
            send_email(RECIPIENTS, "You are subscribed: AICA Pune batch alerts (Level-1 and Level-2)",
                       wrap("<p>Dear friends,</p><p>You will now receive an email whenever ICAI lists a new AICA Level-1 "
                            "or Level-2 batch in Pune, or when registration reopens for a Pune batch. The pages are "
                            f"checked every 30 minutes. This service runs until {EXPIRY_DATE}.</p>"))
            state["welcome_sent"] = True
        if baseline_open:
            send_email(RECIPIENTS, f"{baseline_open[0]['level']}: Pune batch open for registration",
                       wrap("<p>Dear friends,</p><p>An AICA batch in Pune is open for registration:</p>" + batch_table(baseline_open)))
    if new_rows:
        b0 = new_rows[0]
        send_email(RECIPIENTS, f"New {b0['level']} batch in Pune: Batch {b0['batch']} {b0['dates']}".strip(),
                   wrap("<p>Dear friends,</p><p>ICAI has listed a new AICA batch for Pune:</p>" + batch_table(new_rows)))
    if reopened_rows:
        b0 = reopened_rows[0]
        send_email(RECIPIENTS, f"{b0['level']} Pune batch REOPENED: Batch {b0['batch']}",
                   wrap("<p>Dear friends,</p><p>Registration has reopened for this Pune batch:</p>" + batch_table(reopened_rows)))

    if HEARTBEAT:
        change = "Alerts sent today." if (new_rows or reopened_rows) else "No change."
        if errors:
            change += " Page read errors: " + "; ".join(sorted(failed_levels)) + "."
        body = (f"<p><b>Daily heartbeat:</b> watcher running. {change}</p>"
                f"<p>Batches on pages: {len(batches)}. {city} batches tracked: {len(targets)}.</p>"
                + (batch_table(targets.values()) if targets else ""))
        send_email([ADMIN_EMAIL], f"AICA watcher heartbeat: {change}", wrap(body), bcc=False)
        state["last_heartbeat"] = now_utc.isoformat()

    for k, b in targets.items():
        known[k] = {key: b[key] for key in ("level", "batch", "city", "dates", "status", "link")}
    state["batches"] = known
    state["initialised_levels"] = sorted(done_levels | set(ok_levels))
    save_state(state)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
