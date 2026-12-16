import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import warnings

LOG_DIR = Path("logs")
LOG_FILE = LOG_DIR / "outreach.log"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure rotating file logging and silence noisy third-party deprecation warnings."""
    warnings.filterwarnings("ignore", category=FutureWarning, module="fitz")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("outreach_automation")
    if logger.handlers:
        return logger

    logger.setLevel(level)

    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    )
    logger.addHandler(file_handler)
    return logger