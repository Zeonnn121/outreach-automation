from datetime import datetime
import os
import time
from typing import Dict, List, Optional

from dotenv import load_dotenv
from logger_util import setup_logging

logger = setup_logging()
import analytics
import client_config
import db
import followup_sender
import gmail_sender
import imap_reply_detector
import xray_scraper

load_dotenv()

DEFAULT_DAILY_LIMIT = 25
SEND_THROTTLE_SECONDS = 3.0


class AppState:
    def __init__(self) -> None:
        self.live_mode: bool = False  # Always boot in safe TEST mode
        self.daily_limit: int = int(os.getenv("DAILY_SEND_LIMIT", DEFAULT_DAILY_LIMIT))
        self.use_customizer: bool = True

    @property
    def mode_label(self) -> str:
        return "LIVE" if self.live_mode else "TEST (Dry-Run)"


def _count_sent_today() -> int:
    """Count emails with status='sent' logged today in email_sent_history.csv."""
    today_prefix = datetime.now().strftime("%Y-%m-%d")
    count = 0
    for row in db.read_rows(db.HISTORY_FILE):
        if str(row.get("email_sent_status", "")).strip().lower() != "sent":
            continue
        for key in ("sent_at", "timestamp", "created_at", "date"):
            val = str(row.get(key, "")).strip()
            if val.startswith(today_prefix):
                count += 1
                break
    return count


def _remaining_quota(state: AppState) -> int:
    return max(0, state.daily_limit - _count_sent_today())


def _confirm_live_send(action_summary: str) -> bool:
    """Require the operator to literally type SEND before any live email batch."""
    print("\n" + "!" * 56)
    print(f"  LIVE SEND CONFIRMATION: {action_summary}")
    print("!" * 56)
    typed = input("Type SEND to confirm (anything else cancels): ").strip()
    if typed != "SEND":
        print("[CANCELLED] Live send aborted.")
        return False
    return True


def _pick_client() -> Optional[str]:
    """Prompt the user to pick a configured client key from client_config.CLIENTS."""
    keys = list(client_config.CLIENTS.keys())
    if not keys:
        print("[WARN] No clients configured in client_config.py.")
        return None

    print("\nAvailable Candidates:")
    for idx, key in enumerate(keys, 1):
        profile = client_config.CLIENTS[key]
        role = client_config.CANDIDATE_ROLES.get(key, {}).get("primary_role", "N/A")
        print(f"  {idx}. {key} — {profile.get('name', key)} ({role})")

    raw = input("Select candidate number (or press Enter to cancel): ").strip()
    if not raw:
        return None
    try:
        choice = int(raw)
        if 1 <= choice <= len(keys):
            return keys[choice - 1]
    except ValueError:
        pass
    print("[WARN] Invalid selection.")
    return None


def _get_candidate_roles(client_key: str) -> List[str]:
    role_cfg = client_config.CANDIDATE_ROLES.get(client_key, {})
    roles: List[str] = []
    primary = str(role_cfg.get("primary_role", "")).strip()
    if primary:
        roles.append(primary)
    for alt in role_cfg.get("secondary_roles", []):
        alt_str = str(alt).strip()
        if alt_str and alt_str not in roles:
            roles.append(alt_str)
    return roles or ["Software Developer"]


def _get_pending_recruiters_for_client(client_key: str) -> List[Dict[str, str]]:
    """Return recruiters in recruiters.csv not yet contacted by this candidate."""
    candidate_name = str(client_config.CLIENTS[client_key].get("name", client_key))
    pending: List[Dict[str, str]] = []
    for row in db.read_rows(db.RECRUITERS_FILE):
        email = str(row.get("recruiter_email", "")).strip()
        if not email:
            continue
        if gmail_sender.already_contacted(email, candidate_name):
            continue
        pending.append(row)
    return pending

def handle_scrape() -> None:
    """Option 1: Run Google X-Ray search for a candidate's role or a custom role."""
    print("\n--- Scrape Recruiter Posts (Google X-Ray) ---")
    client_key = _pick_client()
    default_role = _get_candidate_roles(client_key)[0] if client_key else "Java Developer"

    role_input = input(f"Target role (press Enter for '{default_role}'): ").strip()
    role = default_role if (not role_input or role_input.isdigit()) else role_input

    num_raw = input("Max results to fetch [15]: ").strip()
    try:
        num_results = max(1, int(num_raw)) if num_raw else 15
    except ValueError:
        num_results = 15

    window = input("Time window — d (24h), w (week), m (month) [w]: ").strip().lower() or "w"
    if window not in ("d", "w", "m"):
        window = "w"

    xray_scraper.scrape_and_save_role(
        role=role,
        num_results=num_results,
        days_window=window,
        fetch_full_text=True,
    )

