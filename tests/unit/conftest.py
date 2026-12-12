"""Unit-test fixtures."""

import pytest


@pytest.fixture(autouse=True)
def isolated_central_dir(tmp_path_factory, monkeypatch):
    """Point the CQS central folder at an empty tmp dir (#74).

    Without this, a canvas_token saved on the developer's machine would answer
    every token lookup, and a test could even overwrite it.
    """
    from handlers import config
    d = tmp_path_factory.mktemp("cqs_central")
    monkeypatch.setenv("CANVAS_QUARTO_SYNC_DIR", str(d))
    config._warned_token_roots.clear()
    yield d
    config._warned_token_roots.clear()
