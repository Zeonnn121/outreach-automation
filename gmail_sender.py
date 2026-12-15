import mimetypes
import os
import re
import smtplib
import time
import unicodedata
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Iterable, List, Optional

from dotenv import load_dotenv

load_dotenv()

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT_STARTTLS = 587
SMTP_PORT_SSL = 465


def sanitize_ascii(text: str) -> str:
    """Convert text to ASCII-safe filename characters to prevent 'noname' attachments."""
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", normalized).strip("_")
    return cleaned or "Candidate"


def build_attachment_filename(candidate_name: str, attachment_path: Path) -> str:
    """Create a timestamped, ASCII-safe filename to bypass Gmail attachment preview caching."""
    safe_name = sanitize_ascii(candidate_name)
    ext = attachment_path.suffix.lower() or ".pdf"
    timestamp = int(time.time())
    return f"{safe_name}_Resume_{timestamp}{ext}"


def _clean_emails(addresses: Optional[Iterable[str]]) -> List[str]:
    if not addresses:
        return []
    seen = set()
    result = []
    for addr in addresses:
        cleaned = (addr or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            result.append(cleaned)
    return result


def build_mime_message(
    sender_email: str,
    to_email: str,
    subject: str,
    body: str,
    candidate_name: str,
    attachment_path: Optional[Path] = None,
    cc_emails: Optional[Iterable[str]] = None,
    extra_headers: Optional[dict] = None,
) -> tuple[MIMEMultipart, str]:
    """Construct a MIME message with an optional PDF attachment and return (message, message_id)."""
    msg = MIMEMultipart()
    message_id = make_msgid(domain="gmail.com")

    cc_list = _clean_emails(cc_emails)

    msg["From"] = sender_email
    msg["To"] = to_email.strip()
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Date"] = formatdate(localtime=True)
    msg["Subject"] = subject
    msg["Message-ID"] = message_id

    if extra_headers:
        for header_name, header_val in extra_headers.items():
            if header_val:
                msg[header_name] = header_val

    msg.attach(MIMEText(body, "plain", "utf-8"))

    if attachment_path is not None:
        attachment_path = Path(attachment_path)
        if not attachment_path.is_file():
            raise FileNotFoundError(f"Attachment not found: {attachment_path}")

        mime_type, _ = mimetypes.guess_type(str(attachment_path))
        maintype, subtype = (mime_type or "application/pdf").split("/", 1)

        with attachment_path.open("rb") as f:
            part = MIMEBase(maintype, subtype)
            part.set_payload(f.read())

        encoders.encode_base64(part)
        safe_filename = build_attachment_filename(candidate_name, attachment_path)
        part.add_header("Content-Disposition", "attachment", filename=safe_filename)
        msg.attach(part)

    return msg, message_id


def connect_smtp(email_addr: str, app_password: str, timeout: int = 20) -> smtplib.SMTP:
    """Connect to Gmail SMTP on 587 (STARTTLS), falling back to 465 (SSL)."""
    try:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT_STARTTLS, timeout=timeout)
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(email_addr, app_password)
        return server
    except (smtplib.SMTPException, OSError) as starttls_err:
        print(f"[WARN] STARTTLS on port {SMTP_PORT_STARTTLS} failed ({starttls_err}). Falling back to SSL on {SMTP_PORT_SSL}...")
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT_SSL, timeout=timeout)
        server.ehlo()
        server.login(email_addr, app_password)
        return server


def send_email(
    to_email: str,
    subject: str,
    body: str,
    candidate_name: str,
    attachment_path: Optional[Path] = None,
    cc_emails: Optional[Iterable[str]] = None,
    bcc_emails: Optional[Iterable[str]] = None,
    extra_headers: Optional[dict] = None,
) -> str:
    """Send an email via Gmail SMTP and return its Message-ID."""
    sender_email = os.getenv("GMAIL_EMAIL", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()

    if not sender_email or not app_password:
        raise ValueError("GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env")

    cc_list = _clean_emails(cc_emails)
    bcc_list = _clean_emails(bcc_emails)

    msg, message_id = build_mime_message(
        sender_email=sender_email,
        to_email=to_email,
        subject=subject,
        body=body,
        candidate_name=candidate_name,
        attachment_path=attachment_path,
        cc_emails=cc_list,
        extra_headers=extra_headers,
    )

    # BCC addresses are included in the SMTP envelope only, never in message headers
    all_recipients = _clean_emails([to_email, *cc_list, *bcc_list])

    with connect_smtp(sender_email, app_password) as server:
        server.sendmail(sender_email, all_recipients, msg.as_string())

    return message_id