def _send_outreach_batch(
    client_key: str,
    state: AppState,
    max_to_send: Optional[int] = None,
) -> Dict[str, int]:
    """Send (or dry-run) outreach emails for a single candidate respecting daily limits."""
    candidate_name = str(client_config.CLIENTS[client_key].get("name", client_key))
    existing_resumes, missing_resumes = client_config.validate_client_resumes(client_key)
    if not existing_resumes:
        print(f"[ERROR] No valid resume found for '{client_key}'. Missing: {missing_resumes}")
        return {"sent": 0, "duplicate": 0, "failed": 0, "dry_run": 0}

    pending = _get_pending_recruiters_for_client(client_key)
    if not pending:
        print(f"[INFO] No uncontacted recruiters left in recruiters.csv for {candidate_name}.")
        return {"sent": 0, "duplicate": 0, "failed": 0, "dry_run": 0}

    quota = _remaining_quota(state)
    if state.live_mode and quota <= 0:
        print(f"[LIMIT] Daily send limit reached ({state.daily_limit}/{state.daily_limit}).")
        return {"sent": 0, "duplicate": 0, "failed": 0, "dry_run": 0}

    cap = min(len(pending), max_to_send or len(pending))
    if state.live_mode:
        cap = min(cap, quota)
    batch = pending[:cap]

    print(
        f"\n[OUTREACH] Candidate: {candidate_name} | Pending: {len(pending)} | "
        f"Batch: {len(batch)} | Mode: {state.mode_label} | Tailor Resume: {state.use_customizer}"
    )

    if state.live_mode:
        if not _confirm_live_send(f"Send {len(batch)} live email(s) as {candidate_name}"):
            return {"sent": 0, "duplicate": 0, "failed": 0, "dry_run": 0}

    counts = {"sent": 0, "duplicate": 0, "failed": 0, "dry_run": 0}
    for idx, row in enumerate(batch, 1):
        rec_email = row.get("recruiter_email", "")
        rec_name = row.get("recruiter_name", "Hiring Team")
        role = row.get("role", "") or _get_candidate_roles(client_key)[0]

        if not state.live_mode:
            print(
                f"  [TEST {idx}/{len(batch)}] Would email {rec_name} <{rec_email}> "
                f"for '{role}' (candidate={candidate_name}, tailor={state.use_customizer})"
            )
            counts["dry_run"] += 1
            continue

        status = gmail_sender.send_outreach_for_recruiter(
            recruiter_row=row,
            client_key=client_key,
            use_customizer=state.use_customizer,
        )
        if status in counts:
            counts[status] += 1

        if idx < len(batch):
            time.sleep(SEND_THROTTLE_SECONDS)

    print(f"[OUTREACH DONE] {candidate_name}: {counts}")
    return counts


def handle_send_outreach(state: AppState) -> None:
    """Option 2: Send outreach emails for a selected candidate."""
    print("\n--- Send Outreach Emails ---")
    client_key = _pick_client()
    if not client_key:
        return

    quota = _remaining_quota(state)
    default_cap = min(5, quota) if state.live_mode and quota > 0 else 5
    raw_cap = input(f"Max emails this run [{default_cap}]: ").strip()
    try:
        max_to_send = max(1, int(raw_cap)) if raw_cap else default_cap
    except ValueError:
        max_to_send = default_cap

    _send_outreach_batch(client_key=client_key, state=state, max_to_send=max_to_send)


def handle_check_replies() -> None:
    """Option 3: Scan Gmail INBOX (read-only) for recruiter replies."""
    print("\n--- Check Gmail Replies (IMAP Read-Only) ---")
    imap_reply_detector.detect_replies()


def handle_followups(state: AppState) -> None:
    """Option 4: Send threaded 7-day follow-ups."""
    print("\n--- Send Threaded Follow-Ups ---")
    days_raw = input("Minimum days since initial email [7]: ").strip()
    try:
        min_days = max(0, int(days_raw)) if days_raw else 7
    except ValueError:
        min_days = 7

    eligible = followup_sender.get_eligible_followups(min_days=min_days)
    if not eligible:
        print(f"[FOLLOWUP] No eligible rows found (min_days={min_days}).")
        return

    quota = _remaining_quota(state)
    limit = min(len(eligible), quota) if state.live_mode else len(eligible)
    if state.live_mode and limit <= 0:
        print(f"[LIMIT] Daily send limit reached ({state.daily_limit}/{state.daily_limit}).")
        return

    print(f"[FOLLOWUP] {len(eligible)} eligible row(s) | Mode: {state.mode_label}")
    if state.live_mode:
        if not _confirm_live_send(f"Send {limit} live threaded follow-up(s)"):
            return

    summary = followup_sender.run_followups(
        min_days=min_days,
        limit=limit,
        dry_run=not state.live_mode,
    )
    print(f"[FOLLOWUP DONE] {summary}")


def handle_analytics() -> None:
    """Option 5: Generate and optionally open analytics_report.html."""
    open_raw = input("Open dashboard in browser? (Y/n): ").strip().lower()
    open_browser = open_raw in ("", "y", "yes")
    analytics.run_analytics(open_browser=open_browser)


def handle_view_clients() -> None:
    """Option 6: List configured candidates and validate their resume files."""
    print("\n--- Configured Candidates & Resume Validation ---")
    for key, profile in client_config.CLIENTS.items():
        existing, missing = client_config.validate_client_resumes(key)
        roles = ", ".join(_get_candidate_roles(key))
        status = "OK" if existing else "MISSING RESUME"
        print(f"  [{status}] {key} — {profile.get('name', key)} | Roles: {roles}")
        for p in existing:
            print(f"       Resume: {p}")
        for m in missing:
            print(f"       Missing: {m}")


