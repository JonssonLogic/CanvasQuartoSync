# Developer Guide — Canvas Quarto Sync

> **Purpose of this file**: Give any new contributor (human or AI) a fast, authoritative overview of the project so they can orient themselves and contribute safely.

---

## What This Project Does

**Canvas Quarto Sync** is a Python CLI tool that synchronizes a local folder of [Quarto](https://quarto.org/) content (`.qmd` files, JSON quizzes, PDFs, images, calendar YAML) to an [Instructure Canvas](https://www.instructure.com/) LMS course.

The user manages their entire course as a **local code repository** (Git). Running `sync_to_canvas.py` walks the directory tree, renders Quarto to HTML, and creates/updates Pages, Assignments, Quizzes, Module Items, and Calendar Events in Canvas via the REST API.

---

## Repository Layout

```
CanvasQuartoSync/
├── sync_to_canvas.py          # Entry point — CLI arg parsing, directory walk, handler dispatch
├── course_board.py            # Layout edits: NN_ -> order files (cqs migrate), Course Board ops
├── exam.py                    # Exam sittings, from new to close or delete (cqs exam, Exams panel)
├── handlers/                  # All content-type handlers + shared utilities
│   ├── __init__.py
│   ├── base_handler.py        # Abstract base (can_handle, sync, add_to_module)
│   ├── single_sync.py         # Reusable single-asset sync (GUI-ready entry point)
│   ├── course_layout.py       # Modules and items in order: _modules.yml/_order.yml or NN_
│   ├── module_structure.py    # Local course reconciled with Canvas, for the Course Board
│   ├── module_settings.py     # _module.yml + completion requirements, sent only when declared (#64)
│   ├── connection.py          # Connect to the course, or say what is missing (Course Board, Exams panel)
│   ├── exam_sitting.py        # What an exam sitting is: roles, files, times, checks
│   ├── exam_status.py         # Where each sitting is and its next step; read-only, for the Exams panel
│   ├── exam_settings.py, exam_templates.py   # [exam] in config.toml; the files `exam new` writes
│   ├── exam_forms.py          # The two forms for exam settings: fields, checks, what is written where
│   ├── settings_file.py       # Change settings in a .yml, .qmd or .toml file, and nothing else in it
│   ├── exam_delete.py         # What goes when an exam is deleted, and when it may not be
│   ├── exam_guides.py         # The PDFs to hand out: two guides and a cover sheet (texts in assets/exam_guides/)
│   ├── exam_word.py           # The cover sheet in Word, on the school's own form, if the course has one
│   ├── seb_config.py, seb_url_filter.py, seb_link.py   # The .seb file, its URL filter, its download box
│   ├── study_guide_handler.py  # .qmd → Canvas Page + PDF (dual output)
│   ├── page_handler.py        # .qmd → Canvas Page
│   ├── assignment_handler.py  # .qmd → Canvas Assignment
│   ├── quiz_handler.py        # .json / .qmd → Canvas Quiz (Classic Quizzes API)
│   ├── new_quiz_handler.py    # .json / .qmd → Canvas Quiz (New Quizzes API)
│   ├── new_quiz_api.py        # REST client wrapper for New Quizzes API
│   ├── qmd_quiz_parser.py     # Parser for QMD quiz format (fenced-div syntax)
│   ├── calendar_handler.py    # schedule.yaml → Canvas calendar events
│   ├── subheader_handler.py   # .md/.qmd → Module SubHeader (visual separator)
│   ├── external_link_handler.py # .qmd → Module External URL link
│   ├── content_utils.py       # Shared: image upload, cross-linking, sync map, pruning
│   ├── render_workspace.py    # Quarto renders in a mirror of the course under %TEMP%
│   ├── dates.py               # Shared: course-local times → UTC (DST-aware)
│   ├── table_styles.py        # Shared: table styling inlined at sync (registries + pass)
│   └── log.py                 # Logging configuration (logger + setup_logging)
├── validate_content.py        # Offline content validation (no Canvas/network needed)
├── init_content_project.py    # Scaffolds a content folder with the AI authoring kit
├── content_kit/               # Source of the kit copied into content folders
│   ├── CLAUDE.md.template     # Lands in the content folder root
│   ├── skills/canvas-content/ # Claude Code skill: SKILL.md + reference/*.md
│   ├── check_content.bat      # Double-click validator (finds the tool at run time)
│   ├── update_kit.bat         # Double-click kit refresh (Windows; macOS/Linux use cqs)
│   ├── starter/               # config.toml, _quarto.yml, branding.css, .gitignore
│   └── example/               # Sample module for --with-example
├── Guides/
│   ├── Canvas_Sync_User_Guide.md   # Full user-facing documentation
│   └── Canvas_token_setup.md       # Get a Canvas API token, save it once per user
├── Example/                   # Reference content directory (module folders, .qmd files)
├── extension/                 # VS Code extension (TypeScript + React)
│   ├── src/                   #   Extension host (Node.js, VS Code API)
│   │   ├── extension.ts       #     Entry point — registers commands, sidebar, status bar
│   │   ├── commands/          #     syncToCanvas, importFromCanvas, diffWithCanvas, purgeCourse, etc.
│   │   ├── providers/         #     Sidebar tree view, preview panel, new project form, status bar
│   │   ├── python/            #     Venv resolution + Python script runner
│   │   └── config/            #     config.toml loader
│   ├── webview/               #   React app (runs in sandboxed webview)
│   │   ├── components/        #     MarkdownRenderer, CodeBlock, MermaidBlock, TabsetBlock, etc.
│   │   ├── preprocessing/     #     qmdPreprocess, remarkCallouts, bibParser, commentParser
│   │   ├── hooks/             #     useFileContent, useComments
│   │   └── styles/            #     Canvas-matching CSS
│   ├── package.json           #   Extension manifest (commands, menus, settings, walkthrough)
│   ├── esbuild.mjs            #   Bundles src/ → dist/extension.js
│   ├── vite.config.ts         #   Bundles webview/ → dist/webview/
│   ├── devInstructions.md     #   Extension build/debug/test guide
│   └── TODO.md                #   Known issues (math highlighting, scroll sync)
├── DEVELOPER_GUIDE.md         # This file — project overview & architecture
├── BUGS_AND_IMPROVEMENTS.md   # Known Canvas limitations (tracking lives in GitHub issues)
├── LESSONS_LEARNED.md         # Canvas API gotchas, design decisions, pitfalls
├── README.md                  # GitHub readme
├── DISCLAIMER.md
├── LICENSE                    # MIT
├── requirements.txt           # Python package dependencies
├── requirements-dev.txt       # Test dependencies (pytest)
├── pytest.ini                 # Pytest configuration and markers
├── TESTING.md                 # Full testing guide
├── tests/                     # Test suite
│   ├── conftest.py            # Shared fixtures, --course-id CLI option, global state reset
│   ├── unit/                  # Pure logic tests (no external deps)
│   ├── integration/           # Mocked Canvas API tests
│   ├── e2e/                   # Real Canvas course tests
│   └── fixtures/
│       └── e2e_content/       # Stable test content for E2E tests
├── cqs.py                     # The cqs command: one verb per script (check, sync, diff, rollup, ...)
├── bin/                       # cqs.cmd / cqs shims; the installers put this folder on the PATH
├── install.ps1                # One-line installer (Python + Git + packages + VS Code extension)
├── run_sync_here.bat          # Double-click sync (copied into a content folder)
└── init_course.bat            # Double-click scaffolder (copied into an empty folder)
```

---

## Architecture Overview

### Sync Pipeline

```
sync_to_canvas.py
  │
  ├── Parse CLI args (content_root, --course-id, --sync-calendar, --force, --check-drift, --only, --accept-drift, --break-lock, --verbose, --quiet, --log-file)
  ├── Initialize logging (handlers/log.py → setup_logging())
  ├── Load Canvas API via canvasapi library
  ├── Ask handlers/course_layout.py for the modules and items, in order
  │
  └── For each file:
        ├── Handler chain: PageHandler → AssignmentHandler → QuizHandler
        │                  → SubHeaderHandler → CalendarHandler
        ├── First handler where can_handle() returns True wins
        └── handler.sync() does rendering + API create/update
```

### Handler Pattern

All handlers inherit `BaseHandler` (ABC):

| Method | Purpose |
|---|---|
| `can_handle(file_path)` | Return `True` if this handler owns the file (checks extension + frontmatter `canvas.type`) |
| `sync(file_path, course, module, ...)` | Render → upload → create/update Canvas object → add to module |
| `add_to_module(module, item_dict, indent)` | Shared logic: find existing module item or create new, sync title/indent/published |

### Key Shared Utilities (`content_utils.py`)

| Function | What it does |
|---|---|
| `process_content()` | Scans HTML/Markdown for images and links; uploads assets, resolves cross-links |
| `upload_file()` | Uploads a file to Canvas with smart caching (skips if its content fingerprint is unchanged) |
| `resolve_cross_link()` | Resolves `[text](other.qmd)` → Canvas URL; creates stubs (JIT) for unsynced targets |
| `prune_orphaned_assets()` | Deletes files in `synced-images`/`synced-files` that are no longer referenced |
| `load_sync_map()` / `save_sync_map()` | Persist `.canvas_sync_map.json` (maps local path → Canvas ID, `source_hash`, `canvas_hash`); written sorted, UTF-8, LF |
| `source_unchanged()` | Has this file been published exactly as it is now? Migrates old `mtime` entries |
| `safe_delete_file/dir()` | Retry-with-backoff deletion (Dropbox/OneDrive lock workaround) |

### Rendering (`render_workspace.py`)

Quarto never runs in the course folder. `render_workspace(content_root)` wraps a sync
run (`sync_to_canvas._sync_content`, `single_sync.sync_single_file`, and
`StudyGuideHandler.sync`, whose PDF outlives the render call); `render_dir(base_path,
content_root)` gives the folder a render writes its `tmp-*` files into: the matching
folder of a mirror of the course under the temp folder. The mirror is made on the first
render of the run (hard links, copies where links fail; `_freeze/` always copied, since
Quarto rewrites it) and removed when the run ends. Outside a run, each render gets a
mirror of its own. `real_path()`/`real_text()` map mirror paths back to course paths for
the sync map and for messages. Write a new render output with `os.replace`, never by
copying onto an existing file: in the mirror that file can be a hard link into the course.

### Dates (`dates.py`)

Every handler funnels its date fields through one normaliser, so all APIs receive
the same thing: a UTC string.

| Function | What it does |
|---|---|
| `to_canvas_iso(value, tz, field)` | The workhorse. `None`/`''` → `''` (clears the field in Canvas); a value already carrying `Z` or an offset is returned unchanged; a naive value — string, or the `datetime`/`date` PyYAML builds from unquoted frontmatter — is read in `tz` and converted to UTC |
| `resolve_timezone(course, content_root)` | `config.toml` `timezone` first, else the Canvas course's `time_zone`. Cached; warns once when the two disagree |
| `dst_anomaly()` / `naive_local()` | Classify a local time as `"gap"` (never happens) or `"ambiguous"` (happens twice); used by the validator |
| `parse_canvas_utc()` / `to_local_naive()` | Read Canvas's UTC back — for comparing instants (calendar dedup) and for the import direction |

Two properties worth preserving when touching this:

- **It always returns a `str`.** The New Quizzes endpoint is JSON, so a `datetime`
  reaching `json.dumps` aborts the sync. Returning a string makes that unrepresentable.
- **Explicit offsets pass through untouched**, so adopting this was not a content
  migration — every pre-existing `...Z` file kept its exact meaning.

Timezone resolution is *lazy*: a course whose dates all carry `Z` never needs one
configured. `tzdata` is a hard requirement on Windows, which ships no tz database.

---

## Naming Conventions

Module order lives in one place, `handlers/course_layout.py`. Nothing else lists
directories to decide what is a module: the sync, single-file sync, the validator,
rollups and the module structure all call `load_layout()`.

- **Order files** (a course with `_modules.yml`): listed folders are modules, in order,
  named after the folder or `- Folder: Name`. In a module, files listed in `_order.yml`
  come first; files a handler claims follow, sorted; anything else is included only when
  listed. `_`-prefixed names are excluded unless listed. Reading never raises: duplicates
  keep their first place and missing entries become `Layout.problems`, because the files
  are merged with `merge=union`.
- **`NN_` prefixes** (no `_modules.yml`): `NN_` folders are modules and `NN_` files are
  items, sorted. Unprefixed files and folders are ignored.
- `course_board.py` changes the layout: `migrate` converts NN_ to order files
  (renames, link rewriting, sync map and snapshot keys), and `op` applies one Course
  Board edit. Both are local only.
- The full sync places modules with `arrange_modules()`, which reuses the slots the
  course's modules already occupy so Canvas-only modules keep their place, and
  `remove_stale_placements()` takes an item out of its old module after a move.

---

## Content Types & Detection

| Extension | Frontmatter `canvas.type` | Handler | Canvas Object |
|---|---|---|---|
| `.qmd` | `study_guide` | `StudyGuideHandler` | Wiki Page + PDF File (dual output) |
| `.qmd` | `page` | `PageHandler` | Wiki Page |
| `.qmd` | `assignment` | `AssignmentHandler` | Assignment |
| `.qmd` | `subheader` | `SubHeaderHandler` | Module Text Header |
| `.qmd` | `external_url` | `ExternalLinkHandler` | Module External URL |
| `.qmd` | `new_quiz` | `NewQuizHandler` | Quiz (New Quizzes) |
| `.qmd` | *(contains `:::: {.question` blocks)* | `QuizHandler` | Quiz (Classic) |
| `.json` | *(has `quiz_engine: new`)* | `NewQuizHandler` | Quiz (New Quizzes) |
| `.json` | *(structural check)* | `QuizHandler` | Quiz (Classic) |
| `.pdf`, `.zip`, etc. | N/A | Solo file logic in `sync_to_canvas.py` | Uploaded File + Module Item |
| `schedule.yaml` | N/A | `CalendarHandler` | Calendar Events |

---

## Smart Sync (fingerprint-based Skipping)

Each handler computes `source_fingerprint()` (`handlers/fingerprint.py`): the file's
content with line endings normalised, plus the local files it references and the
course-wide `_quarto.yml`, `branding.css` and `config.toml` (without the settings that are
only on the papers to hand out for an exam: `_ON_PAPER_ONLY`). `source_unchanged()`
compares it with the entry's `source_hash`. If unchanged → skip Quarto render and
Canvas API update. Always runs `process_content()` to track `ACTIVE_ASSET_IDS` for
pruning.

It replaced `mtime`, which differs per machine, so a shared map made two authors
re-render the whole course on alternate syncs. Entries that still carry an `mtime`
convert themselves: if it matches, the fingerprint is recorded without rendering.

## Canvas edits (drift) and the sync policy

Every handler that has a Canvas object compares it with the entry's `canvas_hash`
(and `canvas_settings_hash` for assignments) **before** deciding to render, whether
or not the source changed. The decision is `get_policy().review()` in
`handlers/sync_policy.py`: keep the Canvas edit if the source is unchanged; on a
conflict, overwrite in solo and refuse in team; `--accept-drift` overrides both.
The Canvas version is saved to `.canvas_drift/` before anything is overwritten.

Quizzes are fingerprinted as canonical text (`classic_quiz_text`, `new_quiz_text`),
so they go through the same hash, snapshot and diff code as page HTML. Entries
record `canvas_kind`, so `check_all_drift` never has to guess whether an id is a
page or an assignment (a New Quiz's id is both a quiz and an assignment id).

## Team mode (`workflow = "team"`)

`handlers/team.py` wraps the content sync in `main()`: `TeamSync.begin()` checks
the git state, takes the lock (`refs/cqs/sync-lock` on the remote) and pulls;
`TeamSync.end()` runs in a `finally`, commits and pushes the map, and releases the
lock. If the map cannot be pushed, the lock is deliberately kept. The design and its
reasoning are in [Guides/Team_Mode.md](Guides/Team_Mode.md).

`github_course.py` (`cqs github`) sets a course up for it in one step. It talks
to the GitHub REST API with a token (`GH_TOKEN`/`GITHUB_TOKEN`, else `gh auth
token`), so the GitHub CLI is optional, and pushes with that token through a
one-off credential helper rather than touching git config. Every check runs
before the first change, and a run that stopped after creating the repository
resumes into it. The extension passes VS Code's GitHub session as `GH_TOKEN`;
the org list comes from `github_course.py orgs --json`, so the logic exists once.

---

## Dependencies

All Python dependencies are listed in `requirements.txt` at the project root. The project uses a **virtual environment** managed with "uv".

**Quick setup** (Windows): `irm https://raw.githubusercontent.com/JonssonLogic/CanvasQuartoSync/main/install.ps1 | iex`

**Manual setup**: activate the venv and install:

```powershell
.venv\Scripts\activate      # Windows
# source .venv/bin/activate  # macOS/Linux
uv pip install -r requirements.txt
```

```
canvasapi          # Canvas REST API wrapper
requests           # Raw HTTP client for New Quizzes API
python-frontmatter # YAML frontmatter parser
PyYAML             # YAML parsing (calendar, quiz metadata)
asteval            # Safe math evaluation for Formula questions
rich               # Colored console output and pretty tracebacks
quarto             # External CLI — must be in PATH
```

---

## Testing

The project has a full test suite in `tests/`. **Always run the tests before and after making changes** to verify nothing is broken.

```powershell
# Run all fast tests (unit + integration, no external deps)
.venv\Scripts\python -m pytest tests/unit/ tests/integration/ -v

# Run a single test file
.venv\Scripts\python -m pytest tests/unit/test_qmd_quiz_parser.py -v

# Run E2E tests against a real Canvas test course
.venv\Scripts\python -m pytest tests/e2e/ -v -m canvas --course-id 12345
```

E2E credentials, course id, and a safety marker can be stored once in a gitignored `./.e2e/config.toml` (copy `tests/e2e/e2e.config.example.toml`) instead of passing them each run — resolution reuses `handlers/config.py`. The target course is purged and re-synced fresh each run, guarded by a course-name marker (`test_course_marker`) so a non-test course is never wiped. Shared logic lives in `tests/e2e/canvas_helpers.py`.

See `TESTING.md` for the full guide including how to set up E2E credentials.

### Test tiers

| Tier | Location | Requires | Speed |
|------|----------|----------|-------|
| Unit | `tests/unit/` | Nothing | < 1 s |
| Integration | `tests/integration/` | Nothing (mocked Canvas API) | < 1 s |
| E2E | `tests/e2e/` | Canvas credentials + Quarto CLI | Minutes |

### Writing tests for new functionality

**Every new feature or bug fix must be accompanied by tests.** This is the primary way to ensure changes do not break existing functionality.

- **New content type / handler** → add `can_handle()` tests in `tests/unit/test_handler_detection.py` and a sync integration test in `tests/integration/`. Add at least one representative content file to `tests/fixtures/e2e_content/` and a corresponding assertion in `tests/e2e/test_full_sync.py`.
- **New parser logic** (quiz format, preprocessor, etc.) → add unit tests directly in a `tests/unit/test_<module>.py` file covering the happy path plus edge cases.
- **New content utility** (upload logic, cross-linking, etc.) → add unit tests in `tests/unit/test_content_utils.py` and, if Canvas API interaction is involved, a mocked integration test.
- **New `canvas.*` setting** → update `CANVAS_SCHEMA` in `validate_content.py` plus both docs (see "Adding or renaming a `canvas.*` setting" below); `tests/unit/test_doc_consistency.py` enforces this.
- **Bug fix** → add a test that reproduces the bug first, then fix it. This prevents regressions.

Follow the **Arrange / Act / Assert** pattern (see `TESTING.md`). Group related tests in a class and use descriptive names (`test_rejects_missing_prefix`, not `test_case_3`).

---

## Common Tasks for AI Assistants

### Adding a new content type
1. Create a new handler class inheriting `BaseHandler`.
2. Implement `can_handle()` and `sync()`.
3. Register the handler in `sync_to_canvas.py`'s handler chain.
4. Add `can_handle()` tests to `tests/unit/test_handler_detection.py`.
5. Add a representative content file to `tests/fixtures/e2e_content/`.
6. Add E2E assertions to `tests/e2e/test_full_sync.py`.

### Syncing a single asset

A single content file can be synced without walking the whole course, via the
`--only <relpath>` CLI flag **or** programmatically (e.g. from a future GUI).

- **Reusable entry point**: `handlers/single_sync.py → sync_single_file(course, content_root, target_abs_path, canvas=None, handlers=None)`. It returns a `SingleSyncResult` dataclass (`success`, `message`, `module_item`, `position`) — no log parsing required.
- **Same handlers as full sync**: both paths build the handler chain via `build_handlers()` and find/create modules via `find_or_create_module()` (both in `single_sync.py`), so behavior is identical to a full sync. The handler still writes the sync map (`save_mapped_id`), so a later full sync recognizes the item.
- **Correct placement**: after syncing, `compute_insert_position()` determines the item's slot by counting the files before it in the module's layout order that are already present as module items. It matches files to module items by title via `content_utils.expected_canvas_title()` (a render-free title computation that mirrors the per-handler title rule).
- The CLI `--only` branch in `sync_to_canvas.py` simply resolves the path and delegates to `sync_single_file()`.

When adding a new content type, no extra work is needed for single-asset sync as long as the handler follows the standard pattern (returns its module item from `sync()` and updates the sync map). If the handler derives its title differently, update `expected_canvas_title()` to match.

### Adding or renaming a `canvas.*` setting

Settings are documented in two places on purpose (the kit is what AI assistants read;
the user guide is what humans read), with a machine-readable schema keeping them honest.
Update **three** places, or `tests/unit/test_doc_consistency.py` will fail:

1. `validate_content.py` → `CANVAS_SCHEMA` (the source of truth for names and value types)
2. `content_kit/skills/canvas-content/reference/frontmatter.md` → a table row
3. `Guides/Canvas_Sync_User_Guide.md` → wherever that content type is described

The test asserts the schema and both documents describe exactly the same set of keys,
in both directions — so a setting can't ship undocumented, and the docs can't describe
a setting the tool doesn't support.

### Adding a table style

Table styling (#47) is data in `handlers/table_styles.py`. The code that applies it
knows no style by name, so a new one is entries in the registries:

- **`TABLE_VALUES`**: what a course can set. `TableValue('stripe', '#f0f4f7')` is
  `--table-stripe` in `branding.css` and `stripe=` on a `.cqs-table` wrapper, with the
  default a feature falls back on. `kind` picks the check in `VALUE_KINDS` that keeps a
  value safe inside `style="..."`.
- **`TABLE_FEATURES`**: what a table asks for, by caption class or in `[tables] style`.
  `quarto_class` is the class Quarto puts on `<table>`: `.striped` arrives as
  `table-striped`, while a class Quarto does not know, such as `.first-col`, arrives
  unchanged. The feature's `rules` are inlined and the class is dropped, so Canvas's
  own rule for it cannot interfere; `canvas_draws=True` keeps the class instead, for
  what only a stylesheet can do (hover).
- **`TARGETS`**: which elements a `Rule` styles. Rows and cells know their section
  (`head`, `body`, `foot`), row and column, so "the first column" is one lambda.
- **`VALUE_RULES`**: rules every table the sync draws gets, applied only where some
  level sets the values they use. `unless` skips a rule for tables with a given
  feature.

So `.borderless` would be one entry:

```python
TableFeature('borderless', 'table-borderless',
             rules=(Rule('cell', 'border: 0'),), note='no lines at all'),
```

plus a row in the options tables of `reference/recipes.md` and the user guide's
"Table styling", and a test. `tests/unit/test_doc_consistency.py` fails until both
documents list every option and value; `[tables] style` and the validator accept the
new name with no further change. Keep in mind that the pass edits only the start tags
of tables a course or table asked to style: a course without table settings must keep
getting byte-identical HTML.

### The content authoring kit

`content_kit/` is the source; `init_content_project.py` copies it into a content folder.
Notes for maintainers:

- The wrappers carry no paths. Each one finds the tool at run time:
  `CANVAS_QUARTO_SYNC_DIR` (must be valid if set), then the install location
  (`%LOCALAPPDATA%\CanvasQuartoSync`, `~/Library/Application Support/CanvasQuartoSync`,
  `~/.local/share/canvasquartosync`, venv inside as `.venv`), then the two earlier
  layouts. `run_sync_here.bat` and the extension's `venvResolver.ts` use the same order.
  The lookup is duplicated in each launcher so a course folder needs no helper file;
  `test_doc_consistency.py` fails if the copies drift, and `test_kit_launchers.py` runs
  them against fake installs.
- The Canvas token is per user, in `canvas_token` in the same folder (or in
  `CANVAS_QUARTO_SYNC_DIR` when set): `handlers/token_store.py` (`central_dir()`) and
  the extension's `canvasToken.ts` (`centralDir()` in `venvResolver.ts`) must agree.
  Lookup order, identical in `handlers/config.py` and `configLoader.ts`:
  `CANVAS_API_TOKEN`, the central file, then the deprecated `canvas_token_path` (warns).
  Unit tests point `CANVAS_QUARTO_SYNC_DIR` at a tmp dir (`tests/unit/conftest.py`), so
  a developer's own token never answers a test. The repo's `.gitignore` lists
  `canvas_token` for a dev clone used as the central folder.
- `.bat` files must stay CRLF (cmd misreads `call :label` with LF), `.sh` files LF.
  `.gitattributes` pins both, and the scaffolder normalises them when copying.
- To have your own course folders use your dev clone, set `CANVAS_QUARTO_SYNC_DIR` to
  it (`setx CANVAS_QUARTO_SYNC_DIR C:\path\to\clone`). The clone needs a `.venv`.
- The skill directory is replaced wholesale on `--update` (tool-owned), while
  `config.toml`, course content, and an edited `CLAUDE.md` are left alone.
- `kit_status()` powers the stale-kit notice in `sync_to_canvas.py`; it must stay
  advisory and never raise.
- The kit tells assistants **never to run the sync scripts**. Preserve that when
  editing `SKILL.md` or `CLAUDE.md.template`.

### Modifying Quarto rendering
- The render pipeline is in `PageHandler.sync()` and `AssignmentHandler.sync()` (duplicated — see Improvements).
- Pattern: write temp `.qmd` → `quarto render --to html` → extract `<main>` content → cleanup temp files.
- Canvas strips `<style>`, so `render_quarto_document()` then inlines what Quarto left to
  classes: callouts, figure alignment, syntax highlighting, math, and tables
  (`handlers/table_styles.py`, see "Adding a table style").

### Working with quizzes
- JSON format: parsed directly in `QuizHandler.sync()`.
- QMD format: parsed by `qmd_quiz_parser.py → parse_qmd_quiz()`, then rendered via `_render_qmd_questions()` batch Quarto call.
- Both formats support the same Canvas quiz settings.
- **Deduplication matching logic**: Canvas questions do not have a client-assigned ID. To match a local question with an existing Canvas question (and gracefully recover missing caches without duplicating), handlers pull all questions from Canvas, map them by `question_name` into arrays. As local questions are synced, they pop from the list. What's left over gets aggressively deleted from Canvas.

### Debugging sync issues
- Check `.canvas_sync_map.json` in the content root for ID mappings.
- Delete the map entry for a file to force re-render on next sync.
- Use `--verbose` (`-v`) to see DEBUG-level output with timestamps and log levels.
- Use `--log-file sync.log` to capture full debug output to a file.
- All output uses Python's `logging` module via the shared `logger` from `handlers/log.py`.

---

## How We Track Work

**Use [GitHub issues](https://github.com/JonssonLogic/CanvasQuartoSync/issues).**
They are the record, not a file in the repo.

This used to be `BUGS_AND_IMPROVEMENTS.md`, and it stopped working once the repo
had more than one maintainer. A shared to-do file conflicts on every merge,
completed items accumulate as strikethrough because a file cannot close
anything, and a pull request has no way to say which entry it addresses.

| What | Where |
|:---|:---|
| A bug, with a reproduction | issue |
| A feature or change someone could pick up | issue |
| A design question needing a decision | issue, before writing code |
| A Canvas limitation nothing can fix | `BUGS_AND_IMPROVEMENTS.md` |
| Why a past decision was made | `LESSONS_LEARNED.md` |
| Half-formed, not yet worth anyone else reading | your own notes |

Not everything belongs in an issue. Something you are still thinking about is
better in a scratch file than as a backlog entry nobody can act on.

### Working on something

- **Branch from `main`**, one concern per branch. A branch that grows past what
  its name says should be split.
- **Reference the issue** in the pull request body. `Fixes #12` closes it on
  merge; plain `#12` just links.
- **A bug fix comes with a test that fails without it.** Easiest way to be sure:
  stash only the fix, run the test, watch it fail, unstash.
- **Verify against a real course** when the claim is about Canvas behaviour.
  Canvas rewrites HTML on save, and assumptions about it are usually wrong.
- **Name the judgement call.** If a change involved a decision that could
  reasonably have gone the other way, say so in the pull request rather than
  deciding it silently. It is what makes a review possible.

### Two kinds of change, two kinds of pull request

**Bug fixes** can go straight to a pull request. The reproduction is the argument.

**Anything that changes behaviour for existing users** starts as an issue.
Defaults, file formats, exit codes, and command-line semantics all fall here.
Agreeing the shape first is cheaper than agreeing it inside a diff.

---

## Important Notes

- **Work is tracked in GitHub issues**, not in a file. See *How We Track Work* above.
- **Read `LESSONS_LEARNED.md`** for Canvas API quirks and design rationale. This file captures things a contributor still needs to be aware of (API limitations, non-obvious design choices, gotchas). Once an issue or limitation is resolved, its entry can be removed.
- **Read `Guides/Canvas_Sync_User_Guide.md`** for the full user-facing feature documentation.
- All dates in Canvas API use ISO 8601 format. Empty string `''` clears a date field; `None` is ignored.
- The Canvas API ignores `published` during module item creation — a separate `.edit()` call is required.

---

## VS Code Extension

The `extension/` directory contains a VS Code extension that wraps the Python tools with a GUI. See `extension/devInstructions.md` for build and debug instructions.

### How it works

The extension has two parts:

- **Extension host** (`src/`): Node.js code that uses the VS Code API. Spawns the Python scripts, manages the sidebar, status bar toggles, and webview panels.
- **Webview** (`webview/`): A React app running in a sandboxed iframe inside VS Code. Handles the QMD preview rendering (remark/rehype pipeline, KaTeX, Mermaid, syntax highlighting) and inline commenting.

### Extension commands

| Command | What it does |
|---|---|
| Sync to Canvas | Opens a menu with Sync All / Sync Current File + toggle flags |
| Sync This File | Syncs a single .qmd file (right-click or editor title icon) |
| Import from Canvas | Runs `import_from_canvas.py` with scope picker |
| Diff with Canvas | Runs `sync_to_canvas.py --check-drift --show-diff` |
| Purge Canvas Course | Runs `purge_course.py` with confirmation (must type course name) |
| Open Exams | The Exams panel: runs `exam.py ... --json` (see below) |
| New Project | Opens a full-page form to scaffold a new course |
| Open Preview | Opens a side-by-side QMD preview matching Canvas styling |
| Create GitHub Repository | Runs `github_course.py` (`cqs github`) with VS Code's GitHub sign-in as `GH_TOKEN`: org picker (last choice first), name, confirmation |
| Invite Teacher to GitHub | Runs `github_course.py invite USER...` |

### Exams panel

Python decides, the panel draws. `exam.py ROOT status --json` gives each sitting's state, next
step, steps that can be used, hint and problems (`handlers/exam_status.py`); no rule about
exams belongs in TypeScript. Every `exam.py` command takes `--json` and prints one line,
`EXAM_RESULT_JSON:{"success", "error", "force", "output", ...}`. `force` is null, or says what
`--force` would do, so that the panel can ask first.

- `providers/examsView.ts` builds the page from the status. It does not import `vscode`, so it
  can be rendered and looked at in a browser. Its `STEPS` must match `STEPS` in
  `exam_status.py`; `tests/unit/test_exam_status.py` compares them.
- `providers/examsPanel.ts` asks the questions and runs the commands. Opening the panel and
  Refresh only read. After an action, a sync or a saved exam file, `prepare()` makes what is
  missing or out of date: the `.seb` file of a sitting that has none (`make_seb` in the status)
  and the papers to hand out. What fails is said on the card, and is not tried again by itself.
  It makes the file with `--no-link`: in a terminal `exam.py seb` also puts the download link on
  a page, and no page may change because the panel was opened.
- `python/tool.ts` runs one script and gives back its answer. Use it for new panels.

What makes a sitting ready is one list, `_to_ready()` in `exam_status.py`. It decides the state
and is what the tooltips show, so the two cannot disagree. A `.seb` file that the sitting has
outgrown is found by `sitting_problems()` and `pages_blocked()` in `exam_sitting.py`: whatever
new goes into the file must be compared there too.

`examiner` and `contact` can be in two places: `exam:` in the sitting's `_module.yml`, and
`[exam]` in `config.toml`. The sitting's own wins, and one that is empty counts as missing.
`computers` works the same way, and so does `credits`, except that the course's is at the top of
`config.toml`, for the study guide too (`exam_credits()`). `contact_phone` goes with the person: a sitting with another
`contact` never gets the number in `config.toml` (`course_people()` in `exam_guides.py`).

The panel's two forms for settings come from `exam_forms.py`: *Edit settings* is `form` of each
sitting in the status, and *Defaults for new exams* is `defaults`. Each field says its name, kind,
value, label and note, and `examsView.ts` only draws it. The page sends back the fields that were
changed, as text, and `exam.py settings` or `defaults` gets one option for each. That text is
checked in Python. In a refusal, `field` in the answer says which field to mark. A new setting is
a line in `SITTING` or `DEFAULTS` there, which also gives the command its option. `class`, `pages`,
`grade_4` and `grade_5` are in the form only when one of the exam's papers uses them (`uses`).

`settings_file.py` changes single lines, so that a teacher's comments, quotes and order stay, and
reads the result back before it is saved: a file is never written if something else in it would
change. `config.toml` is in every page's fingerprint, so the defaults are written inside
`keep_synced()` (`module_structure.py`): what was in sync with Canvas before gets a new fingerprint,
and what was not is still sent by the next sync. Do not add names that courses have already to
`_ON_PAPER_ONLY` in `fingerprint.py` for this: that changes the fingerprints of those courses, and
sends them again once. A new setting that is only on the papers belongs there from the start.

*Delete exam* is `exam.py delete`. In Canvas it deletes what the sync map has for the files in the
exam's folder, and the module with its name. It never looks for anything by its title, and it leaves
what files outside the folder use too. `refuse_if_used()` in `exam_delete.py` stops it where students
have submitted; for a dry run that is a question. The panel moves the folder to the Recycle Bin
(`moveToBin()`), as VS Code has one and Python does not: `folder` in the answer says that it is to go,
and `pages` which pages to sync afterwards. Windows does not move a folder in which a file is open, so
`refuse_if_open()` finds that out before anything is deleted. When something fails halfway, what is
gone has been forgotten in the sync map, and the same command deletes the rest.

The PDFs to hand out (`exam_guides.py`) are Quarto texts, rendered with Typst in a temporary
folder. A PDF carries a fingerprint of its text with the values filled in, which shows if it is
out of date. The supervisor's guide also carries a mark by which `upload_file()` refuses it, and
no other text can show a code. The cover sheet's look is `_COVER_LOOK`: it draws a definition
list as the table and a block quote as the frame, so that the text a teacher edits stays plain
Markdown. The logo comes from the course (`[branding] logo`); none is in this repository.
The total points are added up with `question_points()` in `qmd_quiz_parser.py`, which gives each
question what the sync sends for it. `points` in the quiz file is the gradebook's total: 0 for a dry
run, and in an exam copied from another one that exam's. Canvas does not add up the questions, so
`total_problem()` in `exam_sitting.py` compares the two, and `cqs check` and the card say when a real
exam's total is missing or is another number. Saying it is all the tool does. The sync sends `points`
as it is, and must not correct it or send a sum of its own: a 0 is often meant, and the file and
Canvas would no longer say the same.

The cover sheet in Word (`exam_word.py`) is a form that the teacher puts in the course, with
`{{exam.date}}` and so on in it. The tool fills those in directly in the file's XML, and leaves
everything else in it as it is; it needs neither Word nor a library for that. An exam that is pass
or fail only (`pass_fail` in `guide_values()`) loses all that stands in the braces with `grade_4` or
`grade_5`, and the line it was on, up to the line break, if nothing else is there. Teachers change
their copy by hand, so a copy says in its properties what it was made from, and has a fingerprint
of its text. If the text no longer matches the fingerprint, somebody has changed it, and only
`--force` writes over it.

### Preview rendering pipeline

The preview ports MDViewer's rendering pipeline (from `github.com/JonssonLogic/MDViewer`):

1. `qmdPreprocess.ts` strips YAML, converts fenced divs, tabsets, shortcodes, cross-refs
2. `remarkCallouts.ts` transforms `:::note` directives into callout divs
3. `react-markdown` with remark-gfm, remark-math, remark-directive, rehype-katex, rehype-highlight, rehype-slug, rehype-raw
4. Custom components: CodeBlock (language badge + copy), MermaidBlock (diagram rendering), TabsetBlock (interactive tabs)
5. CSS matches Canvas branding colors from `base_handler.py`

### Commenting system

Comments are stored as an HTML comment block at the end of the `.qmd` file. The format is defined in `commentParser.ts`. Comments are invisible to Canvas sync because HTML comments are stripped during rendering. The extension highlights commented text in the preview via DOM manipulation after React renders.
