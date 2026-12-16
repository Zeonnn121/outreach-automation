import os
from typing import Dict, List, Optional
import requests
from dotenv import load_dotenv
import html
import json
import random
import re
import time

import db
import client_config

load_dotenv()

SERPER_URL = "https://google.serper.dev/search"

DEFAULT_EXCLUSIONS = [
    "bench",
    "hotlist",
    "hot list",
    "bench sales",
    "available candidates",
    "c2c consultants available",
]
# --- Filter Configuration ---

NON_US_PATTERNS = [
    r"\bindia\b", r"\bbangalore\b", r"\bbengaluru\b", r"\bhyderabad\b",
    r"\bpune\b", r"\bchennai\b", r"\bmumbai\b", r"\bnoida\b", r"\bgurgaon\b",
    r"\bgurugram\b", r"\bdelhi\b", r"\blpa\b", r"\binr\b", r"\bctc\b",
    r"\bunited kingdom\b", r"\blondon\b", r"\bmanchester\b", r"\bgbp\b",
    r"\bcanada\b", r"\btoronto\b", r"\bvancouver\b", r"\bmontreal\b",
    r"\baustralia\b", r"\bsydney\b", r"\bmelbourne\b",
    r"\bdubai\b", r"\buae\b", r"\bsingapore\b", r"\bgermany\b", r"\beurope\b",
]

US_SIGNAL_PATTERNS = [
    r"\busa\b", r"\bu\.s\.a?\b", r"\bunited states\b", r"\bus\s+remote\b",
    r"\bremote\s*\(?\s*us\b", r"\bon[\-\s]?site\b", r"\bhybrid\b",
    r"\bc2c\b", r"\bcorp\s*to\s*corp\b", r"\bw2\b", r"\b1099\b",
    r"\busc\b", r"\bgc\b", r"\bgreen\s+card\b", r"\bh1b\b", r"\bopt\b",
    r"\best\b", r"\bcst\b", r"\bmst\b", r"\bpst\b",
    r"\b(texas|california|new york|new jersey|florida|virginia|illinois|georgia|ohio|washington|massachusetts|north carolina|pennsylvania|arizona|colorado|michigan|minnesota|maryland|utah)\b",
    r"\b(dallas|austin|houston|chicago|atlanta|seattle|boston|charlotte|phoenix|denver|irving|plano|san jose|san francisco|newark|jersey city|reston|mclean)\b",
    r",\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b",
]

BENCH_MARKETER_PATTERNS = [
    r"\bbench\s*sales\b",
    r"\bhot\s*list\b",
    r"\bbench\s*list\b",
    r"\bavailable\s+(for\s+)?c2c\b",
    r"\bconsultants?\s+available\b",
    r"\bcandidates?\s+available\b",
    r"\bmy\s+(bench|consultant|candidate)\b",
    r"\bwe\s+have\s+.*(consultant|candidate)s?\s+available\b",
    r"\bshare\s+your\s+(direct\s+client\s+)?requirements?\b",
    r"\bdaily\s+hotlist\b",
    r"\blooking\s+for\s+c2c\s+(roles?|projects?|positions?)\s+for\s+my\b",
]

# Maps common role keywords to required domain signals (prevents e.g. Java matching JavaScript)
ROLE_DOMAIN_KEYWORDS = {
    "java": [r"\bjava\b(?!\s*script)", r"\bspring\b", r"\bspring\s*boot\b", r"\bj2ee\b", r"\bhibernate\b", r"\bmaven\b"],
    "python": [r"\bpython\b", r"\bdjango\b", r"\bflask\b", r"\bfastapi\b"],
    "react": [r"\breact\b", r"\bnext\.?js\b", r"\bredux\b", r"\btypescript\b"],
    "angular": [r"\bangular\b", r"\btypescript\b", r"\brxjs\b"],
    "node": [r"\bnode\.?js\b", r"\bexpress\b", r"\bnestjs\b"],
    ".net": [r"\.net\b", r"\bc#\b", r"\basp\.net\b", r"\bdotnet\b"],
    "devops": [r"\bdevops\b", r"\bkubernetes\b", r"\bk8s\b", r"\bterraform\b", r"\bdocker\b", r"\bci/cd\b", r"\bjenkins\b"],
    "data engineer": [r"\bdata\s+engineer\b", r"\bspark\b", r"\bpyspark\b", r"\bsnowflake\b", r"\bdatabricks\b", r"\bairflow\b", r"\betl\b"],
    "salesforce": [r"\bsalesforce\b", r"\bapex\b", r"\blwc\b", r"\bsfdc\b"],
    "qa": [r"\bqa\b", r"\bselenium\b", r"\bplaywright\b", r"\bcypress\b", r"\bautomation\s+test"],
}

