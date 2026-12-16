from datetime import datetime, timedelta
from email.header import decode_header
from email.parser import BytesHeaderParser
from email.utils import parseaddr
import imaplib
import os
import re
from typing import Dict, List, Optional, Set, Tuple

from dotenv import load_dotenv

import db

load_dotenv()

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993
HEADER_BATCH_SIZE = 100
MSG_ID_REGEX = re.compile(r"<[^>]+>")


def _decode_header_value(raw_value: Optional[str]) -> str:
    if not raw_value:
        return ""
    parts = []
    for chunk, encoding in decode_header(raw_value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(encoding or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_message_ids(header_val: Optional[str]) -> Set[str]:
    if not header_val:
        return set()
    return {m.strip().lower() for m in MSG_ID_REGEX.findall(header_val)}


def _parse_oldest_since_date(pending_rows: List[Dict[str, str]], default_days: int = 30) -> str:
    """Return IMAP SINCE date (DD-Mon-YYYY) based on the oldest pending sent row."""
    earliest: Optional[datetime] = None
    date_keys = ("sent_at", "timestamp", "created_at", "date")

    for row in pending_rows:
        for key in date_keys:
            raw = str(row.get(key, "")).strip()
            if not raw:
                continue
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
                if earliest is None or parsed < earliest:
                    earliest = parsed
                break
            except ValueError:
                continue

    if earliest is None:
        earliest = datetime.now() - timedelta(days=default_days)
    else:
        # Subtract 1 day to absorb timezone differences between local PC and Gmail servers
        earliest = earliest - timedelta(days=1)

    return earliest.strftime("%d-%b-%Y")


def connect_imap(email_address: str, app_password: str) -> imaplib.IMAP4_SSL:
    """Connect and authenticate to Gmail IMAP over SSL."""
    mail = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    mail.login(email_address, app_password)
    return mail


def _fetch_headers_in_batches(
    mail: imaplib.IMAP4_SSL,
    msg_ids: List[bytes],
    batch_size: int = HEADER_BATCH_SIZE,
) -> List[Dict[str, str]]:
    """Fetch only lightweight email headers in batches of 100."""
    parser = BytesHeaderParser()
    headers_list: List[Dict[str, str]] = []

    for start in range(0, len(msg_ids), batch_size):
        batch = msg_ids[start : start + batch_size]
        id_seq = b",".join(batch).decode("ascii")
        status, data = mail.fetch(
            id_seq,
            "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES DATE)])",
        )
        if status != "OK" or not data:
            continue

        for item in data:
            if not isinstance(item, tuple) or len(item) < 2:
                continue
            raw_headers = item[1]
            if not isinstance(raw_headers, bytes):
                continue

            msg = parser.parsebytes(raw_headers)
            from_addr = parseaddr(_decode_header_value(msg.get("From")))[1].strip().lower()
            headers_list.append(
                {
                    "from": from_addr,
                    "subject": _decode_header_value(msg.get("Subject")),
                    "message_id": (msg.get("Message-ID") or "").strip().lower(),
                    "in_reply_to": (msg.get("In-Reply-To") or "").strip().lower(),
                    "references": (msg.get("References") or "").strip().lower(),
                    "date": (msg.get("Date") or "").strip(),
                }
            )

    return headers_list


def detect_replies(default_lookback_days: int = 30) -> Dict[str, object]:
    """
    Scan Gmail INBOX (read-only) for recruiter replies to pending sent emails
    and update replied=1 in email_sent_history.csv.
    """
    db.init_db()
    email_address = os.getenv("GMAIL_EMAIL", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not email_address or not app_password:
        raise ValueError("GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env")

    all_rows = db.read_rows(db.HISTORY_FILE)
    pending_rows = [
        row
        for row in all_rows
        if str(row.get("email_sent_status", "")).strip().lower() == "sent"
        and str(row.get("replied", "0")).strip() in ("", "0", "false", "False")
    ]

    if not pending_rows:
        print("[IMAP] No pending sent emails to check for replies.")
        return {
            "pending_rows": 0,
            "checked_messages": 0,
            "newly_replied": 0,
            "matched_emails": [],
        }

    # Build lookup indexes for fast matching
    sent_message_ids: Set[str] = {
        str(r.get("message_id", "")).strip().lower()
        for r in all_rows
        if str(r.get("message_id", "")).strip()
    }
    pending_by_msgid: Dict[str, List[Dict[str, str]]] = {}
    pending_by_email: Dict[str, List[Dict[str, str]]] = {}

    for row in pending_rows:
        mid = str(row.get("message_id", "")).strip().lower()
        rec_email = str(row.get("recruiter_email", "")).strip().lower()
        if mid:
            pending_by_msgid.setdefault(mid, []).append(row)
        if rec_email:
            pending_by_email.setdefault(rec_email, []).append(row)

    since_str = _parse_oldest_since_date(pending_rows, default_days=default_lookback_days)
    print(f"[IMAP] Checking INBOX (read-only) for replies SINCE {since_str}...")

    mail = connect_imap(email_address, app_password)
    try:
        status, _ = mail.select("INBOX", readonly=True)
        if status != "OK":
            raise RuntimeError("Failed to open Gmail INBOX in read-only mode.")

        status, search_data = mail.search(None, "SINCE", since_str)
        if status != "OK":
            raise RuntimeError("IMAP SEARCH failed.")

        msg_ids = search_data[0].split() if search_data and search_data[0] else []
        print(f"[IMAP] Found {len(msg_ids)} inbox message(s) since {since_str}.")

        headers_list = _fetch_headers_in_batches(mail, msg_ids)
    finally:
        try:
            mail.close()
        except Exception:
            pass
        mail.logout()

    matched_rows: List[Tuple[str, Dict[str, str]]] = []
    updated_keys: Set[Tuple[str, str, str]] = set()

    for hdr in headers_list:
        incoming_mid = hdr["message_id"]
        # Ignore our own outgoing messages that also appear in INBOX (e.g., self-tests)
        if incoming_mid and incoming_mid in sent_message_ids:
            continue

        # 1. Exact thread match via In-Reply-To / References
        ref_ids = _extract_message_ids(hdr["in_reply_to"]) | _extract_message_ids(hdr["references"])
        thread_hits: List[Dict[str, str]] = []
        for ref_id in ref_ids:
            if ref_id in pending_by_msgid:
                thread_hits.extend(pending_by_msgid[ref_id])

        if thread_hits:
            for row in thread_hits:
                key = (row.get("message_id", ""), row.get("recruiter_email", ""), row.get("candidate", ""))
                if key not in updated_keys:
                    updated_keys.add(key)
                    matched_rows.append(("thread", row))
            continue

        # 2. Fallback match by sender email (skip self-address to avoid matching unrelated self emails)
        sender = hdr["from"]
        if sender and sender != email_address.lower() and sender in pending_by_email:
            for row in pending_by_email[sender]:
                key = (row.get("message_id", ""), row.get("recruiter_email", ""), row.get("candidate", ""))
                if key not in updated_keys:
                    updated_keys.add(key)
                    matched_rows.append(("sender", row))

    matched_emails: List[str] = []
    for match_type, row in matched_rows:
        mid = str(row.get("message_id", "")).strip()
        rec_email = str(row.get("recruiter_email", "")).strip()
        candidate = str(row.get("candidate", "")).strip()

        if mid:
            db.update_rows(db.HISTORY_FILE, match={"message_id": mid}, updates={"replied": 1})
        else:
            db.update_rows(
                db.HISTORY_FILE,
                match={"recruiter_email": rec_email, "candidate": candidate},
                updates={"replied": 1},
            )
        matched_emails.append(rec_email)
        print(f"[REPLIED:{match_type}] Marked replied=1 for {rec_email} ({candidate})")

    print(f"[IMAP] Done: {len(matched_emails)} new reply/replies detected.")
    return {
        "pending_rows": len(pending_rows),
        "checked_messages": len(headers_list),
        "newly_replied": len(matched_emails),
        "matched_emails": matched_emails,
    }