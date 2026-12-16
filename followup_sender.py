from datetime import datetime, timedelta
from email.encoders import encode_base64
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import os
from pathlib import Path
import re
import smtplib
import time
from typing import Dict, List, Optional

from dotenv import load_dotenv

import client_config
import db

load_dotenv()

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT_TLS = 587
SMTP_PORT_SSL = 465
THROTTLE_SECONDS = 3.0


def _parse_row_timestamp(row: Dict[str, str]) -> Optional[datetime]:
    """Parse the sent timestamp from a history row across common date column names."""
    for key in ("sent_at", "timestamp", "created_at", "date"):
        raw = str(row.get(key, "")).strip()
        if not raw:
            continue
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            continue
    return None


def _resolve_client_key(candidate_name: str) -> Optional[str]:
    """Map a candidate display name back to its key in client_config.CLIENTS."""
    target = candidate_name.strip().lower()
    for key, profile in client_config.CLIENTS.items():
        if str(profile.get("name", "")).strip().lower() == target or key.lower() == target:
            return key
    return None


def _find_job_description(recruiter_email: str, post_url: str) -> str:
    """Look up the recruiter's JD from recruiters.csv for contextual follow-up hooks."""
    target_email = recruiter_email.strip().lower()
    target_url = post_url.strip()
    for row in db.read_rows(db.RECRUITERS_FILE):
        if target_url and str(row.get("post_url", "")).strip() == target_url:
            return str(row.get("job_description", "")).strip()
        if target_email and str(row.get("recruiter_email", "")).strip().lower() == target_email:
            return str(row.get("job_description", "")).strip()
    return ""


def generate_value_prop_line(
    candidate_name: str,
    role: str,
    job_description: str = "",
) -> str:
    """Generate a concise 1-sentence value-prop line via Gemini with a safe fallback."""
    fallback = (
        f"{candidate_name} brings hands-on production experience in {role} roles "
        "and is immediately available for C2C interviews."
    )

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return fallback

    prompt = (
        f"Write ONE concise, professional follow-up sentence (max 25 words) highlighting why "
        f"{candidate_name} is a strong C2C fit for a {role} opening.\n"
        f"Job description context: {job_description[:600] or 'N/A'}\n"
        "Return only the plain sentence with no quotes, bullets, or filler."
    )

    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model="gemini-flash-lite-latest",
            contents=prompt,
        )
        text = (resp.text or "").strip().strip('"').strip("'")
        text = re.sub(r"\s+", " ", text)
        return text if 15 <= len(text) <= 240 else fallback
    except Exception:
        return fallback


def get_eligible_followups(min_days: int = 7) -> List[Dict[str, str]]:
    """Return sent rows with followup_count == 0, replied == 0, and age >= min_days."""
    db.init_db()
    cutoff = datetime.now() - timedelta(days=min_days)
    eligible: List[Dict[str, str]] = []

    for row in db.read_rows(db.HISTORY_FILE):
        status = str(row.get("email_sent_status", "")).strip().lower()
        replied = str(row.get("replied", "0")).strip().lower()
        try:
            f_count = int(str(row.get("followup_count", "0")).strip() or "0")
        except ValueError:
            f_count = 0

        if status != "sent" or replied not in ("", "0", "false") or f_count != 0:
            continue

        if min_days > 0:
            sent_dt = _parse_row_timestamp(row)
            if sent_dt is not None and sent_dt > cutoff:
                continue

        eligible.append(row)

    return eligible


def _build_threaded_message(
    sender_email: str,
    to_email: str,
    original_subject: str,
    original_message_id: str,
    body: str,
    candidate_name: str,
    attachment_path: Optional[Path] = None,
    cc_emails: Optional[List[str]] = None,
) -> tuple[MIMEMultipart, str, List[str]]:
    """Build a threaded MIME reply (Re:, In-Reply-To, References) with optional resume attachment."""
    subject = (
        original_subject
        if original_subject.lower().startswith("re:")
        else f"Re: {original_subject}"
    )

    msg = MIMEMultipart()
    msg["From"] = formataddr((candidate_name, sender_email))
    msg["To"] = to_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)

    new_msg_id = make_msgid(domain="gmail.com")
    msg["Message-ID"] = new_msg_id

    if original_message_id:
        msg["In-Reply-To"] = original_message_id
        msg["References"] = original_message_id

    clean_cc = [e.strip() for e in (cc_emails or []) if e and e.strip()]
    if clean_cc:
        msg["Cc"] = ", ".join(clean_cc)

    msg.attach(MIMEText(body, "plain", "utf-8"))

    if attachment_path and Path(attachment_path).is_file():
        safe_name = re.sub(r"[^A-Za-z0-9_]+", "_", candidate_name).strip("_") or "Candidate"
        ext = Path(attachment_path).suffix or ".pdf"
        attach_filename = f"{safe_name}_Resume_{int(time.time())}{ext}"

        part = MIMEBase("application", "octet-stream")
        with open(attachment_path, "rb") as f:
            part.set_payload(f.read())
        encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{attach_filename}"')
        msg.attach(part)

    recipients = [to_email] + clean_cc
    return msg, new_msg_id, recipients


