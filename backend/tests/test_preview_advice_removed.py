"""Plan 10 A6: the preview advisory layer is gone. The proxy records no CORS findings, the
composed descriptor carries no advice, and the diagnostics settings are reported as removed."""

import inspect

from app.core.config import Settings, removed_setting_names
from app.preview_proxy import create_preview_proxy_app

DIAGNOSTIC_SETTINGS = [
    "SERVICE_DIAGNOSTIC_THROTTLE_SECONDS",
    "SERVICE_DIAGNOSTIC_RETENTION_DAYS",
    "SERVICE_DIAGNOSTIC_QUEUE_MAXSIZE",
]


def test_the_proxy_has_no_diagnostics_writer() -> None:
    assert "diagnostics" not in inspect.signature(create_preview_proxy_app).parameters


def test_stale_diagnostic_settings_are_reported_not_fatal() -> None:
    environ = {name: "1" for name in DIAGNOSTIC_SETTINGS} | {"PATH": "/bin"}
    assert removed_setting_names(environ, env_file=None) == DIAGNOSTIC_SETTINGS
    fields = type(Settings()).model_fields
    assert not any(name.startswith("service_diagnostic_") for name in fields)
