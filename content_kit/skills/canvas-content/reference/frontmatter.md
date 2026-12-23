# Frontmatter reference

Every `canvas.*` setting, by content type. Settings not listed here are **ignored** by
the sync - a misspelling fails silently, so run the validator.

## Where the title goes

| Content type | Title source |
|---|---|
| page, assignment, study_guide, subheader, external_url | top-level `title:` in the frontmatter |
| quiz, new_quiz | `canvas.title` |

If there's no title at all, the filename is used, with an `NN_` prefix stripped if it has one.
Putting `title:` at the top level of a quiz file does **not** work - it is ignored.

## Shared by every module item

| Key | Type | Default | Notes |
|---|---|---|---|
| `type` | string | - | Selects the handler. See the table in SKILL.md |
| `published` | bool | `false` (subheaders: `true`) | Visible to students. Quizzes and pages default to unpublished |
| `indent` | int | `0` | Indent level in the module list, `0`-`5` |
| `completion_requirement` | string or `{min_score: N}` | - (Canvas keeps what it has) | What a student must do to complete the item: `must_view`, `must_mark_done`, `must_contribute` (pages), `must_submit` or `{min_score: N}` (assignments, quizzes), or `none` to remove one. Not on subheaders. See "Module settings" below |

## Module settings (`_module.yml`)

A module folder may hold `_module.yml` with settings for its Canvas module. It is not a
content file and never syncs as an item. Only what a file declares is sent: a module
without `_module.yml`, or an item without `completion_requirement`, keeps what Canvas has.

```yaml
require_sequential_progress: true
completion_requirements:
  Kursplan.pdf: must_view
```

| Key | Type | Default | Notes |
|---|---|---|---|
| `require_sequential_progress` | bool | - (Canvas keeps what it has) | Students must complete the requirements in order; every item after an unmet requirement is locked. Needs at least one item with a requirement |
| `completion_requirements` | map | - | File name in this folder -> requirement, for items without frontmatter (PDFs, ZIPs). An item's own `completion_requirement` wins |
| `exam` | map | - | Makes the module an exam sitting under Safe Exam Browser. Its keys are below. `cqs exam new` writes it; don't write one by hand |

### Exam sittings (`exam:` in `_module.yml`)

A sitting is one module folder: the start page first, then the New Quiz with
`completion_requirement: must_submit`, then the receipt page, which links `seb:quit`
(`[Avsluta SEB](seb:quit)`). The sync writes `seb:quit` as the sitting's own quit URL.
`seb:quit` belongs on that one page and nowhere else: anywhere else it is a way out of SEB.

| Key | Type | Default | Notes |
|---|---|---|---|
| `kind` | string | `exam` | `exam`, `re-exam` or `dry-run` |
| `quit_token` | string | - (required) | Random lowercase letters and digits; makes the sitting's quit URL. Never change it once the `.seb` file exists |
| `quit_password` | string | - | Closes SEB in an emergency, such as `kolv42`. Only for the exam supervisor. `""` for none. Its hash is in the `.seb` file, which must be made again after a change |
| `seb_file` | string | - | The `.seb` file `cqs exam seb` writes into the sitting folder |
| `also_allow` | list | `[]` | More pages SEB may open, such as a formula sheet. Paths from the sitting folder. The `.seb` file must be made again after a change |
| `computers` | string | as `[exam]` below | `own`, `loan` or `both`: what the students write on. The guides for the students and the supervisor describe it |
| `credits` | string or number | as `credits` in `config.toml` | The credits on the cover sheets, such as `4 hp`, for an exam on a part of the course. A number alone gets the unit of the course's |
| `room` | string | unset | Where the exam is. This and the rest down to `contact_phone` are for the papers to hand out, which have a dotted line where one is empty |
| `students` | string or number | unset | How many students |
| `extended_time` | string | unset | Who has extended writing time, or a sentence such as `"No student has extended writing time."` |
| `pass_points` | number | unset | The points needed to pass |
| `class` | string | unset | The class. This and the next three are only for a school's own form for the cover sheet: the three PDFs do not have them |
| `pages` | string or number | unset | How many pages the exam has |
| `grade_4` | number | unset | The points needed for grade 4. An exam with `pass_points`, but neither this nor `grade_5`, is pass or fail only, and the form leaves the other grades out |
| `grade_5` | number | unset | The points needed for grade 5 |
| `examiner` | string | as `[exam]` below | The examiner, when this exam has another one than the rest of the course |
| `contact` | string | as `[exam]` below | Whom the exam supervisor calls, when it is somebody else for this exam |
| `contact_phone` | string | as `[exam]` below | That person's phone number. In quotes: YAML reads one as something else. A sitting with a `contact` of its own needs this too |
| `state` | string | `open` | `open` or `closed`. `cqs exam close` sets `closed` |

