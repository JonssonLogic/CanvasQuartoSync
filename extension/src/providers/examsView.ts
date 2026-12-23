// ── Exams panel: the page ───────────────────────────────────────────
//
// Data in, HTML out. Nothing here touches VS Code, so the page can be drawn
// and looked at in any browser. What a sitting's state is and what comes next
// is decided in handlers/exam_status.py, where it is tested.

export interface ExamProblem {
  level: 'error' | 'warning' | 'info';
  message: string;
  file?: string;
  code?: string;
  action?: string;
}

export type GuideId = 'student' | 'supervisor' | 'cover';

/**
 * A field of the forms for settings. handlers/exam_forms.py decides which there are, and checks what
 * is typed in them. `hint` is what holds while the field is empty. `fill`: a link's words, and the
 * text that it writes in the field.
 */
export interface Field {
  name: string;
  label: string;
  value: string;
  kind: 'text' | 'time' | 'number' | 'choice' | 'check';
  note: string;
  hint: string;
  choices: [string, string][];
  group: string;
  needed: boolean;
  fill: [string, string] | null;
}

/**
 * One of the PDFs to hand out. `whose` text it is made from: `text` is that file's path. `blanks`
 * are the settings of the sitting that are not written yet, dotted lines on the paper.
 */
export interface Guide {
  id: GuideId;
  label: string;
  pdf: string | null;
  current: boolean;
  problem: string;
  whose: 'sitting' | 'course' | 'tool';
  blanks: string[];
  text: string | null;
}

/**
 * The cover sheet as a Word file, on the school's own `form`. One that is `edited` by hand is
 * never written over unasked, so it may no longer be `current`.
 */
export interface WordFile {
  file: string | null;
  current: boolean;
  edited: boolean;
  problem: string;
  blanks: string[];
  form: string;
}

/** One of the five states, and what it takes to get there. `done` is null for what only the teacher can know. */
export interface TrackState {
  id: string;
  label: string;
  about: string;
  todo: { text: string; done: boolean | null }[];
}

export interface Sitting {
  dir: string;
  name: string;
  kind: 'exam' | 're-exam' | 'dry-run';
  state: 'draft' | 'synced' | 'ready' | 'open' | 'closed';
  state_text: string;
  track: TrackState[];
  when: string;
  start: string;
  end: string;
  phase: 'before' | 'during' | 'after' | null;
  minutes: number | null;
  computers: string;
  next: string | null;
  steps: string[];
  hint: string;
  problems: ExamProblem[];
  canvas_problems: string[];
  /** `boxed`: the pages with the download box. `page`: where it would go, or `no_page` why there is none. */
  seb: {
    file: string | null; exists: boolean; fits: boolean; linked_by: string[]; link: string;
    boxed: string[]; page: string | null; no_page: string; offer_link: boolean;
  };
  /** The quiz has its address in Canvas, so the SEB file can be made. */
  make_seb: boolean;
  guides: Guide[];
  /** null: the course has no form. */
  word: WordFile | null;
  /** Some paper is missing or out of date, and can be made. */
  make_guides: boolean;
  /** The settings it has of its own. Empty for a closed sitting. */
  form: Field[];
  files: { role: string; path: string }[];
  quiz: string | null;
  sync_files: string[];
  module_id: number | null;
  quiz_url: string;
  access_code: string;
  control_word: string;
  quit_password: string;
}

export interface ExamStatus {
  connected: boolean;
  course_name: string;
  problems: ExamProblem[];
  elsewhere: ExamProblem[];
  sittings: Sitting[];
  new: {
    possible: boolean;
    why_not: string;
    start: string;
    end: string;
    access_code: boolean;
    computers: string;
    computers_choices: [string, string][];
    language: 'swedish' | 'english';
  };
  /** The settings the course has for its exams. */
  defaults: Field[];
}

/** What the last command said, shown on the sitting's card until it is dismissed. */
export interface CardResult {
  ok: boolean;
  title: string;
  text: string;
  rules?: { expression: string; why: string }[];
  self_test?: { url: string; want: string; got: string; why: string }[];
}

/**
 * A button for each step exam_status.py can name (STEPS there; a unit test
 * compares the two). `local`: works without a connection to Canvas.
 */
const STEPS: Record<string, { label: string; title: string; local?: boolean }> = {
  write: { label: 'Write the questions', title: 'Open the quiz file', local: true },
  sync: { label: 'Sync sitting', title: 'Sync the files of this sitting, and nothing else in the course' },
  seb: { label: 'Build SEB file', title: 'Write the .seb file, which starts Safe Exam Browser with this exam' },
  sync_pages: { label: 'Sync the download page', title: 'Sync the page that links the .seb file; the file is uploaded with it' },
  open: { label: 'Open sitting', title: 'Publish the module, its pages and the quiz' },
  relock: { label: 'Re-lock', title: 'Hold every student to the module\'s requirements again, after a change to them' },
  close: { label: 'Close sitting', title: 'Delete the module and its pages in Canvas, and keep the quiz. Shows what will happen first.' },
  sync_course: { label: 'Sync the course', title: 'The sync menu: Sync All Files' },
  results: { label: 'Release results', title: 'Open the quiz file, where result_view decides what students see', local: true },
  sync_quiz: { label: 'Sync the quiz', title: 'Sync the quiz file' },
};

const KINDS: Record<string, string> = { exam: 'Exam', 're-exam': 'Re-exam', 'dry-run': 'Dry run' };

/** The folder name the form suggests; the date is added to it. */
const NAMES: Record<string, Record<string, string>> = {
  swedish: { exam: 'Tentamen', 're-exam': 'Omtentamen', 'dry-run': 'Provkörning' },
  english: { exam: 'Exam', 're-exam': 'Re-exam', 'dry-run': 'Dry run' },
};

/** The section of the user guide this panel belongs to. */
export const GUIDE_URL = 'https://github.com/JonssonLogic/CanvasQuartoSync/blob/main/Guides/'
  + 'Canvas_Sync_User_Guide.md#exam-sittings-under-safe-exam-browser-exam-in-_moduleyml';

