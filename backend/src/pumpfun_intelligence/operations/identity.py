"""Stable-format ephemeral identities for independently scaled processes."""

import os
import socket
from uuid import uuid4


def service_instance_id(role: str) -> str:
    host = socket.gethostname()[:48]
    return f"{role}:{host}:{os.getpid()}:{uuid4().hex[:12]}"
