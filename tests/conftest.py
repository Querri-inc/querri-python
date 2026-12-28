"""Shared fixtures for querri SDK tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from querri._auth import TokenStore
from querri._config import ClientConfig
from querri.cli import library as library_cli


@pytest.fixture(autouse=True)
def _own_querri_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads or writes the developer's own ``~/.querri``.

    Both paths are fixed when their module is imported, so setting HOME does
    nothing, and a chat command would save its test chat into the real sign-in.
    """
    home = tmp_path / "querri_home"
    monkeypatch.setattr(TokenStore, "STORE_DIR", home)
    monkeypatch.setattr(TokenStore, "STORE_FILE", home / "tokens.json")
    monkeypatch.setattr(
        library_cli, "_LIBRARY_CONTEXT_FILE", home / "library_context.json"
    )


@pytest.fixture()
def config() -> ClientConfig:
    """A minimal valid ClientConfig for testing."""
    return ClientConfig(
        api_key="qk_test_key_123",
        org_id="org_test_456",
        base_url="https://test.querri.com/api/v1",
        timeout=10.0,
        max_retries=2,
    )