def build_xray_query(
    role: str,
    exclusions: Optional[List[str]] = None,
) -> str:
    """Build a Google X-Ray query targeting public LinkedIn C2C hiring posts."""
    excl = exclusions if exclusions is not None else DEFAULT_EXCLUSIONS
    excl_terms = " ".join(
        f'-"{term}"' if " " in term else f"-{term}"
        for term in excl
        if term.strip()
    )
    # Note: Google ignores bare "@", so match common hiring/contact signals instead
    return (
        f'site:linkedin.com/posts "{role}" '
        f'("C2C" OR "Corp to Corp") '
        f'("email" OR "resume" OR "share your profile") '
        f"{excl_terms}"
    ).strip()


def search_serper(
    query: str,
    num_results: int = 20,
    time_filter: str = "qdr:w",  # qdr:d = 24h, qdr:w = past week, qdr:m = past month
) -> List[Dict[str, str]]:
    """Query Google Search via Serper.dev API (no LinkedIn login required)."""
    api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not api_key:
        raise ValueError("SERPER_API_KEY is not set in .env")

    headers = {
        "X-API-KEY": api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "q": query,
        "gl": "us",
        "hl": "en",
        "num": num_results,
        "tbs": time_filter,
    }

    resp = requests.post(SERPER_URL, headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    results: List[Dict[str, str]] = []
    for item in data.get("organic", []):
        link = str(item.get("link", "")).strip()
        if "linkedin.com/posts/" not in link:
            continue
        results.append(
            {
                "title": str(item.get("title", "")).strip(),
                "post_url": link,
                "snippet": str(item.get("snippet", "")).strip(),
                "date": str(item.get("date", "")).strip(),
            }
        )
    return results


def search_duckduckgo(
    query: str,
    num_results: int = 20,
    timelimit: str = "w",  # "d" = day, "w" = week, "m" = month
) -> List[Dict[str, str]]:
    """Zero-key fallback using DuckDuckGo search (requires `pip install ddgs`)."""
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS
        except ImportError as exc:
            raise ImportError(
                "DuckDuckGo fallback requires `pip install ddgs` "
                "(or set SERPER_API_KEY in .env for Google Search)."
            ) from exc

    results: List[Dict[str, str]] = []
    with DDGS() as ddgs:
        for item in ddgs.text(query, region="us-en", timelimit=timelimit, max_results=num_results):
            link = str(item.get("href", "")).strip()
            if "linkedin.com/posts/" not in link:
                continue
            results.append(
                {
                    "title": str(item.get("title", "")).strip(),
                    "post_url": link,
                    "snippet": str(item.get("body", "")).strip(),
                    "date": "",
                }
            )
    return results


def search_linkedin_posts(
    role: str,
    num_results: int = 20,
    days_window: str = "w",  # "d" (24h), "w" (week), "m" (month)
) -> List[Dict[str, str]]:
    """Run an X-Ray search for a role, preferring Serper (Google) with DDG fallback."""
    query = build_xray_query(role)
    print(f"[XRAY] Query: {query}")

    if os.getenv("SERPER_API_KEY", "").strip():
        print("[XRAY] Using Serper.dev (Google Search)...")
        raw = search_serper(query, num_results=num_results, time_filter=f"qdr:{days_window}")
    else:
        print("[XRAY] SERPER_API_KEY not set — using DuckDuckGo fallback...")
        raw = search_duckduckgo(query, num_results=num_results, timelimit=days_window)

    for item in raw:
        item["role"] = role
    return raw
EMAIL_REGEX = re.compile(
    r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"
)

IGNORED_EMAIL_DOMAINS = {
    "linkedin.com",
    "example.com",
    "sentry.io",
    "w3.org",
    "schema.org",
}

IGNORED_EMAIL_PREFIXES = (
    "noreply",
    "no-reply",
    "donotreply",
    "support@",
    "privacy@",
    "abuse@",
)

PUBLIC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def extract_emails(text: str) -> List[str]:
    """Extract valid recruiter emails from text, skipping system/placeholder addresses."""
    if not text:
        return []

    found: List[str] = []
    seen = set()
    for match in EMAIL_REGEX.findall(text):
        email = match.strip().rstrip(".,;:)").lower()
        if email in seen:
            continue
        domain = email.split("@", 1)[-1]
        if domain in IGNORED_EMAIL_DOMAINS:
            continue
        if any(email.startswith(prefix) for prefix in IGNORED_EMAIL_PREFIXES):
            continue
        seen.add(email)
        found.append(email)
    return found


def extract_recruiter_name(title: str, post_url: str) -> str:
    """Parse recruiter name from search result title or fall back to the URL slug."""
    if title:
        # Common formats: "Jane Doe on LinkedIn: ..." or "Jane Doe - ... | LinkedIn"
        match = re.match(r"^(.+?)\s+(?:on LinkedIn|posted on LinkedIn)\b", title, re.IGNORECASE)
        if match:
            return match.group(1).strip(" -|:")

        if "|" in title:
            left = title.split("|", 1)[0].strip()
            if " - " in left:
                left = left.split(" - ", 1)[0].strip()
            if 2 <= len(left) <= 50:
                return left

    # Fallback: extract from /posts/<first-last-hash>_activity-...
    slug_match = re.search(r"linkedin\.com/posts/([^_/?#]+)", post_url)
    if slug_match:
        parts = slug_match.group(1).split("-")
        # Drop trailing random alphanumeric ID tokens if present
        name_parts = [p for p in parts if p.isalpha() and len(p) > 1][:3]
        if name_parts:
            return " ".join(p.capitalize() for p in name_parts)

    return "Hiring Team"


def _extract_meta_content(page_html: str, prop_or_name: str) -> str:
    """Extract content attribute from a meta tag matching property or name."""
    patterns = [
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop_or_name)}["\'][^>]+content=["\'](.*?)["\']',
        rf'<meta[^>]+content=["\'](.*?)["\'][^>]+(?:property|name)=["\']{re.escape(prop_or_name)}["\']',
    ]
    for pat in patterns:
        m = re.search(pat, page_html, re.IGNORECASE | re.DOTALL)
        if m:
            return html.unescape(m.group(1)).strip()
    return ""


