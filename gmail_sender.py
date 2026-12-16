import mimetypes
import os
import re
import client_config
import db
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
import resume_customizer
from dotenv import load_dotenv

load_dotenv()

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT_STARTTLS = 587
SMTP_PORT_SSL = 465
SEND_DELAY_SECONDS = 3

JD_KEYWORDS: List[str] = [
    # Languages
    "Java", "Python", "JavaScript", "TypeScript", "C#", "C++", "Go", "Golang",
    "Scala", "Kotlin", "Ruby", "PHP", "SQL", "PL/SQL", "Bash",
    # Backend & Frameworks
    "Spring Boot", "Spring", "Spring Cloud", "Hibernate", "JPA", "Microservices",
    "Node.js", "Express", "Django", "Flask", "FastAPI", ".NET", "ASP.NET",
    "GraphQL", "REST API", "gRPC", "Maven", "Gradle",
    # Frontend
    "React", "Angular", "Vue", "Next.js", "HTML", "CSS", "Redux", "Tailwind",
    # Databases & Caching
    "PostgreSQL", "MySQL", "Oracle", "SQL Server", "MongoDB", "Cassandra",
    "DynamoDB", "Redis", "Elasticsearch", "Snowflake", "BigQuery",
    # Cloud & DevOps
    "AWS", "Azure", "GCP", "Docker", "Kubernetes", "Terraform", "Ansible",
    "Jenkins", "GitHub Actions", "GitLab CI", "CI/CD", "Linux", "Helm",
    # Messaging & Data / AI
    "Kafka", "RabbitMQ", "Spark", "PySpark", "Hadoop", "Airflow", "Databricks",
    "ETL", "Power BI", "Tableau", "TensorFlow", "PyTorch", "LangChain",
    "Machine Learning", "LLM", "RAG",
    # Testing & Methodologies
    "JUnit", "Mockito", "Selenium", "Cypress", "Playwright", "Agile", "Scrum",
]

_last_send_ts: float = 0.0


def extract_top_keywords(job_description: str, limit: int = 3) -> List[str]:
    """Return up to `limit` JD_KEYWORDS ranked by frequency (then first appearance)."""
    if not job_description:
        return []

    scored = []
    for kw in JD_KEYWORDS:
        # Use lookaround boundaries so symbols like C++, C#, .NET, Node.js match cleanly
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(kw)}(?![A-Za-z0-9_])", re.IGNORECASE)
        matches = list(pattern.finditer(job_description))
        if matches:
            scored.append((len(matches), -matches[0].start(), kw))

    # Deduplicate overlapping terms (e.g. skip "Spring" if "Spring Boot" already matched)
    scored.sort(reverse=True)
    selected: List[str] = []
    for _, _, kw in scored:
        if any(kw.lower() in existing.lower() for existing in selected):
            continue
        selected.append(kw)
        if len(selected) == limit:
            break
    return selected


def build_hook_sentence(keywords: List[str], role: str) -> str:
    """Build the contextual opening hook sentence from the top JD keywords."""
    if len(keywords) >= 3:
        tech_str = f"{keywords[0]}, {keywords[1]}, and {keywords[2]}"
    elif len(keywords) == 2:
        tech_str = f"{keywords[0]} and {keywords[1]}"
    elif len(keywords) == 1:
        tech_str = keywords[0]
    else:
        return (
            f"My hands-on background in {role} roles maps directly to the requirements "
            "you shared."
        )

    return (
        f"My hands-on experience with {tech_str} maps directly to what you are "
        "looking for."
    )


def build_subject(role: str, candidate: dict, keywords: List[str]) -> str:
    """Generate a personalized C2C outreach subject line."""
    name = candidate.get("name", "Candidate")
    exp = candidate.get("experience", "")
    tech_tag = f" ({', '.join(keywords[:2])})" if keywords else ""
    exp_tag = f" | {exp}" if exp else ""
    return f"C2C Application: {role}{tech_tag} - {name}{exp_tag}"


def compose_outreach_email(
    recruiter_name: str,
    role: str,
    job_description: str,
    candidate: dict,
) -> tuple[str, str, List[str]]:
    """Return (subject, body, top_keywords) personalized to the recruiter and JD."""
    first_name = (recruiter_name or "").strip().split()[0] if recruiter_name else ""
    greeting = f"Hi {first_name}," if first_name else "Hi Hiring Team,"

    top_keywords = extract_top_keywords(job_description, limit=3)
    hook = build_hook_sentence(top_keywords, role)
    subject = build_subject(role, candidate, top_keywords)

    body = (
        f"{greeting}\n\n"
        f"I came across your LinkedIn post for the {role} (C2C) position and wanted to "
        f"share my profile for your consideration. {hook}\n\n"
        "Candidate Summary:\n"
        f"- Name: {candidate.get('name', 'N/A')}\n"
        f"- Experience: {candidate.get('experience', 'N/A')}\n"
        f"- Current Location: {candidate.get('location', 'N/A')}\n"
        f"- Relocation: {candidate.get('relocation', 'N/A')}\n"
        f"- Work Authorization: {candidate.get('work_auth', 'N/A')}\n"
        f"- Availability: {candidate.get('availability', 'N/A')}\n"
        f"- Phone: {candidate.get('phone', 'N/A')}\n"
        f"- LinkedIn: {candidate.get('linkedin', 'N/A')}\n\n"
        "I have attached my updated resume for your review. Please let me know a good "
        "time to connect or if you need any additional details.\n\n"
        f"Best regards,\n{candidate.get('name', '')}"
    )

    return subject, body, top_keywords


