import * as vscode from 'vscode';
import * as path from 'path';
import { spawn } from 'child_process';
import { resolvePython, resolveCqsRoot } from '../python/venvResolver';
import { getCourseRoot, resolveCourseRoot, setCourseRoot } from '../config/configLoader';
import { ensureToken, needsToken, offerTokenMigration } from '../config/canvasToken';
import { diffFileWithCanvas } from '../commands/diffWithCanvas';
import { onDidFinishSync, showSyncMenu } from '../commands/syncToCanvas';
import { setSyncing } from './statusBar';
import { availableUpdate, onDidChangeUpdate, runUpdate } from '../commands/updateCheck';
import {
  rollups, rollupKey, loadRollups, handleRollup, subscribeRollups,
  renderRollupCtl, renderRollupSummary, ROLLUP_CSS, ROLLUP_SCRIPT,
} from './rollups';

// ── Course Board ────────────────────────────────────────────────────
//
// The course in one view: every module and item in the order a sync will
// produce, matched against what Canvas holds. Modules and items are dragged
// to reorder them (courses with _modules.yml / _order.yml), and every action
// that talks to Canvas starts here.
//
// It opens whatever state the course is in. Without a working Canvas
// connection it shows the local course with a banner saying what to fix.
// All HTML is rendered server-side (in TypeScript) to avoid webview
// messaging / document.write issues.

let currentPanel: vscode.WebviewPanel | undefined;
let extContext: vscode.ExtensionContext | undefined;
let askedToConvert = false;
/** Global state: the teacher closed the drag hint. */
const HINT_KEY = 'cqs.courseBoard.dragHintClosed';
const log = vscode.window.createOutputChannel('CQS Course Board');


interface ModuleItem {
  title: string;
  type: string;
  published: boolean;
  indent: number;
  local_path: string | null;
  external_url?: string;
  content_id?: number | null;
  page_url?: string | null;
  module_item_id?: number | null;
  html_url?: string;
  updated_at?: string;
  local_mtime?: string;
  // The sync's own test: content fingerprint vs the one recorded at the last
  // sync. true changed, false unchanged, null/undefined no fingerprint yet.
  local_changed?: boolean | null;
  last_synced_at?: string;
  // true drifted, false checked and clean, null/undefined not checked.
  canvas_drift?: boolean | null;
  // Subheaders and external links: how Canvas differs from the file (#46).
  drift_detail?: string;
  // Subheaders and external links with no sync record: does Canvas agree
  // with the file? true agrees, false differs (drift_detail says how).
  matches_file?: boolean;
  // A file outside modules (#60): no module item; content_id is its own id.
  root?: boolean;
  canvas_kind?: string;
  local_only?: boolean;
  // No Canvas connection: only the local side is known.
  offline?: boolean;
  // false: a Canvas item whose file the course layout leaves out.
  included?: boolean;
  // What students must do with the item, in words, or ''. Absent from an older cqs.
  requirement?: string;
}

interface Module {
  name: string;
  id: number | null;          // null: not in Canvas yet
  published: boolean | null;
  items: ModuleItem[];
  local_dir?: string;
  in_layout?: boolean;        // a module of the local course
  unlisted?: string[];        // files in the folder the sync leaves out
  sequential?: boolean;       // students go through the requirements in order
  exam?: boolean;             // an exam of the Exams panel. Absent from an older cqs.
}

interface Problem {
  level: 'error' | 'warning' | 'info';
  code?: string;
  message: string;
  action?: string;
  path?: string;
}

interface StructureData {
  course_name: string | null;
  course_code: string;
  course_id: number | null;
  total_students?: number | null;
  term?: string;
  workflow_state?: string;
  connected?: boolean;
  problems?: Problem[];
  layout?: {
    mode: 'order-files' | 'nn-prefix';
    problems: Problem[];
    unlisted_dirs: string[];
    root_items: string[];
  };
  modules: Module[];
  // Files outside modules as full rows (#60). Absent from an older cqs.
  root_rows?: ModuleItem[];
}

export async function openCourseBoard(context: vscode.ExtensionContext, course?: unknown): Promise<void> {
  extContext = context;
  const extensionPath = context.extensionPath;
  log.appendLine('[open] called');

  // The workspace may be a parent of the course (or of several courses).
  const root = await resolveCourseRoot(course);
  if (!root) return;
  setCourseRoot(root);
  log.appendLine(`[open] course folder: ${root}`);
  // A course that still names a token file in config.toml: offer, once, to
  // move it to the central folder (#74). Not awaited: the board opens anyway.
  // No token at all: ask for one (once a session; the banner keeps its button).
  void offerTokenMigration(context, root)
    .then(async copied => copied || (needsToken(root) && await ensureToken(root, false)))
    .then(saved => { if (saved) void refreshPanel(extensionPath); })
    .catch(() => undefined);

  if (currentPanel) {
    currentPanel.title = `Course Board: ${path.basename(root)}`;
    currentPanel.reveal();
    await refreshPanel(extensionPath);
    return;
  }

  currentPanel = vscode.window.createWebviewPanel(
    'cqs.courseBoard',
    `Course Board: ${path.basename(root)}`,
    vscode.ViewColumn.One,
    { enableScripts: true, retainContextWhenHidden: true }
  );

  currentPanel.webview.onDidReceiveMessage(async (msg) => {
    const ws = getCourseRoot();
    if (msg.type === 'openFile') {
      if (ws && msg.path) {
        const uri = vscode.Uri.file(path.join(ws, msg.path));
        vscode.window.showTextDocument(uri);
      }
    } else if (msg.type === 'diff') {
      if (msg.localPath) await diffFileWithCanvas(extensionPath, msg.localPath);
    } else if (msg.type === 'syncAll') {
      // The Sync tab's Sync All Files, aimed at the course on the board.
      await showSyncMenu(extensionPath, ws);
    } else if (msg.type === 'refresh') {
      await refreshPanel(extensionPath, !!msg.withDrift);
    } else if (msg.type === 'sync') {
      if (ws && msg.localPath) {
        await handleSync(extensionPath, ws, msg.localPath, true);
        await refreshPanel(extensionPath);
      }
    } else if (msg.type === 'import') {
      await handleImport(extensionPath, msg.itemData);
    } else if (msg.type === 'importModule') {
      // Import all canvas-only items in a module sequentially
      const items: Record<string, unknown>[] = msg.items;
      let imported = 0;
      let failed = 0;
      for (const itemData of items) {
        try {
          await handleImport(extensionPath, itemData);
          imported++;
        } catch {
          failed++;
        }
      }
      const summary = `Module import: ${imported} imported` + (failed ? `, ${failed} failed` : '');
      if (failed) {
        vscode.window.showWarningMessage(summary);
      } else {
        vscode.window.showInformationMessage(summary);
      }
      await refreshPanel(extensionPath);
    } else if (msg.type === 'batchSync') {
      // Sync multiple local items sequentially (no --force for batch)
      const ws = getCourseRoot();
      if (ws) {
        let synced = 0;
        for (const localPath of msg.paths as string[]) {
          await handleSync(extensionPath, ws, localPath, false);
          synced++;
        }
        vscode.window.showInformationMessage(`Synced ${synced} item(s) to Canvas.`);
        await refreshPanel(extensionPath);
      }
    } else if (msg.type === 'batchImport') {
      // Import multiple canvas-only items sequentially
      const items: Record<string, unknown>[] = msg.items;
      let imported = 0;
      let failed = 0;
      for (const itemData of items) {
        try {
          await handleImport(extensionPath, itemData);
          imported++;
        } catch {
          failed++;
        }
      }
      const summary = `Batch import: ${imported} imported` + (failed ? `, ${failed} failed` : '');
      if (failed) {
        vscode.window.showWarningMessage(summary);
      } else {
        vscode.window.showInformationMessage(summary);
      }
      await refreshPanel(extensionPath);
    } else if (msg.type === 'openUrl') {
      if (msg.url) {
        vscode.env.openExternal(vscode.Uri.parse(msg.url));
      }
    } else if (msg.type === 'setPublished') {
      await handleSetPublished(extensionPath, msg.data);
    } else if (msg.type === 'createItem') {
      await handleCreateItem(extensionPath, msg.moduleDir, msg.itemType, msg.moduleName);
    } else if (msg.type === 'createModule') {
      await handleCreateModule(extensionPath);
    } else if (msg.type === 'batchDelete') {
      await handleBatchDelete(extensionPath, msg.items);
    } else if (msg.type === 'rollup') {
      await handleRollup(extensionPath, msg.action, msg.target);
    } else if (msg.type === 'openConfig') {
      await openConfig();
    } else if (msg.type === 'setToken') {
      const saved = await vscode.commands.executeCommand<boolean>('cqs.setCanvasToken', { root: ws });
      if (saved) await refreshPanel(extensionPath);
    } else if (msg.type === 'boardOp') {
      await handleBoardOp(extensionPath, msg.op);
    } else if (msg.type === 'convert') {
      await handleConvert(extensionPath);
    } else if (msg.type === 'runUpdate') {
      runUpdate();
    } else if (msg.type === 'dismissHint') {
      await extContext?.globalState.update(HINT_KEY, true);
    }
  });

  const panel = currentPanel;
  const rollupSub = subscribeRollups((m) => { panel.webview.postMessage(m); });
  // After a full sync, from here or the Sync tab, the statuses are stale.
  const syncSub = onDidFinishSync(() => { void refreshPanel(extensionPath); });
  // An update found while the board is open: its button appears without a
  // redraw, which would ask Canvas everything again.
  const updateSub = onDidChangeUpdate(() => {
    const u = extContext ? availableUpdate(extContext) : undefined;
    void panel.webview.postMessage({ type: 'updateSlot', html: u ? updateButtonHtml(u.version) : '' });
  });
  currentPanel.onDidDispose(() => { currentPanel = undefined; rollupSub.dispose(); syncSub.dispose(); updateSub.dispose(); });

  // Show loading, then fetch and render
  currentPanel.webview.html = wrapHtml('<div class="loading">Reading the course and asking Canvas...</div>');
  await refreshPanel(extensionPath);
}

async function refreshPanel(extensionPath: string, withDrift = false): Promise<void> {
  if (!currentPanel) return;
  // The rollup scan is local and cheap, so it rides along with every load.
  const [result] = await Promise.all([
    fetchStructure(extensionPath, withDrift),
    loadRollups(extensionPath),
  ]);
  if (!currentPanel) return;

  if (result.type === 'error') {
    currentPanel.webview.html = wrapHtml(renderFatal(result.message || 'Unknown error'));
  } else if (result.data) {
    currentPanel.webview.html = wrapHtml(renderBody(result.data));
    if ((result.data.problems || []).some(p => p.code === 'nn_prefix')) {
      offerConversion(extensionPath);
    }
  }
}

// ── Config, board edits, conversion ─────────────────────────────────

const CONFIG_STARTER = `# CanvasQuartoSync course settings. The user guide lists every setting.

course_id      = 0     # the number in the Canvas course address: .../courses/12345
canvas_api_url = ""    # e.g. "https://yourschool.instructure.com"

# The Canvas API token never goes in the course folder. Save it once for all
# your courses with the command "Set Canvas Token" (or 'cqs token set').
`;

async function openConfig(): Promise<void> {
  const ws = getCourseRoot();
  if (!ws) {
    vscode.window.showErrorMessage('Open the course folder first.');
    return;
  }
  const cfg = path.join(ws, 'config.toml');
  if (!fs.existsSync(cfg)) {
    const pick = await vscode.window.showWarningMessage(
      'This folder has no config.toml.', 'Create config.toml');
    if (pick !== 'Create config.toml') return;
    fs.writeFileSync(cfg, CONFIG_STARTER, 'utf-8');
  }
  await vscode.window.showTextDocument(vscode.Uri.file(cfg));
}

