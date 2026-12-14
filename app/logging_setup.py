"""Rotating log file under data/logs."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def close_logging() -> None:
    """Close log files so a test can delete its data folder on Windows."""
    logger = logging.getLogger("aicc")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def setup_logging(data_dir: Path) -> None:
    folder = data_dir / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("aicc")
    target = (folder / "aicc.log").resolve()
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename).resolve() == target:
            return
    handler = RotatingFileHandler(
        folder / "aicc.log",
        maxBytes=1_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
