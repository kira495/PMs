"""Shared config + logging for The Probability Layer."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
MATCHED_DIR = DATA_DIR / "matched"
PROCESSED_DIR = DATA_DIR / "processed"
for _d in (RAW_DIR, MATCHED_DIR, PROCESSED_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# API keys (optional for public-data venues)
KALSHI_API_KEY = os.getenv("KALSHI_API_KEY")
POLYGON_RPC = os.getenv("POLYGON_RPC", "https://polygon-rpc.com")
VOYAGE_API_KEY = os.getenv("VOYAGE_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://localhost/problayer")


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(h)
        logger.setLevel(logging.INFO)
    return logger