export function esc(s: unknown): string {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

/** One of VS Code's own icons. The text next to it always says the same thing. */
function ci(name: string): string {
  return '<i class="codicon codicon-' + name + '" aria-hidden="true"></i>';
}

/** Attributes of something to press: the page script posts them to the panel. */
function act(name: string, data: Record<string, string> = {}): string {
  return ' data-act="' + name + '"'
    + Object.entries(data).map(([k, v]) => ' data-' + k + '="' + esc(v) + '"').join('');
}

function button(label: string, attrs: string, cls = 'secondary', title = '', disabled = false): string {
  return '<button class="btn ' + cls + '"' + attrs + (title ? ' title="' + esc(title) + '"' : '')
    + (disabled ? ' disabled' : '') + '>' + label + '</button>';
}

function link(label: string, attrs: string, title = ''): string {
  return '<a href="#" role="button"' + attrs + (title ? ' title="' + esc(title) + '"' : '') + '>' + label + '</a>';
}

function plural(n: number, word: string): string {
  return n + ' ' + word + (n === 1 ? '' : 's');
}

// ── Parts of a card ─────────────────────────────────────────────────

/** Where the sitting is on its way from draft to closed: a check, a dot, or a ring, each with a tooltip. */
function progress(s: Sitting, key: string): string {
  const now = s.track.findIndex(t => t.id === s.state);
  return '<ol class="progress" aria-label="State: ' + esc(s.state_text) + '">' + s.track.map((t, i) => {
    const cls = i < now ? 'done' : i === now ? 'now' : 'todo';
    const icon = i < now ? 'check' : i === now ? 'circle-filled' : 'circle-outline';
    const id = 'tip-' + key + '-' + t.id;
    return '<li class="' + cls + '"' + (i === now ? ' aria-current="step"' : '') + '><span class="state" tabindex="0" '
      + 'aria-describedby="' + id + '">' + ci(icon) + ' <span>' + esc(t.label) + '</span></span>'
      + '<div class="tip" role="tooltip" id="' + id + '">' + tip(t, i - now) + '</div></li>';
  }).join('') + '</ol>';
}

/** A state's tooltip: what the state means and, `ahead` of where the sitting is, all it takes to get there. */
function tip(t: TrackState, ahead: number): string {
  let h = '<p>' + esc(t.about) + '</p>';
  if (ahead === 0) h += '<p><b>The sitting is here now.</b></p>';
  if (ahead <= 0 || !t.todo.length) return h;
  const marks = { true: ['check', 'Done'], false: ['circle-outline', 'Not done'], null: ['question', 'Check yourself'] };
  h += '<p><b>To get here:</b></p><ul>' + t.todo.map(item => {
    const [icon, word] = marks[String(item.done) as keyof typeof marks];
    return '<li class="' + word.toLowerCase().replace(' ', '-') + '">' + ci(icon) + '<span><span class="sr">' + word + ': </span>'
      + esc(item.text) + '</span></li>';
  }).join('') + '</ul>';
  if (t.todo.some(item => item.done === null)) {
    h += '<p class="dim">' + ci('question') + ' Nothing here can see whether this is done, so check it yourself.</p>';
  }
  return h;
}

function stepButtons(s: Sitting, connected: boolean): string {
  const ids = [...(s.next ? [s.next] : []), ...s.steps.filter(id => id !== s.next)];
  const html = ids.filter(id => STEPS[id]).map(id => {
    const step = STEPS[id];
    const off = !connected && !step.local;
    return button(step.label, act('step', { step: id, dir: s.dir }), id === s.next ? 'primary' : 'secondary',
      off ? 'Needs a connection to Canvas' : step.title, off);
  }).join('');
  return html ? '<div class="buttons">' + html + '</div>' : '';
}

function fileLink(path: string, label: string): string {
  return link(esc(label), act('file', { path }), path);
}

function problemRow(p: ExamProblem): string {
  const level = p.level === 'error' ? 'error' : p.level === 'warning' ? 'warning' : 'info';
  const word = level === 'error' ? 'Error' : level === 'warning' ? 'Warning' : 'Note';
  return '<li class="problem ' + level + '">' + ci(level) + '<div><b>' + word + '</b> '
    + (p.file ? fileLink(p.file, p.file.split('/').pop() || p.file) + ' ' : '')
    + '<span>' + esc(p.message) + '</span>'
    + (p.action ? '<div class="dim">' + esc(p.action) + '</div>' : '') + '</div></li>';
}

/** The self-test's words for what the filter does with an address. */
function verdict(word: string): string {
  return ({ allow: 'Let through', block: 'Blocked', quit: 'Quits SEB' } as Record<string, string>)[word] || esc(word);
}

function resultBox(r: CardResult, dir: string): string {
  let h = '<div class="result ' + (r.ok ? 'ok' : 'failed') + '" role="status">';
  h += '<div class="result-head">' + ci(r.ok ? 'check' : 'error') + '<b>' + esc(r.title) + '</b>'
    + button(ci('close'), act('dismiss', { dir }), 'icon', 'Dismiss') + '</div>';
  if (r.text) h += '<div class="output">' + esc(r.text) + '</div>';
  if (r.rules?.length) {
    const failed = (r.self_test || []).filter(t => t.want !== t.got).length;
    h += '<details' + (failed ? ' open' : '') + '><summary>What SEB lets through: ' + plural(r.rules.length, 'rule') + ', '
      + (failed ? plural(failed, 'self-test address') + ' came out wrong' : 'self-test passed') + '</summary>';
    h += '<table><thead><tr><th>Address</th><th>Why</th></tr></thead><tbody>'
      + r.rules.map(x => '<tr><td><code>' + esc(x.expression) + '</code></td><td>' + esc(x.why) + '</td></tr>').join('')
      + '</tbody></table>';
    if (r.self_test?.length) {
      h += '<p class="dim">The self-test: what the filter does with addresses that must work, or must not.</p>'
        + '<table><thead><tr><th>Result</th><th>Address</th><th>What it is</th></tr></thead><tbody>'
        + r.self_test.map(t => '<tr><td class="nowrap">' + (t.want === t.got ? ci('check') + ' ' + verdict(t.got)
          : ci('error') + ' <b>' + verdict(t.got) + ', should be ' + verdict(t.want).toLowerCase() + '</b>') + '</td><td><code>'
          + esc(t.url) + '</code></td><td>' + esc(t.why) + '</td></tr>').join('')
        + '</tbody></table>';
    }
    h += '</details>';
  }
  return h + '</div>';
}

/** What the teacher has not written, a dotted line on some paper, with a way to the form for it. */
function notFilledIn(s: Sitting): string {
  const blank = new Set([...s.guides, ...(s.word ? [s.word] : [])].flatMap(paper => paper.blanks));
  const fields = s.form.filter(f => blank.has(f.name));
  if (!fields.length) return '';
  return '<p class="dim">Not filled in: ' + fields.map(f => esc(f.label.charAt(0).toLowerCase() + f.label.slice(1))).join(', ') + '. '
    + link('Fill in', act('form', { form: 'edit:' + s.dir, name: fields[0].name }), 'Opens the settings of this exam')
    + ', or write it by hand on the papers.</p>';
}

/** What the students and the exam supervisor get: the two guides, the cover sheet and the SEB file. */
function handout(s: Sitting, connected: boolean): string {
  if (!s.guides.length) return '';                      // a closed sitting
  const row = (label: string, parts: string[], note = '') => '<dt>' + label + '</dt><dd>' + parts.filter(Boolean).join('')
    + (note ? '<span class="dim">' + note + '</span>' : '') + '</dd>';
  const guides = s.guides.map(g => {
    const to = { dir: s.dir, which: g.id };
    return row(esc(g.label), [
      g.problem ? '' : link('Open PDF', act('guide-view', to), g.pdf || 'Makes the PDF, and opens it'),
      link('Edit text', act('guide-edit', to), g.whose === 'sitting' ? 'The text this sitting has of its own'
        : 'Gives this sitting a text of its own to change, and opens it'),
      g.whose === 'sitting' ? link('Use as template', act('guide-template', to),
        'Every sitting in the course without a text of its own uses this one then') : '',
      g.whose === 'course' && g.text ? link('Edit template', act('file', { path: g.text }),
        'The text for every sitting in the course without one of its own') : '',
    ], g.problem ? 'No PDF is made until the error on this page is corrected.'
      : g.id === 'supervisor' ? 'Has the exam\'s codes: not for students.' : '');
  }).join('');

  const to = { dir: s.dir }, w = s.word;
  const word = !w ? '' : row('Cover sheet in Word', [
    w.problem ? '' : link('Open in Word', act('word-view', to), w.file || 'Fills in the form, and opens it'),
    link('Edit form', act('word-form', to), 'Opens ' + w.form + ' in Word: the form that every exam in the course uses'),
    w.edited && !w.current && !w.problem ? link('Fill in again', act('word-again', to),
      'Replaces the file with a new one that has the exam\'s details. Your changes in it are lost.') : '',
  ], w.problem ? 'No Word file is made until the error on this page is corrected.'
    : !w.edited ? ''
      : w.current ? 'You have changed it by hand, so it is left as it is.'
        : 'You have changed it by hand, and the exam has changed since. Check that it is right.');

  const seb = s.seb, off = connected ? '' : ' Needs a connection to Canvas.';
  let parts: string[] = [], note = '';
  if (!seb.exists) {
    note = s.state === 'draft' ? 'Made at the first sync, which can be before the questions are written.' : 'Not made yet.';
  } else {
    parts = [
      link('Copy link', act('seb-copy', to), 'A link to the file, for a page of your own'),
      seb.boxed.length ? link('Remove download link', act('seb-unlink', to), 'Takes the box with the link out of '
        + seb.boxed.join(', ') + ', and syncs the page.' + off) : '',
      !seb.linked_by.length && seb.offer_link ? link('Add download link', act('seb-link', to), 'Puts a box with the link on '
        + (seb.page || 'the front page') + ', and syncs the page.' + off) : '',
      link('Build again', act('step', { step: 'seb', dir: s.dir }), 'Reads Canvas and its login again, and tests the file. It '
        + 'changes only if something in it is out of date.' + off),
    ];
    note = seb.linked_by.length ? 'On ' + seb.linked_by.map(p => fileLink(p, p.split('/').pop() || p)).join(', ') + '.'
      : 'No page in Canvas links it.';
  }
  return '<section class="handout"><div class="handout-head"><h3>To hand out</h3>'
    + (seb.exists || w?.file || s.guides.some(g => g.pdf) ? link('Show in folder', act('reveal', to), 'To attach the files to a message, or copy them') : '')
    + '</div><dl>' + guides + word + (seb.file ? row('SEB file', parts, note) : '') + '</dl>' + notFilledIn(s) + '</section>';
}

/** The codes for the exam room, folded away: the screen may be on a projector. */
function supervisor(s: Sitting): string {
  if (!s.access_code && !s.control_word && !s.quit_password) return '';
  return '<details class="supervisor"><summary>For the exam supervisor</summary><dl>'
    + (s.access_code ? '<dt>Access code</dt><dd><code>' + esc(s.access_code) + '</code> <span class="dim">written on the '
      + 'board when the exam starts, and erased when everyone is in</span></dd>' : '')
    + (s.control_word ? '<dt>Control word</dt><dd><code>' + esc(s.control_word) + '</code> <span class="dim">on the '
      + 'receipt page, once a student has submitted</span></dd>' : '')
    + (s.quit_password ? '<dt>Quit password</dt><dd><code>' + esc(s.quit_password) + '</code> <span class="dim">closes SEB '
      + 'in an emergency</span></dd>' : '')
    + '</dl></details>';
}

function card(s: Sitting, status: ExamStatus, key: string, result?: CardResult): string {
  const facts = [KINDS[s.kind] || s.kind, s.when || 'no date yet',
    ...(s.minutes ? [s.minutes + ' min writing time'] : [])];
  let h = '<section class="card ' + s.state + '" data-card="' + esc(s.dir) + '">';
  h += '<div class="card-head"><h2>' + esc(s.name) + '</h2><span class="dim">' + facts.map(esc).join(' &middot; ') + '</span>'
    + '<span class="edit">' + (s.form.length ? link(ci('gear') + ' Edit settings', act('form', { form: 'edit:' + s.dir }),
      'The hours, the room, the points and so on') : '')
    + link(ci('trash') + ' Delete exam', act('delete', { dir: s.dir }), 'For an exam that is not to be kept, such as a dry run. '
      + 'Deletes its module, its pages and its quiz in Canvas, and its folder here. Shows what will happen first.'
      + (status.connected || s.state === 'draft' ? '' : ' Needs a connection to Canvas.')) + '</span></div><div class="card-body">';
  if (s.form.length) h += editForm(s);
  h += progress(s, key);
  if (result) h += resultBox(result, s.dir);
  h += '<p class="hint">' + esc(s.hint) + '</p>' + stepButtons(s, status.connected);
  const problems = [...s.canvas_problems.map((message): ExamProblem => ({ level: 'error', message })), ...s.problems];
  if (problems.length) h += '<ul class="problems">' + problems.map(problemRow).join('') + '</ul>';
  h += handout(s, status.connected);
  h += '<div class="card-foot"><span class="files">' + s.files.map(f => fileLink(f.path, f.role)).join('') + '</span>'
    + (s.quiz_url ? link('Quiz in Canvas ' + ci('link-external'), act('url', { url: s.quiz_url })) : '')
    + supervisor(s) + '</div>';
  return h + '</div></section>';
}

// ── The forms ───────────────────────────────────────────────────────
//
// They are in the page from the start, hidden. `data-form` is what the page script and the panel
// call each one: new, defaults, or edit: and the sitting's folder.

function field(label: string, input: string, note = ''): string {
  return '<label><span>' + label + '</span>' + input + (note ? '<small class="dim">' + note + '</small>' : '') + '</label>';
}

function select(name: string, choices: [string, string][], value?: string): string {
  return '<select name="' + esc(name) + '">' + choices.map(([id, label]) => '<option value="' + esc(id) + '"'
    + (id === value ? ' selected' : '') + '>' + esc(label) + '</option>').join('') + '</select>';
}

/**
 * A text field for a time. A browser's own time and date fields follow the language of VS Code, and
 * in English show 08:00 AM and 12/23/2026.
 */
function clock(name: string, value: string, hint: string, needed: boolean): string {
  return '<input name="' + esc(name) + '" type="text" inputmode="numeric" placeholder="' + esc(hint) + '" maxlength="5" '
    + 'autocomplete="off" data-read="clock" value="' + esc(value) + '"' + (needed ? ' required' : '') + '>';
}

function check(name: string, label: string, attrs = ''): string {
  return '<label class="check"><input name="' + esc(name) + '" type="checkbox"' + attrs + '> <span>' + esc(label) + '</span></label>';
}

const ERROR = '<p class="form-error" role="alert" hidden></p>';

function saveOrCancel(label: string): string {
  return '<div class="buttons"><button class="btn primary" type="submit">' + label + '</button>'
    + button('Cancel', act('cancel') + ' type="button"') + '</div>';
}

/** Fields that Python has listed, under their headings. */
function settings(fields: Field[]): string {
  const box = (f: Field): string => {
    if (f.kind === 'check') return check(f.name, f.label, f.value === 'true' ? ' checked' : '');
    const input = f.kind === 'choice' ? select(f.name, f.choices, f.value) : f.kind === 'time' ? clock(f.name, f.value, f.hint, f.needed)
      : '<input name="' + esc(f.name) + '" type="text" autocomplete="off" value="' + esc(f.value) + '" placeholder="' + esc(f.hint)
        + '"' + (f.kind === 'number' ? ' inputmode="decimal"' : '') + '>';
    return '<div>' + field(esc(f.label), input, esc(f.note))
      + (f.fill ? link(esc(f.fill[0]), act('fill', { name: f.name, text: f.fill[1] }), f.fill[1]) : '') + '</div>';
  };
  return [...new Set(fields.map(f => f.group))].map(group => {
    const own = fields.filter(f => f.group === group);
    return (group ? '<h3>' + esc(group) + '</h3>' : '') + '<div class="fields">'
      + own.filter(f => f.kind !== 'check').map(box).join('') + '</div>' + own.filter(f => f.kind === 'check').map(box).join('');
  }).join('');
}

/** What one exam has of its own, on its card. */
function editForm(s: Sitting): string {
  return '<form class="settings" data-form="edit:' + esc(s.dir) + '" data-dir="' + esc(s.dir) + '" aria-label="Settings of '
    + esc(s.name) + '" novalidate hidden>' + settings(s.form)
    + '<p class="dim">An exam without an examiner or a contact person of its own has the one in '
    + link('Defaults for new exams', act('form', { form: 'defaults' })) + '. The day cannot be changed: it is in the names of the '
    + 'exam and its files. For another day, make a new exam that copies this one.</p>' + ERROR + saveOrCancel('Save') + '</form>';
}

/** What the course has for its exams: [exam] in config.toml. */
function defaultsForm(status: ExamStatus): string {
  return '<form class="card" data-form="defaults" aria-label="Defaults for new exams" novalidate hidden>'
    + '<div class="card-head"><h2>Defaults for new exams</h2><span class="dim">What you choose once for the course. It is kept in '
    + fileLink('config.toml', 'config.toml') + '.</span></div><div class="card-body">' + settings(status.defaults)
    + '<p class="dim">The addresses that your school\'s login goes through are also in config.toml: <code>login_hosts</code> under '
    + '<code>[seb]</code>.</p>' + ERROR + saveOrCancel('Save') + '</div></form>';
}

function newForm(status: ExamStatus): string {
  const n = status.new;
  const copies = status.sittings.filter(s => s.quiz).map(s => '<option value="' + esc(s.dir) + '" data-start="' + esc(s.start)
    + '" data-end="' + esc(s.end) + '" data-minutes="' + esc(s.minutes ?? '') + '" data-code="' + (s.access_code ? '1' : '')
    + '" data-computers="' + esc(s.computers) + '">' + esc(s.name) + '</option>').join('');
  let h = '<form id="new-form" class="card" data-form="new" hidden data-names="' + esc(JSON.stringify(NAMES[n.language] || NAMES.english))
    + '" data-start="' + esc(n.start) + '" data-end="' + esc(n.end) + '" data-code="' + (n.access_code ? '1' : '')
    + '" data-computers="' + esc(n.computers) + '" novalidate>';
  h += '<div class="card-head"><h2>New exam sitting</h2><span class="dim">Writes a folder in the course. Nothing goes to Canvas yet.</span></div>';
  h += '<div class="card-body"><div class="fields">';
  h += field('Kind', select('kind', Object.entries(KINDS)), 'A dry run is worth 0 points.');
  h += field('Name', '<input name="name" type="text" required>', 'The date is added to it.');
  // A text field for the day too. The button beside it opens the browser's calendar.
  h += field('Date', '<span class="date"><input name="date" type="text" inputmode="numeric" placeholder="YYYY-MM-DD" maxlength="10" '
    + 'autocomplete="off" data-read="day" required><span class="pick" title="Choose in a calendar">' + ci('calendar')
    + '<input type="date" tabindex="-1" aria-hidden="true"></span></span>');
  h += field('Starts', clock('start', '', '08:00', true));
  h += field('Ends', clock('end', '', '12:00', true));
  h += field('Writing time (minutes)', '<input name="minutes" type="number" min="1" step="1">', 'Empty: from start to end.');
  h += field('Students write on', select('computers', n.computers_choices), 'The guides describe it.');
  if (copies) {
    h += field('Copy settings from', '<select name="from"><option value="">No earlier sitting</option>' + copies + '</select>');
  }
  h += '</div>';
  if (copies) h += check('questions', 'Copy its questions too', ' disabled');
  h += check('code', 'Give the quiz a random access code, which the supervisor writes on the board when the exam starts');
  // The exam in words, to see at a glance that the day and the hours are the right ones.
  return h + '<p class="summary" aria-live="polite"></p>' + ERROR + saveOrCancel('Create sitting') + '</div></form>';
}

// ── The page ────────────────────────────────────────────────────────

const PROBLEM_BUTTONS: Record<string, [string, string][]> = {
  no_credentials: [['Set Canvas token', 'token'], ['Open config.toml', 'config']],
  bad_token: [['Set Canvas token', 'token']],
  no_config: [['Open config.toml', 'config']],
  no_course_id: [['Open config.toml', 'config']],
  unknown_course: [['Open config.toml', 'config']],
  course_not_found: [['Open config.toml', 'config']],
  wrong_course: [['Open config.toml', 'config']],
};

function banner(p: ExamProblem): string {
  const level = p.level === 'error' ? 'error' : p.level === 'warning' ? 'warning' : 'info';
  return '<div class="banner ' + level + '">' + ci(level) + '<div class="banner-text"><b>' + esc(p.message) + '</b>'
    + (p.action ? '<div>' + esc(p.action) + '</div>' : '') + '</div>'
    + (PROBLEM_BUTTONS[p.code || ''] || []).map(([label, name]) => button(label, act(name))).join('') + '</div>';
}

/** The whole page's body. `results` are keyed by the sitting's folder. */
export function renderExams(status: ExamStatus, results: ReadonlyMap<string, CardResult> = new Map()): string {
  const active = status.sittings.filter(s => s.state !== 'closed');
  const closed = status.sittings.filter(s => s.state === 'closed');
  const facts = [status.course_name, plural(active.length, 'sitting') + (closed.length ? ' and ' + closed.length + ' closed' : ''),
    ...(status.connected ? [] : ['not connected to Canvas'])].filter(Boolean);

  let h = '<header><div><h1>Exams</h1><div class="dim">' + facts.map(esc).join(' &middot; ')
    + '<span id="busy" role="status"></span></div></div><div class="buttons">'
    + button(ci('add') + ' New exam', act('form', { form: 'new', name: 'name' }), status.sittings.length ? 'secondary' : 'primary',
      status.new.why_not || 'Write the folder for a new sitting', !status.new.possible)
    + button(ci('gear') + ' Defaults for new exams', act('form', { form: 'defaults' }), 'secondary',
      status.new.why_not || 'What the course has for all its exams, such as the hours and the examiner', !status.new.possible)
    + button('Help', act('url', { url: GUIDE_URL }), 'secondary', 'Exam sittings in the user guide, in your browser')
    + button('Refresh', act('refresh')) + '</div></header>';

  if (!status.connected) {
    h += status.problems.map(banner).join('');
    h += '<p class="dim offline">Without Canvas, this is what the files say.</p>';
  } else {
    h += status.problems.map(banner).join('');
  }
  if (!status.new.possible) h += banner({ level: 'info', message: status.new.why_not });
  if (status.elsewhere.length) {
    h += '<section class="card"><div class="card-head"><h2>Outside the sittings</h2><span class="dim">what the exams depend on'
      + '</span></div><div class="card-body"><ul class="problems">' + status.elsewhere.map(problemRow).join('') + '</ul></div></section>';
  }
  if (status.new.possible) h += newForm(status) + defaultsForm(status);

  if (!status.sittings.length) {
    h += '<div class="empty"><p>This course has no exam sitting yet.</p>'
      + '<p>A <b>sitting</b> is one exam on one date, taken in Safe Exam Browser (SEB): a start page, the quiz and a receipt page, '
      + 'which holds the way out of SEB and stays locked until the student has submitted. Each re-exam is a sitting of its own.</p>'
      + '<p>Here you take a sitting from draft to closed. Each one shows where it is and what to do next.</p></div>';
  }
  const cards = (list: Sitting[], group: string) => list.map((s, i) => card(s, status, group + i, results.get(s.dir))).join('');
  h += cards(active, 'a');
  if (closed.length) h += '<h2 class="group">Closed</h2>' + cards(closed, 'c');
  return h;
}

/** Shown when there is no status at all. `outdated`: the installed tool has no `exam status`. */
export function renderUnavailable(error: string, outdated: boolean): string {
  return '<header><div><h1>Exams</h1></div><div class="buttons">' + button('Refresh', act('refresh')) + '</div></header>'
    + '<div class="banner error">' + ci('error') + '<div class="banner-text"><b>'
    + (outdated ? 'The installed CanvasQuartoSync is older than this panel.' : 'Could not read the exam sittings.') + '</b><div>'
    + (outdated ? 'Update it, then press Refresh.' : esc(error)) + '</div></div>'
    + (outdated ? button('Update', act('update')) : button('Open config.toml', act('config'))) + '</div>';
}

export function renderPage(body: string, head: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
${head}
<style>${CSS}</style>
</head>
<body>
${body}
<script>${SCRIPT}</script>
</body>
</html>`;
}

const CSS = `
*{box-sizing:border-box;margin:0;padding:0}
[hidden]{display:none!important}
body{font-family:var(--vscode-font-family);font-size:13px;line-height:1.5;color:var(--vscode-foreground);background:var(--vscode-editor-background);padding:0 24px 32px}
header{position:sticky;top:0;z-index:10;display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;padding:20px 0 12px;margin-bottom:16px;background:var(--vscode-editor-background);border-bottom:1px solid var(--vscode-widget-border,rgba(128,128,128,.35))}
h1{font-size:18px;font-weight:600}
h2{font-size:14px;font-weight:600}
h2.group{margin:28px 0 10px;color:var(--vscode-descriptionForeground)}
.dim,small{color:var(--vscode-descriptionForeground)}
a{color:var(--vscode-textLink-foreground);text-decoration:none}
a:hover{text-decoration:underline}
code{font-family:var(--vscode-editor-font-family);overflow-wrap:anywhere}
.codicon{vertical-align:text-bottom}
:focus-visible{outline:1px solid var(--vscode-focusBorder);outline-offset:2px}
.btn{font:inherit;font-size:12px;padding:5px 12px;border-radius:4px;border:1px solid var(--vscode-button-border,transparent);cursor:pointer;color:var(--vscode-button-secondaryForeground);background:var(--vscode-button-secondaryBackground)}
.btn:hover{background:var(--vscode-button-secondaryHoverBackground)}
.btn.primary{color:var(--vscode-button-foreground);background:var(--vscode-button-background)}
.btn.primary:hover{background:var(--vscode-button-hoverBackground)}
.btn.icon{padding:0 4px;margin-left:auto;background:none;color:inherit;border:none}
.btn:disabled{opacity:.5;cursor:default}
.buttons{display:flex;flex-wrap:wrap;gap:8px}
#busy:not(:empty)::before{content:'\\00a0\\00b7\\00a0'}
#busy{color:var(--vscode-foreground)}
.card{max-width:980px;margin-bottom:16px;border:1px solid var(--vscode-widget-border,rgba(128,128,128,.35));border-radius:6px}
.card-head{display:flex;flex-wrap:wrap;gap:2px 12px;align-items:baseline;padding:10px 14px;border-radius:5px 5px 0 0;background:var(--vscode-sideBar-background)}
.card-body,.settings{display:flex;flex-direction:column;gap:12px;align-items:flex-start}
.card-body{padding:12px 14px}
.edit{margin-left:auto;display:flex;flex-wrap:wrap;gap:2px 14px}
.settings{width:100%;padding:12px;border-radius:4px;border:1px solid var(--vscode-widget-border,rgba(128,128,128,.35));background:var(--vscode-textBlockQuote-background,rgba(128,128,128,.1))}
form,.fields input,.fields select{scroll-margin-top:90px}
.progress{display:flex;flex-wrap:wrap;gap:0 18px;list-style:none;color:var(--vscode-descriptionForeground)}
.progress>li{position:relative;padding:2px 0}
.progress .codicon{font-size:13px}
.state{cursor:help}
.state>span{text-decoration:underline dotted;text-underline-offset:3px}
.now>.state{font-weight:600;color:var(--vscode-foreground)}
/* The tooltip touches its state, so the pointer can move onto it. */
.tip{display:none;position:absolute;z-index:20;top:100%;left:0;width:min(400px,calc(100vw - 48px));padding:10px 12px;border-radius:4px;color:var(--vscode-editorHoverWidget-foreground,var(--vscode-foreground));background:var(--vscode-editorHoverWidget-background,var(--vscode-editor-background));border:1px solid var(--vscode-editorHoverWidget-border,rgba(128,128,128,.35));box-shadow:0 2px 8px var(--vscode-widget-shadow,rgba(0,0,0,.36));font-weight:400;cursor:default}
.tip.above{top:auto;bottom:100%}
.progress>li:not(.quiet):hover>.tip,.progress>li:not(.quiet):focus-within>.tip{display:flex;flex-direction:column;gap:6px;animation:tip .1s .15s both}
@keyframes tip{from{opacity:0}to{opacity:1}}
.tip ul{list-style:none;display:flex;flex-direction:column;gap:5px}
.tip li{display:flex;gap:8px}
.tip li .codicon{margin-top:2px}
.tip li.done{color:var(--vscode-descriptionForeground)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.hint{max-width:72ch}
.problems{list-style:none;display:flex;flex-direction:column;gap:8px;width:100%}
.problem{display:flex;gap:8px;max-width:88ch}
.problem.error .codicon,.banner.error>.codicon,.result.failed .result-head>.codicon,td .codicon-error{color:var(--vscode-errorForeground)}
.problem.warning .codicon,.banner.warning>.codicon{color:var(--vscode-editorWarning-foreground)}
.problem .codicon{margin-top:2px}
.card-foot{display:flex;flex-wrap:wrap;gap:6px 20px;width:100%;font-size:12px;padding-top:10px;border-top:1px solid var(--vscode-widget-border,rgba(128,128,128,.35))}
.files{display:flex;flex-wrap:wrap;gap:4px 14px}
.supervisor[open]{flex-basis:100%}
.handout{width:100%;padding-top:10px;border-top:1px solid var(--vscode-widget-border,rgba(128,128,128,.35))}
.handout-head{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline}
.handout dd{display:flex;flex-wrap:wrap;gap:2px 14px}
.handout>p{margin-top:8px}
.handout>p a{white-space:nowrap}
h3{font-size:13px;font-weight:600}
summary{cursor:pointer}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin-top:8px}
dd code{font-weight:600;user-select:all}
.result{width:100%;border:1px solid var(--vscode-widget-border,rgba(128,128,128,.35));border-radius:4px;padding:10px 12px;background:var(--vscode-textBlockQuote-background,rgba(128,128,128,.1));display:flex;flex-direction:column;gap:8px}
.result.failed{border-color:var(--vscode-errorForeground)}
.result-head{display:flex;gap:8px;align-items:center}
.output{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;max-width:100ch}
table{border-collapse:collapse;margin-top:8px;font-size:12px;width:100%}
th,td{text-align:left;vertical-align:top;padding:3px 14px 3px 0;border-bottom:1px solid var(--vscode-widget-border,rgba(128,128,128,.25))}
details p{margin-top:12px}
.nowrap{white-space:nowrap}
.banner{display:flex;flex-wrap:wrap;gap:8px 10px;align-items:flex-start;max-width:980px;margin-bottom:12px;padding:10px 14px;border-radius:4px;border:1px solid var(--vscode-widget-border,rgba(128,128,128,.35));background:var(--vscode-textBlockQuote-background,rgba(128,128,128,.1))}
.banner>.codicon{margin-top:2px}
.banner-text{flex:1 1 320px;max-width:80ch}
.empty{max-width:68ch}
.empty p{margin:10px 0}
.fields{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px 16px;width:100%}
.fields label{display:flex;flex-direction:column;gap:3px}
.check{display:flex;gap:8px;align-items:baseline}
.date{display:flex;gap:4px}
.pick{position:relative;flex:none;width:30px;display:grid;place-items:center;border-radius:2px}
.pick:hover{background:var(--vscode-toolbar-hoverBackground,rgba(128,128,128,.2))}
.pick input{position:absolute;inset:0;opacity:0;cursor:pointer}
.pick input::-webkit-calendar-picker-indicator{position:absolute;inset:0;width:100%;height:100%;margin:0;padding:0;cursor:pointer}
input[aria-invalid=true]{border-color:var(--vscode-inputValidation-errorBorder,var(--vscode-errorForeground))!important}
input:not([type=checkbox]),select{font:inherit;width:100%;padding:4px 6px;border-radius:2px;color:var(--vscode-input-foreground);background:var(--vscode-input-background);border:1px solid var(--vscode-input-border,var(--vscode-widget-border,rgba(128,128,128,.35)));color-scheme:light dark}
.vscode-dark input,.vscode-dark select{color-scheme:dark}
.vscode-light input,.vscode-light select{color-scheme:light}
.offline{margin-bottom:12px}
.card-foot .codicon{font-size:12px}
.summary:empty{display:none}
.form-error{color:var(--vscode-errorForeground)}
.loading{padding:40px 0;color:var(--vscode-descriptionForeground)}
`;

// The page is drawn again after every action, so the forms that are open, and what is typed in
// them, are kept in the webview's state and put back.
const SCRIPT = `
(function(){
var vscode=acquireVsCodeApi(),forms=[].slice.call(document.querySelectorAll('form[data-form]')),form=byId('new');
function post(m){vscode.postMessage(m)}
// 9, 900, 9.00 and 09:00 are all 09:00; '' for what is not a time.
function clock(v){
  var m=/^(\\d{1,2})(?:[:.](\\d{2}))?$/.exec(v.trim())||/^(\\d{1,2})(\\d{2})$/.exec(v.trim());
  return m&&m[1]<24&&(m[2]||0)<60?two(m[1])+':'+(m[2]||'00'):'';
}
// 2027-01-05, 2027-1-5, 20270105 and 270105 are the same day; '' for what is not a day.
function isoDay(v){
  v=v.trim();
  var m=/^(\\d{4})-(\\d\\d?)-(\\d\\d?)$/.exec(v)||/^(\\d{4})(\\d\\d)(\\d\\d)$/.exec(v)||/^(\\d\\d)(\\d\\d)(\\d\\d)$/.exec(v);
  if(!m)return '';
  var y=m[1].length===2?'20'+m[1]:m[1],d=new Date(y,m[2]-1,m[3]);
  return d.getMonth()===m[2]-1&&d.getDate()===+m[3]?y+'-'+two(m[2])+'-'+two(m[3]):'';
}
function two(n){return ('0'+n).slice(-2)}

// ── Every form ──
function byId(id){return forms.filter(function(f){return f.dataset.form===id})[0]}
function fields(f){return [].filter.call(f.elements,function(el){return el.name})}
function set(el,v){
  if(el.type==='checkbox')el.checked=!!v&&v!=='false';else el.value=v;
  if(el.selectedIndex<0)el.selectedIndex=Math.max(0,[].findIndex.call(el.options,function(o){return o.defaultSelected}));
}
// Write a time or a day the way it is kept. One that cannot be read is marked.
function read(el){return {day:isoDay,clock:clock}[el.dataset.read](el.value)}
function tidy(el){
  if(!el.dataset.read)return;
  var v=read(el);
  if(v)el.value=v;
  el.setAttribute('aria-invalid',!v&&!!el.value);
}
// What is wrong, as the panel or the page says it, and the field it is about.
function error(f,text,name){
  var e=f.querySelector('.form-error');
  e.textContent=text?text.charAt(0).toUpperCase()+text.slice(1):'';
  e.hidden=!text;
  f.wrong=text?[text,name]:null;
  if(name&&f.elements[name])f.elements[name].setAttribute('aria-invalid',true);
}
function show(f,name){
  f.hidden=false;error(f);
  if(f===form)fill();
  f.scrollIntoView({block:'nearest'});
  var el=f.elements[name]||fields(f)[0];
  el.focus();
  save();
}
function hide(f){
  f.reset();error(f);
  fields(f).forEach(function(el){el.removeAttribute('aria-invalid')});
  if(f.elements.questions)f.elements.questions.disabled=true;
  f.hidden=true;save();
}
// The two forms for settings send only what differs from the files, so nothing else in them is touched.
function changes(f){
  var o={};
  fields(f).forEach(function(el){
    if(el.type==='checkbox'?el.checked!==el.defaultChecked:el.options?!el.options[el.selectedIndex].defaultSelected:el.value!==el.defaultValue)
      o[el.name]=el.type==='checkbox'?String(el.checked):el.value;
  });
  return o;
}
function save(){
  var open={};
  if(form)summary();
  forms.forEach(function(f){if(!f.hidden)open[f.dataset.form]={values:f===form?all():changes(f),wrong:f.wrong}});
  vscode.setState({forms:open,scroll:window.scrollY});
}
forms.forEach(function(f){
  f.addEventListener('input',function(e){e.target.removeAttribute('aria-invalid');save()});
  f.addEventListener('change',function(e){tidy(e.target);save()});
  if(f!==form)f.addEventListener('submit',function(e){
    e.preventDefault();
    fields(f).forEach(tidy);
    var values=changes(f);
    if(!Object.keys(values).length){hide(f);return}
    error(f);save();post({type:'settings',id:f.dataset.form,dir:f.dataset.dir,values:values});
  });
});

// ── The form for a new exam ──
var ASK={name:'Name: write what the exam is called.',date:'Date: write it as 2027-01-15.',start:'Starts: write the time as 08:00.',end:'Ends: write the time as 12:00.'};
var suggested='';
function val(n){var el=form.elements[n];return el?(el.type==='checkbox'?el.checked:el.value):''}
function put(n,v){if(form.elements[n])set(form.elements[n],v)}
function all(){var o={};fields(form).forEach(function(el){o[el.name]=val(el.name)});return o}
function span(){var s=val('start').split(':'),t=val('end').split(':');return (t[0]*60+ +t[1])-(s[0]*60+ +s[1])}
function suggest(){return JSON.parse(form.dataset.names)[val('kind')]||''}
function rename(){if(val('name')===suggested){suggested=suggest();put('name',suggested)}}
function fill(){if(!val('name')){suggested='';rename();['start','end','code','computers'].forEach(function(n){put(n,form.dataset[n])})}}
function summary(){
  var date=read(form.elements.date),start=read(form.elements.start),end=read(form.elements.end),d=date.split('-'),t=[],day=new Date(d[0],d[1]-1,d[2]),now=new Date();
  if(date){
    t.push(day.toLocaleDateString('en-GB',{weekday:'long',day:'numeric',month:'long',year:'numeric'}));
    if(day<new Date(now.getFullYear(),now.getMonth(),now.getDate()))t.push('which has passed');
    if(start&&end){t.push(start+'\u2013'+end);t.push((val('minutes')||span())+' min')}
    var name=val('name').trim();
    if(name)t[0]=(name.indexOf(date)<0?name+' '+date:name)+': '+t[0];
  }
  form.querySelector('.pick input').value=date;
  form.querySelector('.summary').textContent=t.join(', ');
}
if(form){
  form.addEventListener('submit',function(e){
    e.preventDefault();
    fields(form).forEach(tidy);
    var wrong=val('name').trim()?['date','start','end'].filter(function(n){return !read(form.elements[n])})[0]:'name';
    error(form,wrong&&ASK[wrong],wrong);save();
    if(wrong)form.elements[wrong].focus();else post({type:'create',form:all()});
  });
  form.querySelector('.pick input').addEventListener('input',function(e){if(e.target.value){put('date',e.target.value);tidy(form.elements.date);save()}});
  form.addEventListener('input',function(e){
    if(e.target.name==='kind')rename();
    if(e.target.name==='from'){
      var o=form.elements.from.selectedOptions[0].dataset,q=form.elements.questions;
      q.disabled=!val('from');if(q.disabled)q.checked=false;
      if(o.start)put('start',o.start);
      if(o.end)put('end',o.end);
      if(val('from')){
        put('code',o.code||form.dataset.code);
        put('computers',o.computers||form.dataset.computers);
        put('minutes',Number(o.minutes)===span()?'':o.minutes);
        if(val('kind')==='exam'){put('kind','re-exam');rename()}
      }
    }
    save();
  });
}

// ── The page ──
function busy(text){
  document.getElementById('busy')&&(document.getElementById('busy').textContent=text||'');
  document.querySelectorAll('.btn').forEach(function(b){
    if(text){if(!b.disabled){b.disabled=true;b.dataset.was='1'}}
    else if(b.dataset.was){b.disabled=false;delete b.dataset.was}
  });
}
document.addEventListener('click',function(e){
  var el=e.target.closest('[data-act]');if(!el||el.disabled)return;
  e.preventDefault();
  var d=el.dataset,f=el.closest('form');
  if(d.act==='form'){if(byId(d.form))show(byId(d.form),d.name)}
  else if(d.act==='cancel')hide(f);
  else if(d.act==='fill'){set(f.elements[d.name],d.text);f.elements[d.name].focus();save()}
  else post({type:d.act,step:d.step,dir:d.dir,path:d.path,url:d.url,which:d.which});
});
document.addEventListener('keydown',function(e){
  if(e.key===' '&&e.target.matches&&e.target.matches('a[data-act]')){e.preventDefault();e.target.click()}
  if(e.key==='Escape')document.querySelectorAll('.progress>li').forEach(function(li){if(li.matches(':hover,:focus-within'))li.classList.add('quiet')});
});
// A tooltip opens under its state. It moves to stay inside the window.
function place(li){
  var tip=li.querySelector('.tip'),at=li.getBoundingClientRect();
  tip.classList.remove('above');tip.style.left='0px';
  var r=tip.getBoundingClientRect(),over=r.right-(document.documentElement.clientWidth-12);
  if(over>0)tip.style.left=-Math.min(over,at.left-12)+'px';
  if(r.bottom>window.innerHeight&&at.top-r.height>document.querySelector('header').offsetHeight)tip.classList.add('above');
}
document.querySelectorAll('.progress>li').forEach(function(li){
  li.addEventListener('mouseenter',function(){place(li)});
  li.addEventListener('focusin',function(){place(li)});
  li.addEventListener('mouseleave',function(){li.classList.remove('quiet')});
  li.addEventListener('focusout',function(){li.classList.remove('quiet')});
});
window.addEventListener('scroll',save);
window.addEventListener('message',function(e){
  var m=e.data,f=byId(m.id);
  if(m.type==='busy')busy(m.text);
  if(m.type==='formError'&&f){
    error(f,m.text,m.field);save();
    if(f.elements[m.field])f.elements[m.field].focus();
  }
  if(m.type==='formDone'&&f)hide(f);
});
var st=vscode.getState()||{};
forms.forEach(function(f){
  var was=(st.forms||{})[f.dataset.form];
  if(!was)return;
  f.hidden=false;
  fields(f).forEach(function(el){if(el.name in was.values)set(el,was.values[el.name])});
  if(was.wrong)error(f,was.wrong[0],was.wrong[1]);
});
if(form&&!form.hidden){
  if(form.elements.questions)form.elements.questions.disabled=!val('from');
  if(val('name')===suggest())suggested=val('name');
  summary();
}
if(st.scroll)window.scrollTo(0,st.scroll);
})();
`;