What holds for every sitting of the course is set in `config.toml`, under `[exam]` and
`[seb]`. All of it is optional. `contact`, `contact_phone`, `examiner`, `guide_templates`,
`link_page` and `login_hosts` hold for the sittings there are too, unless a sitting has a contact
person or an examiner of its own; the others only fill in new ones. Change `[exam]` with
`cqs exam defaults`, such as `cqs exam defaults --start 08:00`, or let the teacher use *Defaults
for new exams* in the Exams panel. After an edit by hand, the next sync may send every page and
quiz in the course again. In a `.toml` file a line belongs to the nearest `[section]` above it, so add a setting below its
own heading. The school's logo on the cover sheet is under `[branding]`: `logo` is an image in
the course folder, and `logo_text` the line under it.

| Key | Type | Default | Notes |
|---|---|---|---|
| `access_code` | bool | `false` | `[exam]`. `true` gives each new sitting's quiz a random access code, such as `kugghjul-moment-538`. The code itself is `canvas.access_code` in the quiz file; never reuse one from an earlier sitting |
| `computers` | string | `both` | `[exam]`. What the students write on: `own`, `loan` or `both` |
| `contact` | string | unset | `[exam]`. Whom the exam supervisor calls, e.g. `"Anna Berg"`. It is in the supervisor's guide and on the cover sheet; without it there is a line to fill in by hand |
| `contact_phone` | string | unset | `[exam]`. That person's phone number, e.g. `"070-174 06 05"`. Not used for a sitting with another `contact` |
| `examiner` | string | unset | `[exam]`. The examiner's name, for the cover sheet |
| `guide_templates` | string | `_exam_templates` | `[exam]`. The folder with the course's own texts for the guides and the cover sheet, and the school's Word form for the cover sheet. Several courses can share one: `"../Exam templates"` |
| `link_page` | string or `false` | the front page | `[exam]`. Where `cqs exam seb` and `cqs exam link` put the box with the `.seb` download link (path from the course folder). `false`: nowhere, the teacher always hands out the file another way |
| `start` | string | unset | `[exam]`. When a new sitting's quiz opens, e.g. `"08:00"` |
| `end` | string | unset | `[exam]`. When it closes |
| `ip_filter` | string or list | unset | `[exam]`. The exam room's networks, as for a quiz |
| `calculator_type` | string | unset | `[exam]`. `none`, `basic` or `scientific` |
| `file_prefix` | string | `course_code` | `[exam]`. What `.seb` file names begin with |
| `login_hosts` | string or list | unset | `[seb]`. The hosts the institution's login passes through, which SEB must let through |

When the sync changes the requirements of a **published** module, students who already
got past them keep that access until the teacher runs `cqs relock "<module>"`. That is
the teacher's call, like the sync itself: mention it, never run it.

## page

| Key | Type | Default | Notes |
|---|---|---|---|
| `front_page` | bool | `false` | Makes this the course home page and sets the course to show it. A front page cannot be unpublished - see gotchas.md |

## assignment

