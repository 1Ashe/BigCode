"""Legacy path for terminal backend detection."""

from bigcode.coding.teams.models import BackendDetectionError  # noqa: F401
from bigcode.connections.process.backend_detect import detect_backend, detect_pane_backend  # noqa: F401