def _send_mime(sender_email: str, app_password: str, msg: MIMEMultipart, recipients: List[str]) -> None:
    """Send MIME message via Gmail STARTTLS (587) with SSL (465) fallback."""
    raw = msg.as_string()
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT_TLS, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender_email, app_password)
            server.sendmail(sender_email, recipients, raw)
    except Exception:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT_SSL, timeout=30) as server:
            server.login(sender_email, app_password)
            server.sendmail(sender_email, recipients, raw)


def send_followup_for_row(
    row: Dict[str, str],
    dry_run: bool = False,
) -> str:
    """Send a threaded follow-up for a single history row and update CSV tracking."""
    sender_email = os.getenv("GMAIL_EMAIL", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not sender_email or not app_password:
        raise ValueError("GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env")

    recruiter_email = str(row.get("recruiter_email", "")).strip()
    recruiter_name = str(row.get("recruiter_name", "")).strip() or "there"
    candidate_name = str(row.get("candidate", "")).strip() or "Candidate"
    role = str(row.get("role", "")).strip() or "Software Developer"
    original_subject = str(row.get("subject", "")).strip() or f"C2C Application: {role}"
    original_msg_id = str(row.get("message_id", "")).strip()
    post_url = str(row.get("post_url", "")).strip()

    client_key = _resolve_client_key(candidate_name)
    attachment_path: Optional[Path] = None
    cc_emails: List[str] = []

    if client_key:
        candidate = client_config.CLIENTS[client_key]
        existing, _ = client_config.validate_client_resumes(client_key)
        if existing:
            attachment_path = existing[0]
        if candidate.get("email"):
            cc_emails.append(str(candidate["email"]))
        if getattr(client_config, "TEAM_LEAD_EMAIL", ""):
            cc_emails.append(str(client_config.TEAM_LEAD_EMAIL))

    jd = _find_job_description(recruiter_email, post_url)
    value_prop = generate_value_prop_line(candidate_name, role, jd)

    body = (
        f"Hi {recruiter_name},\n\n"
        f"Just following up on my previous email regarding the {role} (C2C) position. "
        f"{value_prop}\n\n"
        f"I have re-attached {candidate_name}'s resume for quick reference. "
        "Please let me know if this role is still open or if you'd like to schedule a quick call.\n\n"
        f"Best regards,\n{candidate_name}"
    )

    if dry_run:
        print(f"[DRY-RUN] Would thread follow-up to {recruiter_email} | In-Reply-To: {original_msg_id}")
        print(f"          Value prop: {value_prop}")
        return "dry_run"

    msg, new_msg_id, recipients = _build_threaded_message(
        sender_email=sender_email,
        to_email=recruiter_email,
        original_subject=original_subject,
        original_message_id=original_msg_id,
        body=body,
        candidate_name=candidate_name,
        attachment_path=attachment_path,
        cc_emails=cc_emails,
    )

    try:
        _send_mime(sender_email, app_password, msg, recipients)
        now_iso = datetime.now().isoformat(timespec="seconds")

        match_filter = (
            {"message_id": original_msg_id}
            if original_msg_id
            else {"recruiter_email": recruiter_email, "candidate": candidate_name}
        )
        db.update_rows(
            db.HISTORY_FILE,
            match=match_filter,
            updates={"followup_count": 1, "last_followup_at": now_iso},
        )
        print(f"[FOLLOWUP SENT] {recruiter_email} | New MsgID: {new_msg_id}")
        return "sent"
    except Exception as exc:
        print(f"[FOLLOWUP FAIL] {recruiter_email}: {exc}")
        return "failed"


def run_followups(
    min_days: int = 7,
    limit: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, int]:
    """Process all eligible follow-up rows with a 3-second throttle between sends."""
    eligible = get_eligible_followups(min_days=min_days)
    if limit is not None:
        eligible = eligible[:limit]

    print(f"[FOLLOWUP] Found {len(eligible)} eligible row(s) (min_days={min_days}).")
    counts = {"eligible": len(eligible), "sent": 0, "failed": 0, "dry_run": 0}

    for idx, row in enumerate(eligible, 1):
        result = send_followup_for_row(row, dry_run=dry_run)
        if result in counts:
            counts[result] += 1
        if not dry_run and idx < len(eligible):
            time.sleep(THROTTLE_SECONDS)

    return counts