| Key | Type | Default | Notes |
|---|---|---|---|
| `points` | number | `0` | Points possible |
| `due_at` | ISO 8601 | unset | e.g. `"2026-03-15T23:59:00"` (course-local). Removing the key **clears** the date in Canvas |
| `unlock_at` | ISO 8601 | unset | Available from |
| `lock_at` | ISO 8601 | unset | Available until |
| `grading_type` | string | Canvas default | `points`, `percentage`, `pass_fail`, `letter_grade`, `gpa_scale`, `not_graded` |
| `submission_types` | list | `[online_upload]` | `online_upload`, `online_text_entry`, `online_url`, `media_recording`, `student_annotation`, `none`, `external_tool`, `on_paper` |
| `allowed_extensions` | list | `[]` | Only with `online_upload`, e.g. `[pdf, zip]` |
| `omit_from_final_grade` | bool | `false` | Graded but excluded from the final grade |
| `hide_in_gradebook` | bool | `false` | No gradebook column at all. Canvas requires `points: 0` (or unset); the sync sets `omit_from_final_grade` for you. Removing the key puts the column back |
| `group_assignment` | bool | `false` | Marks this as group work. Without `group_set`, the sync **prompts interactively** and writes your answer back into this file |
| `group_set` | string | unset | Name of an existing Canvas group set. Must already exist in the course |
| `rollup` | block | unset | Derive this assignment's grade from several others. Nested settings below |

Nested under `rollup:`

| Key | Type | Default | Notes |
|---|---|---|---|
| `requires` | list | **required** | Paths to the assignments that must be passed, relative to **this file** - the same rule as links in the body |
| `pass_at` | number | `1` | Score at or above which a requirement counts as passed. A `pass_fail` requirement counts on `complete` regardless, and an excused one always counts |

A rollup is for the case where a student records system wants **one** result but
teaching wants **several** assignments. Declaring it here marks this assignment
for every student who has passed all of `requires`. Nothing else is graded, and
a grade is only ever raised, never withdrawn.

It is not applied by a sync. Run `python rollup.py <content_root> --status` to
see who qualifies and `--apply` to mark them. A course may declare as many
rollups as it likes, each in the frontmatter of its own target.

## study_guide

Renders twice: an HTML Canvas page in its own module, plus a PDF uploaded to another.
See study-guide.md for the preprocessor and required `config.toml` keys.

| Key | Type | Default | Notes |
|---|---|---|---|
| `front_page` | bool | `false` | As for pages |
| `preprocess` | bool | `false` | Expand plain markdown into dual-format HTML/PDF content |
| `preprocessor` | string | unset | `yh` for a YH course: Yh-poäng and IG/G/VG. `yh = true` in config.toml does the same for every study guide. See study-guide.md |
| `pdf` | block | - | Nested settings below |

Nested under `pdf:`

| Key | Type | Default | Notes |
|---|---|---|---|
| `target_module` | string | current module | Module that receives the PDF. Created if missing |
| `filename` | string | `<title>.pdf` | Filename uploaded to Canvas |
| `title` | string | the filename | Module item label |
| `published` | bool | `false` | Whether the PDF item is visible |

## subheader

No settings beyond the shared three. The file body is ignored - only the title,
`published`, and `indent` are used. `.md` files work here as well as `.qmd`.

## external_url

The file body is ignored entirely; only frontmatter is read.

| Key | Type | Default | Notes |
|---|---|---|---|
| `url` | string | **required** | Full URL including `https://` |
| `new_tab` | bool | `false` | Open in a new browser tab |

## quiz (Classic engine)