def _extract_jsonld_text(page_html: str) -> str:
    """Extract full post body from LinkedIn's public JSON-LD script block if present."""
    blocks = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page_html,
        re.IGNORECASE | re.DOTALL,
    )
    for block in blocks:
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("articleBody", "text", "description"):
                val = item.get(key)
                if isinstance(val, str) and len(val.strip()) > 40:
                    return html.unescape(val).strip()
    return ""


def fetch_public_post_text(post_url: str, timeout: int = 15) -> str:
    """Fetch public LinkedIn post text without logging in (JSON-LD -> og:description)."""
    try:
        resp = requests.get(post_url, headers=PUBLIC_HEADERS, timeout=timeout)
        if resp.status_code != 200:
            return ""
        page_html = resp.text

        jsonld_text = _extract_jsonld_text(page_html)
        if jsonld_text:
            return jsonld_text

        og_desc = _extract_meta_content(page_html, "og:description")
        if og_desc:
            return og_desc

        return _extract_meta_content(page_html, "description")
    except requests.RequestException:
        return ""


def extract_recruiter_record(
    raw_post: Dict[str, str],
    fetch_full_text: bool = True,
) -> Optional[Dict[str, str]]:
    """
    Build a recruiter row from a raw X-Ray result.
    Fetches public post metadata when full JD text is wanted or snippet lacks an email.
    Returns None if no valid recruiter email is found.
    """
    post_url = raw_post.get("post_url", "").strip()
    title = raw_post.get("title", "").strip()
    snippet = raw_post.get("snippet", "").strip()
    role = raw_post.get("role", "").strip()

    combined_text = f"{title}\n{snippet}".strip()
    emails = extract_emails(combined_text)

    full_text = ""
    if post_url and (fetch_full_text or not emails):
        time.sleep(random.uniform(1.0, 2.2))  # Polite pacing
        full_text = fetch_public_post_text(post_url)
        if full_text:
            emails = extract_emails(full_text) or emails

    if not emails:
        return None

    job_description = full_text if len(full_text) > len(snippet) else snippet
    job_description = re.sub(r"\s+", " ", job_description).strip()

    return {
        "recruiter_name": extract_recruiter_name(title, post_url),
        "recruiter_email": emails[0],
        "role": role,
        "post_url": post_url,
        "job_description": job_description,
        "email_sent_status": "pending",
    }