def enforce_send_delay(delay_seconds: int = SEND_DELAY_SECONDS) -> None:
    """Sleep if needed so consecutive SMTP sends stay at least `delay_seconds` apart."""
    global _last_send_ts
    if _last_send_ts > 0:
        elapsed = time.monotonic() - _last_send_ts
        remaining = delay_seconds - elapsed
        if remaining > 0:
            time.sleep(remaining)
    _last_send_ts = time.monotonic()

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

    all_recipients = _clean_emails([to_email, *cc_list, *bcc_list])
    enforce_send_delay()

    with connect_smtp(sender_email, app_password) as server:
        server.sendmail(sender_email, all_recipients, msg.as_string())

    return message_id
def already_contacted(recruiter_email: str, candidate_name: str) -> bool:
    """Return True if this candidate has already successfully emailed this recruiter."""
    target_email = recruiter_email.strip().lower()
    target_candidate = candidate_name.strip().lower()

    for row in db.read_rows(db.HISTORY_FILE):
        if (
            row.get("recruiter_email", "").strip().lower() == target_email
            and row.get("candidate", "").strip().lower() == target_candidate
            and row.get("email_sent_status", "").strip().lower() == "sent"
        ):
            return True
    return False


def send_outreach_for_recruiter(
    recruiter_row: dict,
    client_key: str,
    attachment_path: Optional[Path] = None,
) -> str:
    """
    Send a personalized outreach email to a single recruiter row with de-duplication.
    Returns one of: 'sent', 'duplicate', 'failed'.
    """
    candidate = client_config.CLIENTS[client_key]
    candidate_name = str(candidate["name"])

    recruiter_email = str(recruiter_row.get("recruiter_email", "")).strip()
    recruiter_name = str(recruiter_row.get("recruiter_name", "")).strip()
    role = str(recruiter_row.get("role", "")).strip() or str(
        client_config.CANDIDATE_ROLES.get(client_key, {}).get("primary_role", "Developer")
    )
    post_url = str(recruiter_row.get("post_url", "")).strip()
    job_description = str(recruiter_row.get("job_description", "")).strip()

    if not recruiter_email:
        print("[WARN] Skipping row with empty recruiter_email.")
        return "failed"

    # De-duplication gate
    if already_contacted(recruiter_email, candidate_name):
        print(f"[SKIP] Duplicate blocked: {candidate_name} already emailed {recruiter_email}.")
        return "duplicate"

    # Resolve default resume if none explicitly passed (Task 11 will hook customize_resume here)
    if attachment_path is None:
        existing, _ = client_config.validate_client_resumes(client_key)
        if not existing:
            raise FileNotFoundError(f"No valid resume found for client '{client_key}'")
        attachment_path = existing[0]

    subject, body, _ = compose_outreach_email(
        recruiter_name=recruiter_name,
        role=role,
        job_description=job_description,
        candidate=candidate,
    )

    cc_emails = [str(candidate.get("email", "")), client_config.TEAM_LEAD_EMAIL]
    bcc_emails = [client_config.ADMIN_EMAIL]

    try:
        message_id = send_email(
            to_email=recruiter_email,
            subject=subject,
            body=body,
            candidate_name=candidate_name,
            attachment_path=attachment_path,
            cc_emails=cc_emails,
            bcc_emails=bcc_emails,
        )

        db.append_row(
            db.HISTORY_FILE,
            {
                "recruiter_name": recruiter_name,
                "recruiter_email": recruiter_email,
                "role": role,
                "post_url": post_url,
                "candidate": candidate_name,
                "email_sent_status": "sent",
                "subject": subject,
                "message_id": message_id,
                "followup_count": 0,
                "last_followup_at": "",
                "replied": 0,
            },
        )
        db.update_rows(
            db.RECRUITERS_FILE,
            match={"recruiter_email": recruiter_email},
            updates={"email_sent_status": "sent"},
        )
        print(f"[SENT] {recruiter_email} | Message-ID: {message_id}")
        return "sent"

    except Exception as exc:
        print(f"[FAIL] Could not send to {recruiter_email}: {exc}")
        db.append_row(
            db.HISTORY_FILE,
            {
                "recruiter_name": recruiter_name,
                "recruiter_email": recruiter_email,
                "role": role,
                "post_url": post_url,
                "candidate": candidate_name,
                "email_sent_status": "failed",
                "subject": subject,
                "message_id": "",
                "followup_count": 0,
                "last_followup_at": "",
                "replied": 0,
            },
        )
        db.update_rows(
            db.RECRUITERS_FILE,
            match={"recruiter_email": recruiter_email},
            updates={"email_sent_status": "failed"},
        )
        return "failed"


