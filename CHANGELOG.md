# Changelog

What changed in each release, for the people using it. Earlier releases are described
on the [GitHub releases page](https://github.com/JonssonLogic/CanvasQuartoSync/releases).

## Unreleased

### The Exams panel in VS Code (#69)

**Exams** in the sidebar, next to Course Board, takes an exam sitting from draft to closed
without the terminal. The panel lists every sitting of the course, closed ones too, each
with its date and time, how far it has come (Draft, Synced, Ready, Open, Closed), and the
next step as the main button.

- **Point at a state to see what it takes to get there.** Under *Ready*, for example: the
  questions, no errors, a sync and the SEB file, with a check mark on what is done.
- **New exam** is a form: kind, name, date, times, writing time, what the students write on,
  and which sitting to copy. Times are 24-hour, whatever language VS Code has.
- **Edit settings** on an exam's card is a form for what you decide about it: the hours, the
  writing time, what the students write on, the credits, the room, the number of students,
  extended writing time, the points to pass, the examiner and whom the supervisor calls. The
  papers to hand out (below) are made again when you save.
- **Defaults for new exams** is a form for what the course has for all its exams, such as the
  hours, the exam room's networks and the examiner: `[exam]` in `config.toml`. What you save
  there does not make the next sync send the course again, which an edit by hand can do.
- **Sync sitting** syncs that sitting's files and nothing else in the course.
- **The SEB file is made for you** after the first sync, also before the questions are
  written. The card shows what SEB lets through and how the self-test of the filter went.
- **To hand out** has the SEB file, two guides and a cover sheet (below), and opens their
  folder. A download link in Canvas is a choice.
- **Open**, **Re-lock** and **Close**. Closing shows everything it will delete and keep
  before it asks. Where `cqs exam` would need `--force`, the panel says why and asks.
- **Delete exam** takes away an exam that is not to be kept, such as a dry run: the module, its
  pages and its quiz in Canvas, the line in `_modules.yml`, the download link, and the folder,
  which goes to the Recycle Bin. It shows everything before it asks. An exam that students have
  submitted is not deleted, since their attempts and grades would go with the quiz.
- **Problems stand on the card,** with a link to the file to fix: what `cqs check` finds, and
  what differs in Canvas, such as a module that has lost its sequential order.
- **The total points of a real exam are checked.** Canvas shows the `points` line in the quiz
  file as the total, and does not add up the questions. The card and `cqs check` warn when the
  line is missing, or when the questions add up to something else. You change the file: the sync
  never does. A dry run is worth 0, and that 0 is not copied to a real exam made from it.
- The access code, the control word and the quit password are under *For the exam supervisor*.

In the terminal:

- **`cqs exam status`** prints the same: where each sitting is, and what to do next. It only
  reads, and `--offline` looks at the files alone.
- **`cqs exam new --time-limit 240`** sets a writing time shorter than the time the quiz is
  open.
- **`cqs exam settings`** and **`cqs exam defaults`** show what is in the two forms, and change
  it: `cqs exam settings --room "E2 401"`. Comments in the files stay as they are.
- **`cqs exam delete "Dry run 2027-01-08"`** deletes an exam in the same way, except that the
  folder is left for you to delete.

### Exams: papers for the students and the exam supervisor (#69)

- **Every sitting folder gets three PDFs, to send or print,** in Swedish or English, as the
  course. The Exams panel makes them; in a terminal, `cqs exam guides` does.
  - The students' guide goes step by step, from installing SEB to leaving the room.
  - The supervisor's guide has the codes, what to do before, during and after the exam, and
    what to do when something goes wrong.
  - The cover sheet has the facts about the exam on one page, and how it works in SEB. The day,
    the hours, the number of questions, their points added up and the permitted aids are filled
    in from the quiz. The room, the number of students, extended time, the points to pass and the
    examiner are dotted lines until you write them in the exam's settings.
- **The examiner, and whom the supervisor calls,** with a phone number, can be set once for the
  course, in *Defaults for new exams*. An exam that has its own in its settings uses those. The
  course's number is never put beside another name.
- **An exam on a part of the course can have its own credits,** such as `4 hp`, in its settings.
  Both cover sheets, the PDF and the one in Word, then show those instead of the whole course's.
- **Your school's logo** on the cover sheet: `logo` and `logo_text` under `[branding]` in
  `config.toml`.
- **The cover sheet in Word too, on your school's own form,** if it has one. Put the form in the
  course as `_exam_templates/_forsattsblad.docx` (`_cover_sheet.docx` in an English course), and
  write `{{exam.date}}` in it where the day goes. Every sitting then gets a copy with its own
  details, together with the PDFs. You can change the copy by hand: the tool does not write over
  it unless you ask for that. A form that asks for the class, the number of pages or the points
  for grades 4 and 5 can have those too: `{{exam.class}}`, `{{exam.pages}}`, `{{exam.grade_4}}`
  and `{{exam.grade_5}}`. An exam with points to pass, but none for grades 4 and 5, is pass or
  fail only: `{{Grade 4: exam.grade_4 points}}`, with the words in the braces, is then left out.
- **Own or borrowed computers.** `computers` under `[exam]` in `config.toml` says what the
  students write on (`own`, `loan` or `both`), and `cqs exam new --computers` says it for one
  sitting. The guides describe that.
- **The texts are yours to change:** for one sitting, or as a template for the course or for
  several courses (`guide_templates`). See the user guide, "The papers to hand out".
- **A short quit password for each sitting,** such as `kolv42`. `cqs exam new` makes it, and
  `quit_password` in the sitting's `_module.yml` holds it. `cqs exam seb` no longer asks for
  one. `--password-stdin` and `--no-password` work as before, and what they say is written in
  `_module.yml` too, so that the supervisor's guide has the same password as the file.
- **The download link in Canvas says *Download the SEB file*,** as the papers and the panel do.
  `cqs exam link` gives a link you already have the new text.
- **The supervisor's guide never goes to Canvas,** since it has the codes. The sync refuses
  to upload it, whatever the file is called.
- **A sitting that you already have** gets its PDFs the first time you open one, or run
  `cqs exam guides`. Its `_module.yml` then gets a quit password, if it has no SEB file yet,
  and empty lines for what you fill in.

**The Course Board** marks modules that students take in order with a lock, and shows on each
item what it requires of the student, such as *Must submit*. Its question before a delete now
says what really goes. It said that a module is deleted with its contents, but Canvas keeps the
pages, assignments and quizzes, outside any module.

### Exams: you choose the access code and how students get the SEB file (#79, #80)

What you want for every exam sitting of a course is set once, under `[exam]` in its
`config.toml`. All of it is optional. The starter `config.toml` lists every setting,
commented out.

- **A random access code for each sitting, if you want one.** `cqs exam new` with
  `--access-code`, or `access_code = true` in `config.toml` for every new sitting
  (`--no-access-code`: not this one). The code is two engineering words and a number, such
  as `kugghjul-moment-538`, in Swedish or English as the course. A re-exam made with
  `--from` never gets the exam's code, which students know.
- **You choose how students get the `.seb` file.** `cqs exam seb` writes it, and puts a box
  with a download link on the front page, or on the page `link_page` names. To hand the file out
  another way, use `--no-link`, or `link_page = false` for the whole course. **`cqs exam link`**
  puts the box there afterwards, and `cqs exam link --remove` takes it out. In the Exams panel
  the link is a choice of its own. `cqs exam open` does not ask for one.
- **`cqs exam open` ends with what the supervisor needs:** the access code, the control word
  and the quit password. It warns if one of the sitting's files has changed since the last
  sync, since Canvas then still has the earlier version.
- **`cqs check`** reports a setting that is misspelled, stands in the wrong section, or has a
  value that cannot be used. `cqs exam new` and `seb` stop at one that cannot be used; `open`
  and `close` only warn, so a slip in `config.toml` never stops an exam.

### Fixed: quiz question text after a figure was dropped (#81)

A quiz question that began with a captioned figure reached Canvas as the figure alone;
the question text after it was lost. Chunks of the quiz render are now cut out at their
own closing tag, so a figure inside a question no longer ends it. New and classic quizzes.

### Rollups for graded modules: any-of requirements and grade_from (#77)

A rollup can now fill a graded module, not only a pass/fail one.

- A `requires` entry that is itself a list is met by **any one** of its paths: a quiz
  sat at the ordinary exam or at a re-exam, each its own Canvas assignment.
- `grade_from: <path>` gives the target that assignment's grade instead of full marks,
  once it reaches `grade_pass_at` (default `pass_at`) and every requirement is met.
  Example: a project module in LADOK gets the oral exam's grade 3, 4 or 5 for the
  students who have also passed the quiz.
- Grades are still only raised: a better result later is written, and a target that
  already holds more than it is owed is reported as a conflict and kept.
- `rollup.py --status` (and `--json`) shows the grade each student would get.

### The Canvas token: one per user, saved once (#74)

The Canvas API token now lives once per user in the CQS folder beside the tool's venv,
as `canvas_token` (Linux `~/.local/share/canvasquartosync/`, macOS
`~/Library/Application Support/CanvasQuartoSync/`, Windows
`%LOCALAPPDATA%\CanvasQuartoSync\`), readable only by its owner. A course works on any
computer where its teacher has saved a token, and a course folder never holds one.

- **Set Canvas Token** (VS Code command): a password box, a check with Canvas, then
  "Signed in to Canvas as <name>". The next sync and the Course Board use it at once,
  with no restart of the VS Code server.
- The Course Board's "No Canvas API token" and "Canvas refused the API token" banners
  get a **Set Canvas token** button, and the board shows the course as soon as it is saved.
- **Asked for, not just reported.** With no token for this user (no `CANVAS_API_TOKEN`,
  no central file, and a `canvas_token_path` that points nowhere on this computer, such
  as another teacher's `C:\...` path), the extension asks for the token when a course
  opens, when the Course Board opens, and before a sync, import, diff or purge. In a
  terminal, `cqs sync`, `import`, `rollup`, `purge` and `exam` ask for it too, check it
  and save it, then carry on. Without a terminal (CI, the extension's own runs) they
  stop with the message, which now names the missing file.
- **`cqs token set`** prompts for the token (never as an argument) and checks it;
  **`cqs token show`** prints it masked, with its file and its Canvas user.
- Lookup order, the same in the sync and the extension: `CANVAS_API_TOKEN`, then the
  central file, then `canvas_token_path` in `config.toml`, which still works but is
  **deprecated** and warns.
- Migration: when a course's `canvas_token_path` names a file that exists and no
  central token is saved, the Course Board (and `cqs token set`) offers once to copy it,
  then to remove the key from `config.toml`.
- New Project, Initialize Course and `cqs init` no longer write `canvas_token_path`;
  they ask for the token when none is saved. The `config.toml` templates say the token
  never goes in the course folder.
- Every "credentials not found" message names the central file and the command. The
  board's banner no longer reads "No a Canvas API token".

### Open the Course Board or Calendar for a named course

`cqs.openCourseBoard` and `cqs.openCalendar` take an optional course folder (a path or
Uri inside the course, or the course folder itself). Another extension, a link or a
script can open the right course in a window that holds several, without the quick pick.
A folder with no `config.toml` at or above it gets an error message. Without the
argument the commands work as before.

### Exam sittings under Safe Exam Browser (#66, #68)

An exam taken in Safe Exam Browser (SEB) is now one module folder, a **sitting**: a start
page, the quiz, and a receipt page that stays locked until the quiz is submitted. See the
user guide, "Exam sittings under Safe Exam Browser".

- **`cqs exam new "Tentamen" --date 2027-01-15`** writes the folder ready for its
  questions: the three files in order, sequential order, `must_submit` on the quiz, one
  attempt, the dates and writing time, restricted results, a control word for the exam
  supervisor, and an `exam:` block in `_module.yml`. `--from` copies an earlier sitting's
  settings, and `--with-questions` its questions. Defaults come from a new `[exam]` table
  in `config.toml`. Local only.
- **`cqs exam seb`** writes the sitting's `.seb` file after its first sync. SEB lets
  through the institution's login (`[seb] login_hosts`), this sitting's start and receipt
  pages and its quiz, and nothing else, not even an earlier sitting's pages. The filter
  is printed with a self-test. Only the quit password's hash goes into the file.
- **A `.seb` file that no longer fits is noticed,** by `cqs exam status` and the Exams panel:
  the quiz was made again, a page got a new title and so a new address in Canvas, or the quit
  password, `also_allow` or `login_hosts` changed. `cqs check` finds all of it but the new
  title, which only Canvas shows.
- **Canvas's own login is let through by itself:** `/login*` and `/SAML2/*` on Canvas's
  host, and the institution's own address for Canvas when Canvas sends its login there
  first (`canvas.ju.se` for `ju.instructure.com`), found by following the login redirects.
  `cqs exam seb` warns about any redirect the file would block. SEB's "Page blocked"
  message now shows the blocked address instead of `""`.
- **The way to the receipt page** is in the quiz's instructions and on the start page,
  naming SEB's home button as students see it, **|◀**. Both pages tell students to raise
  their hand and show the control word, and the start page says that the access code's
  *Submit* (*Lämna in*) button only opens the quiz.
- **`seb:quit`** on the receipt page becomes the sitting's own quit URL when synced. A
  receipt page left over from an earlier sitting, or from the dry run, cannot close a
  later sitting's SEB.
- **`cqs exam open`** publishes the sitting on exam day. It refuses while the `.seb` file is
  missing or no longer fits, or is linked on a page but not uploaded as it is now. `--force`
  opens anyway.
  The files it marks published stay "In sync", so the next sync does not send them again.
  **`cqs exam close`**, afterwards, deletes its module and pages in Canvas and keeps the
  quiz, with every attempt and grade, outside any module. It takes the download box off
  its page; a sync then removes the link and the file from Canvas. The quiz stays
  sync-managed, so results are released with a sync. `--dry-run` shows what it would do. It ends by reminding the teacher to check
  every attempt's log first: Canvas does not check that the quiz was taken in SEB, and
  the log's browser per session is how an attempt outside SEB is found.
- **`cqs check`** checks every sitting: its order, the quiz's settings, `seb:quit` on the
  receipt page only, and that the `.seb` file lets the current quiz through. It warns
  about links to a closed sitting's `.seb`.
- The SEB URL-filter test is a port of SEB's own code and is under the MPL-2.0, noted in
  `LICENSE`.

### Fixes

- **Text above the first `#` heading of a preprocessed study guide is no longer dropped
  (#79).** `cqs exam link` puts the download box there when the study guide is the front page,
  so students had no link. Other text you had there now shows as well, on the page and in the
  PDF. The box itself stays out of the PDF.
- **`access_code: ""` takes the access code away from a New Quiz.** It used to make Canvas
  ask for a code that did not exist, so no student could start. If the line is only deleted,
  Canvas keeps the code, as before.
- **A `config.toml` that cannot be read** now gives a message that names the line, in `cqs
  check` and `cqs exam`, instead of a Python error.
- **`cqs check` says when a question's points are not a number,** such as `points="0,5"` with
  a decimal comma. It used to say that the quiz was fine, and the sync then stopped at that
  question.
- **True/false questions in New Quizzes get the right answer.** Every true/false question
  reached Canvas with *False* as the correct answer, whatever the file said, in `.qmd` and
  `.json` quizzes alike. The answers are rendered before upload, and the rendered answer
  lost the text the value was read from. Swedish answers count too: *Sant* and *Rätt* are
  true, *Falskt* and *Fel* false. An answer that is neither is logged. Resync quizzes with
  true/false questions to correct them in Canvas.
- **Files with mixed line endings are edited in place.** Text appended on Windows ends
  its lines in CRLF, even when the file was written with LF. In such a file the Course
  Board's publish toggle wrote a second frontmatter in front of the first instead of
  changing the value, and the sync then read the wrong one. Every edit that changes one
  line of a file (the publish state, a `_modules.yml` line, `cqs exam open` and `close`)
  now handles both endings, and writes the file back with the ending of its first line.

## 0.18.0 - 2026-12-08

### A calmer Course Board

- **Four status words instead of eleven: To sync, Changed in Canvas, Only in Canvas, In
  sync.** One for each thing to do next. A question mark and a hollow dot mean a guess
  from timestamps ("Changed in Canvas?" was "Check Canvas"); the tooltip says why.
- **The numbers at the top are filters**: "3 to sync · 1 changed in Canvas · 2 only in
  Canvas". Click one to show only those rows, again to show all. A **search box** matches
  titles and file names. Esc or *Show all* clears; the filter stays across refreshes.
- **The title opens the file; ↗ next to it opens Canvas.** The path column is gone: the
  path is the title's tooltip. The type column is gone too: the type is the icon's
  tooltip, and the icons are VS Code's own instead of emoji.
- **"Synced 3d ago"** says when the file last went to Canvas. Canvas's own timestamp,
  which also moves for publishing and grading, is in the tooltip.
- **Statuses are text, buttons are boxes.** The module's Published badge is a real
  button like the rows', the module checkbox is a plain selection instead of a red
  delete box, and Sync ↑ shows on rows that are in sync only on hover.
- **The module header says what to do**: "2 to sync · 1 changed in Canvas" instead of
  "4/4 synced", with **Sync module ↑** next to it.
- **The board keeps its place**: scroll, collapsed modules, selection, filter and focus
  survive every refresh. A spinner shows on the row being synced, and publishing offers
  **Undo**.
- **Colours come from the theme**, so light and high-contrast themes work.
- **Keyboard**: Tab reaches titles, links and module names, Enter opens them, and
  Alt+Up/Down moves the focused row or module.
- The subtitle reads "HT2026 · 45 students · Course published · …" (the course id is in
  its tooltip), and the drag hint can be closed for good.

### Updates announce themselves

- **Once a day the extension checks for a new release.** When there is one, a
  notification offers *Update*, *What's new* and *Later*, and the Course Board shows
  **Update to x.y.z**. Update runs the same update script as by hand, in a terminal, and
  then offers to reload the window. Commands: **Check for Updates** and **Update
  CanvasQuartoSync**. This starts with 0.18.0: from 0.17.0, update once by hand.

### Publishing no longer makes a file "Local newer"

- **Publishing or unpublishing on the Course Board, or pulling the published state from
  Canvas, leaves a synced file "In sync".** The new state is written into the file, and
  that write alone used to make the file differ from its sync record, so it showed
  "Local newer" and the next sync re-sent content Canvas already had. The record now
  follows the write when the file was in sync before it. A file with other edits not
  yet synced stays "Local newer".

### Files outside modules on the Course Board (#60)

- **Each file synced outside any module gets a full row** under "Outside modules", like a
  module item: its sync status, whether it is published, a link to Canvas, Delete, and
  Diff when Canvas has changed. They used to be a list of names. The count says how many
  are synced.
- **The publish toggle works on the page, assignment or quiz itself**, as it is in no
  module, and writes `published` into the file as module items do. **Pull published
  state** copies it from Canvas for these files too.
- **Delete removes the Canvas object, the file and its line in `_modules.yml`.** An
  uploaded file (a PDF, an image) outside modules has Delete but no publish toggle.

### Subheaders and external links have a sync status (#46)

- **The Course Board shows them as "In sync", "Local newer" or "Canvas newer"**, not
  "Unknown". The sync now records them in the sync map. Their only content is the
  title, indent, URL and new-tab setting, so the board compares all of it with Canvas
  for free: a subheader renamed in Canvas shows "Canvas newer", and the tooltip says
  what differs.
- **Renaming a subheader, or giving a link a new URL, updates the item in Canvas.** It
  used to add a second item next to the old one.
- **`new_tab` now reaches links that already exist**, when the file sets it. A link
  set to open in a new tab by hand in Canvas keeps that while the file says nothing.

### Files outside modules may live in a folder (#71)

- **`_modules.yml` can list a file with its folder**, `- Worked examples/Centroid.qmd`,
  to sync it outside any module without moving it to the course root. Its links and its
  sync record stay as they are. Only the listed files in the folder are synced.
- `cqs check` reports a file listed this way that is in a module folder. It stays in its
  module.

### New Quiz settings that never reached Canvas (#65)

These were sent under names Canvas silently drops, or without the switch the API
reference says they need. A sync skips files that have not changed, so sync each New
Quiz that uses them with `--force` to fix it in Canvas:
`cqs sync "03_Module/01_Quiz.qmd" --force`.

- **`result_view.show_correctness_at` and `hide_correctness_at` now reach Canvas.** They
  were sent under shorter names than Canvas uses and never set.
- **`allowed_attempts: N` now limits a New Quiz to N attempts.** Such quizzes allowed
  unlimited attempts: Canvas stored the number, but without its switch, `attempt_limit`,
  which cqs never sent. Single-attempt quizzes were not affected. `allowed_attempts: -1`
  now turns the limit off explicitly.
- **`cooling_period_seconds` now sends its switch, `cooling_period: true`**, for the same
  reason. `cqs check` warns when it is set on a quiz with a single attempt, where it does
  nothing.
- **New: `result_view.show_correctness_frequency`**: `always`, or `after_last_attempt` to
  show right and wrong only after the student's last attempt. Needs `show_correctness`.

### Completion requirements and sequential order from the course folder (#64)

- **`completion_requirement` on any module item but a text header**: `must_view`,
  `must_mark_done`, `must_contribute`, `must_submit`, `{min_score: N}`, or `none` to
  remove one. The sync sets it, and restores it when the item is re-created.
- **`_module.yml` in a module folder** holds that module's settings:
  `require_sequential_progress: true` locks every item after an unmet requirement, and
  `completion_requirements` gives files without frontmatter (PDFs) theirs.
- **Only what is declared is sent.** A module or item that declares nothing keeps what
  Canvas has, so requirements made by hand are never touched.
- **`cqs relock MODULE`**: Canvas does not lock students out of what they already
  unlocked when requirements are added later. The sync says so when it changes the
  requirements of a published module, and this re-locks it.
- `cqs check` warns about sequential order with no requirement to put in order, a
  requirement Canvas does not offer for that kind of item, and a `_module.yml` or
  `_modules.yml` in the wrong folder.

### The schedule in Canvas, with a button

- **Sync > Publish Calendar to Canvas** syncs `schedule.yaml` and nothing else. In a
  terminal: `cqs sync --only schedule.yaml`.
- **The calendar sync now updates and removes events**, also with `--sync-calendar`. A
  changed event is replaced instead of duplicated. This covers events created from this
  version on. Older ones, and events added in Canvas, are left alone.

### The schedule in Outlook, with a button

- **Sync > Publish Calendar to Outlook** does what `cqs ics --publish` does and opens the
  subscription in Outlook. Click it again when `schedule.yaml` has changed.
- **Documentation > Calendar in Outlook** shows how to subscribe by hand.

### Course Board

- **"Local newer" means the file's content changed.** The board compared timestamps,
  so a pull, checkout or merge marked every file a colleague had synced as "Local
  newer", although a sync would skip them. It now compares the same content
  fingerprint the sync does. Files synced before fingerprints were recorded still go by
  timestamp until their next sync.
- **Sync All** next to **+ New Module** opens the same menu as *Sync All Files* in the
  Sync tab, for the course on the board. The board reads the course again when a full
  sync ends, also one started from the Sync tab.
- **"Unknown" is plain grey text**, not a filled badge that looked like a button.

### Import keeps the Canvas editor's formatting

- **Strike-through, underline, text and background colour, fonts and font sizes now
  survive `cqs import`** (and the drift diff). The Canvas editor writes these as
  `<span style="...">`, which the importer used to drop. They come back as Pandoc
  markdown that renders to the same HTML: `~~struck~~`, `[text]{.underline}`,
  `[text]{style="color: #e03e2d;"}`.
- **Align and Directionality are kept**: an aligned or right-to-left paragraph becomes a
  `::: {style="text-align: center;"}` div, a heading gets `{style="..."}`.
- **Superscript and subscript import as `x^2^` and `H~2~O`**; they used to come out as
  the literal text `^{2}` and `~{2}`.
- Fix: `<s>`, `<b>` and `<i>` no longer match the start of `<span>`, `<br>` or `<img>`.

## 0.17.0 - 2026-11-06

### One folder, a sandbox and a live course

- **Name your courses in `config.toml` and switch with one word**: `course_id = "live"`
  with a `[courses]` table (`live = 17671`, `training = 74`), or `--course-id training`
  for one run. Each course keeps its own sync map (`.canvas_sync_map.json` for the first,
  `.canvas_sync_map.<id>.json` for the others), so switching never mixes their Canvas ids.
- **"Wrong course" now says how to fix it.** It used to suggest `--force`, which only
  re-renders files and never got past the check. It now shows the `[courses]` table to add.
  A course that is not listed is still refused.
- **The Course Board shows "Wrong course" as a banner** instead of "JSON parse error":
  the error was printed on stdout in front of the board's JSON.
- **Renames and moves update every course's map**, from the Course Board and from a sync.
- New course folders gitignore `.canvas_sync_map*.json`, so every course's map stays out
  of a solo course's repo. Team mode commits and pushes all of them.

### The sync keeps `_order.yml` in step with the folder

- **Every sync now updates each module's `_order.yml`**, also a one-file sync from the
  Course Board: new content files are listed
  last, lines for files that are gone are removed (nothing is deleted in Canvas), and the
  sync logs each change. Lines for files that still exist are never touched, so a manual
  order survives. `PDFs and notes` are only kept if you listed them yourself.
- **A rename keeps its place and its Canvas id**: one dead line plus one new file with the
  same extension is treated as a rename, so Canvas gets an update and not a duplicate.
  Anything less clear is not guessed at. Fixes #55.
- **Syncing a file by its old name syncs the renamed file.** The Course Board shows
  `_order.yml`, so right after a rename it asked for the old name and the sync failed
  with "File not found".
- **In team mode, the `_order.yml` files a sync changed are committed and pushed** with
  the sync map, instead of waiting for the next sync.

### Table styling

- **Tables can look like your course.** Canvas draws tables with its own faint, fixed
  styling. A course can now have the sync draw them instead, with visible stripes,
  lines and header colours: `[tables] style` in `config.toml` chooses the options,
  `--table-*` values on `:root` in `branding.css` the colours.
- **One table can differ from the rest.** A class defined in `branding.css` (a named
  style), or a `::: {.cqs-table stripe="..."}` wrapper, styles a single table and
  overrides the course. `.plain` leaves a table as Canvas draws it.
- **Nothing changes until a course asks.** Without these settings the sync produces
  exactly the HTML it did before, and the `table` rules already in `branding.css`
  still reach study guides only.
- `cqs check` reports options it does not know, values that are not colours, and
  wrappers with no table inside.
- `.hover` is passed on to Canvas as before. The sync cannot draw a hover effect, and
  Canvas's own shows no visible highlight.

### A calendar in VS Code

- **The course schedule and your Outlook calendar side by side.** Tools > Calendar (or
  "Open Calendar") shows `schedule.yaml` next to any number of Outlook calendars, read
  from their published ICS links. Outlook stays read-only, each calendar can be hidden,
  and the ICS address is kept in VS Code's secret storage, not in the course folder.
- **Week, month and course views.** The week runs Monday to Friday with Swedish week
  numbers, and Swedish public holidays are red. The month view scrolls on from one month
  into the next, a mini-calendar on the left jumps to any week, and the course view lists
  every booking, week by week.
- **Book by clicking or dragging** in the week view, snapped to half hours, with title,
  place and a comment (the event's description in Canvas). A recurring booking shows a
  preview with red days and Outlook clashes first, and is written as one entry per
  occasion, so a single occasion can be cancelled on its own.
- **Edit by double-click, right-click or the edit button, and drag to move or stretch.**
  Edits change only that entry in `schedule.yaml`; comments and layout stay. An old
  `days:` series is split into single entries the first time one occasion is changed.
- Nothing in the calendar talks to Canvas: the schedule still reaches Canvas with
  `cqs sync --sync-calendar`, and Outlook with `cqs ics`.

### Fixes

- **Publishing in Canvas sticks.** Publishing or unpublishing in Canvas left
  `canvas.published` in the file behind, and the next sync put the old state back. A
  Course Board refresh now copies Canvas's state into the files, where the two differ.
- **Course Board actions are committed and pushed in team mode.** Deleting, importing,
  publishing or creating a module changed the local files but left them for you to
  commit and push. Each now runs like a sync: it commits and pulls first, holds the sync
  lock, and commits and pushes what it changed ("Deleted by Mirza: Test_page.qmd").
- **A quiz students have answered is no longer doubled.** Canvas locks the questions of
  a New Quiz once it has submissions. The sync then created a copy of every question and
  left the old one, so the quiz had each question twice. A locked question is now left
  as it is, and the sync warns once and names the locked ones.
- **An imported file is not uploaded again.** Importing a file from Canvas (Course Board
  or `cqs import`) did not record it in the sync map, so the next sync uploaded a second
  copy and added it to the module next to the original.
- **External links without `https://` are no longer added again on every sync.** Canvas
  stores `mechanics.ju.se` as `http://mechanics.ju.se`, and the sync compared the raw
  strings, so it never found the existing link.
- **Imported file names are decoded**: `L1+Fj%C3%A4drar.pdf` is saved as `L1 Fjädrar.pdf`.

### Tooling

- **`cqs --version` shows which build runs**: a build from `dev-deploy.ps1` reads
  `0.16.0+b6eb056 (feat/x)`, with `modified` if it had uncommitted changes. A release
  install shows the bare version.
- **`cqs` works in VS Code terminals without restarting VS Code.** The extension puts
  the install's `bin` folder on PATH for its terminals. `update.ps1` also adds it to the
  user PATH, as `install.ps1` does, and `dev-deploy.ps1` no longer stops on Node's
  deprecation warning when installing the extension.

## 0.16.0 - 2026-11-03

### Renders no longer happen in the course folder

- **Quarto renders in a mirror of the course under the temp folder**, not next to the
  source. Dropbox, OneDrive and VS Code no longer see the `tmp-*` files, so they cannot
  lock them, and nothing is left behind in the course when a render fails. The mirror is
  hard links (instant, no extra space), made once per sync and removed at the end. If it
  cannot be made, the render happens in place as before.
- **A PDF that Quarto wrote is used even if Quarto then exits with an error.** Quarto
  fails when only its cleanup cannot delete a locked folder (os error 32), after the PDF
  is finished; that used to throw the PDF away.
- **A study guide whose PDF fails to render or upload keeps its old PDF in Canvas.** The
  unused-file cleanup at the end of the sync used to delete it, leaving the course with no
  PDF until the next successful render.

### Team mode: no committing by hand

- **The sync commits your changes itself**, new and deleted files included, then pulls
  your colleagues' work in under yours and pushes. It used to refuse to run with
  uncommitted or unpushed changes. The only thing that stops it now is a **merge
  conflict**: it names the files, keeps your commit on your computer, and syncs nothing.
- **Leftover changes to the sync map after a sync are gone.** Uploaded files record when
  they were synced, and the Course Board no longer writes the map when it refreshes.
- **Deleting a file in the Course Board removes it from the module's `_order.yml`**, so
  the board no longer warns that the order file lists a file that does not exist.
- **A study guide's PDF shows with its guide** in the Course Board instead of as "Not in
  order". The sync no longer records the rendered PDF as a source file of its own.

### Course Board: the publish toggle sticks ([#48](https://github.com/JonssonLogic/CanvasQuartoSync/issues/48))

- **Publish/Draft on an item now writes `canvas.published` into its file** (`.qmd` or
  `.json` quiz), as well as changing Canvas. Before, only Canvas changed, and the next
  Sync quietly put the old state back. Only that one line in the frontmatter is
  touched; comments and key order stay. A study guide's PDF row writes
  `canvas.pdf.published`.
- **PDFs, ZIPs and other plain files** are published when they are first added, and after
  that a sync leaves their state alone. Unpublishing a handout in the board lasts.
- A sync that changes an item's published state says so in the log
  (`Published: …` / `Unpublished: …`).

### `cqs ics`: the schedule in Outlook

- **`cqs ics`** writes `schedule.yaml` as an iCalendar file (`<course_code>.ics`).
  **`cqs ics --publish`** also puts it on a secret GitHub gist and prints an address that
  never changes. Subscribe to it once in Outlook, Google or Apple Calendar; after that,
  editing `schedule.yaml` and publishing again is the whole update.
- Event ids are stable, so an unchanged event stays the same event, and a moved or removed
  one moves or disappears in the subscribed calendar. No duplicates, unlike the Canvas
  calendar sync.
- Optional `[ics]` table in `config.toml`: `name`, `file`, and `gist` (written by the first
  publish).

### Preview: comments that work, and MDViewer's rendering

- **Comment highlights show up** even when the commented text spans bold, links, math or
  table cells. Comments are anchored in the source instead of searched for in the
  rendered page, so Hide/Show comments has something to toggle.
- A comment popup and a comment panel, which also lists orphaned comments (whose text
  is gone). Right-click an entry for *Go to comment* and *Delete comment*.
- Comments on links open with a right-click; a left click inside a link follows it.
- Saving a comment goes through the open editor, so it is not lost when the file has
  unsaved changes. A comment whose context contains `-->` no longer breaks the comment
  block.
- From MDViewer: definition lists, LaTeX in figure captions, the Swedish "AI:n" fix for
  directives, and a highlighted raw source view.

### Courses in a subfolder, and YH courses

- **The Course Board opens on a course in a subfolder.** It used to read `config.toml`
  from the workspace root only. It now takes the course of the active file, else the
  root, else the one course under it, and asks when there are several.
- **Sync this file works from any workspace.** It uses the nearest folder above the file
  that holds a `config.toml`, the same rule as `cqs`. Sync All uses the active file's
  course.
- **Study guides for yrkeshögskola courses**: `yh = true` in `config.toml` (or
  `canvas.preprocessor: yh` in the guide) gives Yh-poäng on the cover, IG/G/VG grade
  cards taken from the table header, and a teacher table with optional photo, link and
  e-mail.

## 0.15.0 - 2026-10-21

### Course Board, and module order without `NN_` prefixes

The VS Code panel *Module Structure* is now the **Course Board**, the main place to work
on a course. A course's module order no longer has to live in its file names.

#### Order files

- New courses list their modules in **`_modules.yml`** at the course root, one folder
  per line, top to bottom. `- Folder: Name in Canvas` gives a module a different name.
- Each module folder can have an **`_order.yml`** listing its items in order.
- A folder is a module only if `_modules.yml` lists it, so `graphics/` and drafts stay out.
- Inside a module, a file with a `canvas.type` (or a quiz) is included without being
  listed, and goes last. A new page needs no bookkeeping. PDFs, plain notes and images
  are synced only when `_order.yml` lists them, so a quiz description file can no longer
  turn into a page by accident. Names starting with `_` stay out unless listed.
- File and folder names are plain: `Welcome.qmd`, not `01_Welcome.qmd`. Reordering never
  renames anything and never breaks a link.
- **Several teachers**: both files are one entry per line, with one order file per
  module, so people working in different modules never touch the same file. The files
  are marked `merge=union` in `.gitattributes`, so a git merge never stops on them, and
  the tool reads a merged file tolerantly: a duplicate line keeps its first place, an
  entry whose file is gone is skipped with a warning, and unlisted content is added at
  the end.
- Courses with `NN_` prefixes keep working exactly as before.

#### Course Board (VS Code)

- **Drag to reorder** modules (by the handle) and items (by the row), or drag an item
  into another module. This rewrites the order files, and for a move also the file's
  folder, the links that point at it, and its sync map entry. Nothing reaches Canvas
  until the next sync.
- Shows the course **in the order a sync will produce**, with Canvas-only modules and
  items slotted in after what they follow in Canvas.
- **Opens even without Canvas.** A missing `config.toml`, `course_id` or token, a refused
  token, an unknown course or no network used to replace the panel with
  "Python exit 1: ...". Now the local course is shown under a banner that says what is
  wrong and what to do, with **Open config.toml** and **Retry**.
- **Config** button in the header opens `config.toml`, or offers to create one.
- A local module that Canvas does not have yet appears in its place, marked
  *Not in Canvas yet*, with **Create in Canvas ↑**. Every module has **Sync all ↑**.
  (These used to sit in a "Local Only (no Canvas module)" list with no way to sync them.)
- Files in a module folder that the sync skips are listed under the module with
  **+ Add**. Folders with content that are not in the course offer **Add to course**.
- `+ New` items and modules, and imports from Canvas, use plain names and are added to
  the order files in a course that has them.
- An `NN_` course gets a banner and a one-time prompt per session (with *Don't ask
  again*) offering **Preview conversion**.
- The command is *Open Course Board* (`cqs.openCourseBoard`). The old
  `cqs.showModuleStructure` still works, so existing keybindings keep working.

#### Converting a course: `cqs migrate`

- `cqs migrate --dry-run` lists what would change; `cqs migrate` does it. The Course
  Board runs the same thing after showing the preview.
- Removes the `NN_` prefix from module folders and the files directly in them (a name
  that is already taken keeps its prefix), and writes `_modules.yml` and `_order.yml` in
  the current order.
- Rewrites links and paths that point at a renamed file in every text file of the
  course, including `#anchors` and project-root links (`/Folder/file.qmd`).
- Moves sync map entries and drift snapshots with their files, so every Canvas id is
  kept. Canvas sees the same module names and item titles.
- A file that was ignored for lacking a prefix but has a `canvas.type` gets a leading
  `_`, so it stays out of Canvas as before.
- Refuses to run with uncommitted changes, so the conversion is one commit of its own
  (`--allow-dirty` overrides). Local only; never contacts Canvas.

#### Sync

- **Modules are placed in Canvas in local order.** Before, a module created by a sync
  stayed wherever Canvas appended it. Modules that exist only in Canvas keep their place.
  This applies to `NN_` courses too.
- **An item moved to another module folder leaves its old module.** It is added to the
  new module and taken out of the old one, so a move does not leave a duplicate. Only
  the course's own modules are touched, and only pages, assignments, quizzes and files.
  This applies to `NN_` courses too: if a page was also added by hand to a second module
  of the course, the next sync removes that copy.
- Syncing one file into a module Canvas does not have yet creates the module in its
  place, not at the end.
- `--module-structure` always prints a document. Without a Canvas connection it holds
  the local course and a `problems` list instead of exiting with 1.

#### Checking content

- `cqs check` says why a file with `canvas:` metadata would be skipped: a folder not in
  `_modules.yml`, a leading `_`, a missing `NN_` prefix in an older course.
- Problems in `_modules.yml` and `_order.yml` are reported: entries whose file is gone,
  git conflict markers, a file that is not a list.
- An `NN_` course gets a note (not a warning) at the end of `cqs check` pointing to
  `cqs migrate`.

#### New courses and imports

- `cqs init` starts a course with an empty `_modules.yml` and the `.gitattributes`
  lines. The example module is `Introduction/Welcome.qmd`.
- `cqs import` into a new folder writes order files. Importing into a folder that
  already holds an `NN_` course keeps using prefixes.

#### For AI assistants

- The `canvas-content` skill and the course `CLAUDE.md` describe both layouts and how to
  tell them apart, and tell assistants not to run `cqs migrate` unless asked. Run
  `cqs kit update` in a course folder to get them.
