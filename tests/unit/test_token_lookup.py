"""Token lookup order (#74): CANVAS_API_TOKEN, then the central canvas_token
file, then the deprecated canvas_token_path in config.toml, with a warning.

The central folder is tmp, through CANVAS_QUARTO_SYNC_DIR (see conftest.py).
"""

import logging
import os
import stat

import pytest

from handlers import config, token_store
from handlers.config import get_api_credentials


@pytest.fixture(autouse=True)
def no_env_token(monkeypatch):
    monkeypatch.delenv("CANVAS_API_TOKEN", raising=False)
    monkeypatch.delenv("CANVAS_API_URL", raising=False)


@pytest.fixture
def course(tmp_path):
    root = tmp_path / "course"
    root.mkdir()
    (root / "path-token").write_text("path-token\n")
    (root / "config.toml").write_text(
        'canvas_api_url = "https://canvas.test"\ncanvas_token_path = "path-token"\n')
    return str(root)


def _token_warnings(caplog):
    return [r for r in caplog.records if "canvas_token_path" in r.getMessage()]


def test_central_dir_follows_env(isolated_central_dir):
    assert token_store.central_dir() == str(isolated_central_dir)
    assert token_store.token_path() == os.path.join(str(isolated_central_dir), "canvas_token")


def test_install_dir_linux_default(monkeypatch, tmp_path):
    if os.name == "nt" or os.sys.platform == "darwin":
        pytest.skip("Linux layout")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv("CANVAS_QUARTO_SYNC_DIR")
    assert token_store.central_dir() == os.path.join(str(tmp_path), "canvasquartosync")


def test_env_beats_central_file(course, monkeypatch):
    token_store.write_central_token("file-token")
    monkeypatch.setenv("CANVAS_API_TOKEN", "env-token")
    assert get_api_credentials(course)[1] == "env-token"


def test_central_file_beats_token_path(course, caplog):
    token_store.write_central_token("file-token")
    with caplog.at_level(logging.WARNING):
        assert get_api_credentials(course)[1] == "file-token"
    assert _token_warnings(caplog) == []


def test_token_path_read_with_warning(course, caplog):
    with caplog.at_level(logging.WARNING):
        assert get_api_credentials(course)[1] == "path-token"
    assert len(_token_warnings(caplog)) == 1
    assert "deprecated" in _token_warnings(caplog)[0].getMessage()


def test_token_path_warns_once_per_course(course, caplog):
    with caplog.at_level(logging.WARNING):
        get_api_credentials(course)
        config._config_cache.clear()
        get_api_credentials(course)
    assert len(_token_warnings(caplog)) == 1


def test_no_token_anywhere(tmp_path):
    (tmp_path / "config.toml").write_text('canvas_api_url = "https://canvas.test"\n')
    assert get_api_credentials(str(tmp_path)) == ("https://canvas.test", "")


def test_unresolvable_token_path_gives_no_token_and_no_warning(tmp_path, caplog):
    (tmp_path / "config.toml").write_text('canvas_token_path = "C:/Users/someone/privateCanvasToken"\n')
    with caplog.at_level(logging.WARNING):
        assert get_api_credentials(str(tmp_path))[1] == ""
    assert _token_warnings(caplog) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_write_is_owner_only(isolated_central_dir):
    path = token_store.write_central_token("  secret-token\n")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert token_store.read_central_token() == "secret-token"


def test_write_tightens_an_existing_file(isolated_central_dir):
    if os.name == "nt":
        pytest.skip("POSIX file modes")
    p = isolated_central_dir / "canvas_token"
    p.write_text("old")
    os.chmod(p, 0o644)
    token_store.write_central_token("new")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


def test_empty_token_refused():
    with pytest.raises(ValueError):
        token_store.write_central_token("   ")


def test_mask_hides_the_middle():
    assert token_store.mask("1234~abcdefghijklmnopqrstuvwxyz") == "1234…wxyz"
    assert token_store.mask("short") == "*****"


def test_api_base_strips_api_v1():
    assert token_store.api_base("https://x.instructure.com/api/v1/") == "https://x.instructure.com"


def test_remove_token_path_key_keeps_the_rest(course):
    assert token_store.remove_token_path_key(course)
    text = open(os.path.join(course, "config.toml")).read()
    assert "canvas_token_path" not in text
    assert 'canvas_api_url = "https://canvas.test"' in text
    assert not token_store.remove_token_path_key(course)


def test_missing_credentials_message_names_central_file_and_command():
    msg = config.missing_credentials_message()
    assert token_store.token_path() in msg
    assert "Set Canvas Token" in msg
    assert "cqs token set" in msg


# ---------------------------------------------------------------------------
# Asking for the token when there is none
# ---------------------------------------------------------------------------

@pytest.fixture
def dead_course(tmp_path):
    """A course synced on another computer: its token file is not here."""
    root = tmp_path / "dead"
    root.mkdir()
    (root / "config.toml").write_text(
        'canvas_api_url = "https://canvas.test"\ncanvas_token_path = "c:/top_secret/token.txt"\n')
    return str(root)


class _Tty:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


def test_message_names_the_missing_token_file(dead_course):
    msg = config.missing_credentials_message(dead_course)
    assert "c:/top_secret/token.txt" in msg and "not on this computer" in msg


def test_terminal_prompts_checks_and_saves(dead_course, monkeypatch):
    import getpass
    monkeypatch.setattr("sys.stdin", _Tty(True))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "typed-token")
    monkeypatch.setattr(token_store, "canvas_user", lambda url, tok: {"name": "Ada"})
    assert config.ensure_api_credentials(dead_course) == ("https://canvas.test", "typed-token")
    assert token_store.read_central_token() == "typed-token"
    config._config_cache.clear()
    assert get_api_credentials(dead_course)[1] == "typed-token"


def test_rejected_token_is_not_saved(dead_course, monkeypatch):
    import getpass
    monkeypatch.setattr("sys.stdin", _Tty(True))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "bad")

    def refuse(url, tok):
        raise ValueError("Canvas rejected the token (401).")
    monkeypatch.setattr(token_store, "canvas_user", refuse)
    assert config.ensure_api_credentials(dead_course)[1] == ""
    assert token_store.read_central_token() is None


def test_no_terminal_no_prompt(dead_course, monkeypatch):
    import getpass
    monkeypatch.setattr("sys.stdin", _Tty(False))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": pytest.fail("prompted"))
    assert config.ensure_api_credentials(dead_course)[1] == ""


def test_module_structure_banner_names_the_missing_file(dead_course, capsys):
    import json
    import sync_to_canvas
    sync_to_canvas._print_module_structure(dead_course, "https://canvas.test", "", 1, False)
    problems = json.loads(capsys.readouterr().out)["problems"]
    cred = [p for p in problems if p["code"] == "no_credentials"]
    assert cred and "c:/top_secret/token.txt" in cred[0]["message"]