| Key | Type | Default | Notes |
|---|---|---|---|
| `title` | string | filename | Quiz title |
| `quiz_type` | string | `practice_quiz` | `practice_quiz`, `assignment` (graded), `graded_survey`, `survey` |
| `description` | string | unset | Inline HTML/text intro |
| `description_file` | string | unset | Path to a `.qmd` rendered as the description. Must not be a module item itself: no `canvas.type`, not listed in `_order.yml`, and no `NN_` prefix in an `NN_` course |
| `due_at` / `unlock_at` / `lock_at` | ISO 8601 | unset | As for assignments |
| `shuffle_answers` | bool | `false` | Randomise answer order |
| `show_correct_answers` | bool | Canvas default | Classic only |
| `allowed_attempts` | int | `1` | `1` = single, `-1` = unlimited, `N` = N attempts |
| `time_limit` | int | unset | **Minutes** on Classic |
| `one_question_at_a_time` | bool | `false` | Show one question per screen |
| `cant_go_back` | bool | `false` | No effect unless `one_question_at_a_time` is true |
| `access_code` | string | unset | Password required to start. In quotes if it is digits. Removing the key does **not** remove the code in Canvas; on a New Quiz `access_code: ""` does |
| `ip_filter` | string or list | unset | Only these IPv4 addresses may take the quiz. Comma-separated string or YAML list of single addresses, ranges `a-b`, or CIDR blocks, e.g. `ip_filter: "193.10.0.1-193.10.255.255"`. Ranges are sent to Classic as the CIDR blocks covering them. Removing the key does **not** lift the filter in Canvas - clear it there by hand |
| `omit_from_final_grade` | bool | `false` | Excluded from the final grade. Needs `quiz_type: assignment` or `graded_survey` - other types never reach the gradebook |

A classic quiz cannot be hidden from the gradebook; see [gotchas](gotchas.md).

## new_quiz (New Quizzes engine)

Accepts every shared quiz key above (`title`, dates, `shuffle_answers`,
`allowed_attempts`, `time_limit`, `one_question_at_a_time`, `cant_go_back`,
`access_code`, `ip_filter`) with one difference: **`time_limit` is in seconds**, not minutes.
`quiz_type`, `description`, `description_file`, and `show_correct_answers` are
Classic-only and do nothing here.

"Detect multiple sessions" is not exposed by the public New Quizzes API, so it
must be switched on by hand in Canvas. A re-sync never sends it: the sync
PATCHes only the `quiz_settings` fields whose keys appear in the frontmatter,
not the whole settings object, so the hand-made setting is not overwritten.

| Key | Type | Default | Notes |
|---|---|---|---|
| `quiz_engine` | string | - | JSON files only: set to `new` to select this engine |
| `ip_filter` | string or list | unset | Only these IPv4 addresses may take the quiz, e.g. `ip_filter: "193.10.0.1-193.10.255.255"`. Same syntax as Classic (addresses, ranges `a-b`, CIDR; string or list), sent as address ranges. Removing the key does **not** lift the filter in Canvas |
| `points` | number | unset | The total in the gradebook. Canvas does not add up the questions, so write what they are worth together. See [gotchas](gotchas.md) |
| `instructions` | string | unset | Shown before the quiz starts |
| `shuffle_questions` | bool | `false` | Randomise question order |
| `calculator_type` | string | `none` | `none`, `basic`, `scientific` |
| `score_to_keep` | string | `highest` | `highest`, `latest`, `average`, `first`. Required by Canvas whenever multiple attempts are enabled |
| `cooling_period_seconds` | int | unset | Enforced wait between attempts. No effect unless `allowed_attempts` is more than 1 or `-1` |
| `grading_type` | string | `points` | Same values as assignments. Leave at `points` unless you have a reason - it is what makes autograding work |
| `omit_from_final_grade` | bool | `false` | Excluded from the final grade |
| `hide_in_gradebook` | bool | `false` | Hidden from the gradebook. Canvas requires `omit_from_final_grade: true` **and** points to be 0 - which on a New Quiz includes every question needing `points_possible="0"`. See [gotchas](gotchas.md) |
| `result_view` | block | unset | What students see after submitting; nested settings below |

Nested under `result_view:` - `restricted` is the master switch; when it is `false`
Canvas shows everything regardless of the rest.