def scrape_and_save_role(
    role: str,
    num_results: int = 15,
    days_window: str = "w",
    fetch_full_text: bool = True,
) -> List[Dict[str, str]]:
    """Search, filter, extract recruiter details, and append valid rows to recruiters.csv."""
    db.init_db()
    existing_rows = db.read_rows(db.RECRUITERS_FILE)
    seen_emails = {r.get("recruiter_email", "").strip().lower() for r in existing_rows}
    seen_urls = {r.get("post_url", "").strip() for r in existing_rows}

    raw_posts = search_linkedin_posts(role, num_results=num_results, days_window=days_window)

    saved: List[Dict[str, str]] = []
    for idx, post in enumerate(raw_posts, 1):
        post_url = post.get("post_url", "").strip()
        if post_url and post_url in seen_urls:
            continue

        record = extract_recruiter_record(post, fetch_full_text=fetch_full_text)
        if not record:
            continue

        email_key = record.get("recruiter_email", "").strip().lower()
        if not email_key or email_key in seen_emails:
            continue

        keep, reason = should_keep_post(record.get("job_description", ""), role)
        if not keep:
            print(f"[FILTERED:{reason}] Skipped {record['recruiter_email']}")
            continue

        db.append_row(db.RECRUITERS_FILE, record)
        seen_emails.add(email_key)
        if post_url:
            seen_urls.add(post_url)
        saved.append(record)
        print(
            f"[SAVED {len(saved)}/{idx}] {record['recruiter_name']} "
            f"<{record['recruiter_email']}>"
        )

    print(f"[XRAY] Done for '{role}': {len(saved)} recruiter rows saved to {db.RECRUITERS_FILE}.")
    return saved

def is_usa_job(text: str) -> bool:
    """Return True if the post looks like a US-based role and not an overseas posting."""
    if not text:
        return False

    has_non_us = any(re.search(pat, text, flags=re.IGNORECASE) for pat in NON_US_PATTERNS)
    has_us_signal = any(re.search(pat, text) for pat in US_SIGNAL_PATTERNS[:]) or any(
        re.search(pat, text, flags=re.IGNORECASE) for pat in US_SIGNAL_PATTERNS[:-1]
    )

    # Reject explicit non-US posts unless strong US location/visa markers are also present
    if has_non_us and not has_us_signal:
        return False
    return has_us_signal


def is_bench_marketer(text: str) -> bool:
    """Return True if the post is a bench-sales hotlist rather than a hiring requirement."""
    if not text:
        return False
    return any(re.search(pat, text, flags=re.IGNORECASE) for pat in BENCH_MARKETER_PATTERNS)


def matches_role_domain(text: str, role: str) -> bool:
    """Return True if the post text actually matches the target role's tech domain."""
    if not text or not role:
        return True

    role_lower = role.lower()
    for domain_key, patterns in ROLE_DOMAIN_KEYWORDS.items():
        if domain_key in role_lower:
            return any(re.search(pat, text, flags=re.IGNORECASE) for pat in patterns)

    # Generic fallback for roles not listed in ROLE_DOMAIN_KEYWORDS
    stop_words = {"senior", "sr", "junior", "jr", "lead", "developer", "engineer", "consultant", "specialist", "architect"}
    tokens = [t for t in re.findall(r"[a-zA-Z0-9+#.]+", role_lower) if len(t) >= 2 and t not in stop_words]
    if not tokens:
        return True
    return any(re.search(rf"\b{re.escape(tok)}\b", text, flags=re.IGNORECASE) for tok in tokens)


def should_keep_post(job_description: str, role: str) -> tuple[bool, str]:
    """Run all quality filters on a post. Returns (keep, reason)."""
    if is_bench_marketer(job_description):
        return False, "bench_marketer"
    if not is_usa_job(job_description):
        return False, "non_us"
    if not matches_role_domain(job_description, role):
        return False, "domain_mismatch"
    return True, "ok"