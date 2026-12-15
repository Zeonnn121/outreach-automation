import os
from pathlib import Path
from typing import Dict, List, Tuple

DEFAULT_EXCLUSION_KEYWORDS = [
    "hotlist",
    "fulltime",
    "full-time",
    "available consultants",
    "bench",
    "w2 only",
    "no c2c",
]

TEAM_LEAD_EMAIL = os.getenv("TEAM_LEAD_EMAIL", "")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")

CANDIDATE_ROLES: Dict[str, Dict[str, object]] = {
    "zeon": {
        "primary_role": "Java Developer",
        "search_roles": [
            "Java Developer",
            "Java Backend Developer",
            "Spring Boot Developer",
        ],
        "exclusion_keywords": DEFAULT_EXCLUSION_KEYWORDS,
    }
}

CLIENTS: Dict[str, Dict[str, object]] = {
    "zeon": {
        "name": "Zeon D'Souza",
        "email": "your_test_email@gmail.com",  # Replace with your real test inbox
        "phone": "555-010-0000",
        "linkedin": "https://www.linkedin.com/in/your-profile",
        "location": "Dallas, TX",
        "relocation": "Yes",
        "work_auth": "H1B",
        "availability": "Immediate",
        "experience": "5+ Years",
        "resume_candidates": [
            "clients/resume.pdf",
        ],
    }
}


def validate_client_resumes(client_key: str) -> Tuple[List[Path], List[Path]]:
    """Return (existing_paths, missing_paths) for a candidate's configured resumes."""
    client = CLIENTS.get(client_key)
    if not client:
        raise KeyError(f"Unknown client key: {client_key}")

    existing: List[Path] = []
    missing: List[Path] = []
    for raw_path in client.get("resume_candidates", []):
        p = Path(str(raw_path))
        if p.is_file():
            existing.append(p)
        else:
            missing.append(p)
    return existing, missing