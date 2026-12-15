import csv
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

RECRUITERS_FILE = Path("recruiters.csv")
HISTORY_FILE = Path("email_sent_history.csv")

RECRUITERS_HEADERS = [
    "recruiter_name",
    "recruiter_email",
    "role",
    "post_url",
    "job_description",
    "email_sent_status",
    "timestamp",
]

HISTORY_HEADERS = [
    "recruiter_name",
    "recruiter_email",
    "role",
    "post_url",
    "candidate",
    "email_sent_status",
    "timestamp",
    "subject",
    "message_id",
    "followup_count",
    "last_followup_at",
    "replied",
]

SCHEMA_MAP = {
    RECRUITERS_FILE: RECRUITERS_HEADERS,
    HISTORY_FILE: HISTORY_HEADERS,
}


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ensure_csv(file_path: Path, headers: List[str]) -> None:
    """Create the CSV with headers if missing, or migrate missing headers."""
    if not file_path.exists() or file_path.stat().st_size == 0:
        with file_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
        return

    with file_path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        existing_headers = reader.fieldnames or []
        missing = [h for h in headers if h not in existing_headers]
        if not missing:
            return
        rows = list(reader)

    new_headers = existing_headers + missing
    with file_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=new_headers)
        writer.writeheader()
        for row in rows:
            for col in missing:
                row.setdefault(col, "")
            writer.writerow(row)


def init_db() -> None:
    """Initialize and migrate both CSV databases."""
    for path, headers in SCHEMA_MAP.items():
        ensure_csv(path, headers)


def read_rows(file_path: Path) -> List[Dict[str, str]]:
    """Return all rows from a CSV as a list of dicts."""
    ensure_csv(file_path, SCHEMA_MAP[file_path])
    with file_path.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_row(file_path: Path, row: Dict[str, object]) -> None:
    """Append a single row to the CSV, filling missing columns with defaults."""
    headers = SCHEMA_MAP[file_path]
    ensure_csv(file_path, headers)

    clean_row = {h: "" for h in headers}
    clean_row.update({k: "" if v is None else str(v) for k, v in row.items() if k in headers})

    if not clean_row.get("timestamp"):
        clean_row["timestamp"] = now_iso()

    if file_path == RECRUITERS_FILE and not clean_row.get("email_sent_status"):
        clean_row["email_sent_status"] = "pending"

    if file_path == HISTORY_FILE:
        if clean_row.get("followup_count") == "":
            clean_row["followup_count"] = "0"
        if clean_row.get("replied") == "":
            clean_row["replied"] = "0"

    with file_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writerow(clean_row)


def update_rows(
    file_path: Path,
    match: Dict[str, str],
    updates: Dict[str, object],
) -> int:
    """Update all rows matching `match` (case-insensitive on email) with `updates`."""
    headers = SCHEMA_MAP[file_path]
    rows = read_rows(file_path)
    updated_count = 0

    for row in rows:
        is_match = True
        for k, v in match.items():
            row_val = row.get(k, "")
            if "email" in k:
                if row_val.strip().lower() != str(v).strip().lower():
                    is_match = False
                    break
            elif row_val != str(v):
                is_match = False
                break

        if is_match:
            for uk, uv in updates.items():
                if uk in headers:
                    row[uk] = "" if uv is None else str(uv)
            updated_count += 1

    if updated_count > 0:
        with file_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)

    return updated_count