/** Run course_board.py. Local only: it never talks to Canvas. */
function runBoard(extensionPath: string, ws: string, args: string[]): Promise<{ code: number; stdout: string; stderr: string }> {
  return new Promise((resolve) => {
    const pythonPath = resolvePython();
    if (!pythonPath) {
      resolve({ code: 1, stdout: '', stderr: 'Python venv not found. Run install.ps1.' });
      return;
    }
    const script = path.join(resolveCqsRoot(extensionPath), 'course_board.py');
    let stdout = '';
    let stderr = '';
    const proc = spawn(pythonPath, [script, ws, ...args], { cwd: ws, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    proc.stdout?.on('data', (d: Buffer) => { stdout += d.toString(); });
    proc.stderr?.on('data', (d: Buffer) => { stderr += d.toString(); });
    proc.on('close', (code) => resolve({ code: code ?? 1, stdout, stderr }));
    proc.on('error', (err) => resolve({ code: 1, stdout, stderr: err.message }));
  });
}

async function handleBoardOp(extensionPath: string, op: Record<string, unknown>): Promise<void> {
  const ws = getCourseRoot();
  if (!ws || !op) return;
  const res = await runBoard(extensionPath, ws, ['op', JSON.stringify(op)]);
  const line = res.stdout.split('\n').find(l => l.trim().startsWith('BOARD_RESULT_JSON:'));
  try {
    const out = line ? JSON.parse(line.trim().slice('BOARD_RESULT_JSON:'.length)) : null;
    if (!out) {
      vscode.window.showErrorMessage('Course Board: ' + (res.stderr.trim() || 'no answer from course_board.py').slice(0, 400));
    } else if (!out.success) {
      vscode.window.showErrorMessage('Course Board: ' + out.error);
    } else {
      vscode.window.setStatusBarMessage('$(check) ' + out.message, 4000);
    }
  } catch {
    vscode.window.showErrorMessage('Course Board: could not read the result.');
  }
  await refreshPanel(extensionPath);
}

/** Ask once per session whether an NN_ course should move to order files. */
function offerConversion(extensionPath: string): void {
  if (askedToConvert || !extContext) return;
  askedToConvert = true;
  if (extContext.workspaceState.get<boolean>('cqs.convertDismissed')) return;
  vscode.window.showInformationMessage(
    'This course orders modules with NN_ prefixes in file names. Convert it to order files, '
      + 'so you can rearrange it by dragging in the Course Board?',
    'Preview conversion', 'Not now', "Don't ask again"
  ).then((pick) => {
    if (pick === 'Preview conversion') {
      handleConvert(extensionPath);
    } else if (pick === "Don't ask again") {
      extContext?.workspaceState.update('cqs.convertDismissed', true);
    }
  });
}

/** Show what the conversion would do, then do it if asked. */
async function handleConvert(extensionPath: string): Promise<void> {
  const ws = getCourseRoot();
  if (!ws) return;
  const dry = await runBoard(extensionPath, ws, ['migrate', '--dry-run']);
  if (dry.code !== 0) {
    vscode.window.showErrorMessage('Cannot convert: ' + (dry.stderr.trim() || dry.stdout.trim()).slice(0, 400));
    return;
  }
  const doc = await vscode.workspace.openTextDocument({
    content: 'Converting this course from NN_ prefixes to order files\n'
      + '=========================================================\n\n'
      + 'Nothing has changed yet. This is what Convert would do. Nothing in Canvas changes:\n'
      + 'the next sync shows the same module names and item titles.\n\n'
      + dry.stdout,
    language: 'plaintext',
  });
  await vscode.window.showTextDocument(doc, { viewColumn: vscode.ViewColumn.Beside, preview: true });

  const pick = await vscode.window.showWarningMessage(
    'Convert this course to order files?',
    {
      modal: true,
      detail: 'Module folders and their files lose the NN_ prefix, links to them are updated, and '
        + '_modules.yml and _order.yml are written in the current order. The sync map follows, so '
        + 'Canvas ids are kept.\n\nCommit the result as one change. In a team course, ask the others '
        + 'to commit and push first, and to pull afterwards.',
    },
    'Convert'
  );
  if (pick !== 'Convert') return;

  let res = await runBoard(extensionPath, ws, ['migrate']);
  if (res.code !== 0 && /uncommitted/.test(res.stderr)) {
    const again = await vscode.window.showWarningMessage(
      'The course has uncommitted changes.',
      { modal: true, detail: 'Converting now mixes the renames with your other changes. Commit them first if you can.' },
      'Convert anyway'
    );
    if (again !== 'Convert anyway') return;
    res = await runBoard(extensionPath, ws, ['migrate', '--allow-dirty']);
  }
  if (res.code !== 0) {
    vscode.window.showErrorMessage('Conversion failed: ' + (res.stderr.trim() || res.stdout.trim()).slice(0, 400));
  } else {
    log.appendLine('[convert]\n' + res.stdout);
    vscode.window.showInformationMessage(
      'Converted to order files. Drag modules and items in the Course Board to reorder them.',
      'Show changes'
    ).then((p) => { if (p === 'Show changes') vscode.commands.executeCommand('workbench.view.scm'); });
  }
  await refreshPanel(extensionPath);
}

/**
 * Publish or unpublish, then offer Undo.
 *
 * The toggle sits in a row of other buttons, and a click on it goes straight
 * to students. Undo sends the opposite state through the same path, so the
 * file is written back too; it is not offered again for the undo itself.
 */
async function handleSetPublished(extensionPath: string, data: Record<string, unknown>, undoable = true): Promise<void> {
  const ws = getCourseRoot();
  if (!ws) return;
  const pythonPath = resolvePython();
  if (!pythonPath) return;

  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');
  const pubJson = JSON.stringify(data);
  const args = [scriptPath, ws, '--set-published', pubJson];

  setSyncing(true);
  const result = await new Promise<string>((resolve) => {
    let stdout = '';
    const proc = spawn(pythonPath, args, { cwd: ws, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    proc.stdout?.on('data', (d: Buffer) => { stdout += d.toString(); });
    proc.on('close', () => { setSyncing(false); resolve(stdout); });
    proc.on('error', () => { setSyncing(false); resolve(''); });
  });

  const jsonLine = result.split('\n').find(l => l.trim().startsWith('PUBLISH_RESULT_JSON:'));
  if (jsonLine) {
    try {
      const res = JSON.parse(jsonLine.trim().replace('PUBLISH_RESULT_JSON:', ''));
      if (res.success) {
        if (undoable && typeof data.published === 'boolean') {
          // Not awaited: the board redraws now, while the notification waits.
          void vscode.window.showInformationMessage(res.message, 'Undo').then((pick) => {
            if (pick === 'Undo') {
              void handleSetPublished(extensionPath, { ...data, published: !data.published }, false);
            }
          });
        } else {
          vscode.window.showInformationMessage(res.message);
        }
      } else {
        vscode.window.showErrorMessage('Publish failed: ' + res.error);
      }
    } catch {
      vscode.window.showErrorMessage('Failed to parse publish result.');
    }
  }
  await refreshPanel(extensionPath);
}

async function handleSync(extensionPath: string, ws: string, localPath: string, force: boolean): Promise<void> {
  const pythonPath = resolvePython();
  if (!pythonPath) return;
  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');
  const args = [scriptPath, ws, '--only', localPath];
  if (force) args.push('--force');

  // Close previous sync terminal
  const TERM_NAME = 'Canvas Sync';
  vscode.window.terminals.filter(t => t.name === TERM_NAME).forEach(t => t.dispose());

  setSyncing(true);
  await new Promise<void>((resolve) => {
    const writeEmitter = new vscode.EventEmitter<string>();
    const closeEmitter = new vscode.EventEmitter<number | void>();
    const pty: vscode.Pseudoterminal = {
      onDidWrite: writeEmitter.event,
      onDidClose: closeEmitter.event,
      open() {
        writeEmitter.fire(`\x1b[1m> Syncing ${path.basename(localPath)}...\x1b[0m\r\n\r\n`);
        const proc = spawn(pythonPath, args, { cwd: ws, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
        proc.stdout?.on('data', (d: Buffer) => {
          for (const line of d.toString().split('\n')) {
            if (line) writeEmitter.fire(line + '\r\n');
          }
        });
        proc.stderr?.on('data', (d: Buffer) => {
          writeEmitter.fire(`\x1b[31m${d.toString().replace(/\n/g, '\r\n')}\x1b[0m`);
        });
        proc.on('close', (code) => {
          writeEmitter.fire('\r\n');
          if (code === 0) {
            writeEmitter.fire(`\x1b[32m✔ Sync complete.\x1b[0m\r\n`);
          } else {
            writeEmitter.fire(`\x1b[31m✖ Sync failed (exit ${code}).\x1b[0m\r\n`);
          }
          setSyncing(false);
          resolve();
        });
        proc.on('error', (err) => {
          writeEmitter.fire(`\x1b[31mError: ${err.message}\x1b[0m\r\n`);
          setSyncing(false);
          resolve();
        });
      },
      close() {},
    };
    const terminal = vscode.window.createTerminal({ name: TERM_NAME, pty });
    terminal.show(true);
  });
}

async function handleImport(extensionPath: string, itemData: Record<string, unknown>): Promise<void> {
  const ws = getCourseRoot();
  if (!ws) return;
  const pythonPath = resolvePython();
  if (!pythonPath) return;

  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');
  const itemJson = JSON.stringify(itemData);
  const args = [scriptPath, ws, '--import-item', itemJson];

  setSyncing(true);
  const result = await new Promise<string>((resolve) => {
    let stdout = '';
    let stderr = '';
    const proc = spawn(pythonPath, args, { cwd: ws, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    proc.stdout?.on('data', (d: Buffer) => { stdout += d.toString(); });
    proc.stderr?.on('data', (d: Buffer) => { stderr += d.toString(); });
    proc.on('close', () => { setSyncing(false); resolve(stdout); });
    proc.on('error', () => { setSyncing(false); resolve(''); });
  });

  const jsonLine = result.split('\n').find(l => l.trim().startsWith('IMPORT_RESULT_JSON:'));
  if (jsonLine) {
    try {
      const res = JSON.parse(jsonLine.trim().replace('IMPORT_RESULT_JSON:', ''));
      if (res.success) {
        vscode.window.showInformationMessage('Imported: ' + res.file);
        // Open the file
        const uri = vscode.Uri.file(path.join(ws, res.file));
        vscode.window.showTextDocument(uri);
        // Refresh the panel
        await refreshPanel(extensionPath);
      } else {
        vscode.window.showErrorMessage('Import failed: ' + res.error);
      }
    } catch {
      vscode.window.showErrorMessage('Failed to parse import result.');
    }
  } else {
    vscode.window.showErrorMessage('Import produced no output.');
  }
}

import * as fs from 'fs';

const ITEM_TEMPLATES: Record<string, string> = {
  page: `---
title: "New Page"
canvas:
  type: page
  published: false
---

`,
  assignment: `---
title: "New Assignment"
canvas:
  type: assignment
  published: false
  points: 0
  submission_types:
  - online_upload
---

`,
  quiz: `---
title: "New Quiz"
canvas:
  type: quiz
  published: false
---

`,
  external_url: `---
title: "New Link"
canvas:
  type: external_url
  url: ""
  published: false
  new_tab: true
---
`,
};

const TYPE_LABELS: Record<string, string> = {
  page: 'Page',
  assignment: 'Assignment',
  quiz: 'Quiz',
  external_url: 'External_URL',
};

async function handleCreateItem(extensionPath: string, moduleDir: string, itemType: string, moduleName?: string): Promise<void> {
  const ws = getCourseRoot();
  if (!ws) return;

  const template = ITEM_TEMPLATES[itemType];
  if (!template) {
    vscode.window.showErrorMessage('Unknown item type: ' + itemType);
    return;
  }

  const modPath = path.join(ws, moduleDir);
  if (!fs.existsSync(modPath)) {
    fs.mkdirSync(modPath, { recursive: true });
  }

  // A course with order files names files plainly and lists the folder in
  // _modules.yml; an NN_ course numbers them.
  const ordered = fs.existsSync(path.join(ws, '_modules.yml'));
  let prefix = '';
  if (!ordered) {
    // Determine next file index
    const existing = fs.readdirSync(modPath).filter(f => /^\d{2,}_/.test(f)).sort();
    let nextIdx = 1;
    if (existing.length > 0) {
      const m = existing[existing.length - 1].match(/^(\d+)/);
      if (m) nextIdx = parseInt(m[1], 10) + 1;
    }
    prefix = nextIdx.toString().padStart(2, '0') + '_';
  }
  const label = TYPE_LABELS[itemType] || 'Item';

  // Find next unused "New <Label>" suffix by scanning existing filenames
  const baseRe = new RegExp(`^${ordered ? '' : '\\d{2,}_'}New_${label}(?:_(\\d+))?\\.qmd$`, 'i');
  let suffix = 0;
  for (const f of fs.readdirSync(modPath)) {
    const m = f.match(baseRe);
    if (m) {
      const n = m[1] ? parseInt(m[1], 10) : 1;
      if (n > suffix) suffix = n;
    }
  }
  const nextSuffix = suffix === 0 ? 1 : suffix + 1;
  const titleName = nextSuffix === 1 ? `New ${label}` : `New ${label} ${nextSuffix}`;
  const fileSuffix = nextSuffix === 1 ? '' : `_${nextSuffix}`;
  const filename = `${prefix}New_${label}${fileSuffix}.qmd`;
  const filePath = path.join(modPath, filename);

  const content = template.replace(/title: "New [^"]+"/, `title: "${titleName}"`);
  fs.writeFileSync(filePath, content, 'utf-8');
  if (ordered) {
    // A module that so far existed only in Canvas becomes part of the course.
    // Already listed: add-module changes nothing.
    await runBoard(extensionPath, ws, ['op', JSON.stringify({ op: 'add-module', dir: moduleDir, name: moduleName })]);
  }
  const uri = vscode.Uri.file(filePath);
  await vscode.window.showTextDocument(uri);
  await refreshPanel(extensionPath);
}

async function handleCreateModule(extensionPath: string): Promise<void> {
  const ws = getCourseRoot();
  if (!ws) return;

  const name = await vscode.window.showInputBox({
    prompt: 'Name of the new module',
    placeHolder: 'e.g. Introduction to Sensors',
    validateInput: (v) => (v && v.trim() ? null : 'Name is required'),
  });
  if (!name) return;

  const pubPick = await vscode.window.showQuickPick(
    [
      { label: 'Draft', description: 'Create unpublished', value: false },
      { label: 'Published', description: 'Create and publish immediately', value: true },
    ],
    { placeHolder: 'Publish state for the new module' }
  );
  if (!pubPick) return;

  const pythonPath = resolvePython();
  if (!pythonPath) return;
  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');
  const payload = JSON.stringify({ name: name.trim(), published: pubPick.value });
  const args = [scriptPath, ws, '--create-module', payload];

  setSyncing(true);
  const result = await new Promise<string>((resolve) => {
    let stdout = '';
    const proc = spawn(pythonPath, args, { cwd: ws, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    proc.stdout?.on('data', (d: Buffer) => { stdout += d.toString(); });
    proc.on('close', () => { setSyncing(false); resolve(stdout); });
    proc.on('error', () => { setSyncing(false); resolve(''); });
  });

  const jsonLine = result.split('\n').find(l => l.trim().startsWith('CREATE_MODULE_JSON:'));
  if (jsonLine) {
    try {
      const res = JSON.parse(jsonLine.trim().replace('CREATE_MODULE_JSON:', ''));
      if (res.success) {
        vscode.window.showInformationMessage(res.message + (res.module_dir ? ` (${res.module_dir})` : ''));
      } else {
        vscode.window.showErrorMessage('Create module failed: ' + res.error);
      }
    } catch {
      vscode.window.showErrorMessage('Failed to parse create-module result.');
    }
  } else {
    vscode.window.showErrorMessage('Create module produced no output.');
  }
  await refreshPanel(extensionPath);
}

/**
 * What a delete does, for each kind of row that is selected. Canvas keeps what a module holds: only a
 * row outside modules ('content', #60) is the page or the quiz itself.
 */
function deleteDetail(items: Record<string, unknown>[]): string {
  const say = (which: (i: Record<string, unknown>) => boolean, one: string, more: string): string[] => {
    const n = items.filter(which).length;
    return n ? [`${n} ${n === 1 ? one : more}`] : [];
  };
  const exams = items.filter(i => i.exam).map(i => `"${i.exam}"`);
  return [
    ...say(i => i.target === 'module' && i.module_id != null,
      'module is deleted in Canvas, and so is its folder on your computer. Its pages, assignments and quizzes stay in Canvas, outside any module.',
      'modules are deleted in Canvas, and so are their folders on your computer. Their pages, assignments and quizzes stay in Canvas, outside any module.'),
    ...say(i => i.target === 'module' && i.module_id == null,
      'module that is not in Canvas: its folder on your computer is deleted.',
      'modules that are not in Canvas: their folders on your computer are deleted.'),
    ...say(i => i.target === 'item',
      'item is taken out of its module in Canvas, and its file on your computer is deleted. The page, assignment or quiz itself stays in Canvas.',
      'items are taken out of their modules in Canvas, and their files on your computer are deleted. The pages, assignments and quizzes themselves stay in Canvas.'),
    ...say(i => i.target === 'content',
      'item outside modules is deleted in Canvas, with all that students have submitted to it, and so is its file on your computer.',
      'items outside modules are deleted in Canvas, with all that students have submitted to them, and so are their files on your computer.'),
    ...say(i => i.target === 'local_file', 'file on your computer is deleted.', 'files on your computer are deleted.'),
    ...(exams.length ? [`${exams.join(' and ')} ${exams.length === 1 ? 'is an exam' : 'are exams'}. To delete `
      + `${exams.length === 1 ? 'its pages and its quiz' : 'their pages and quizzes'} in Canvas too, use Delete exam in the Exams panel instead.`] : []),
    'This cannot be undone.',
  ].join('\n\n');
}

async function handleBatchDelete(extensionPath: string, items: Record<string, unknown>[]): Promise<void> {
  const ws = getCourseRoot();
  if (!ws || !items || items.length === 0) return;

  const detail = deleteDetail(items);
  const choice = await vscode.window.showWarningMessage(
    `Delete ${items.length} selected item${items.length > 1 ? 's' : ''}?`,
    { modal: true, detail },
    'Delete'
  );
  if (choice !== 'Delete') return;

  const pythonPath = resolvePython();
  if (!pythonPath) return;
  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');
  const payload = JSON.stringify({ items });
  const args = [scriptPath, ws, '--delete', payload];

  setSyncing(true);
  const result = await new Promise<string>((resolve) => {
    let stdout = '';
    const proc = spawn(pythonPath, args, { cwd: ws, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    proc.stdout?.on('data', (d: Buffer) => { stdout += d.toString(); });
    proc.on('close', () => { setSyncing(false); resolve(stdout); });
    proc.on('error', () => { setSyncing(false); resolve(''); });
  });

  const jsonLine = result.split('\n').find(l => l.trim().startsWith('DELETE_RESULT_JSON:'));
  if (jsonLine) {
    try {
      const res = JSON.parse(jsonLine.trim().replace('DELETE_RESULT_JSON:', ''));
      const msg = `Deleted ${res.deleted}` + (res.failed ? `, ${res.failed} failed` : '');
      if (res.failed) {
        vscode.window.showWarningMessage(msg + (res.errors?.length ? ': ' + res.errors.join('; ') : ''));
      } else {
        vscode.window.showInformationMessage(msg);
      }
    } catch {
      vscode.window.showErrorMessage('Failed to parse delete result.');
    }
  } else {
    vscode.window.showErrorMessage('Delete produced no output.');
  }
  await refreshPanel(extensionPath);
}

// ── Fetch from Python ───────────────────────────────────────────────

async function fetchStructure(
  extensionPath: string,
  withDrift = false
): Promise<{ type: string; data?: StructureData; message?: string }> {
  const workspaceRoot = getCourseRoot();
  if (!workspaceRoot) return { type: 'error', message: 'No folder is open. Open the course folder (File > Open Folder) to see its board.' };

  const pythonPath = resolvePython();
  if (!pythonPath) return { type: 'error', message: 'The CanvasQuartoSync Python environment was not found. Run install.ps1 (Windows) or install.sh again.' };

  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');
  const args = [scriptPath, workspaceRoot, '--module-structure'];
  // Off by default: drift costs one Canvas request per synced item, and
  // opening the panel should not pay for an answer nobody asked for.
  if (withDrift) args.push('--with-drift');

  log.appendLine('[fetch] python=' + pythonPath);
  log.appendLine('[fetch] cwd=' + workspaceRoot);
  setSyncing(true);

  return new Promise((resolve) => {
    let stdout = '';
    let stderr = '';

    const proc = spawn(pythonPath, args, { cwd: workspaceRoot, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    proc.stdout?.on('data', (d: Buffer) => { stdout += d.toString(); });
    proc.stderr?.on('data', (d: Buffer) => { stderr += d.toString(); });

    proc.on('close', (code) => {
      setSyncing(false);
      log.appendLine('[fetch] exit=' + code);
      if (code !== 0) {
        // The tool logs through rich, which writes to stdout, so stderr is
        // empty on a normal failure and this message used to read just
        // 'Python exit 1:'. Prefer whichever stream actually said something.
        const detail = (stderr.trim() || stdout.trim() || '(no output)').slice(0, 500);
        resolve({ type: 'error', message: 'Python exit ' + code + ': ' + detail });
        return;
      }
      // --module-structure implies --quiet upstream, so stdout is the
      // JSON document and nothing else. No prefix to look for.
      try {
        resolve({ type: 'structure', data: JSON.parse(stdout.trim()) });
      } catch (e) {
        resolve({
          type: 'error',
          message: 'JSON parse error: ' + e + ' | ' + (stderr || stdout).slice(0, 500),
        });
      }
    });

    proc.on('error', (err) => {
      setSyncing(false);
      resolve({ type: 'error', message: 'Spawn error: ' + err.message });
    });
  });
}

// ── HTML rendering (all server-side) ────────────────────────────────

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/** A full local date and time for a tooltip: 2026-12-08 14:05. */
function fmtTime(isoStr: string): string {
  const d = new Date(isoStr);
  if (isNaN(d.getTime())) return isoStr;
  return d.toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' });
}

function relativeTime(isoStr: string): string {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  const now = new Date();
  const diffMs = now.getTime() - d.getTime();
  const diffMin = Math.floor(diffMs / 60000);
  if (diffMin < 1) return 'just now';
  if (diffMin < 60) return diffMin + 'm ago';
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return diffHr + 'h ago';
  const diffDays = Math.floor(diffHr / 24);
  if (diffDays < 30) return diffDays + 'd ago';
  // Show date
  return d.toLocaleDateString('sv-SE', { month: 'short', day: 'numeric' });
}

/** A codicon: VS Code's own icon font, so icons follow the theme like text. */
function ci(name: string): string {
  return '<i class="codicon codicon-' + name + '"></i>';
}

const TYPE_ICONS: Record<string, string> = {
  Page: 'file',
  Assignment: 'checklist',
  Quiz: 'question',
  File: 'attach',
  ExternalUrl: 'link',
  ExternalTool: 'tools',
  SubHeader: 'pin',
};

/**
 * What state is this item in, as words.
 *
 * The panel used to answer this with a coloured dot and a legend, which is
 * unreadable if you cannot separate the colours, and needs a lookup even if
 * you can. The text is the answer; any colour is decoration on top of it.
 *
 * `title` carries the part that does not fit in two words, including the one
 * honest caveat: without a drift check we know our own file has not changed
 * since we pushed it, but not whether somebody edited it in Canvas.
 *
 * The words are four, by what the teacher does next: To sync (press Sync),
 * Changed in Canvas (look, then sync or import), Only in Canvas (import) and
 * In sync (nothing). A word with a question mark is a guess from timestamps
 * or no comparison at all; the tooltip says which. `cls` keeps the finer
 * state, as the buttons need it.
 */
function syncStatus(item: ModuleItem): { cls: string; text: string; title: string } {
  if (item.offline) {
    return item.local_only
      ? { cls: 'not-synced', text: 'To sync', title: 'Never synced: the sync map has no record of this file. (Not connected to Canvas.)' }
      : { cls: 'unknown', text: 'In sync?', title: 'Synced before. Not connected to Canvas, so only the local side is known.' };
  }
  if (item.local_only) {
    return {
      cls: 'not-synced',
      text: 'To sync',
      title: 'New: exists locally, never pushed to Canvas.',
    };
  }
  if (!item.local_path) {
    return {
      cls: 'canvas-only',
      text: 'Only in Canvas',
      title: 'Exists in Canvas with no local file. Import it to bring it under source control.',
    };
  }

  // A content hash beats every timestamp, and for an assignment it is the only
  // signal there is: Canvas bumps their updated_at for submissions and grading,
  // so it is never fetched and never means anything about the content.
  if (item.canvas_drift === true) {
    return {
      cls: 'canvas-newer',
      text: 'Changed in Canvas',
      title: item.drift_detail
        ? 'Changed in Canvas since the last sync: ' + item.drift_detail + '. Syncing puts the file\'s version back.'
        : 'Canvas content differs from what was last synced. Syncing overwrites it.',
    };
  }

  // A subheader or link nobody has synced yet: no record says which side
  // moved, but the two can still be compared, and that is all a status needs.
  if (item.matches_file === true) {
    return {
      cls: 'in-sync',
      text: 'In sync',
      title: 'Canvas matches the file. No sync has recorded it yet; the next one will.',
    };
  }
  if (item.matches_file === false) {
    return {
      cls: 'differs',
      text: 'To sync',
      title: 'Canvas and the file differ: ' + (item.drift_detail || 'details unknown')
        + '. No sync record says which side changed. Syncing puts the file version in Canvas.',
    };
  }

  const syncTime = item.last_synced_at ? new Date(item.last_synced_at).getTime() : 0;
  const localTime = item.local_mtime ? new Date(item.local_mtime).getTime() : 0;
  const canvasTime = item.updated_at ? new Date(item.updated_at).getTime() : 0;

  if (syncTime) {
    // updated_at is not a content timestamp for anything. Canvas bumps it for
    // publishing, grading and settings changes, so it cannot say the content
    // changed, only that something happened. Claiming "Canvas newer" from it
    // made the panel accuse Canvas of an edit the panel itself had just caused
    // by publishing an item. Only the hash gets to make that claim; the
    // timestamp gets to raise the question.
    if (item.canvas_drift == null && canvasTime > syncTime + 60000) {
      return {
        cls: 'check-canvas',
        text: 'Changed in Canvas?',
        title: 'Canvas reports activity since the last sync, but a timestamp '
          + 'moves for publishing and settings changes too, so it may not be the '
          + 'content. Press Check Canvas to compare it properly.',
      };
    }
    // The local side has a content hash too: the fingerprint the sync itself
    // compares before it skips a file. A pull, checkout or merge rewrites
    // files and moves their mtime without changing a byte, so the timestamp
    // is only a fallback for map entries written before fingerprints.
    const localChanged = item.local_changed != null
      ? item.local_changed
      : localTime > syncTime + 60000;
    if (localChanged) {
      return {
        cls: 'local-newer',
        text: 'To sync',
        title: item.local_changed === true
          ? 'The local file differs from what was last synced. Sync to push it.'
          : 'The local file was modified after the last sync (by timestamp; no '
            + 'content fingerprint recorded yet). Sync to push it.',
      };
    }
    return {
      cls: 'in-sync',
      text: 'In sync',
      title: item.canvas_drift === false
        ? 'Local file and Canvas content both match the last sync.'
        : 'Local file unchanged since the last sync. The Canvas side has not been '
          + 'checked: press Check Canvas to compare content.',
    };
  }

  // Never synced by this tool, so the only comparison left is two timestamps.
  if (canvasTime && localTime) {
    if (Math.abs(canvasTime - localTime) < 120000) {
      return { cls: 'in-sync', text: 'In sync', title: 'Timestamps match. Never synced by this tool.' };
    }
    return canvasTime > localTime
      ? { cls: 'canvas-newer', text: 'Changed in Canvas?', title: 'By timestamp, Canvas is newer than the local file. Never synced by this tool, so there is no content to compare.' }
      : { cls: 'local-newer', text: 'To sync', title: 'By timestamp, the local file is newer than Canvas. Never synced by this tool.' };
  }

  return {
    cls: 'unknown',
    text: 'In sync?',
    title: 'Matched to a local file, but there is nothing to compare: no sync '
      + 'record and no usable Canvas timestamp.',
  };
}

/**
 * What a group of rows needs, in words: "2 to sync · 1 changed in Canvas".
 * The old "4/4 synced" counted rows matched to a file, and sat above rows that
 * said "Local newer". The rows' own statuses are the source here.
 */
function needsSummary(items: ModuleItem[]): string {
  const c = groupCounts(items);
  const parts: string[] = [];
  for (const g of ['to-sync', 'changed', 'canvas-only'] as const) {
    if (c[g]) parts.push(c[g] + ' ' + groupLabel(g, c));
  }
  if (parts.length) return parts.join(' &middot; ');
  if (!items.length) return 'Empty';
  return c.inSyncGuess ? 'All in sync?' : 'All in sync';
}

type StatusGroup = 'to-sync' | 'changed' | 'canvas-only' | 'in-sync' | 'excluded';

/** The four words, as groups to count and filter by. */
function statusGroup(cls: string): StatusGroup {
  switch (cls) {
    case 'local-newer': case 'not-synced': case 'differs': return 'to-sync';
    case 'canvas-newer': case 'check-canvas': return 'changed';
    case 'canvas-only': return 'canvas-only';
    case 'excluded': return 'excluded';
    default: return 'in-sync';
  }
}

interface GroupCounts {
  'to-sync': number; changed: number; 'canvas-only': number; 'in-sync': number;
  changedGuess: number; inSyncGuess: number;
}

function groupCounts(items: ModuleItem[]): GroupCounts {
  const c: GroupCounts = { 'to-sync': 0, changed: 0, 'canvas-only': 0, 'in-sync': 0, changedGuess: 0, inSyncGuess: 0 };
  for (const i of items) {
    if (i.included === false) continue;
    const s = syncStatus(i);
    const g = statusGroup(s.cls);
    if (g === 'excluded') continue;
    c[g]++;
    const guess = s.text.endsWith('?');
    if (guess && g === 'changed') c.changedGuess++;
    if (guess && g === 'in-sync') c.inSyncGuess++;
  }
  return c;
}

/** The group's words; a "?" when every row in it is a guess, as on the rows. */
function groupLabel(g: 'to-sync' | 'changed' | 'canvas-only' | 'in-sync', c: GroupCounts): string {
  switch (g) {
    case 'to-sync': return 'to sync';
    case 'changed': return 'changed in Canvas' + (c.changedGuess === c.changed ? '?' : '');
    case 'canvas-only': return 'only in Canvas';
    case 'in-sync': return 'in sync' + (c.inSyncGuess === c['in-sync'] ? '?' : '');
  }
}

/** Button label and what it does, for the actions a problem can offer. */
const PROBLEM_ACTIONS: Record<string, { label: string; js: string }[]> = {
  no_config: [{ label: 'Open config.toml', js: 'openConfig()' }, { label: 'Retry', js: 'refresh()' }],
  no_course_id: [{ label: 'Open config.toml', js: 'openConfig()' }, { label: 'Retry', js: 'refresh()' }],
  // The token is the user's, saved once in the CQS folder (#74); config.toml
  // only holds canvas_api_url, which no_credentials may also be about.
  no_credentials: [{ label: 'Set Canvas token', js: 'setToken()' }, { label: 'Open config.toml', js: 'openConfig()' }, { label: 'Retry', js: 'refresh()' }],
  bad_token: [{ label: 'Set Canvas token', js: 'setToken()' }, { label: 'Retry', js: 'refresh()' }],
  course_not_found: [{ label: 'Open config.toml', js: 'openConfig()' }, { label: 'Retry', js: 'refresh()' }],
  connect_failed: [{ label: 'Retry', js: 'refresh()' }, { label: 'Open config.toml', js: 'openConfig()' }],
  wrong_course: [{ label: 'Open config.toml', js: 'openConfig()' }, { label: 'Retry', js: 'refresh()' }],
  nn_prefix: [{ label: 'Preview conversion', js: 'convertLayout()' }],
  fatal: [{ label: 'Retry', js: 'refresh()' }, { label: 'Open config.toml', js: 'openConfig()' }],
};

function renderBanner(p: Problem): string {
  const level = p.level === 'error' ? 'error' : p.level === 'warning' ? 'warning' : 'info';
  let h = '<div class="banner ' + level + '"><span class="banner-icon">' + ci(level) + '</span><div class="banner-text">';
  h += '<div class="banner-msg">' + esc(p.message) + '</div>';
  if (p.action) h += '<div class="banner-action">' + esc(p.action) + '</div>';
  h += '</div><div class="banner-btns">';
  for (const a of PROBLEM_ACTIONS[p.code || ''] || []) {
    h += '<button class="refresh-btn" onclick="' + a.js + '">' + esc(a.label) + '</button>';
  }
  h += '</div></div>';
  return h;
}

/** The page shown when there is no structure at all: a banner and nothing else. */
function renderFatal(message: string): string {
  let h = '<div class="header"><div><h1>Course Board</h1>'
    + '<div class="subtitle">Could not read the course</div></div>' + headerButtons(false) + '</div>';
  h += renderBanner({ level: 'error', code: 'fatal', message, action: '' });
  return h;
}

function headerButtons(online: boolean): string {
  const off = online ? '' : ' disabled title="Needs a connection to Canvas"';
  // One primary button: Sync All is what the board is for. The rest are secondary.
  return '<div class="header-btns">'
    + '<span id="update-slot">' + updateButton() + '</span>'
    + '<button class="refresh-btn secondary" onclick="doCreateModule()"' + (online ? ' title="Create a new module in Canvas and a folder for it"' : off) + '>+ New Module</button>'
    + '<button class="refresh-btn" onclick="doSyncAll()"' + (online ? ' title="Sync the whole course to Canvas: the same menu as Sync All Files in the Sync tab"' : off) + '>Sync All</button>'
    + '<button class="refresh-btn secondary" onclick="checkCanvas()"' + (online ? ' title="Ask Canvas what has changed since the last sync. One request per synced item, so it takes a moment."' : off) + '>Check Canvas</button>'
    + '<button class="refresh-btn secondary" onclick="openConfig()" title="Open config.toml: course id, Canvas address, workflow">Config</button>'
    + '<button class="refresh-btn secondary" onclick="refresh()">Refresh</button>'
    + '</div>';
}

/** "Update to 0.18.0", while a newer release waits (see updateCheck.ts). */
function updateButton(): string {
  const u = extContext ? availableUpdate(extContext) : undefined;
  return u ? updateButtonHtml(u.version) : '';
}

function updateButtonHtml(version: string): string {
  return '<button class="refresh-btn secondary update-btn" onclick="runUpdate()"'
    + ' title="CanvasQuartoSync ' + esc(version) + ' is out. Runs the update in a terminal; then reload the window.">'
    + ci('cloud-download') + ' Update to ' + esc(version) + '</button>';
}

function moduleDirGuess(mod: Module, mi: number, ordered: boolean): string {
  if (mod.local_dir) return mod.local_dir;
  const fromItem = mod.items.find(i => i.local_path)?.local_path?.split('/')[0];
  if (fromItem) return fromItem;
  const safe = mod.name.replace(/[^a-zA-Z0-9åäöÅÄÖ _-]/g, '').replace(/\s+/g, ' ').trim() || 'Module';
  return ordered ? safe : (mi + 1).toString().padStart(2, '0') + '_' + safe;
}

function jsArg(s: string): string {
  return esc(s).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

/** Where a row sits: in a module, or among the files outside modules (#60). */
interface RowContext {
  online: boolean;
  ordered: boolean;
  inLayout: boolean;
  // False only for a module Canvas does not have yet: Sync then creates it.
  hasCanvas: boolean;
  localDir: string;
  modDir: string;
  modName: string;
  modId: number | null;
  sequential: boolean;
}

// Files outside modules that can be published on their own; a file's state is
// its module item's, and it has none.
const ROOT_PUBLISHABLE = ['page', 'assignment', 'new_quiz', 'classic_quiz'];

/** One item row: the same for module items and for files outside modules. */
function renderItemRow(item: ModuleItem, ctx: RowContext): string {
  const { online, ordered, inLayout, hasCanvas, localDir, modDir } = ctx;
  const mod = { id: ctx.modId, name: ctx.modName };
  let h = '';
  const isLocalOnly = !!item.local_only;
  const hasLocal = !!item.local_path;
  const icon = ci(TYPE_ICONS[item.type] || ((isLocalOnly || item.offline) ? 'file' : 'package'));
  const excluded = item.included === false;

  const status = excluded ? {
    cls: 'excluded',
    text: 'Not in order',
    title: 'Matched to a local file that the course layout does not include, so a sync leaves it alone. '
      + 'Add it to the module to keep it in sync.',
  } : syncStatus(item);
  const safePath = hasLocal ? esc(item.local_path!.replace(/\\/g, '/')) : '';
  const draggableRow = ordered && inLayout && hasLocal && !excluded
    && localDir !== '' && item.local_path!.split('/')[0] === localDir;
  // The title always opens the file, the way a file name does everywhere else
  // in VS Code. Canvas has its own link next to it; a row with no file opens
  // Canvas from the title, as that is all there is.
  let titleClick = '';
  const canvasOpen = item.html_url
    ? 'openUrl(\'' + esc(item.html_url).replace(/'/g, "\\'") + '\')' : '';
  // The board has no path column: the file's path is the title's tooltip.
  if (hasLocal) {
    titleClick = ' onclick="openFile(\'' + safePath.replace(/'/g, "\\'") + '\')" title="' + safePath + '"';
  } else if (canvasOpen) {
    const tip = item.external_url ? esc(item.external_url) : 'Open in Canvas';
    titleClick = ' onclick="' + canvasOpen + '" title="' + tip + '"';
  }
  // Reachable with Tab, opened with Enter (data-kbd, in the page script).
  if (titleClick) titleClick += ' tabindex="0" role="link" data-kbd';
  const canvasLink = (hasLocal && canvasOpen)
    ? '<span class="canvas-link" tabindex="0" role="link" data-kbd onclick="event.stopPropagation();' + canvasOpen + '" title="Open in Canvas">' + ci('link-external') + '</span>'
    : '';
  const clickCls = titleClick ? ' clickable' : '';
  const requirement = item.requirement
    ? '<span class="requirement" title="' + esc('Completion requirement in the module.'
      + (ctx.sequential ? ' The items after it stay locked until it is met.' : '')) + '">' + esc(item.requirement) + '</span>'
    : '';

  // The type is the icon's tooltip; there is no type column. Whether it is
  // in Canvas yet is the status column's job.
  const typeText = item.type || 'File';

  // Build import data for canvas-only items
  const importDataObj = (!hasLocal && !isLocalOnly) ? {
    module_dir: modDir,
    module_name: mod.name,
    item_type: item.type,
    content_id: item.content_id || null,
    page_url: item.page_url || null,
    title: item.title,
    published: item.published,
    indent: item.indent,
    external_url: item.external_url || '',
  } : null;

  const dataKind = !online ? 'local' : (hasLocal && !excluded) ? 'sync' : hasLocal ? 'local' : 'import';
  const dataVal = hasLocal ? safePath : (importDataObj ? esc(JSON.stringify(importDataObj)) : '');
  // Build delete payload for this item
  let deleteObj: Record<string, unknown>;
  if (isLocalOnly || item.offline) {
    deleteObj = { target: 'local_file', local_path: hasLocal ? item.local_path : '' };
  } else if (item.module_item_id) {
    deleteObj = { target: 'item', module_id: mod.id, item_id: item.module_item_id, local_path: hasLocal ? item.local_path : '' };
  } else if (item.root && item.content_id != null) {
    deleteObj = { target: 'content', kind: item.canvas_kind, id: item.content_id, local_path: hasLocal ? item.local_path : '' };
  } else {
    deleteObj = { target: 'local_file', local_path: hasLocal ? item.local_path : '' };
  }
  const deleteVal = esc(JSON.stringify(deleteObj));
  h += '<div class="item' + clickCls + (draggableRow ? ' drag-item' : '') + '"'
    + (draggableRow ? ' draggable="true" data-path="' + safePath + '"' : '')
    + ' data-kind="' + dataKind + '" data-value="' + dataVal.replace(/"/g, '&quot;') + '"'
    // For the filters at the top and the search box.
    + ' data-group="' + statusGroup(status.cls) + '"'
    + ' data-search="' + esc((item.title + ' ' + (item.local_path || '')).toLowerCase()) + '">';
  h += '<span class="cb-cell"><input type="checkbox" class="item-cb" onclick="event.stopPropagation();onCheckChanged()" data-kind="' + dataKind + '" data-value="' + dataVal.replace(/"/g, '&quot;') + '" data-delete="' + deleteVal.replace(/"/g, '&quot;') + '"></span>';
  h += '<span class="icon" title="' + esc(typeText) + '">' + icon + '</span>';
  // A rollup target carries its button inside the title cell, at the
  // right edge, so it sits left of the Canvas link without adding a grid
  // column that every other row would have to leave empty.
  const ru = hasLocal ? rollups.get(rollupKey(item.local_path!)) : undefined;
  if (ru) {
    h += '<span class="title has-rollup"><span class="title-text"' + titleClick + '>' + esc(item.title) + '</span>'
      + requirement + '<span class="rollup-ctl" data-rollup="' + esc(rollupKey(item.local_path!)) + '">'
      + renderRollupCtl(ru) + '</span></span>';
  } else {
    h += '<span class="title has-rollup"><span class="title-text"' + titleClick + '>' + esc(item.title) + '</span>'
      + requirement + '</span>';
  }
  // The Canvas link has its own column, so the arrows line up row to row.
  // The cell is always there, empty when there is no link, or the cells
  // after it would shift one column left.
  h += '<span class="canvas-cell">' + canvasLink + '</span>';
  // When this file last went to Canvas. Canvas's own updated_at moves for
  // publishing and grading too, so it is only in the tooltip.
  const syncedText = item.last_synced_at ? 'Synced ' + relativeTime(item.last_synced_at) : '';
  const timeTip = [
    item.last_synced_at ? 'Last synced: ' + fmtTime(item.last_synced_at) : '',
    item.updated_at ? 'Canvas last changed: ' + fmtTime(item.updated_at) : '',
  ].filter(Boolean).join('\n');
  h += '<span class="updated"' + (timeTip ? ' title="' + esc(timeTip) + '"' : '') + '>' + syncedText + '</span>';

  const guess = status.text.endsWith('?') ? ' guess' : '';
  h += '<span class="status ' + status.cls + guess + '" title="' + esc(status.title) + '">'
    + status.text + '</span>';

  // Action buttons
  h += '<span class="actions">';
  if (online) {
    // Publish/unpublish toggle for Canvas items (not local-only). A file
    // outside modules has no module item: its own object carries the state.
    const rootPublishable = !!item.root && item.content_id != null
      && ROOT_PUBLISHABLE.includes(item.canvas_kind || '');
    if (!isLocalOnly && (item.module_item_id || rootPublishable)) {
      const togglePub = !item.published;
      // Words, not a green or grey circle. It sits next to the sync status,
      // and a row should not need colour vision to be read.
      const pubTitle = item.published ? 'Published. Click to unpublish.' : 'Draft. Click to publish.';
      const pubBtnCls = item.published ? 'pub-on' : 'pub-off';
      const pubTarget = item.module_item_id
        ? '{target:\'item\',module_id:' + mod.id + ',item_id:' + item.module_item_id
        // An old map may hold a page's slug as its id: quoted, never raw in the attribute.
        : '{target:\'content\',kind:\'' + jsArg(item.canvas_kind || '') + '\',id:'
          + (typeof item.content_id === 'number' ? String(item.content_id) : '\'' + jsArg(String(item.content_id)) + '\'');
      h += '<button class="action-btn pub-btn ' + pubBtnCls + '" onclick="event.stopPropagation();doSetPublished('
        + pubTarget + ',published:' + togglePub
        // The file is written too, so the next sync keeps the new state.
        + (hasLocal ? ',local_path:\'' + safePath.replace(/'/g, "\\'") + '\'' : '')
        + '},this)" title="' + pubTitle + '">'
        + (item.published ? 'Published' : 'Draft') + '</button>';
    }
    // Only offered where Canvas is known to differ. Everywhere else it
    // would spend a Canvas round trip to say "nothing changed".
    // Subheaders and links have no content to diff; their tooltip names the difference.
    const moduleOnly = item.type === 'SubHeader' || item.type === 'ExternalUrl';
    if (hasLocal && !moduleOnly && (status.cls === 'canvas-newer' || status.cls === 'check-canvas')) {
      h += '<button class="action-btn diff-btn" onclick="event.stopPropagation();doDiff(\''
        + safePath.replace(/'/g, "\\'") + '\')" title="Show what changed in Canvas, side by side with your local file">Diff</button>';
    }
    if (excluded && ordered) {
      h += '<button class="action-btn new-btn" onclick="event.stopPropagation();boardOp({op:\'include-item\',path:\''
        + safePath.replace(/'/g, "\\'") + '\'})" title="List the file in this module\'s _order.yml so the sync keeps it">+ Add</button>';
    } else if (isLocalOnly || hasLocal) {
      // Has local file: Sync button
      // A row in sync has nothing to push: its button waits for the hover.
      const quiet = status.cls === 'in-sync' ? ' quiet' : '';
      h += '<button class="action-btn sync-btn' + quiet + '" onclick="event.stopPropagation();doSync(\''
        + safePath.replace(/'/g, "\\'") + '\')" title="' + (hasCanvas ? 'Upload to Canvas' : 'Create the module in Canvas and upload this file') + '">Sync &#x2191;</button>';
    } else {
      // Canvas-only: Import button
      const importData = esc(JSON.stringify(importDataObj));
      h += '<button class="action-btn import-btn" onclick="event.stopPropagation();doImport(\''
        + importData.replace(/'/g, '&#39;') + '\')" title="Import from Canvas">Import &#x2193;</button>';
    }
  }
  h += '</span>';
  h += '</div>';
  if (ru) {
    h += '<div class="rollup-summary" data-ctx="row" data-rollup="' + esc(rollupKey(item.local_path!)) + '">'
      + renderRollupSummary(ru, 'row') + '</div>';
  }
  return h;
}

function renderBody(data: StructureData): string {
  const online = data.connected !== false;
  const ordered = data.layout?.mode === 'order-files';
  const allItems = data.modules.flatMap(m => m.items).concat(data.root_rows || []);
  const canvasItems = allItems.filter(i => !i.local_only && !i.offline).length;

  let h = '';

  // Header
  h += '<div class="header"><div>';
  const courseTitle = online
    ? (data.course_code ? esc(data.course_code) + ' &mdash; ' + esc(data.course_name || '') : esc(data.course_name || ''))
    : 'Course Board';
  h += '<h1>' + courseTitle + '</h1>';
  // The subtitle is for the teacher: term, students, whether the course is
  // open. The course id and the layout mode are for whoever debugs it, so
  // they are in the tooltip.
  const infoParts: string[] = [];
  if (online) {
    if (data.term) infoParts.push(esc(data.term));
    if (data.total_students != null) infoParts.push(data.total_students + ' students');
    const courseState: Record<string, string> = {
      available: 'Course published', unpublished: 'Course not published',
      completed: 'Course concluded', deleted: 'Course deleted',
    };
    if (data.workflow_state) infoParts.push(esc(courseState[data.workflow_state] || data.workflow_state));
  } else {
    infoParts.push('Not connected to Canvas');
  }
  infoParts.push(data.modules.length + ' modules');
  infoParts.push(online ? canvasItems + ' items' : allItems.length + ' local files');
  if (online) {
    // Say plainly whether the Canvas side was compared, so "In sync" cannot be
    // read as a promise the panel never made.
    const driftChecked = data.modules.some(m => m.items.some(i => i.canvas_drift != null));
    infoParts.push(driftChecked ? 'Canvas content compared' : 'Canvas content not compared yet');
  }
  const infoTip = (online ? 'Canvas course id ' + data.course_id + '. ' : '')
    + (ordered ? 'Order from _modules.yml and _order.yml.' : 'Order from NN_ prefixes in file and folder names.');
  h += '<div class="subtitle" title="' + esc(infoTip) + '">' + infoParts.join(' &middot; ') + '</div>';
  h += '</div>' + headerButtons(online) + '</div>';

  // What is wrong, and what to do: config and connection first, then the
  // order files, then the invitation to convert.
  const problems = (data.problems || []).slice().sort((a, b) =>
    (a.level === 'info' ? 1 : 0) - (b.level === 'info' ? 1 : 0));
  for (const p of problems.filter(p => p.level !== 'info')) h += renderBanner(p);
  const layoutProblems = data.layout?.problems || [];
  if (layoutProblems.length) {
    h += renderBanner({
      level: layoutProblems.some(p => p.level === 'error') ? 'error' : 'warning',
      code: 'layout',
      message: 'The order files need a look:',
      action: layoutProblems.map(p => p.path + ': ' + p.message).join('\n'),
    });
  }
  for (const p of problems.filter(p => p.level === 'info')) h += renderBanner(p);

  // What needs doing, in the rows' own words; each number is a filter. The
  // search box narrows by title and file name. Both live in the page script.
  h += '<div class="stats">';
  if (online) {
    const c = groupCounts(allItems);
    const tips: Record<string, string> = {
      'to-sync': 'Files that are new or changed since the last sync. Show only these.',
      changed: 'Changed in Canvas since the last sync. Show only these.'
        + (c.changedGuess ? ' ' + c.changedGuess + ' of them by timestamp only: Check Canvas compares the content.' : ''),
      'canvas-only': 'In Canvas with no local file. Show only these.',
      'in-sync': 'Nothing to do. Show only these.'
        + (c.inSyncGuess ? ' ' + c.inSyncGuess + ' of them could not be compared.' : ''),
    };
    for (const g of ['to-sync', 'changed', 'canvas-only', 'in-sync'] as const) {
      if (!c[g]) continue;
      h += '<button class="filter-chip g-' + g + '" data-filter="' + g + '" onclick="setFilter(\'' + g + '\')"'
        + ' title="' + esc(tips[g]) + '"><span class="num">' + c[g] + '</span> ' + groupLabel(g, c) + '</button>';
    }
  }
  h += '<button class="filter-clear" onclick="clearFilters()" title="Show every row (Esc)">Show all</button>';
  h += '<input id="board-search" type="search" placeholder="Search titles and files" oninput="setQuery(this.value)"'
    + ' onkeydown="if(event.key===\'Escape\'){clearFilters();}">';
  h += '</div>';
  h += '<div class="no-match">No rows match. <button class="filter-clear-inline" onclick="clearFilters()">Show all</button></div>';
  // Once read, it is closed for good: the choice is kept in the extension's
  // global state, so it stays closed in every course.
  if (ordered && !extContext?.globalState.get<boolean>(HINT_KEY)) {
    h += '<div class="hint"><span>Drag modules by their handle and items by their row to reorder, or into another module to move them. '
      + 'With the keyboard: Tab to a title or module name, then Alt+Up/Down. '
      + 'Nothing changes in Canvas until the next sync.</span>'
      + '<button class="hint-close" onclick="dismissHint()" title="Hide this hint">' + ci('close') + '</button></div>';
  }

  // Modules
  h += '<div id="modules">';
  for (let mi = 0; mi < data.modules.length; mi++) {
    const mod = data.modules[mi];
    const hasCanvas = mod.id != null;
    const inLayout = !!mod.in_layout;
    const dragMod = ordered && inLayout;
    const modCanvasItems = mod.items.filter(i => !i.local_only && !i.offline);
    const modLocalOnly = mod.items.filter(i => i.local_only);
    const modSynced = modCanvasItems.filter(i => i.local_path).length;
    const modDir = moduleDirGuess(mod, mi, ordered);
    const localDir = mod.local_dir || '';

    h += '<div class="module' + (hasCanvas ? '' : ' not-in-canvas') + (inLayout || !hasCanvas ? '' : ' canvas-only-module')
      + '" data-mi="' + mi + '" data-key="' + esc(mod.name) + '" data-dir="' + esc(localDir) + '" data-inlayout="' + (dragMod ? '1' : '0') + '">';
    h += '<div class="module-header"' + (dragMod ? ' draggable="true" title="Drag to reorder modules"' : '') + '>';
    if (dragMod) h += '<span class="drag-handle">&#x2807;</span>';
    const modDelData = esc(JSON.stringify({ target: 'module', module_id: mod.id, local_dir: localDir || (hasCanvas ? modDir : ''),
      exam: mod.exam ? mod.name : undefined }));
    // A selection like the rows' own, not a red delete box: what happens to
    // the selection is chosen in the bar at the bottom.
    h += '<input type="checkbox" class="item-cb mod-cb" onclick="event.stopPropagation();onCheckChanged()" data-kind="delete" data-delete="' + modDelData.replace(/"/g, '&quot;') + '" title="Select the module"> ';
    h += '<span class="toggle" id="toggle-' + mi + '" onclick="toggleModule(' + mi + ')">&#9660;</span> ';
    h += '<span class="mod-name" onclick="toggleModule(' + mi + ')" tabindex="0" role="button" data-kbd'
      + ' title="Enter opens or closes the module' + (dragMod ? '; Alt+Up/Down moves it' : '') + '"'
      + ' style="flex:1;cursor:pointer">' + esc(mod.name)
      + (mod.sequential ? ' <span class="sequential" title="Students go through this module\'s requirements in order: an item stays '
        + 'locked until the ones before it are done.">' + ci('lock') + ' In order</span>' : '') + '</span>';
    // The module's state is text, like a row's status; publishing is a
    // button, the same one the rows have.
    if (!hasCanvas && online) {
      h += ' <span class="mod-state new" title="This folder is a module locally, but Canvas has no module for it yet. Syncing creates it.">Not in Canvas yet</span>';
    }
    if (hasCanvas && !inLayout && ordered) {
      h += ' <span class="mod-state canvas-only" title="Exists only in Canvas. Import its items to bring it into the course folder.">Only in Canvas</span>';
    }
    if (hasCanvas && online) {
      const togglePubMod = !mod.published;
      h += ' <button class="action-btn pub-btn module-action-btn ' + (mod.published ? 'pub-on' : 'pub-off') + '"'
        + ' onclick="event.stopPropagation();doSetPublished({target:\'module\',module_id:' + mod.id + ',published:' + togglePubMod + '},this)"'
        + ' title="' + (mod.published ? 'Published. Click to unpublish the module.' : 'Draft. Click to publish the module.') + '">'
        + (mod.published ? 'Published' : 'Draft') + '</button>';
    }

    // "Import Module" button if there are canvas-only items (exclude local-only)
    const canvasOnlyInMod = modCanvasItems.filter(i => !i.local_path);
    if (online && canvasOnlyInMod.length > 0) {
      h += '<button class="action-btn import-btn module-action-btn" onclick="event.stopPropagation();doImportModule(' + mi + ')" title="Import all '
        + canvasOnlyInMod.length + ' Canvas-only items">Import &#x2193; (' + canvasOnlyInMod.length + ')</button>';
    }

    // Sync the whole module. For a module Canvas does not have yet this is how
    // it gets created: the first file synced makes it.
    const syncPaths = mod.items.filter(i => i.local_path && i.included !== false).map(i => i.local_path!.replace(/\\/g, '/'));
    if (online && syncPaths.length > 0) {
      const label = hasCanvas ? 'Sync module &#x2191;' : 'Create in Canvas &#x2191;';
      const title = hasCanvas
        ? 'Sync all ' + syncPaths.length + ' files in this module, in order'
        : 'Create the module "' + mod.name + '" in Canvas and sync its ' + syncPaths.length + ' files into it, in order';
      h += '<button class="action-btn sync-btn module-action-btn" onclick="event.stopPropagation();doSyncModule(' + mi + ')" title="' + esc(title) + '">' + label + '</button>';
      h += '<div class="module-sync-data" data-mi="' + mi + '" data-paths="' + esc(JSON.stringify(syncPaths)) + '" style="display:none"></div>';
    }

    // "+ New" dropdown
    h += '<div class="new-dropdown" style="position:relative;display:inline-block">';
    h += '<button class="action-btn new-btn module-action-btn" onclick="event.stopPropagation();toggleNewMenu(' + mi + ')" title="Create new item in this module">+ New &#x25BE;</button>';
    h += '<div class="new-menu hidden" id="new-menu-' + mi + '">';
    const escDir = jsArg(modDir);
    const escName = jsArg(mod.name);
    h += '<div class="new-menu-item" onclick="doCreateItem(\'' + escDir + '\',\'page\',\'' + escName + '\')">' + ci('file') + ' Page</div>';
    h += '<div class="new-menu-item" onclick="doCreateItem(\'' + escDir + '\',\'assignment\',\'' + escName + '\')">' + ci('checklist') + ' Assignment</div>';
    h += '<div class="new-menu-item" onclick="doCreateItem(\'' + escDir + '\',\'quiz\',\'' + escName + '\')">' + ci('question') + ' Quiz</div>';
    h += '<div class="new-menu-item" onclick="doCreateItem(\'' + escDir + '\',\'external_url\',\'' + escName + '\')">' + ci('link') + ' External URL</div>';
    h += '</div></div>';

    // What the module needs; the old link count is in the tooltip.
    const countText = online ? needsSummary(mod.items) : mod.items.length + ' files';
    const countTitle = online
      ? modSynced + ' of ' + modCanvasItems.length + ' Canvas items have a local file'
        + (modLocalOnly.length ? '; ' + modLocalOnly.length + ' local files not in Canvas yet' : '')
      : '';
    const needs = online && !countText.startsWith('All in sync') && countText !== 'Empty';
    h += '<span class="count' + (needs ? ' needs' : '')
      + '"' + (countTitle ? ' title="' + esc(countTitle) + '"' : '') + '>' + countText + '</span>';
    h += '</div>';
    h += '<div class="module-items" id="items-' + mi + '" data-dir="' + esc(localDir) + '">';

    const rowCtx: RowContext = {
      online, ordered, inLayout, hasCanvas, localDir, modDir, modName: mod.name, modId: mod.id,
      sequential: !!mod.sequential,
    };
    for (const item of mod.items) {
      h += renderItemRow(item, rowCtx);
    }
    if (dragMod && mod.items.length === 0) {
      h += '<div class="drop-empty">Empty. Drag items here, or use + New.</div>';
    }

    h += '</div>';

    // Files in the folder the sync leaves out: PDFs and notes nobody listed.
    if (ordered && inLayout && mod.unlisted && mod.unlisted.length > 0) {
      h += '<div class="unlisted"><span class="unlisted-label" title="These files are in the module folder but not in its _order.yml, '
        + 'and do not declare a canvas.type, so the sync skips them.">Not synced:</span>';
      for (const f of mod.unlisted) {
        const rel = jsArg(localDir + '/' + f);
        h += '<span class="unlisted-file"><span class="clickable" onclick="openFile(\'' + rel + '\')">' + esc(f) + '</span>'
          + '<button class="action-btn new-btn" onclick="boardOp({op:\'include-item\',path:\'' + rel + '\'})" title="Add to the module, last">+ Add</button></span>';
      }
      h += '</div>';
    }
    h += '</div>';

    // Store module import data as data attributes on hidden elements
    if (canvasOnlyInMod.length > 0) {
      const moduleImportItems = canvasOnlyInMod.map(item => ({
        module_dir: modDir,
        module_name: mod.name,
        item_type: item.type,
        content_id: item.content_id || null,
        page_url: item.page_url || null,
        title: item.title,
        published: item.published,
        indent: item.indent,
        external_url: item.external_url || '',
      }));
      h += '<div class="module-import-data" data-mi="' + mi + '" data-items="'
        + esc(JSON.stringify(moduleImportItems)) + '" style="display:none"></div>';
    }
  }
  h += '</div>';

  // Folders with content that the course does not list
  const unlistedDirs = data.layout?.unlisted_dirs || [];
  if (ordered && unlistedDirs.length > 0) {
    h += '<div class="module orphan-module"><div class="module-header">'
      + '<span style="flex:1">Folders not in the course</span>'
      + '<span class="count">not listed in _modules.yml, so not synced</span></div><div class="side-list">';
    for (const d of unlistedDirs) {
      h += '<div class="side-row"><span>' + ci('folder') + ' ' + esc(d) + '</span>'
        + '<button class="action-btn new-btn" onclick="boardOp({op:\'add-module\',dir:\'' + jsArg(d) + '\'})" title="List it in _modules.yml as the last module">Add to course</button></div>';
    }
    h += '</div></div>';
  }

  // Files synced outside any module (#60): full rows, like module items.
  const rootRows = data.root_rows;
  if (rootRows && rootRows.length > 0) {
    h += '<div class="module orphan-module"><div class="module-header"><span style="flex:1">Outside modules</span>'
      + '<span class="count" title="Pages, assignments and quizzes in no module. _modules.yml lists them.">'
      + (online ? needsSummary(rootRows) : rootRows.length + ' files') + '</span></div>';
    h += '<div class="module-items">';
    const rootCtx: RowContext = {
      online, ordered, inLayout: true, hasCanvas: true, localDir: '', modDir: '', modName: '', modId: null, sequential: false,
    };
    for (const item of rootRows) {
      h += renderItemRow(item, rootCtx);
    }
    h += '</div></div>';
  } else if (!rootRows && (data.layout?.root_items || []).length > 0) {
    // An older cqs sends file names only.
    h += '<div class="module orphan-module"><div class="module-header"><span style="flex:1">Outside modules</span>'
      + '<span class="count">synced without a module</span></div><div class="side-list">';
    for (const f of data.layout!.root_items) {
      h += '<div class="side-row"><span class="clickable" onclick="openFile(\'' + jsArg(f) + '\')">' + ci('file') + ' ' + esc(f) + '</span>'
        + (online ? '<button class="action-btn sync-btn" onclick="doSync(\'' + jsArg(f) + '\')">Sync &#x2191;</button>' : '') + '</div>';
    }
    h += '</div></div>';
  }

  // Batch action bar
  h += '<div id="batch-bar" class="batch-bar hidden">';
  h += '<span id="batch-count">0 selected</span>';
  h += '<button class="action-btn sync-btn" onclick="doBatchSync()" id="batch-sync-btn" style="display:none">Sync selected &#x2191;</button>';
  h += '<button class="action-btn import-btn" onclick="doBatchImport()" id="batch-import-btn" style="display:none">Import selected &#x2193;</button>';
  h += '<button class="action-btn delete-btn" onclick="doBatchDelete()" id="batch-delete-btn">Delete selected ' + ci('trash') + '</button>';
  h += '<button class="action-btn" onclick="clearSelection()">Clear</button>';
  h += '</div>';

  return h;
}

/** The codicon stylesheet, copied into dist/ by esbuild.mjs. */
function codiconLink(): string {
  if (!currentPanel || !extContext) return '';
  const uri = currentPanel.webview.asWebviewUri(
    vscode.Uri.joinPath(extContext.extensionUri, 'dist', 'codicons', 'codicon.css'));
  return '<link rel="stylesheet" href="' + uri.toString() + '">';
}

function wrapHtml(body: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
${codiconLink()}
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:var(--vscode-font-family);color:var(--vscode-foreground);background:var(--vscode-editor-background);padding:16px 24px;line-height:1.5}
.header{position:sticky;top:0;z-index:200;background:var(--vscode-editor-background);display:flex;align-items:center;justify-content:space-between;margin-bottom:20px;padding:12px 0;border-bottom:1px solid var(--vscode-widget-border)}
.header h1{font-size:18px;font-weight:600}
.header .subtitle{font-size:12px;color:var(--vscode-descriptionForeground);margin-top:2px}
.refresh-btn{background:var(--vscode-button-background);color:var(--vscode-button-foreground);border:1px solid var(--vscode-button-border,transparent);padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px}
.refresh-btn:hover{background:var(--vscode-button-hoverBackground)}
.module{margin-bottom:16px;border:1px solid var(--vscode-widget-border);border-radius:6px;overflow:hidden}
.module-header{background:var(--vscode-sideBar-background);padding:10px 14px;font-weight:600;font-size:14px;display:flex;align-items:center;gap:8px;cursor:pointer;user-select:none}
.module-header:hover{background:var(--vscode-list-hoverBackground)}
.module-header .toggle{font-size:10px;transition:transform 0.15s}
.module-header .toggle.collapsed{transform:rotate(-90deg)}
.module-header .count{font-size:11px;color:var(--vscode-descriptionForeground);font-weight:400;margin-left:auto}
.module-header .count.needs{color:var(--vscode-foreground)}
/* A module's state is read, like a row's status: coloured text with a dot. */
.mod-state{font-size:11px;font-weight:600;display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.mod-state::before{content:'';width:7px;height:7px;border-radius:50%;background:currentColor;flex:none}
.mod-state.new{color:var(--cqs-ok)}
.mod-state.canvas-only{color:var(--cqs-bad)}
/* Columns: checkbox, icon, title, Canvas link, synced, status, actions.
   The title keeps a real minimum width and takes the rest; the breakpoint at
   the end of this sheet drops the synced time on narrow panels. */
.module-items{padding:4px 0;display:grid;grid-template-columns:22px 24px minmax(160px,1fr) 24px auto auto auto;align-items:center;row-gap:1px;min-height:8px}.module-items.hidden{display:none}
.item{display:grid;grid-column:1/-1;grid-template-columns:subgrid;align-items:center;cursor:default;font-size:13px}
.item>*{padding:4px 0}
.item:hover{background:var(--vscode-list-hoverBackground)}
.item.drag-item{cursor:grab}
.item.dragging,.module.dragging{opacity:0.45}
.module.drop-target{outline:2px dashed var(--vscode-focusBorder);outline-offset:-2px}
.drag-handle{cursor:grab;color:var(--vscode-descriptionForeground);font-size:14px;padding-right:2px}
.module-header[draggable="true"]{cursor:grab}
.drop-empty{grid-column:1/-1;padding:8px 14px;font-size:12px;color:var(--vscode-descriptionForeground);font-style:italic}
.hint{font-size:12px;color:var(--vscode-descriptionForeground);margin:-6px 0 14px;display:flex;align-items:flex-start;gap:8px}
.hint-close{background:none;border:none;color:var(--vscode-descriptionForeground);cursor:pointer;padding:1px 3px;border-radius:3px;display:inline-flex;flex:none}
.hint-close:hover{background:var(--vscode-toolbar-hoverBackground,rgba(255,255,255,0.1));color:var(--vscode-foreground)}
.hint-close .codicon{font-size:12px}
#update-slot{display:contents}
.refresh-btn.secondary.update-btn{border-color:var(--cqs-ok);color:var(--cqs-ok);display:inline-flex;align-items:center;gap:5px}
/* Where the keyboard is: the theme's focus border on everything Tab reaches. */
[data-kbd]:focus,.filter-chip:focus,.action-btn:focus,.refresh-btn:focus,.hint-close:focus,.filter-clear:focus{outline:none}
[data-kbd]:focus-visible,.filter-chip:focus-visible,.action-btn:focus-visible,.refresh-btn:focus-visible,.hint-close:focus-visible,.filter-clear:focus-visible,.item-cb:focus-visible{outline:1px solid var(--vscode-focusBorder);outline-offset:1px}
.item .title-text[data-kbd]:focus-visible{outline-offset:-1px}
.header-btns{display:flex;gap:8px}
.refresh-btn:disabled{opacity:0.45;cursor:default}
/* A theme that leaves the secondary colours undefined would leave these as bare
   text: the fallbacks and the border keep them buttons, as on the rows. */
.refresh-btn.secondary{background:var(--vscode-button-secondaryBackground,#3a3d41);color:var(--vscode-button-secondaryForeground,var(--vscode-foreground));border:1px solid var(--vscode-button-border,var(--vscode-panel-border,#555))}
.refresh-btn.secondary:hover:not(:disabled){background:var(--vscode-button-secondaryHoverBackground,#45494e)}
.banner{display:flex;gap:12px;align-items:flex-start;padding:10px 14px;border-radius:6px;margin-bottom:12px;border:1px solid}
.banner.error{background:color-mix(in srgb,var(--cqs-danger) 10%,transparent);border-color:color-mix(in srgb,var(--cqs-danger) 50%,transparent)}
.banner.warning{background:color-mix(in srgb,var(--cqs-warn) 10%,transparent);border-color:color-mix(in srgb,var(--cqs-warn) 50%,transparent)}
.banner.info{background:color-mix(in srgb,var(--cqs-info) 8%,transparent);border-color:color-mix(in srgb,var(--cqs-info) 40%,transparent)}
.banner-icon{line-height:1.4}
.banner-icon .codicon{font-size:16px}
.banner.error .banner-icon{color:var(--vscode-editorError-foreground,#f14c4c)}
.banner.warning .banner-icon{color:var(--cqs-warn)}
.banner.info .banner-icon{color:var(--vscode-editorInfo-foreground,#3794ff)}
.codicon{vertical-align:text-bottom}
.new-menu-item .codicon,.side-row .codicon{margin-right:4px}
.action-btn .codicon{font-size:12px}
.banner-text{flex:1;font-size:13px}
.banner-msg{font-weight:600}
.banner-action{color:var(--vscode-descriptionForeground);white-space:pre-line;margin-top:2px}
.banner-btns{display:flex;gap:6px;flex-wrap:wrap}
.module.not-in-canvas{border-style:dashed}
.item .status.excluded{color:var(--vscode-descriptionForeground);font-weight:400;font-style:italic}
.unlisted{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;padding:6px 14px 8px 52px;font-size:12px;color:var(--vscode-descriptionForeground);border-top:1px dashed var(--vscode-widget-border)}
.unlisted-file{display:inline-flex;gap:6px;align-items:center}
.clickable{cursor:pointer}
.side-list{padding:4px 0}
.side-row{display:flex;justify-content:space-between;align-items:center;padding:4px 14px;font-size:13px}
.side-row:hover{background:var(--vscode-list-hoverBackground)}
.item .title-text[onclick]{cursor:pointer}
.item .title-text[onclick]:hover{text-decoration:underline}
.item .canvas-cell{text-align:center;padding-right:8px}
.canvas-link{cursor:pointer;color:var(--vscode-textLink-foreground,#3794ff);padding:1px 3px;border-radius:3px;opacity:0.55;display:inline-flex}
.canvas-link .codicon{font-size:13px}
.item:hover .canvas-link{opacity:1}
.canvas-link:hover{background:var(--vscode-toolbar-hoverBackground,rgba(255,255,255,0.1))}
.item .icon{text-align:center;padding-left:4px;color:var(--vscode-icon-foreground,var(--vscode-foreground));display:flex;justify-content:center}
.item .icon .codicon{font-size:15px}
.item .title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding-left:6px;padding-right:8px}
/* A status is read, not clicked: coloured text with a dot, no box. Boxes are
   for buttons. Colours come from the theme (the Git decoration colours VS Code
   users already know), so light and high-contrast themes stay readable. */
.item .status{font-size:11px;white-space:nowrap;padding:2px 8px 2px 4px;justify-self:end;display:inline-flex;align-items:center;gap:6px;font-weight:600;cursor:default}
.item .status::before{content:'';width:7px;height:7px;border-radius:50%;background:currentColor;flex:none}
.item .status.in-sync{color:var(--vscode-descriptionForeground);font-weight:400}
.item .status.in-sync::before{opacity:0.5}
.item .status.local-newer{color:var(--cqs-ok)}
/* One colour per word: To sync green, Changed in Canvas yellow, Only in Canvas
   red, In sync grey. A hollow dot marks a guess (the words with "?"). */
.item .status.not-synced,.item .status.differs{color:var(--cqs-ok)}
.item .status.canvas-newer{color:var(--cqs-warn)}
.item .status.check-canvas{color:var(--cqs-warn);font-weight:400}
.item .status.guess::before,.item .status.excluded::before{background:none;border:1px solid currentColor;width:5px;height:5px}
.item .status.canvas-only{color:var(--cqs-bad)}
.item .status.unknown{color:var(--vscode-descriptionForeground);font-weight:400;font-style:italic}
.item .updated{font-size:11px;color:var(--vscode-descriptionForeground);text-align:right;white-space:nowrap;padding:0 8px}
.item .actions{display:flex;gap:4px;padding-right:10px;padding-left:6px;justify-self:end}
.action-btn{background:none;border:1px solid var(--vscode-button-secondaryBackground, #333);color:var(--vscode-foreground);padding:2px 8px;border-radius:3px;cursor:pointer;font-size:11px;white-space:nowrap;display:inline-flex;align-items:center;gap:3px}
.action-btn:hover{background:var(--vscode-button-secondaryHoverBackground, #444)}
.action-btn.import-btn{border-color:var(--cqs-info);color:var(--cqs-info)}
.action-btn.import-btn:hover{background:color-mix(in srgb,var(--cqs-info) 15%,transparent)}
.action-btn.sync-btn{border-color:var(--cqs-ok);color:var(--cqs-ok)}
.action-btn.sync-btn:hover{background:color-mix(in srgb,var(--cqs-ok) 15%,transparent)}
.item .action-btn.sync-btn.quiet{visibility:hidden}
.item.busy .action-btn.sync-btn{visibility:visible}
.item.busy{opacity:0.7}
.action-btn:disabled{cursor:default}
.spin{width:9px;height:9px;border:1.5px solid currentColor;border-right-color:transparent;border-radius:50%;display:inline-block;animation:cqs-spin 0.8s linear infinite}
@keyframes cqs-spin{to{transform:rotate(360deg)}}
.item:hover .action-btn.sync-btn.quiet,.item .action-btn.sync-btn.quiet:focus{visibility:visible}
body.has-batch{padding-bottom:64px}
.action-btn.diff-btn{border-color:var(--cqs-warn);color:var(--cqs-warn)}
.action-btn.diff-btn:hover{background:color-mix(in srgb,var(--cqs-warn) 15%,transparent)}
.action-btn.delete-btn{border-color:var(--cqs-danger);color:var(--cqs-danger)}
.action-btn.delete-btn:hover{background:color-mix(in srgb,var(--cqs-danger) 15%,transparent)}
.mod-cb{margin-right:2px}
.unmatched-section{margin-top:24px;border:1px solid var(--vscode-widget-border);border-radius:6px;overflow:hidden}
.unmatched-section .section-header{background:var(--vscode-sideBar-background);padding:10px 14px;font-weight:600;font-size:14px;color:var(--vscode-descriptionForeground)}
.unmatched-item{padding:5px 14px 5px 20px;font-size:13px;color:var(--vscode-descriptionForeground);cursor:pointer}
.unmatched-item:hover{background:var(--vscode-list-hoverBackground)}
.loading,.error-msg{padding:40px;text-align:center;font-size:14px}
.error-msg{color:var(--vscode-errorForeground);white-space:pre-wrap}
/* The numbers at the top are filters: chips you click. Their colours are the
   rows' status colours. */
.stats{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:16px;font-size:12px}
.filter-chip{background:none;border:1px solid var(--vscode-widget-border,#444);border-radius:12px;padding:2px 10px;color:var(--vscode-foreground);cursor:pointer;font-size:12px;display:inline-flex;align-items:baseline;gap:5px;font-family:inherit}
.filter-chip:hover{background:var(--vscode-list-hoverBackground)}
.filter-chip.active{border-color:var(--vscode-focusBorder);background:var(--vscode-list-inactiveSelectionBackground,rgba(255,255,255,0.08))}
.filter-chip .num{font-weight:600;font-size:14px}
.filter-chip.g-to-sync .num{color:var(--cqs-ok)}
.filter-chip.g-changed .num{color:var(--cqs-warn)}
.filter-chip.g-canvas-only .num{color:var(--cqs-bad)}
.filter-chip.g-in-sync .num{color:var(--vscode-descriptionForeground)}
.filter-clear,.filter-clear-inline{background:none;border:none;color:var(--vscode-textLink-foreground,#3794ff);cursor:pointer;font-size:12px;padding:2px 4px;font-family:inherit}
.filter-clear:hover,.filter-clear-inline:hover{text-decoration:underline}
.filter-clear{display:none}
body.filtering .filter-clear{display:inline}
#board-search{margin-left:auto;width:220px;max-width:100%;background:var(--vscode-input-background);color:var(--vscode-input-foreground);border:1px solid var(--vscode-input-border,var(--vscode-widget-border,#444));border-radius:2px;padding:3px 8px;font-size:12px;font-family:inherit}
#board-search:focus{outline:1px solid var(--vscode-focusBorder);outline-offset:-1px}
.no-match{display:none;padding:24px;text-align:center;color:var(--vscode-descriptionForeground);font-size:13px}
body.no-match-shown .no-match{display:block}
.item.filtered-out,.module.filtered-out{display:none}
body.filtering .module-items.hidden{display:grid}
body.filtering .rollup-summary,body.filtering .unlisted,body.filtering .drop-empty,body.filtering .hint{display:none!important}
.cb-cell{display:flex;align-items:center;justify-content:center}
.item-cb{cursor:pointer;width:14px;height:14px;accent-color:var(--vscode-focusBorder,#007fd4)}
.module-action-btn{font-size:11px;padding:2px 8px;margin-left:4px}
.new-btn{border-color:var(--cqs-muted);color:var(--vscode-foreground)}
.new-btn:hover{background:color-mix(in srgb,var(--cqs-muted) 15%,transparent)}
.new-menu{position:fixed;z-index:1000;background:var(--vscode-menu-background,var(--vscode-sideBar-background));border:1px solid var(--vscode-widget-border);border-radius:4px;padding:4px 0;min-width:160px;box-shadow:0 4px 12px var(--cqs-shadow)}
.new-menu.hidden{display:none}
.new-menu-item{padding:6px 14px;font-size:12px;cursor:pointer;white-space:nowrap}
.new-menu-item:hover{background:var(--vscode-list-hoverBackground)}
/* High contrast: every edge is the theme's contrast border, and a tint is no
   help there, so boxes rely on their border alone. */
body.vscode-high-contrast .module,body.vscode-high-contrast .filter-chip,body.vscode-high-contrast #board-search,body.vscode-high-contrast .header{border-color:var(--vscode-contrastBorder)}
body.vscode-high-contrast .filter-chip.active{border-color:var(--vscode-contrastActiveBorder,var(--vscode-focusBorder))}
.orphan-module{border-color:color-mix(in srgb,var(--cqs-info) 30%,transparent)}
.pub-btn{font-size:10px;padding:2px 6px;min-width:76px;font-weight:600;justify-content:center}
.pub-btn.pub-on{border-color:var(--cqs-ok);color:var(--cqs-ok);background:color-mix(in srgb,var(--cqs-ok) 12%,transparent)}
.pub-btn.pub-on:hover{background:color-mix(in srgb,var(--cqs-ok) 22%,transparent)}
.pub-btn.pub-off{border-color:var(--vscode-descriptionForeground);color:var(--vscode-foreground);background:none;font-weight:400}
.pub-btn.pub-off:hover{background:var(--vscode-list-hoverBackground)}
.batch-bar{position:fixed;bottom:0;left:0;right:0;background:var(--vscode-sideBar-background);border-top:2px solid var(--vscode-focusBorder);padding:10px 24px;display:flex;align-items:center;gap:12px;z-index:100;font-size:13px}
.batch-bar.hidden{display:none}
#batch-count{font-weight:600;min-width:90px}
.item .title.has-rollup{display:flex;align-items:center;gap:8px;min-width:0}
.item .title-text{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.item .title.has-rollup .rollup-ctl{margin-left:auto}
.requirement,.sequential{flex:none;font-size:11px;font-weight:400;color:var(--vscode-descriptionForeground);white-space:nowrap}
.sequential{margin-left:6px}
.sequential .codicon{font-size:12px}
.rollup-summary{grid-column:1/-1;padding:2px 10px 8px 52px;font-size:12px}
${ROLLUP_CSS}
/* Narrow panels. Rows are subgrid and auto-placed, so a hidden cell must
   also lose its column, or every later cell shifts one step left. */
.header{flex-wrap:wrap;gap:10px}
.header-btns{flex-wrap:wrap}
.module-header{flex-wrap:wrap;row-gap:4px}
@media (max-width:1000px){
  .module-items{grid-template-columns:22px 24px minmax(140px,1fr) 24px auto auto}
  .item .updated{display:none}
}
@media (max-width:800px){
  body{padding:12px 12px}
  .module-items{grid-template-columns:22px 24px minmax(120px,1fr) 24px auto auto}
  .stats{flex-wrap:wrap;gap:10px 16px}
}
@media (max-width:600px){
  .module-items{grid-template-columns:22px 24px minmax(100px,1fr) 24px auto auto}
  .item .actions{padding-right:6px}
}
</style>
</head>
<body>
<div id="app">${body}</div>
<script>
const vscode=acquireVsCodeApi();
function toggleModule(i){var el=document.getElementById("items-"+i),t=document.getElementById("toggle-"+i);el.classList.toggle("hidden");t.classList.toggle("collapsed");saveView()}

// ── The view survives a refresh ──
// Every action replaces the page, which used to throw away the scroll
// position, the collapsed modules and the selection. They are kept in the
// webview state, which outlives the page. Modules are keyed by name, since
// their index moves when they are reordered; rows by their delete payload.
var restoring=false;
function saveView(){
  if(restoring)return;
  var collapsed=[],selected=[];
  document.querySelectorAll('#modules > .module[data-key]').forEach(function(m){
    var items=m.querySelector('.module-items');
    if(items&&items.classList.contains('hidden'))collapsed.push(m.getAttribute('data-key'));
  });
  document.querySelectorAll('.item-cb:checked').forEach(function(cb){selected.push(cb.getAttribute('data-delete'))});
  vscode.setState({scroll:window.scrollY,collapsed:collapsed,selected:selected,filter:boardFilter,query:boardQuery,focus:focusKey()});
}

// ── Keyboard ──
// Titles, Canvas links and module names take Tab; Enter or Space opens them.
// Alt+Up/Down moves the focused row within its module, or the focused module
// among the modules, through the same board edit as a drop. The page is drawn
// again after it, so where the focus was is kept in the state and put back.
function focusKey(){
  var el=document.activeElement;
  if(!el||!el.closest)return null;
  var row=el.closest('.item');
  if(row){var cb=row.querySelector('.item-cb');return cb?{row:cb.getAttribute('data-delete'),link:el.classList.contains('canvas-link')}:null;}
  var mod=el.closest('.module[data-key]');
  if(mod&&el.closest('.module-header'))return {mod:mod.getAttribute('data-key')};
  return null;
}
function restoreFocus(k){
  if(!k)return;
  var el=null;
  if(k.row){
    document.querySelectorAll('.item .item-cb').forEach(function(cb){
      if(!el&&cb.getAttribute('data-delete')===k.row){
        var row=cb.closest('.item');
        el=(k.link&&row.querySelector('.canvas-link'))||row.querySelector('.title-text[data-kbd]')||cb;
      }
    });
  }else if(k.mod){
    document.querySelectorAll('.module[data-key]').forEach(function(m){
      if(!el&&m.getAttribute('data-key')===k.mod)el=m.querySelector('.mod-name');
    });
  }
  if(el)el.focus({preventScroll:true});
}
document.addEventListener('keydown',function(e){
  var el=document.activeElement;
  if(!el||!el.closest)return;
  if((e.key==='Enter'||e.key===' ')&&el.hasAttribute('data-kbd')){e.preventDefault();el.click();return;}
  if(!e.altKey||(e.key!=='ArrowUp'&&e.key!=='ArrowDown'))return;
  if(document.body.classList.contains('filtering'))return;
  var up=e.key==='ArrowUp';
  var row=el.closest('.item.drag-item');
  if(row){
    var c=row.parentElement,rows=dragRows(c),i=rows.indexOf(row),j=i+(up?-1:1);
    e.preventDefault();
    if(j<0||j>=rows.length)return;
    if(up)c.insertBefore(row,rows[j]);else c.insertBefore(row,rows[j].nextElementSibling);
    el.focus({preventScroll:true});
    saveView();
    boardOp({op:'move-item',path:row.getAttribute('data-path'),to_dir:c.getAttribute('data-dir'),index:j});
    return;
  }
  var hdr=el.closest('.module-header');
  var mod=hdr&&hdr.parentElement;
  if(mod&&mod.getAttribute('data-inlayout')==='1'){
    var mods=layoutModules(),mi=mods.indexOf(mod),mj=mi+(up?-1:1);
    e.preventDefault();
    if(mj<0||mj>=mods.length)return;
    var p=mod.parentElement;
    if(up)p.insertBefore(mod,mods[mj]);else p.insertBefore(mod,mods[mj].nextElementSibling);
    el.focus({preventScroll:true});
    saveView();
    boardOp({op:'move-module',dir:mod.getAttribute('data-dir'),index:mj});
  }
});

// ── Filters and search ──
// A filter shows one status group; the search matches every word against
// the title and the file name. While either is on, collapsed modules open,
// modules with no match hide, and dragging is off: a drop among hidden rows
// would land somewhere the teacher cannot see.
var boardFilter=null,boardQuery='';
function setFilter(g){boardFilter=(boardFilter===g)?null:g;applyFilter();saveView()}
function setQuery(q){boardQuery=q;applyFilter();saveView()}
function clearFilters(){
  boardFilter=null;boardQuery='';
  var s=document.getElementById('board-search');if(s)s.value='';
  applyFilter();saveView();
}
function applyFilter(){
  var words=boardQuery.toLowerCase().split(/\\s+/).filter(Boolean);
  var on=!!boardFilter||words.length>0;
  document.body.classList.toggle('filtering',on);
  document.querySelectorAll('.filter-chip').forEach(function(c){c.classList.toggle('active',c.getAttribute('data-filter')===boardFilter)});
  var any=false;
  document.querySelectorAll('.item').forEach(function(r){
    var hay=r.getAttribute('data-search')||'';
    var ok=!on||((!boardFilter||r.getAttribute('data-group')===boardFilter)
      &&words.every(function(w){return hay.indexOf(w)>=0}));
    r.classList.toggle('filtered-out',!ok);
    if(ok)any=true;
  });
  document.querySelectorAll('.module').forEach(function(m){
    m.classList.toggle('filtered-out',on&&!m.querySelector('.item:not(.filtered-out)'));
  });
  document.body.classList.toggle('no-match-shown',on&&!any);
}
document.addEventListener('keydown',function(e){
  if(e.key==='Escape'&&document.body.classList.contains('filtering'))clearFilters();
});
var scrollTimer=null;
window.addEventListener('scroll',function(){clearTimeout(scrollTimer);scrollTimer=setTimeout(saveView,150)});
function openFile(p){vscode.postMessage({type:"openFile",path:p})}
function runUpdate(){vscode.postMessage({type:"runUpdate"})}
window.addEventListener('message',function(e){
  var m=e.data;
  if(m&&m.type==='updateSlot'){var s=document.getElementById('update-slot');if(s)s.innerHTML=m.html;}
});
function dismissHint(){var h=document.querySelector('.hint');if(h)h.remove();vscode.postMessage({type:"dismissHint"})}
function refresh(){vscode.postMessage({type:"refresh"})}
function openUrl(u){vscode.postMessage({type:"openUrl",url:u})}
// The board is drawn again when the work is done, which clears these marks.
function markBusy(paths,label){
  document.querySelectorAll('.item[data-kind="sync"]').forEach(function(r){
    if(paths.indexOf(r.getAttribute('data-value'))<0)return;
    r.classList.add('busy');
    var b=r.querySelector('.sync-btn');
    if(b){b.disabled=true;b.innerHTML='<span class="spin"></span>'+(label||'Sync');}
  });
}
function markButtonBusy(b,label){
  if(!b)return;
  b.disabled=true;b.innerHTML='<span class="spin"></span>'+label;
  var r=b.closest('.item');if(r)r.classList.add('busy');
}
function doSync(p){markBusy([p]);vscode.postMessage({type:"sync",localPath:p})}
function doSyncAll(){vscode.postMessage({type:"syncAll"})}
function doSetPublished(d,b){if(b&&b.tagName==='BUTTON')markButtonBusy(b,d.published?'Publishing':'Unpublishing');vscode.postMessage({type:"setPublished",data:d})}
function doCreateModule(){vscode.postMessage({type:"createModule"})}
function checkCanvas(){vscode.postMessage({type:"refresh",withDrift:true})}
function doDiff(p){vscode.postMessage({type:"diff",localPath:p})}
function doImport(jsonStr){try{var d=JSON.parse(jsonStr);vscode.postMessage({type:"import",itemData:d})}catch(e){console.error(e)}}
function toggleNewMenu(mi){
  var menu=document.getElementById("new-menu-"+mi);
  var wasHidden=menu.classList.contains("hidden");
  document.querySelectorAll(".new-menu").forEach(function(m){m.classList.add("hidden");});
  if(wasHidden){
    var btn=menu.previousElementSibling;
    var r=btn.getBoundingClientRect();
    menu.classList.remove("hidden");
    var mh=menu.offsetHeight||180;
    var vh=window.innerHeight;
    var top=(r.bottom+mh+4<=vh)?(r.bottom+2):Math.max(4,r.top-mh-2);
    menu.style.top=top+"px";
    menu.style.left=Math.max(4,r.right-160)+"px";
  }
}
function doCreateItem(dir,type,name){
  document.querySelectorAll(".new-menu").forEach(function(m){m.classList.add("hidden");});
  vscode.postMessage({type:"createItem",moduleDir:dir,itemType:type,moduleName:name});
}
function openConfig(){vscode.postMessage({type:"openConfig"})}
function setToken(){vscode.postMessage({type:"setToken"})}
function convertLayout(){vscode.postMessage({type:"convert"})}
function boardOp(op){vscode.postMessage({type:"boardOp",op:op})}
function doSyncModule(mi){
  var el=document.querySelector('.module-sync-data[data-mi="'+mi+'"]');
  if(!el)return;
  try{var ps=JSON.parse(el.getAttribute('data-paths'));markBusy(ps);vscode.postMessage({type:"batchSync",paths:ps});}catch(e){console.error(e)}
}

// ── Drag and drop ──
// Rows move live while dragging; on drop the new place is read back from
// the DOM and sent as one board edit. A drop anywhere else refreshes, which
// puts everything back.
var drag=null;   // {kind:'item'|'module', el, from, fromIndex, dropped}
function dragRows(container){return Array.prototype.slice.call(container.querySelectorAll(':scope > .item.drag-item'));}
function layoutModules(){return Array.prototype.slice.call(document.querySelectorAll('#modules > .module[data-inlayout="1"]'));}
document.addEventListener('dragstart',function(e){
  var t=e.target;
  if(!t||!t.closest)return;
  if(document.body.classList.contains('filtering')){e.preventDefault();return;}
  var row=t.closest('.item.drag-item');
  if(row){
    var c=row.parentElement;
    drag={kind:'item',el:row,from:c.getAttribute('data-dir'),fromIndex:dragRows(c).indexOf(row),dropped:false};
    e.dataTransfer.effectAllowed='move';
    e.dataTransfer.setData('text/plain',row.getAttribute('data-path'));
    document.querySelectorAll('.rollup-summary').forEach(function(x){x.style.display='none'});
  }else{
    var hdr=t.closest('.module-header[draggable="true"]');
    if(!hdr)return;
    var mod=hdr.parentElement;
    drag={kind:'module',el:mod,fromIndex:layoutModules().indexOf(mod),dropped:false};
    e.dataTransfer.effectAllowed='move';
    e.dataTransfer.setData('text/plain',mod.getAttribute('data-dir'));
  }
  setTimeout(function(){if(drag)drag.el.classList.add('dragging')},0);
});
function rowAfter(container,y){
  var rows=Array.prototype.slice.call(container.querySelectorAll(':scope > .item:not(.dragging)'));
  for(var i=0;i<rows.length;i++){var r=rows[i].getBoundingClientRect();if(y<r.top+r.height/2)return rows[i];}
  return null;
}
document.addEventListener('dragover',function(e){
  if(!drag)return;
  var t=e.target;if(!t||!t.closest)return;
  var mod=t.closest('#modules > .module[data-inlayout="1"]');
  if(!mod)return;
  if(drag.kind==='item'){
    var c=mod.querySelector('.module-items');
    e.preventDefault();
    if(c.classList.contains('hidden'))return;
    var empty=c.querySelector('.drop-empty');if(empty)empty.remove();
    var after=rowAfter(c,e.clientY);
    if(after!==drag.el&&(after?after.previousElementSibling!==drag.el:c.lastElementChild!==drag.el)){
      if(after)c.insertBefore(drag.el,after);else c.appendChild(drag.el);
    }
  }else{
    e.preventDefault();
    if(mod===drag.el)return;
    var r=mod.getBoundingClientRect();
    var before=e.clientY<r.top+r.height/2;
    var parent=mod.parentElement;
    if(before)parent.insertBefore(drag.el,mod);else parent.insertBefore(drag.el,mod.nextElementSibling);
  }
});
document.addEventListener('drop',function(e){
  if(!drag)return;
  e.preventDefault();
  drag.dropped=true;
  if(drag.kind==='item'){
    var c=drag.el.parentElement;
    var to=c.getAttribute('data-dir');
    var idx=dragRows(c).indexOf(drag.el);
    if(to===drag.from&&idx===drag.fromIndex){drag.el.classList.remove('dragging');drag=null;return;}
    boardOp({op:'move-item',path:drag.el.getAttribute('data-path'),to_dir:to,index:idx});
  }else{
    var i=layoutModules().indexOf(drag.el);
    if(i===drag.fromIndex){drag.el.classList.remove('dragging');drag=null;return;}
    boardOp({op:'move-module',dir:drag.el.getAttribute('data-dir'),index:i});
  }
  drag=null;
});
document.addEventListener('dragend',function(){
  if(drag&&!drag.dropped){refresh();}
  if(drag)drag.el.classList.remove('dragging');
  drag=null;
});
document.addEventListener("click",function(e){
  if(!e.target.closest(".new-dropdown")){
    document.querySelectorAll(".new-menu").forEach(function(m){m.classList.add("hidden");});
  }
});
function doImportModule(mi){
  var el=document.querySelector('.module-import-data[data-mi="'+mi+'"]');
  if(!el){console.error('No import data for module',mi);return;}
  try{
    var items=JSON.parse(el.getAttribute('data-items'));
    vscode.postMessage({type:"importModule",items:items});
  }catch(e){console.error('doImportModule error',e);}
}
function onCheckChanged(){
  var cbs=document.querySelectorAll('.item-cb:checked');
  var bar=document.getElementById('batch-bar');
  var countEl=document.getElementById('batch-count');
  var syncBtn=document.getElementById('batch-sync-btn');
  var importBtn=document.getElementById('batch-import-btn');
  var deleteBtn=document.getElementById('batch-delete-btn');
  var syncCount=0,importCount=0;
  cbs.forEach(function(cb){if(cb.dataset.kind==='sync')syncCount++;else if(cb.dataset.kind==='import')importCount++;});
  var total=cbs.length;
  document.body.classList.toggle('has-batch',total>0);
  saveView();
  if(total===0){bar.classList.add('hidden');return;}
  bar.classList.remove('hidden');
  countEl.textContent=total+' selected';
  syncBtn.style.display=syncCount>0?'inline-flex':'none';
  if(syncCount>0)syncBtn.textContent='Sync '+syncCount+' \\u2191';
  importBtn.style.display=importCount>0?'inline-flex':'none';
  if(importCount>0)importBtn.textContent='Import '+importCount+' \\u2193';
  deleteBtn.textContent='Delete '+total;
}
function doBatchSync(){
  var cbs=document.querySelectorAll('.item-cb:checked[data-kind="sync"]');
  var paths=[];cbs.forEach(function(cb){paths.push(cb.dataset.value);});
  if(paths.length===0)return;
  markBusy(paths);
  vscode.postMessage({type:"batchSync",paths:paths});
  clearSelection();
}
function doBatchImport(){
  var cbs=document.querySelectorAll('.item-cb:checked[data-kind="import"]');
  var items=[];cbs.forEach(function(cb){try{items.push(JSON.parse(cb.dataset.value))}catch(e){}});
  if(items.length===0)return;
  vscode.postMessage({type:"batchImport",items:items});
  clearSelection();
}
function doBatchDelete(){
  var cbs=document.querySelectorAll('.item-cb:checked');
  var items=[];
  cbs.forEach(function(cb){
    var raw=cb.getAttribute('data-delete');
    if(!raw)return;
    try{items.push(JSON.parse(raw));}catch(e){}
  });
  if(items.length===0)return;
  vscode.postMessage({type:"batchDelete",items:items});
}
function clearSelection(){
  document.querySelectorAll('.item-cb:checked').forEach(function(cb){cb.checked=false;});
  onCheckChanged();
}
${ROLLUP_SCRIPT}
(function restoreView(){
  var st=vscode.getState();
  if(!st||!document.getElementById('modules'))return;
  restoring=true;
  var collapsed=st.collapsed||[],selected=st.selected||[];
  boardFilter=st.filter||null;boardQuery=st.query||'';
  var sb=document.getElementById('board-search');if(sb)sb.value=boardQuery;
  // A filter whose group has gone (nothing left to sync) is dropped.
  if(boardFilter&&!document.querySelector('.filter-chip[data-filter="'+boardFilter+'"]'))boardFilter=null;
  applyFilter();
  document.querySelectorAll('#modules > .module[data-key]').forEach(function(m){
    if(collapsed.indexOf(m.getAttribute('data-key'))<0)return;
    var mi=m.getAttribute('data-mi');
    var items=document.getElementById('items-'+mi),t=document.getElementById('toggle-'+mi);
    if(items)items.classList.add('hidden');
    if(t)t.classList.add('collapsed');
  });
  if(selected.length){
    document.querySelectorAll('.item-cb').forEach(function(cb){if(selected.indexOf(cb.getAttribute('data-delete'))>=0)cb.checked=true});
    onCheckChanged();
  }
  window.scrollTo(0,st.scroll||0);
  restoreFocus(st.focus);
  restoring=false;
  saveView();
})();
</script>
</body>
</html>`;
}
