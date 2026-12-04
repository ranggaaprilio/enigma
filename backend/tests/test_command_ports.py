"""The two pure helpers that outlived static run detection (Plan 10 A8)."""

import pytest

from app.services.command_ports import framework_signature, infer_port


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("vite --host", 5173),
        ("next dev", 3000),
        ("uvicorn app.main:app", 8000),
        ("uvicorn app.main:app --port 9001", 9001),
        ("pnpm dev -p 4000", 4000),
        ("echo hello", None),
        ("serve --port 99999", None),
    ],
)
def test_infer_port(command, expected):
    assert infer_port(command) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("vite --host 0.0.0.0", "vite"),
        ("UVICORN app.main:app", "uvicorn"),
        ("python manage.py runserver", "manage.py runserver"),
        ("postgres -D data", None),
    ],
)
def test_framework_signature(command, expected):
    assert framework_signature(command) == expected
