# Canvas API Token Setup

## Getting the Canvas API token
1. Login to Canvas
2. Go to Account -> Settings
3. Under "Approved integrations", select "+ New access token"
4. Write a Purpose and click "Generate token"
5. Copy the token string — you will need it in the next step

## Saving the token

The token belongs to you, not to a course. Save it once and every course on this
computer finds it. It never goes in a course folder, so it is never committed and a
second teacher's clone of the course needs no edits.

**In VS Code:** run **Canvas Quarto Sync: Set Canvas Token** from the command palette,
or click **Set Canvas token** on the Course Board. Paste the token. The extension asks
Canvas who it belongs to, saves it, and says "Signed in to Canvas as <name>". The next
sync uses it; nothing needs a restart.

**In a terminal:**

```
cqs token set      # prompts for the token; never pass it as an argument
cqs token show     # the token masked, its file, and the Canvas user it belongs to
```

Both save to the same file, `canvas_token` in the CQS folder beside the tool's venv,
readable only by you (mode 0600):

| System  | File |
|---------|------|
| Linux   | `$XDG_DATA_HOME/canvasquartosync/canvas_token` (default `~/.local/share/canvasquartosync/canvas_token`) |
| macOS   | `~/Library/Application Support/CanvasQuartoSync/canvas_token` |
| Windows | `%LOCALAPPDATA%\CanvasQuartoSync\canvas_token` |

`CANVAS_QUARTO_SYNC_DIR` (a dev clone) moves the folder, and the file with it.

The Canvas address stays per course: `canvas_api_url` in `config.toml`.

## Lookup order

The sync and the extension look for the token in the same order:

1. `CANVAS_API_TOKEN` environment variable (CI, one-off overrides)
2. the central `canvas_token` file
3. `canvas_token_path` in `config.toml`: **deprecated**. It still works and prints a
   warning. A path in `config.toml` points into one person's home folder, so the course
   works on one computer and not on the next.

## When there is no token

If none of the three gives a token, for example on a new computer, or a course whose
`canvas_token_path` points to another teacher's `C:\...` file, the tool asks for it:
VS Code when the course opens and before a sync, import, diff or purge; a terminal
`cqs sync` (and `import`, `rollup`, `purge`, `exam`) at the prompt. The token is checked
with Canvas and saved in the central file, and the work carries on. Runs without a
terminal (CI) stop with a message that names the missing file and the command.

## Moving from `canvas_token_path`

When a course's `config.toml` still has `canvas_token_path`, the file it names exists,
and no central token is saved yet, the Course Board offers once to copy that token to
the central file, and then to remove `canvas_token_path` from `config.toml`.
`cqs token set` makes the same offer in a terminal. Once the central file exists,
delete `canvas_token_path` from every course's `config.toml`.
