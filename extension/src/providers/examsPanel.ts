import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import { courseChanged, onDidFinishSync, showSyncMenu, syncFiles } from '../commands/syncToCanvas';
import { runUpdate } from '../commands/updateCheck';
import { ensureToken, needsToken } from '../config/canvasToken';
import { resolveCourseRoot } from '../config/configLoader';
import { runTool, ToolResult } from '../python/tool';
import {
  CardResult, ExamStatus, Guide, GUIDE_URL, renderExams, renderPage, renderUnavailable, Sitting,
} from './examsView';

// ── Exams Panel (#69) ───────────────────────────────────────────────
//
// The course's exam sittings under Safe Exam Browser, each with where it
// stands and the next thing to do. A teacher does this two or three times a
// term, months apart, so the panel remembers the order of the steps for them.
//
// It holds no exam logic of its own. `exam.py ... --json` says what is what and
// does the work, the same code as `cqs exam` in a terminal; examsView.ts draws
// it. Here is only what needs VS Code: asking before something reaches the
// students or is deleted, opening files, and the sync terminal.
//
// Opening the panel only reads. After something has changed it also makes what
// a sitting is ready for: see prepare().

const log = vscode.window.createOutputChannel('CQS Exams');

let panel: vscode.WebviewPanel | undefined;
let extension: vscode.ExtensionContext;
let root = '';
let status: ExamStatus | undefined;
/** What the last command said, by the sitting's folder. */
const results = new Map<string, CardResult>();
/** Only the latest reading is shown, whichever finishes first. */
let reading = 0;
/** A step is running: it reads the status itself when it is done. */
let working = false;
/** A file was saved, or a sync ended, since the last reading. */
let stale = false;
/** Sittings where something failed. Nothing is tried again there by itself until something works. */
const gaveUp = new Set<string>();

export async function openExams(context: vscode.ExtensionContext, course?: unknown): Promise<void> {
  extension = context;
  const found = await resolveCourseRoot(course);
  if (!found) return;
  if (found !== root) {
    // The step's commands run in `root`, and two courses may have a sitting with the same folder name.
    if (working) {
      vscode.window.showWarningMessage(`Exams: finish or cancel the step in ${path.basename(root)} first.`);
      return;
    }
    // Until the new course is read, a click on the old page finds no sitting.
    status = undefined;
    results.clear();
    gaveUp.clear();
  }
  root = found;
  if (needsToken(root)) {
    void ensureToken(root, false).then(saved => { if (saved) void refresh(); });
  }

  const title = `Exams: ${path.basename(root)}`;
  if (panel) {
    panel.title = title;
    panel.reveal();
    await refresh();
    return;
  }
  panel = vscode.window.createWebviewPanel('cqs.exams', title, vscode.ViewColumn.One, {
    enableScripts: true,
    retainContextWhenHidden: true,
  });
  const subscriptions = [
    onDidFinishSync(() => { gaveUp.clear(); changed(); }),
    vscode.workspace.onDidSaveTextDocument((doc) => { if (isExamFile(doc.uri)) changed(); }),
  ];
  panel.onDidDispose(() => {
    panel = undefined;
    status = undefined;
    results.clear();
    gaveUp.clear();
    subscriptions.forEach(s => s.dispose());
  });
  panel.webview.onDidReceiveMessage((msg) => {
    handle(msg).catch((e) => {
      log.appendLine(`[error] ${e instanceof Error ? e.stack : String(e)}`);
      vscode.window.showErrorMessage(`Exams: ${e instanceof Error ? e.message : String(e)}`);
    });
  });
  show('<div class="loading">Reading the exam sittings…</div>');
  await refresh();
}

// ── Reading and drawing ─────────────────────────────────────────────

function show(body: string): void {
  if (!panel) return;
  const icons = panel.webview.asWebviewUri(
    vscode.Uri.joinPath(extension.extensionUri, 'dist', 'codicons', 'codicon.css'));
  const source = panel.webview.cspSource;
  panel.webview.html = renderPage(body,
    `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${source} 'unsafe-inline'; `
    + `font-src ${source}; script-src 'unsafe-inline';"><link rel="stylesheet" href="${icons}">`);
}