| Key | Type | Notes |
|---|---|---|
| `restricted` | bool | Hide results from students |
| `show_questions` | bool | Show question text in results |
| `show_student_responses` | bool | Show what the student answered |
| `show_responses_frequency` | string | `always`, `once_per_attempt`, `after_last_attempt`, `once_after_last_attempt`. Needs `show_student_responses` |
| `show_responses_at` | ISO 8601 | Start showing responses at this time |
| `hide_responses_at` | ISO 8601 | Stop showing responses at this time |
| `show_correctness` | bool | Mark answers right/wrong |
| `show_correctness_frequency` | string | `always`, `after_last_attempt`. Needs `show_correctness` |
| `show_correctness_at` | ISO 8601 | Start showing correctness |
| `hide_correctness_at` | ISO 8601 | Stop showing correctness |
| `show_correct_answers` | bool | Reveal the correct answer |
| `show_feedback` | bool | Show per-question feedback comments |
| `show_points_awarded` | bool | Show points earned |
| `show_points_possible` | bool | Show points available |

Example:

```yaml
---
canvas:
  type: new_quiz
  title: "Beam Bending Concepts"
  published: true
  points: 10
  time_limit: 1800          # seconds = 30 minutes
  allowed_attempts: -1
  score_to_keep: highest
  result_view:
    restricted: true
    show_questions: true
    show_student_responses: true
    show_responses_frequency: after_last_attempt
    show_correctness: false
    show_points_awarded: true
---
```

## Dates

Use ISO 8601 and **write the time students should see**:

```yaml
due_at: "2026-03-15T23:59:00"     # 23:59 course-local, all year round
```

A time with no `Z` and no offset is read as **course-local wall clock** and
converted to the right UTC instant at sync time, so daylight saving is handled for
you. Prefer this form - it is the one that keeps a weekly 23:59 deadline at 23:59
in every week of the semester.

Adding `Z` or an offset still means exactly what it says, and is passed through
untouched:

```yaml
due_at: "2026-03-15T22:59:00Z"        # an exact UTC instant
due_at: "2026-03-15T23:59:00+01:00"   # an exact instant, stated as an offset
```

Avoid hardcoding an offset unless you mean it: `+02:00` is simply wrong for the
half of the year Sweden is on `+01:00`, and a fixed `...Z` deadline shifts by an
hour when the clocks change. See `gotchas.md`.

### Accepted spellings

All of these are read as course-local time:

| Written | Means |
|---|---|
| `"2026-08-17T09:00:00"` | 09:00:00 - **use this one** |
| `"2026-08-17 09:00:00"` | same, space instead of `T` |
| `"2026-08-17T09:00"` | 09:00:00, seconds default to zero |
| `"2026-08-17"` | **midnight (00:00)** - see below |

**A bare date means the START of that day.** `due_at: "2026-08-17"` is a deadline at
00:00 on the 17th, which is almost never what is wanted - write
`"2026-08-17T23:59:00"` for end of day. `check_content` warns about this on `due_at`
and `lock_at`. It stays quiet for `unlock_at`, where "available from the 17th"
genuinely does mean midnight.

**Quoting is optional but recommended.** Unquoted values work fine; quoting just
reads consistently with the JSON quiz format, where quotes are mandatory.

**Removing a date key clears it in Canvas** - the local file is the source of
truth, so an omitted `due_at` means "no due date", not "leave whatever is there".

### Where the timezone comes from

`timezone` in `config.toml` if set, otherwise the Canvas course's own setting. Either
way the sync converts correctly.

The difference shows up in `check_content`, which runs **offline** and so can only see
`config.toml`. Without a `timezone` there it cannot check local times at all, and the
daylight-saving warnings below never fire. If you want those checks, set it:

```toml
timezone = "Europe/Stockholm"
```

With it set, `check_content` flags the two times daylight saving makes strange: an
hour that never happens (clocks jump forward) and one that happens twice (clocks go
back).
