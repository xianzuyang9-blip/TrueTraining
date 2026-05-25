# Compatibility shim – expose the FastAPI app for legacy imports
from services.workspace_service.main import app  # noqa: F401
