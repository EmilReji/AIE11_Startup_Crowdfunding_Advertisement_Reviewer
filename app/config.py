import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
SELECTED = ROOT / "data/selected"
PROCESSED = ROOT / "data/processed"
MODEL = os.getenv("EMBED_MODEL", "text-embedding-3-small")
AGENT_MODEL = os.getenv("AGENT_MODEL", "gpt-5.4-mini")
TOKEN_LIMIT = 8191
BATCH_SIZE = 32
COLLECTION = os.getenv("QDRANT_COLLECTION", "regulation_crowdfunding")

QDRANT_URL = os.getenv("QDRANT_URL", "").strip()
QDRANT_PATH = os.getenv("QDRANT_PATH", "").strip()
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY") or None
DEFAULT_QDRANT_URL = "http://127.0.0.1:6333"


def _choice(name: str, default: str, alternative: str) -> str:
    value = os.getenv(name, default)
    if value not in (default, alternative):
        raise ValueError(f"{name} must be {default} or {alternative}")
    return value


RETRIEVAL_MODE = _choice("RETRIEVAL_MODE", "dense", "hybrid")
ROUTING_PROMPT_VERSION = _choice("ROUTING_PROMPT_VERSION", "baseline", "expanded")


def hosted() -> bool:
    return os.getenv("RENDER") == "true" or bool(os.getenv("RENDER_EXTERNAL_HOSTNAME"))


def trusted_hosts() -> list[str]:
    hosts = [
        os.getenv("RENDER_EXTERNAL_HOSTNAME", ""),
        *os.getenv("ALLOWED_HOSTS", "").split(","),
    ]
    hosts = [host.strip().lower() for host in hosts if host.strip()]
    if any(any(c in host for c in "*/:@?# ") for host in hosts):
        raise ValueError("Use exact hostnames without wildcards, schemes or ports")
    if hosted():
        if not hosts:
            raise ValueError("Missing Render hostname")
        return hosts
    return ["127.0.0.1", "localhost", "testserver", *hosts]
