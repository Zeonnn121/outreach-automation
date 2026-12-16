# C2C Recruitment & Outreach Automation

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Gemini](https://img.shields.io/badge/AI-Google%20Gemini-4285F4?logo=google&logoColor=white)
![Email](https://img.shields.io/badge/Email-Gmail%20SMTP%20%2F%20IMAP-EA4335?logo=gmail&logoColor=white)
![PDF](https://img.shields.io/badge/PDF-LibreOffice%20Headless-18A303?logo=libreoffice&logoColor=white)

A modular, CLI-driven Python automation pipeline for US Corp-to-Corp (C2C) IT recruitment outreach. It sources recruiter hiring posts via **no-login Google X-Ray search** (eliminating LinkedIn account-ban risk), tailors candidate resumes per job description using **Google Gemini** while preserving original formatting, dispatches throttled Gmail outreach with deduplication, tracks replies over read-only **IMAP**, sends threaded **7-day follow-ups**, and exports an offline dark-themed **HTML analytics dashboard**.

---

## Table of Contents

- [Key Features](#key-features)
- [Pipeline Workflow](#pipeline-workflow)
- [Project Structure](#project-structure)
- [Module Breakdown](#module-breakdown)
- [Prerequisites](#prerequisites)
- [Installation & Setup](#installation--setup)
- [Configuration](#configuration)
- [Usage](#usage)
- [Built-In Safety Guardrails](#built-in-safety-guardrails)
- [Data Schema (CSV Storage)](#data-schema-csv-storage)
- [Troubleshooting](#troubleshooting)
- [Disclaimer](#disclaimer)

---

## Key Features

- **Zero-Ban Lead Sourcing (Google X-Ray Search):** Queries public `site:linkedin.com/posts` C2C hiring posts via [Serper.dev](https://serper.dev) (with an automatic zero-key DuckDuckGo fallback). No LinkedIn login or browser automation required.
- **Public Post Enrichment & Smart Filtering:** Fetches unauthenticated JSON-LD / Open Graph metadata and `mailto:` links when search snippets truncate emails. Filters out non-US jobs, bench-sales hotlists, and tech-stack mismatches before saving.
- **Style-Preserving AI Resume Tailoring:** Converts base PDF resumes to DOCX (`pdf2docx`), extracts Summary, Experience, and Skills sections (across paragraphs and tables), tailors wording to each recruiter's JD via Gemini (`gemini-flash-lite-latest`) with JSON schema validation, overwrites text run-by-run to preserve styling, and exports back to PDF via headless LibreOffice under a file mutex.
- **Personalized, Throttled Gmail Outreach:** Extracts top JD keywords for tailored email hooks, enforces CC/BCC rules, attaches ASCII-safe timestamped PDFs, throttles sends (3-second delay), and blocks duplicate `(recruiter_email, candidate)` outreach.
- **Read-Only IMAP Reply Detection:** Scans Gmail `INBOX` in read-only mode (`SINCE` the oldest pending email), fetches headers in batches of 100, filters out bounce notifications (`mailer-daemon@`, `postmaster@`), and marks `replied=1` via `In-Reply-To`/`References` threading or sender matching.
- **Threaded 7-Day Follow-Ups:** Identifies unreplied outreach older than 7 days, generates a concise Gemini value-proposition line (with a deterministic fallback), re-attaches the resume, and sends properly threaded replies (`Re:`, `In-Reply-To`, `References`) that nest inside the original Gmail conversation.
- **Offline HTML Analytics Dashboard:** Computes delivery rate, reply rate, follow-up coverage, and per-candidate/per-role breakdowns, exporting a self-contained dark-themed `analytics_report.html` with zero external CDN dependencies.
- **Multi-Candidate Batch Mode:** Supports multiple candidate profiles and resumes in `client_config.py`, with a single-command batch workflow across all configured candidates.

---

## Pipeline Workflow

```mermaid
flowchart LR
    A[1. X-Ray Search<br/>Serper / DuckDuckGo] --> B[2. Enrich & Filter<br/>US / C2C / Domain]
    B --> C[(recruiters.csv)]
    C --> D[3. AI Resume Tailoring<br/>pdf2docx + Gemini + LibreOffice]
    D --> E[4. Gmail SMTP Outreach<br/>Deduplicated & Throttled]
    E --> F[(email_sent_history.csv)]
    F --> G[5. IMAP Reply Detector<br/>Read-Only INBOX Scan]
    G --> F
    F --> H[6. Threaded Follow-Ups<br/>7-Day Rule + In-Reply-To]
    H --> F
    F --> I[7. Analytics Dashboard<br/>analytics_report.html]
```

---

## Project Structure

```text
outreach_automation/
├── main.py                     # Interactive CLI menu, safety guards, batch mode
├── client_config.py            # Candidate profiles, target roles, resume validation
├── db.py                       # CSV database helpers & automatic header migration
├── xray_scraper.py             # Google X-Ray search, public post enrichment & filters
├── resume_customizer.py        # PDF->DOCX, Gemini tailoring, LibreOffice PDF export
├── lock_util.py                # Cross-process file mutex for PDF conversion safety
├── gmail_sender.py             # Gmail SMTP sender, JD hooks, CC/BCC, deduplication
├── imap_reply_detector.py      # Read-only Gmail IMAP reply scanner
├── followup_sender.py          # 7-day threaded follow-up engine
├── analytics.py                # KPI calculator & dark-themed HTML dashboard builder
├── logger_util.py              # Rotating file logger (logs/outreach.log)
├── clients/                    # Base candidate resume files (PDF / DOCX)
├── scratch/                    # Temporary tailored DOCX/PDF artifacts
├── logs/                       # Rotating application logs (auto-created)
├── recruiters.csv              # Scraped & filtered recruiter leads (auto-created)
├── email_sent_history.csv      # Outreach, reply & follow-up ledger (auto-created)
├── analytics_report.html       # Generated offline dashboard (auto-created)
├── requirements.txt            # Python dependencies
├── .env                        # API keys & runtime settings (not committed)
└── README.md
```

---

## Module Breakdown

| Module | Responsibility |
| :--- | :--- |
| `main.py` | Interactive CLI (Options 0–8), `TEST`/`LIVE` mode toggle, daily quota enforcement, typed `SEND` confirmation, and multi-candidate batch execution. |
| `client_config.py` | Central registry for candidate metadata (`CLIENTS`), role mappings (`CANDIDATE_ROLES`), CC/BCC addresses, and resume file validation. |
| `db.py` | Initializes and migrates `recruiters.csv` and `email_sent_history.csv`; provides atomic read, append, and filtered update helpers. |
| `xray_scraper.py` | Builds Google X-Ray queries (`site:linkedin.com/posts`), calls Serper.dev or DuckDuckGo, parses public post JSON-LD/meta tags, and applies US/C2C/bench/domain filters. |
| `resume_customizer.py` | Converts PDF to DOCX via `pdf2docx`, tailors sections with Gemini JSON output, performs style-preserving run overwrites, and exports PDF via LibreOffice headless (or Word COM fallback). |
| `lock_util.py` | File-based mutex preventing concurrent LibreOffice / Word COM collisions and cleaning up hung processes. |
| `gmail_sender.py` | Sends MIME emails over Gmail SMTP (port 587 STARTTLS with port 465 SSL fallback), extracts JD keyword hooks, enforces deduplication, and logs `Message-ID`s. |
| `imap_reply_detector.py` | Connects to `imap.gmail.com:993` in read-only mode, searches `SINCE` the oldest unreplied email, fetches headers in batches of 100, ignores bounces, and updates `replied=1`. |
| `followup_sender.py` | Filters eligible 7-day unreplied rows, generates a Gemini value-prop sentence, re-attaches the resume, and threads replies using `Re:`, `In-Reply-To`, and `References`. |
| `analytics.py` | Aggregates outreach, delivery, reply, and follow-up KPIs and writes `analytics_report.html`. |
| `logger_util.py` | Configures rotating logs (`logs/outreach.log`, 2 MB x 3 backups) and suppresses noisy third-party deprecation warnings. |

---

## Prerequisites

- **Python 3.10+**
- **LibreOffice** (recommended for fast, unattended headless PDF conversion without Microsoft Word popups or licensing requirements)
- **Gmail Account with 2-Step Verification** enabled and a 16-character **Google App Password**
- **Google Gemini API Key** (from [Google AI Studio](https://aistudio.google.com/))
- **Serper.dev API Key** *(optional, recommended)* — 2,500 free Google Search queries; falls back to DuckDuckGo (`ddgs`) if omitted

---

## Installation & Setup

### 1. Clone the repository

```powershell
git clone [https://github.com/](https://github.com/)<your-username>/outreach_automation.git
cd outreach_automation
```

### 2. Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install Python dependencies

```powershell
pip install -r requirements.txt
```

### 4. Install LibreOffice (for unattended PDF export)

**Windows (winget):**
```powershell
winget install --id TheDocumentFoundation.LibreOffice -e
```

**macOS (Homebrew):**
```bash
brew install --cask libreoffice
```

**Ubuntu / Debian:**
```bash
sudo apt-get update && sudo apt-get install -y libreoffice
```

---

## Configuration

### 1. Environment Variables (`.env`)

Create a `.env` file in the project root:

```env
# Required — Gmail SMTP & IMAP
GMAIL_EMAIL=your_email@gmail.com
GMAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx

# Required — AI Resume Tailoring & Follow-Up Value Props
GEMINI_API_KEY=your_gemini_api_key

# Recommended — Google X-Ray Search (falls back to DuckDuckGo if left blank)
SERPER_API_KEY=your_serper_api_key

# PDF Conversion Engine: "libreoffice" (recommended) or "auto" (Word COM -> LibreOffice fallback)
PDF_CONVERTER=libreoffice

# Safety — Maximum live emails per calendar day
DAILY_SEND_LIMIT=25
```

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `GMAIL_EMAIL` | Yes | — | Gmail address used for SMTP sending and IMAP reply scanning. |
| `GMAIL_APP_PASSWORD` | Yes | — | 16-character Gmail App Password (not your regular account password). |
| `GEMINI_API_KEY` | Yes | — | API key for `gemini-flash-lite-latest` resume tailoring and follow-up hooks. |
| `SERPER_API_KEY` | No | *(DDG fallback)* | Serper.dev API key for fresh Google X-Ray results with US geo and date filters. |
| `PDF_CONVERTER` | No | `auto` | Set to `libreoffice` to skip Word COM and convert headlessly via `soffice`. |
| `DAILY_SEND_LIMIT` | No | `25` | Hard cap on live emails sent per day across all candidates. |

### 2. Candidate Profiles (`client_config.py`)

Place each candidate's base resume inside `clients/` (e.g., `clients/resume.pdf`) and register them in `client_config.py` under `CLIENTS` and `CANDIDATE_ROLES`. You can verify all paths directly from the CLI using **Option 6**.

---

## Usage

Launch the interactive CLI:

```powershell
python main.py
```

### CLI Menu Reference

| Option | Action | Description |
| :---: | :--- | :--- |
| **1** | **Scrape Recruiter Posts (Google X-Ray)** | Pick a candidate (or enter a custom role), choose result count and time window (`d`/`w`/`m`), enrich public posts, filter, and append to `recruiters.csv`. |
| **2** | **Send Outreach Emails (Single Candidate)** | Tailor resume per JD (if enabled) and send/preview outreach for uncontacted recruiters, respecting daily quota and deduplication. |
| **3** | **Check Gmail Replies (IMAP Read-Only)** | Scan `INBOX` since the oldest pending sent email and mark matching rows `replied=1`. |
| **4** | **Send Threaded Follow-Ups (7-Day Rule)** | Send/preview threaded `Re:` follow-ups for unreplied emails older than the chosen day threshold (default: 7 days). |
| **5** | **View & Export Analytics Dashboard** | Print a terminal KPI summary and export `analytics_report.html` (with optional auto-open in browser). |
| **6** | **View Candidates & Validate Resumes** | List all configured candidates, roles, and verify their resume files exist on disk. |
| **7** | **Settings** | Switch between `TEST (Dry-Run)` and `LIVE` mode, adjust `DAILY_SEND_LIMIT`, and toggle AI resume tailoring (`ON`/`OFF`). |
| **8** | **Batch Mode (All Candidates)** | Optionally scrape for every configured candidate, then run outreach across all candidates until done or daily quota is reached. |
| **0** | **Exit** | Close the application. |

---

## Built-In Safety Guardrails

- **Safe-by-Default Boot:** Always starts in `TEST (Dry-Run)` mode. Zero emails are dispatched until you explicitly switch to `LIVE` in Option 7.
- **Typed Confirmation Gate:** Every `LIVE` outreach or follow-up batch requires typing `SEND` verbatim to proceed.
- **Cross-Run Deduplication:** Checks `email_sent_history.csv` before calling Gemini or SMTP so the same `(recruiter_email, candidate)` pair is never emailed twice.
- **Daily Send Cap:** Enforces `DAILY_SEND_LIMIT` against today's logged sends in `email_sent_history.csv`.
- **Rate Throttling:** Inserts a 3-second delay between outbound emails and polite pacing between public post fetches.
- **Read-Only IMAP:** Opens Gmail `INBOX` with `readonly=True` so unread emails in your inbox are never altered.

---

## Data Schema (CSV Storage)

Both CSV files are auto-created and schema-migrated by `db.py`:

### `recruiters.csv`
`recruiter_name`, `recruiter_email`, `role`, `post_url`, `job_description`, `email_sent_status`

### `email_sent_history.csv`
`recruiter_name`, `recruiter_email`, `role`, `post_url`, `candidate`, `email_sent_status`, `subject`, `message_id`, `followup_count`, `last_followup_at`, `replied`

---

## Troubleshooting

- **`PermissionError` on `scratch/*.docx` (Windows / OneDrive):** Close any open Microsoft Word windows or run `taskkill /f /im winword.exe`. The pipeline uses timestamped filenames and stages conversions in `%TEMP%` to avoid OneDrive sync locks.
- **`Open.SaveAs` or Word activation popups during PDF export:** Install LibreOffice and set `PDF_CONVERTER=libreoffice` in `.env`.
- **Gmail SMTP / IMAP AuthenticationError:** Ensure 2-Step Verification is active on your Google account and use a 16-character **App Password** in `GMAIL_APP_PASSWORD`, not your regular Gmail password.
- **DuckDuckGo rate limits or sparse results:** Add a free `SERPER_API_KEY` to `.env` for faster, cleaner Google X-Ray results with accurate date filtering.
- **Debugging errors:** Full stack traces are written automatically to `logs/outreach.log`.

---

## Disclaimer

This tool is intended for legitimate, targeted B2B/C2C recruitment outreach. Always comply with applicable email regulations (such as CAN-SPAM), Gmail sending limits, and recruiter opt-out requests. Never commit your `.env` file, API keys, or private candidate resumes to a public repository.