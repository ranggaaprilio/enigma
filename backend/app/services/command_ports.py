"""What a command line says about the port and framework it runs.

The two pure helpers that outlived static run detection (Plan 10 A8): the service manager, the
workspace env and the setup proof fall back to ``infer_port`` when a command declares no port,
and the preview composition classifies a service from ``framework_signature``. One table, so
they never disagree.
"""

from __future__ import annotations

import re

# Default ports for frameworks that do not state one on the command line.
_PORT_BY_SIGNATURE = (
    ("vite", 5173),
    ("next", 3000),
    ("react-scripts", 3000),
    ("nuxt", 3000),
    ("remix", 3000),
    ("ng serve", 4200),
    ("uvicorn", 8000),
    ("fastapi", 8000),
    ("manage.py runserver", 8000),
    ("gunicorn", 8000),
    ("flask", 5000),
    ("artisan serve", 8000),
    ("spring-boot", 8080),
    ("bootrun", 8080),
    ("rails", 3000),
)

_EXPLICIT_PORT = re.compile(r"(?:--port[= ]|-p[= ]|:)(\d{2,5})\b")


def infer_port(command: str) -> int | None:
    """An explicit ``--port``/``-p`` wins; otherwise fall back to the framework's default."""
    explicit = _EXPLICIT_PORT.search(command)
    if explicit:
        port = int(explicit.group(1))
        if 1 <= port <= 65535:
            return port
    lowered = command.lower()
    for signature, port in _PORT_BY_SIGNATURE:
        if signature in lowered:
            return port
    return None


def framework_signature(command: str) -> str | None:
    """The matched key from `_PORT_BY_SIGNATURE` (e.g. ``"vite"``, ``"uvicorn"``), or `None`.
    The preview composition classifies a service as web/api from this single source of
    truth, rather than a second hardcoded port/name table."""
    lowered = command.lower()
    for signature, _port in _PORT_BY_SIGNATURE:
        if signature in lowered:
            return signature
    return None