def handle_settings(state: AppState) -> None:
    """Option 7: Toggle TEST/LIVE mode, daily limit, and resume tailoring."""
    print("\n--- Settings ---")
    print(f"  Current Mode          : {state.mode_label}")
    print(f"  Daily Send Limit      : {state.daily_limit} (sent today: {_count_sent_today()})")
    print(f"  AI Resume Tailoring   : {'ON' if state.use_customizer else 'OFF'}")

    mode_in = input("Switch mode? Enter 'test' or 'live' (Enter to keep): ").strip().lower()
    if mode_in == "live":
        state.live_mode = True
        print("[SETTINGS] Mode switched to LIVE (typed SEND confirmation still required).")
    elif mode_in == "test":
        state.live_mode = False
        print("[SETTINGS] Mode switched to TEST (Dry-Run).")

    limit_in = input(f"New daily send limit [{state.daily_limit}]: ").strip()
    if limit_in:
        try:
            state.daily_limit = max(1, int(limit_in))
            print(f"[SETTINGS] Daily send limit set to {state.daily_limit}.")
        except ValueError:
            print("[WARN] Invalid number; keeping existing limit.")

    tailor_in = input("AI Resume Tailoring? Enter 'on' or 'off' (Enter to keep): ").strip().lower()
    if tailor_in == "on":
        state.use_customizer = True
    elif tailor_in == "off":
        state.use_customizer = False


def handle_batch_all_candidates(state: AppState) -> None:
    """Option 8: Run Scrape + Outreach across ALL configured candidates."""
    keys = list(client_config.CLIENTS.keys())
    if not keys:
        print("[WARN] No clients configured.")
        return

    print(f"\n--- Batch Pipeline (All {len(keys)} Candidate(s)) | Mode: {state.mode_label} ---")
    do_scrape = input("Step 1 — Run X-Ray scrape for each candidate first? (y/N): ").strip().lower() in ("y", "yes")
    per_raw = input("Max outreach emails per candidate [5]: ").strip()
    try:
        per_candidate = max(1, int(per_raw)) if per_raw else 5
    except ValueError:
        per_candidate = 5

    if do_scrape:
        for key in keys:
            primary_role = _get_candidate_roles(key)[0]
            print(f"\n[BATCH SCRAPE] {key} -> '{primary_role}'")
            try:
                xray_scraper.scrape_and_save_role(
                    role=primary_role,
                    num_results=10,
                    days_window="w",
                    fetch_full_text=True,
                )
            except Exception as exc:
                logger.exception("Menu action '%s' failed", choice)
                print(f"[ERROR] Action failed: {exc} (details logged to logs/outreach.log)")
    for key in keys:
        if state.live_mode and _remaining_quota(state) <= 0:
            print("[BATCH] Daily send limit reached; stopping remaining candidates.")
            break
        _send_outreach_batch(client_key=key, state=state, max_to_send=per_candidate)


def print_menu(state: AppState) -> None:
    sent_today = _count_sent_today()
    print("\n" + "=" * 58)
    print("  C2C RECRUITMENT & OUTREACH AUTOMATION")
    print("=" * 58)
    print(
        f"  Mode: {state.mode_label:<16} | "
        f"Quota Today: {sent_today}/{state.daily_limit} | "
        f"AI Tailor: {'ON' if state.use_customizer else 'OFF'}"
    )
    print("-" * 58)
    print("  1. Scrape Recruiter Posts (Google X-Ray)")
    print("  2. Send Outreach Emails (Single Candidate)")
    print("  3. Check Gmail Replies (IMAP Read-Only)")
    print("  4. Send Threaded Follow-Ups (7-Day Rule)")
    print("  5. View & Export Analytics Dashboard")
    print("  6. View Candidates & Validate Resumes")
    print("  7. Settings (TEST/LIVE Mode, Daily Limit, AI Tailor)")
    print("  8. Batch Mode — Scrape & Outreach for ALL Candidates")
    print("  0. Exit")
    print("=" * 58)


def main() -> None:
    db.init_db()
    state = AppState()

    while True:
        print_menu(state)
        choice = input("Select an option: ").strip()

        try:
            if choice == "1":
                handle_scrape()
            elif choice == "2":
                handle_send_outreach(state)
            elif choice == "3":
                handle_check_replies()
            elif choice == "4":
                handle_followups(state)
            elif choice == "5":
                handle_analytics()
            elif choice == "6":
                handle_view_clients()
            elif choice == "7":
                handle_settings(state)
            elif choice == "8":
                handle_batch_all_candidates(state)
            elif choice == "0":
                print("Goodbye!")
                break
            else:
                print("[WARN] Unknown option. Choose 0-8.")
        except KeyboardInterrupt:
            print("\n[INTERRUPTED] Returning to menu.")
        except Exception as exc:
            print(f"[ERROR] Action failed: {exc}")


if __name__ == "__main__":
    main()