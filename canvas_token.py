"""cqs token set | show: your Canvas API token, saved once for every course (#74).

    cqs token set [--url URL]   prompt for the token, check it against Canvas, save it
    cqs token show              the saved token (masked), its file and its Canvas user

The token lives in the CQS central folder (see handlers/token_store.py), never
in a course folder. It is read from a prompt, never from an argument, so it
does not end up in the shell history.
"""

import argparse
import getpass
import os
import sys

from handlers import token_store


def _course_cfg(course):
    if not course:
        return {}
    from handlers.config import _read_toml
    try:
        return _read_toml(course)
    except Exception:
        return {}


def _canvas_url(args, cfg):
    return args.url or os.environ.get("CANVAS_API_URL") or cfg.get("canvas_api_url") or ""


def _old_token_file(course, cfg):
    """The file a deprecated canvas_token_path points at, when it exists."""
    rel = cfg.get("canvas_token_path")
    if not rel:
        return None
    path = rel if os.path.isabs(rel) else os.path.join(course, rel)
    return path if os.path.isfile(path) else None


def _ask(question):
    if not sys.stdin.isatty():
        return False
    return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes", "j", "ja")


def cmd_set(args):
    cfg = _course_cfg(args.course)
    url = _canvas_url(args, cfg)

    token = None
    old = _old_token_file(args.course, cfg) if args.course else None
    if old and token_store.read_central_token() is None:
        if _ask(f"config.toml points to a token in {old}. Copy it to {token_store.token_path()}?"):
            with open(old, "r", encoding="utf-8") as f:
                token = f.read().strip() or None

    if token is None:
        if not url and sys.stdin.isatty():
            url = input("Canvas address (e.g. https://ju.instructure.com): ").strip()
        token = getpass.getpass("Canvas API token (Canvas: Account > Settings > New access token): ").strip()
    if not token:
        print("cqs token: no token entered, nothing saved.", file=sys.stderr)
        return 1

    who = None
    if url:
        try:
            who = token_store.canvas_user(url, token)
        except ValueError as e:
            print(f"cqs token: {e}\nNothing saved.", file=sys.stderr)
            return 1
    path = token_store.write_central_token(token)
    if who:
        print(f"Signed in to Canvas as {who.get('name') or who.get('id')}.")
    else:
        print("Saved without a check: no Canvas address (set canvas_api_url in config.toml, or pass --url).")
    print(f"Token saved in {path}")

    if old and args.course and _ask("Remove canvas_token_path from config.toml? The token never goes in the course folder."):
        if token_store.remove_token_path_key(args.course):
            print(f"Removed canvas_token_path from {os.path.join(args.course, 'config.toml')}")
    if os.environ.get("CANVAS_API_TOKEN"):
        print("Note: CANVAS_API_TOKEN is set in this shell and overrides the saved file.")
    return 0


def cmd_show(args):
    cfg = _course_cfg(args.course)
    path = token_store.token_path()
    token = token_store.read_central_token()
    env = os.environ.get("CANVAS_API_TOKEN")
    lines = [f"file:    {path}" + ("" if token else "  (none saved: run 'cqs token set')")]
    if token:
        lines.append(f"token:   {token_store.mask(token)}")
    if env:
        lines.append(f"env:     CANVAS_API_TOKEN = {token_store.mask(env)}  (overrides the file)")
    if args.course and cfg.get("canvas_token_path"):
        how = ("'cqs token set' copies it" if _old_token_file(args.course, cfg)
               else "the file is not on this computer; delete the key")
        lines.append(f"course:  config.toml still has canvas_token_path = \"{cfg['canvas_token_path']}\""
                     f" (deprecated; {how})")

    effective = env or token
    url = _canvas_url(args, cfg)
    if effective and url:
        try:
            who = token_store.canvas_user(url, effective)
            lines.append(f"canvas:  {who.get('name')} (user {who.get('id')}) at {token_store.api_base(url)}")
        except ValueError as e:
            lines.append(f"canvas:  {e}")
    elif effective:
        lines.append("canvas:  not checked (no canvas_api_url here; pass --url)")
    print("\n".join(lines))
    return 0 if effective else 1


def main():
    parser = argparse.ArgumentParser(prog="cqs token",
                                     description="Your Canvas API token, saved once for every course.")
    parser.add_argument("action", choices=["set", "show"])
    parser.add_argument("--url", help="Canvas address, if no config.toml names it.")
    parser.add_argument("--course", help=argparse.SUPPRESS)
    args = parser.parse_args(sys.argv[1:])
    return cmd_set(args) if args.action == "set" else cmd_show(args)


if __name__ == "__main__":
    sys.exit(main())
