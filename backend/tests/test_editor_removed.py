"""Plan 10 A4: the embedded editor (code-server) is gone. Its settings are reported as
removed rather than silently ignored, and no editor route is mounted."""

from app.api.router import api_router
from app.core.config import Settings, removed_setting_names

EDITOR_SETTINGS = [
    "EDITOR_CODE_SERVER_BINARY",
    "EDITOR_PORT",
    "EDITOR_PRIME_TTL_SECONDS",
    "EDITOR_INSTALL_TIMEOUT_SECONDS",
    "EDITOR_AUTO_INSTALL",
]


def test_stale_editor_settings_are_reported_not_fatal() -> None:
    environ = {name: "1" for name in EDITOR_SETTINGS} | {"PATH": "/bin"}
    assert removed_setting_names(environ, env_file=None) == EDITOR_SETTINGS
    settings = Settings(editor_auto_install=False, editor_port=13337)
    assert not any(name.startswith("editor_") for name in type(settings).model_fields)


def test_no_editor_route_is_mounted() -> None:
    paths = [getattr(route, "path", "") for route in api_router.routes]
    assert not [path for path in paths if "/editor" in path]
