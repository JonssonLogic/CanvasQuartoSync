"""The Canvas API token: one per user, in the CQS central folder (#74).

A token belongs to a person and a machine, so it lives beside the tool's venv,
never in a course folder:

    Linux    $XDG_DATA_HOME/canvasquartosync/canvas_token
             (default ~/.local/share/canvasquartosync/canvas_token)
    macOS    ~/Library/Application Support/CanvasQuartoSync/canvas_token
    Windows  %LOCALAPPDATA%\\CanvasQuartoSync\\canvas_token

CANVAS_QUARTO_SYNC_DIR moves the folder (a dev clone, or a test). Keep
central_dir() in step with centralDir() in extension/src/python/venvResolver.ts.

Lookup order, the same in handlers.config.load_config and the extension's
configLoader.ts:

    1. CANVAS_API_TOKEN
    2. the central canvas_token file
    3. canvas_token_path in config.toml (deprecated, warns)
"""

import os
import sys

TOKEN_FILENAME = "canvas_token"


def install_dir():
    """Where install.ps1 / install.sh put the tool. Keep in step with venvResolver.ts."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "CanvasQuartoSync")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "CanvasQuartoSync")
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(data, "canvasquartosync")


def central_dir():
    """The per-user CQS folder: CANVAS_QUARTO_SYNC_DIR if set, else the install folder."""
    return os.environ.get("CANVAS_QUARTO_SYNC_DIR") or install_dir()


def token_path():
    return os.path.join(central_dir(), TOKEN_FILENAME)


def read_central_token():
    """The token in the central file, or None when there is none."""
    try:
        with open(token_path(), "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except (FileNotFoundError, NotADirectoryError):
        return None


def write_central_token(token):
    """Save the token to the central file, readable by its owner only. Returns the path."""
    token = token.strip()
    if not token:
        raise ValueError("empty token")
    path = token_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Create with 0600 from the start, so the token is never world-readable,
    # not even between open() and chmod().
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    if os.name != "nt":
        os.chmod(path, 0o600)  # an older file keeps its mode through O_CREAT
    return path


def mask(token):
    """A token as it may be shown: the first 4 and last 4 characters."""
    if not token:
        return ""
    if len(token) <= 12:
        return "*" * len(token)
    return f"{token[:4]}…{token[-4:]}"


def api_base(url):
    """canvas_api_url without a trailing / or /api/v1, as some configs write it."""
    url = (url or "").strip().rstrip("/")
    if url.endswith("/api/v1"):
        url = url[: -len("/api/v1")]
    return url


def canvas_user(url, token, timeout=15):
    """The Canvas user the token belongs to, as a dict, by GET /api/v1/users/self.

    Raises ValueError with a readable message when Canvas refuses the token or
    cannot be reached.
    """
    import requests

    endpoint = f"{api_base(url)}/api/v1/users/self"
    try:
        r = requests.get(endpoint, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
    except requests.RequestException as e:
        raise ValueError(f"could not reach Canvas at {api_base(url)}: {e}") from e
    if r.status_code == 401:
        raise ValueError("Canvas rejected the token (401). Create a new one in Canvas: "
                         "Account > Settings > New access token.")
    if not r.ok:
        raise ValueError(f"Canvas answered {r.status_code} for {endpoint}")
    return r.json()


def remove_token_path_key(content_root):
    """Delete the canvas_token_path line from config.toml. True when one was removed.

    Line-based, so the rest of the file (comments, order) stays as it was.
    """
    import re

    path = os.path.join(content_root, "config.toml")
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return False
    kept = [ln for ln in lines if not re.match(r"\s*canvas_token_path\s*=", ln)]
    if len(kept) == len(lines):
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(kept)
    return True


def prompt_and_save(url):
    """Ask for the token in a terminal, check it with Canvas, save it. The token, or None.

    Three tries; getpass, so the token is never echoed or kept in the history.
    """
    import getpass
    for _ in range(3):
        try:
            token = getpass.getpass("Canvas API token (Canvas: Account > Settings > "
                                    "New access token; Enter to skip): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not token:
            return None
        try:
            who = canvas_user(url, token)
        except ValueError as e:
            print(f"{e} Not saved.")
            continue
        path = write_central_token(token)
        print(f"Signed in to Canvas as {who.get('name') or who.get('id')}. Saved in {path}.")
        return token
    return None
