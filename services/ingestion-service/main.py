# Compatibility shim – expose the FastAPI app at the top‑level path for legacy imports
from app.main import app  # noqa: F401