def customize_resume(
    client_key: str,
    resume_path: Path,
    job_description: str,
    role: str = "",
) -> Path:
    """
    Dispatcher that routes resume customization per client.
    Add client-specific customizer branches here when needed.
    """
    # Example for future client-specific customizers:
    # if client_key == "safi":
    #     return safi_customizer.customize(resume_path, job_description, role)
    return resume_customizer.customize_resume(
        resume_path=resume_path,
        job_description=job_description,
        role=role,
    )


def send_outreach_for_recruiter(
    recruiter_row: dict,
    client_key: str,
    attachment_path: Optional[Path] = None,
    use_customizer: bool = True,
) -> str:
    """
    Customize the candidate's resume for this JD, send the outreach email with
    de-duplication, and log the result. Returns: 'sent', 'duplicate', or 'failed'.
    """
    candidate = client_config.CLIENTS[client_key]
    candidate_name = str(candidate["name"])

    recruiter_email = str(recruiter_row.get("recruiter_email", "")).strip()
    recruiter_name = str(recruiter_row.get("recruiter_name", "")).strip()
    role = str(recruiter_row.get("role", "")).strip() or str(
        client_config.CANDIDATE_ROLES.get(client_key, {}).get("primary_role", "Developer")
    )
    post_url = str(recruiter_row.get("post_url", "")).strip()
    job_description = str(recruiter_row.get("job_description", "")).strip()

    if not recruiter_email:
        print("[WARN] Skipping row with empty recruiter_email.")
        return "failed"

    # De-duplication gate (checked BEFORE calling the LLM to save API quota)
    if already_contacted(recruiter_email, candidate_name):
        print(f"[SKIP] Duplicate blocked: {candidate_name} already emailed {recruiter_email}.")
        return "duplicate"

    # Resolve base resume and tailor it to this recruiter's JD
    if attachment_path is None:
        existing, _ = client_config.validate_client_resumes(client_key)
        if not existing:
            raise FileNotFoundError(f"No valid resume found for client '{client_key}'")
        base_resume = existing[0]

        if use_customizer and job_description:
            try:
                attachment_path = customize_resume(
                    client_key=client_key,
                    resume_path=base_resume,
                    job_description=job_description,
                    role=role,
                )
                print(f"[CUSTOMIZED] Tailored PDF ready: {attachment_path.name}")
            except Exception as exc:
                print(f"[WARN] Resume customization failed ({exc}). Falling back to base resume.")
                attachment_path = base_resume
        else:
            attachment_path = base_resume

    subject, body, _ = compose_outreach_email(
        recruiter_name=recruiter_name,
        role=role,
        job_description=job_description,
        candidate=candidate,
    )

    cc_emails = [str(candidate.get("email", "")), client_config.TEAM_LEAD_EMAIL]
    bcc_emails = [client_config.ADMIN_EMAIL]

    try:
        message_id = send_email(
            to_email=recruiter_email,
            subject=subject,
            body=body,
            candidate_name=candidate_name,
            attachment_path=attachment_path,
            cc_emails=cc_emails,
            bcc_emails=bcc_emails,
        )

        db.append_row(
            db.HISTORY_FILE,
            {
                "recruiter_name": recruiter_name,
                "recruiter_email": recruiter_email,
                "role": role,
                "post_url": post_url,
                "candidate": candidate_name,
                "email_sent_status": "sent",
                "subject": subject,
                "message_id": message_id,
                "followup_count": 0,
                "last_followup_at": "",
                "replied": 0,
            },
        )
        db.update_rows(
            db.RECRUITERS_FILE,
            match={"recruiter_email": recruiter_email},
            updates={"email_sent_status": "sent"},
        )
        print(f"[SENT] {recruiter_email} | Message-ID: {message_id}")
        return "sent"

    except Exception as exc:
        print(f"[FAIL] Could not send to {recruiter_email}: {exc}")
        db.append_row(
            db.HISTORY_FILE,
            {
                "recruiter_name": recruiter_name,
                "recruiter_email": recruiter_email,
                "role": role,
                "post_url": post_url,
                "candidate": candidate_name,
                "email_sent_status": "failed",
                "subject": subject,
                "message_id": "",
                "followup_count": 0,
                "last_followup_at": "",
                "replied": 0,
            },
        )
        db.update_rows(
            db.RECRUITERS_FILE,
            match={"recruiter_email": recruiter_email},
            updates={"email_sent_status": "failed"},
        )
        return "failed"