function draw(): void {
  if (status) show(renderExams(status, results));
}

function exam(args: string[]): Promise<ToolResult> {
  log.appendLine(`> exam.py ${args.join(' ')}`);
  const [command, ...rest] = args;
  return runTool(extension.extensionPath, root, 'exam.py', [command, '--json', ...rest], 'EXAM_RESULT_JSON',
    { log: line => log.appendLine(line) });
}

function busy(text: string): void {
  void panel?.webview.postMessage({ type: 'busy', text });
}

async function refresh(): Promise<void> {
  if (!panel) return;
  const mine = ++reading;
  busy('Reading…');
  const answer = await exam(['status']);
  if (mine !== reading || !panel) return;
  if (answer.success && answer.status) {
    status = answer.status as ExamStatus;
    draw();
  } else {
    status = undefined;
    show(renderUnavailable(answer.error, /invalid choice: '?status/.test(answer.error)));
  }
}

/** A file's path in the course, to compare with: in lower case. */
function relative(uri: vscode.Uri): string {
  return path.relative(root, uri.fsPath).replace(/\\/g, '/').toLowerCase();
}

/** Is it a file in the sitting's folder? */
function isIn(s: Sitting, uri: vscode.Uri): boolean {
  return uri.scheme === 'file' && relative(uri).startsWith(s.dir.toLowerCase() + '/');
}

function isExamFile(uri: vscode.Uri): boolean {
  if (uri.scheme !== 'file' || !status) return false;
  const rel = relative(uri);
  return rel === 'config.toml' || rel === '_modules.yml'
    || status.sittings.some(s => isIn(s, uri) || s.seb.linked_by.some(p => p.toLowerCase() === rel)
      || s.guides.some(g => g.text !== null && samePath(g.text, uri.fsPath)));
}

/** Read again. During a step it waits: the step reads when it is done. */
function changed(): void {
  if (working) stale = true;
  else void work('Reading…', async () => true);
}

// ── Messages from the page ──────────────────────────────────────────

interface NewForm {
  kind: string; name: string; date: string; start: string; end: string;
  minutes: string; computers: string; from: string; questions: boolean; code: boolean;
}

/** From the forms for settings: `id` is the form, and `values` what the teacher has changed in it. */
interface Message {
  type: string; step?: string; dir?: string; path?: string; url?: string; which?: string; form?: NewForm;
  id?: string; values?: Record<string, string>;
}

async function handle(msg: Message): Promise<void> {
  switch (msg.type) {
    case 'refresh': return refresh();
    case 'file': return openFile(msg.path);
    case 'url': return openUrl(msg.url);
    case 'config': return openFile('config.toml');
    case 'token':
      if (await vscode.commands.executeCommand('cqs.setCanvasToken', { root })) await refresh();
      return;
    case 'update': return runUpdate();
    case 'dismiss':
      results.delete(msg.dir ?? '');
      return draw();
    case 'create': return work('Writing the sitting…', () => create(msg.form));
    case 'settings': return work('Saving the settings…', () => saveSettings(msg));
  }
  const sitting = status?.sittings.find(s => s.dir === msg.dir);
  if (!sitting) return;
  const guide = sitting.guides.find(g => g.id === msg.which);
  switch (msg.type) {
    case 'step': return step(msg.step ?? '', sitting);
    case 'delete': return work('Looking at what there is to delete…', () => deleteExam(sitting));
    case 'reveal': return reveal(sitting);
    case 'seb-copy': return copyLink(sitting);
    case 'seb-link': return work('Adding the download link…', () => addLink(sitting));
    case 'seb-unlink': return work('Removing the download link…', () => removeLink(sitting));
    case 'guide-view': return guide && work('Opening the PDF…', () => viewGuide(sitting, guide));
    case 'guide-edit': return guide && work('Opening the text…', () => editGuide(sitting, guide));
    case 'guide-template': return guide && work('Making the template…', () => useAsTemplate(sitting, guide));
    case 'word-view': return work('Opening the Word file…', () => viewWord(sitting));
    case 'word-form': return work('Opening the form…', () => editForm(sitting));
    case 'word-again': return work('Filling in the form…', () => fillInAgain(sitting));
  }
}

/** One thing at a time, with the page's buttons off meanwhile. `action` says if anything may have changed. */
async function work(text: string, action: () => Promise<boolean>): Promise<void> {
  if (working) return;
  working = true;
  busy(text);
  try {
    let again = true;
    try {
      again = await action();
    } finally {
      while ((again || stale) && panel) {
        again = stale = false;
        await refresh();
        await prepare();
      }
    }
  } finally {
    working = false;
    busy('');
  }
}

/**
 * Make what the sittings are ready for: the SEB file, as soon as the quiz has its address in Canvas,
 * and papers that no longer say what the sitting does. What fails is said on the card, and is then
 * the teacher's to try again.
 */
async function prepare(): Promise<void> {
  const now = status;
  if (!now) return;
  let made = false;
  for (const s of now.sittings) {
    const seb = s.make_seb && now.connected;
    if (!panel || gaveUp.has(s.dir) || (!seb && !s.make_guides)) continue;
    made = true;
    if (seb) {
      busy('Building the SEB file…');
      reportSeb(s, await exam(['seb', s.dir, '--no-link']));
    } else {
      busy('Making the papers to hand out…');
      const answer = await exam(['guides', s.dir]);
      if (!answer.success) report(s.dir, false, 'Not every paper to hand out was made', answer.error);
    }
  }
  if (made) await refresh();
}

/** A file of the course, or a template that several courses share, which has a path of its own. */
function absolute(file: string): string {
  return path.isAbsolute(file) ? file : path.join(root, file);
}

function samePath(a: string, b: string): boolean {
  return path.relative(a, b) === '';
}

async function openFile(name?: string | null): Promise<void> {
  if (!name) return;
  if (!fs.existsSync(absolute(name))) {
    vscode.window.showWarningMessage(`${name} does not exist.`);
    return;
  }
  await vscode.window.showTextDocument(vscode.Uri.file(absolute(name)));
}

function openUrl(url?: string): void {
  if (url && (url === GUIDE_URL || status?.sittings.some(s => s.quiz_url === url))) {
    void vscode.env.openExternal(vscode.Uri.parse(url));
  }
}

// ── The steps ───────────────────────────────────────────────────────

async function step(id: string, s: Sitting): Promise<void> {
  switch (id) {
    case 'write':
    case 'results':
      return openFile(s.quiz);
    case 'sync_course':
      return showSyncMenu(extension.extensionPath, root);
    case 'sync': return work('Syncing…', () => sync(s, s.sync_files));
    case 'sync_quiz': return work('Syncing…', () => sync(s, s.quiz ? [s.quiz] : []));
    case 'sync_pages': return work('Syncing…', () => sync(s, s.seb.linked_by));
    case 'seb': return work('Building the SEB file…', () => buildSeb(s));
    case 'open': return work('Opening…', () => openSitting(s));
    case 'relock': return work('Re-locking…', () => relock(s));
    case 'close': return work('Closing…', () => closeSitting(s));
  }
}

function report(dir: string, ok: boolean, title: string, text: string, more: Partial<CardResult> = {}): void {
  results.set(dir, { ok, title, text, ...more });
  if (ok) gaveUp.delete(dir);
  else gaveUp.add(dir);
}

/** Something worked that needs no message: one about what failed before is out of date. */
function worked(dir: string): void {
  if (results.get(dir)?.ok === false) results.delete(dir);
  gaveUp.delete(dir);
}

/** The commands read the files from disk: what is typed but not saved is not in them. */
async function saved(files: (string | null)[]): Promise<boolean> {
  const wanted = files.filter((f): f is string => f !== null).map(absolute);
  const dirty = vscode.workspace.textDocuments.filter(d => d.isDirty && wanted.some(f => samePath(f, d.uri.fsPath)));
  if (!dirty.length) return true;
  const names = dirty.map(d => path.basename(d.uri.fsPath)).join(', ');
  const go = await vscode.window.showWarningMessage(`${names}: there are changes you have not saved.`, { modal: true }, 'Save and go on');
  if (!go) return false;
  for (const doc of dirty) if (!(await doc.save())) return false;
  return true;
}

/**
 * Run an exam command. If it refuses something --force would do, say why and ask;
 * undefined means the user left it at that. `forced` in the answer: they did not.
 */
async function examOrAsk(args: string[]): Promise<ToolResult | undefined> {
  const first = await exam(args);
  if (first.success || typeof first.force !== 'string') return first;
  const label = first.force.replace(/^to /, '');
  const button = label.charAt(0).toUpperCase() + label.slice(1);
  const go = await vscode.window.showWarningMessage(first.error, { modal: true }, button);
  return go ? { ...await exam([...args, '--force']), forced: true } : undefined;
}

async function create(form?: NewForm): Promise<boolean> {
  if (!form) return false;
  const args = ['new', '--kind', form.kind, '--date', form.date, '--start', form.start, '--end', form.end,
    '--computers', form.computers, form.code ? '--access-code' : '--no-access-code'];
  if (form.minutes) args.push('--time-limit', String(form.minutes));
  if (form.from) args.push('--from', form.from, ...(form.questions ? ['--with-questions'] : []));
  // After "--", so that a name starting with "-" is a name.
  const answer = await exam([...args, '--', form.name]);
  if (!formDone('new', answer)) return false;
  const dir = String(answer.dir);
  report(dir, true, `Wrote the folder "${dir}"`, 'It has the start page, the quiz, the receipt page, two guides and a cover '
    + 'sheet, and is listed last in _modules.yml. Nothing is in Canvas yet.');
  return true;
}

/** Close a form in the page when what it asked for is done, or say in it why not. */
function formDone(id: string, answer: ToolResult): boolean {
  void panel?.webview.postMessage(answer.success ? { type: 'formDone', id }
    : { type: 'formError', id, text: answer.error, field: answer.field });
  return answer.success;
}

/** What a teacher changed in the settings of one exam, or in those the course has for all of them. */
async function saveSettings(msg: Message): Promise<boolean> {
  const s = status?.sittings.find(x => x.dir === msg.dir);
  if (!msg.id || (msg.dir && !s)) return false;
  if (!(await saved(s ? s.files.map(f => f.path) : ['config.toml']))) return false;
  const options = Object.entries(msg.values ?? {}).map(([name, value]) => `--${name.replace(/_/g, '-')}=${value}`);
  const answer = await exam(s ? ['settings', s.dir, ...options] : ['defaults', ...options]);
  if (!formDone(msg.id, answer)) return false;
  if (s) worked(s.dir);
  return true;
}

async function sync(s: Sitting, files: string[]): Promise<boolean> {
  if (!(await saved(files))) return false;
  if (s.state === 'open') {
    const go = await vscode.window.showWarningMessage(`Sync "${s.name}" while it is open?`,
      { modal: true, detail: 'Students may be in it now. They get the new version at once.' }, 'Sync');
    if (!go) return false;
  }
  const why = await syncFiles(extension.extensionPath, root, files, `Syncing ${s.name}`);
  if (why) {
    report(s.dir, false, 'The sync stopped', why);
  } else {
    results.delete(s.dir);
    gaveUp.delete(s.dir);
  }
  return true;
}

async function buildSeb(s: Sitting): Promise<boolean> {
  if (!(await saved([...s.files.map(f => f.path), 'config.toml']))) return false;
  const answer = await examOrAsk(['seb', s.dir, '--no-link']);
  if (!answer) return false;
  reportSeb(s, answer);
  return true;
}

function reportSeb(s: Sitting, answer: ToolResult): void {
  report(s.dir, answer.success, answer.success ? 'The SEB file is made' : 'No SEB file was made',
    [answer.error, answer.output].filter(Boolean).join('\n\n'),
    { rules: answer.rules as CardResult['rules'], self_test: answer.self_test as CardResult['self_test'] });
}

async function openSitting(s: Sitting): Promise<boolean> {
  if (!(await saved(s.files.map(f => f.path)))) return false;
  const left = s.track.find(t => t.id === 'ready')?.todo.filter(item => !item.done).map(item => `- ${item.text}`) ?? [];
  const go = await vscode.window.showWarningMessage(`Open "${s.name}"?`, {
    modal: true,
    detail: [
      `Students see the module, its pages and the quiz at once.${s.when ? ` The exam is ${s.when}.` : ''}`,
      ...(left.length ? [`Not done yet:\n${left.join('\n')}`] : []),
      ...(s.seb.exists && !s.seb.linked_by.length
        ? ['No page in Canvas links the SEB file: make sure that every student has it.'] : []),
    ].join('\n\n'),
  }, 'Open sitting');
  if (!go) return false;
  const answer = await examOrAsk(['open', s.dir]);
  if (!answer) return false;
  report(s.dir, answer.success, answer.success ? 'The sitting is open' : 'The sitting was not opened',
    [answer.error, answer.output].filter(Boolean).join('\n\n'));
  return true;
}

async function relock(s: Sitting): Promise<boolean> {
  const go = await vscode.window.showWarningMessage(`Re-lock "${s.name}"?`, {
    modal: true,
    detail: 'Canvas works out every student\'s progress again from the module\'s requirements. Use it after a change to them: '
      + 'until then, students keep what they had already unlocked.',
  }, 'Re-lock');
  if (!go) return false;
  const answer = await runTool(extension.extensionPath, root, 'sync_to_canvas.py',
    ['--relock-module', JSON.stringify(s.module_id ? { module_id: s.module_id } : { module: s.dir })],
    'RELOCK_RESULT_JSON', { log: line => log.appendLine(line) });
  report(s.dir, answer.success, answer.success ? 'The module is re-locked' : 'The module was not re-locked',
    answer.success ? String(answer.message ?? '') : answer.error);
  return true;
}

async function closeSitting(s: Sitting): Promise<boolean> {
  if (!(await saved([...s.files.map(f => f.path), '_modules.yml']))) return false;
  const plan = await examOrAsk(['close', s.dir, '--dry-run']);
  if (!plan) return false;
  if (!plan.success) {
    report(s.dir, false, 'The sitting cannot be closed', plan.error);
    return true;
  }
  const go = await vscode.window.showWarningMessage(`Close "${s.name}"?`,
    { modal: true, detail: String(plan.plan ?? '') }, 'Close sitting');
  if (!go) return false;
  const answer = await exam(['close', s.dir, '--yes', ...(plan.forced ? ['--force'] : [])]);
  report(s.dir, answer.success, answer.success ? 'The sitting is closed' : 'The sitting was not closed',
    [answer.error, answer.output].filter(Boolean).join('\n\n'));
  return true;
}

/**
 * For an exam that is not to be kept. Python deletes it in Canvas and takes it out of the rest of the
 * course. The folder goes to the Recycle Bin from here, as Python has none.
 */
async function deleteExam(s: Sitting): Promise<boolean> {
  const open = vscode.workspace.textDocuments.filter(d => isIn(s, d.uri)).map(d => d.uri.fsPath);
  if (!(await saved([...open, '_modules.yml', ...s.seb.boxed]))) return false;
  const plan = await examOrAsk(['delete', s.dir, '--dry-run']);
  if (!plan) return false;
  if (!plan.success) {
    report(s.dir, false, 'The exam cannot be deleted', plan.error);
    return true;
  }
  const go = await vscode.window.showWarningMessage(`Delete "${s.name}"?`,
    { modal: true, detail: String(plan.plan ?? '') }, 'Delete exam');
  if (!go) return false;
  busy('Deleting…');
  const answer = await exam(['delete', s.dir, '--yes', ...(plan.forced ? ['--force'] : [])]);
  if (!answer.success || !answer.folder) {              // no folder to move: another course has the exam too
    report(s.dir, answer.success, answer.success ? 'The exam is deleted in this course' : 'The exam was not deleted',
      [answer.error, answer.output].filter(Boolean).join('\n\n'));
    courseChanged();                                    // after an error too: some of it may be gone
    return true;
  }
  const kept = await moveToBin(s, String(answer.folder));

  const pages = answer.pages as string[], users = answer.used_by as string[];
  const why = pages.length ? await syncFiles(extension.extensionPath, root, pages, `Syncing ${pages.join(' and ')}`) : undefined;
  const left = [
    ...(why ? [`The sync of ${pages.join(' and ')} stopped, so students still see the download link: ${why}`] : []),
    ...(users.length ? [`Take out what uses a file in the exam's folder: ${users.join(', ')}.`] : []),
  ];
  if (kept) {
    report(s.dir, false, 'The folder is still here', [`The exam is deleted, but its folder could not be moved to the ${answer.bin}. `
      + `Close what is open in it, and press Delete exam again. ${kept}`, ...left].join('\n\n'));
  } else {
    results.delete(s.dir);
    gaveUp.delete(s.dir);
    // The card is gone, so what there is to say is said here.
    const text = [`"${s.name}" is deleted. Its folder is in the ${answer.bin}.`, ...left].join(' ');
    void (left.length ? vscode.window.showWarningMessage(text) : vscode.window.showInformationMessage(text));
  }
  courseChanged();
  return true;
}

/** Move the sitting's folder to the Recycle Bin. Returns why it could not be done, or ''. */
async function moveToBin(s: Sitting, folder: string): Promise<string> {
  // A tab that is left open could write its file again.
  await vscode.window.tabGroups.close(vscode.window.tabGroups.all.flatMap(group => group.tabs).filter(tab => {
    const files = (tab.input ?? {}) as { uri?: vscode.Uri; original?: vscode.Uri; modified?: vscode.Uri };
    return [files.uri, files.original, files.modified].some(uri => uri && isIn(s, uri));
  }));
  try {
    await vscode.workspace.fs.delete(vscode.Uri.file(absolute(folder)), { recursive: true, useTrash: true });
    return '';
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}

// ── What to hand out ────────────────────────────────────────────────

/** Show the files in the computer's file manager, to attach to a message or to copy. */
async function reveal(s: Sitting): Promise<void> {
  const files = [s.seb.exists ? s.seb.file : null, ...s.guides.map(g => g.pdf), s.word?.file, s.quiz];
  const file = files.find((f): f is string => !!f && fs.existsSync(absolute(f)));
  if (file) await vscode.commands.executeCommand('revealFileInOS', vscode.Uri.file(absolute(file)));
}

async function copyLink(s: Sitting): Promise<void> {
  await vscode.env.clipboard.writeText(s.seb.link);
  vscode.window.showInformationMessage(
    'Copied. The link is for a page directly in the course folder. The page must be outside the sitting, where students '
    + 'reach it in an ordinary browser. Sync it afterwards: the file is uploaded with the page.');
}

async function addLink(s: Sitting): Promise<boolean> {
  const page = s.seb.page;
  if (!page) {
    const go = await vscode.window.showWarningMessage('There is no page for the download link.', {
      modal: true, detail: `${s.seb.no_page.charAt(0).toUpperCase() + s.seb.no_page.slice(1)}.`,
    }, 'Open config.toml');
    if (go) await openFile('config.toml');
    return false;
  }
  if (!(await saved([page]))) return false;
  const go = await vscode.window.showWarningMessage(`Put the download link on ${page}?`, {
    modal: true,
    detail: `A box with a link to ${path.basename(s.seb.file ?? '')} goes at the top of the page. The page is then synced, as it is `
      + 'now in your folder, and the file goes to Canvas with it. Students who see the page see the link.',
  }, 'Add and sync');
  return go ? linkAndSync(s, []) : false;
}

async function removeLink(s: Sitting): Promise<boolean> {
  if (!(await saved(s.seb.boxed))) return false;
  const pages = s.seb.boxed.join(' and ');
  const go = await vscode.window.showWarningMessage(`Take the download link out of ${pages}?`, {
    modal: true, detail: 'The page is then synced, as it is now in your folder, so students no longer see the link.',
  }, 'Remove and sync');
  return go ? linkAndSync(s, ['--remove']) : false;
}

async function linkAndSync(s: Sitting, options: string[]): Promise<boolean> {
  const answer = await exam(['link', s.dir, ...options]);
  if (!answer.success) {
    report(s.dir, false, 'The download link was not changed', answer.error);
    return true;
  }
  const pages = answer.pages as string[];
  const why = pages.length ? await syncFiles(extension.extensionPath, root, pages, `Syncing ${s.name}`) : undefined;
  report(s.dir, !why, why ? 'The sync stopped' : options.length ? 'The download link is removed' : 'The download link is in Canvas',
    [why, answer.output].filter(Boolean).join('\n\n'));
  return true;
}

/** Python opens the PDF: VS Code gives Windows an address, in which an "ö" in a folder's name comes out wrong. */
async function viewGuide(s: Sitting, g: Guide): Promise<boolean> {
  if (!(await saved([...s.files.map(f => f.path), 'config.toml', g.text]))) return false;
  const answer = await exam(['guides', s.dir, '--view', g.id]);
  if (answer.success) worked(s.dir);
  else report(s.dir, false, 'The PDF was not opened', answer.error);
  return !g.current || !answer.success;
}

async function viewWord(s: Sitting, options: string[] = []): Promise<boolean> {
  if (!(await saved([...s.files.map(f => f.path), 'config.toml']))) return false;
  const answer = await exam(['guides', s.dir, '--view', 'word', ...options]);
  if (answer.success) worked(s.dir);
  else report(s.dir, false, 'The Word file was not opened', answer.error);
  return true;
}

async function fillInAgain(s: Sitting): Promise<boolean> {
  const go = await vscode.window.showWarningMessage('Fill in the form again?', {
    modal: true,
    detail: `${path.basename(s.word?.file ?? '')} is replaced by a new one with the exam's details. The changes you have made in it are lost.`,
  }, 'Fill in again');
  return go ? viewWord(s, ['--force']) : false;
}

async function editForm(s: Sitting): Promise<boolean> {
  const answer = await exam(['guides', s.dir, '--edit', 'word']);
  if (!answer.success) report(s.dir, false, 'The form was not opened', answer.error);
  return !answer.success;
}

async function editGuide(s: Sitting, g: Guide): Promise<boolean> {
  if (g.whose === 'sitting') {
    await openFile(g.text);
    return false;
  }
  const answer = await exam(['guides', s.dir, '--edit', g.id]);
  if (answer.success) await openFile(String(answer.path));
  else report(s.dir, false, 'The text was not opened', answer.error);
  return true;
}

async function useAsTemplate(s: Sitting, g: Guide): Promise<boolean> {
  if (!(await saved([g.text]))) return false;
  const answer = await examOrAsk(['guides', s.dir, '--template', g.id]);
  if (!answer) return false;
  if (!answer.success) {
    report(s.dir, false, 'No template was made', answer.error);
    return true;
  }
  // The text has moved. Left open, its tab would write the old file again.
  const tabs = vscode.window.tabGroups.all.flatMap(group => group.tabs).filter(tab => g.text !== null
    && tab.input instanceof vscode.TabInputText && samePath(tab.input.uri.fsPath, g.text));
  await vscode.window.tabGroups.close(tabs);
  report(s.dir, true, `${g.label}: the text is the course's template now`,
    `Every sitting without a text of its own uses it, and so does this one. It is in ${answer.path}.`);
  return true;
}
