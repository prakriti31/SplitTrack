"""Shared pytest config: seed env vars for the shared libs before they import."""
import os
import sys
from pathlib import Path

# Ensure the services can import shared.* when pytest runs from project root.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JWT_SECRET", "test-secret-32-bytes-min-1234567890")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")
os.environ.setdefault("MONGO_DB", "tracksplitai_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
os.environ.setdefault("GEMINI_API_KEY", "")  # never call real Gemini in tests
