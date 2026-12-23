import * as vscode from 'vscode';
import { ensureToken } from '../config/canvasToken';
import * as path from 'path';
import { spawn } from 'child_process';
import { resolvePython, resolveCqsRoot } from '../python/venvResolver';
import { findCourseRoot, getWorkspaceRoot } from '../config/configLoader';
import { setSyncing } from '../providers/statusBar';
import { syncOptions } from '../providers/syncOptions';

const TERMINAL_NAME = 'Canvas Sync';

// Fires when a sync run ends, however it ends, so a view showing sync state
// (the Course Board) can read it again.
const finishedEmitter = new vscode.EventEmitter<void>();
export const onDidFinishSync = finishedEmitter.event;

/** Something else than a sync has changed the course: let the views read it again. */
export function courseChanged(): void {
  finishedEmitter.fire();
}

// ── Colorize terminal output by log level ────────────────────────────

function colorizeLine(line: string): string {
  let clean = line.replace(/\x1b\[[0-9;]*m/g, '');
  clean = clean.replace(/\[\/?\w[\w\s]*\]/g, '');

  // ── Verbose mode: lines have explicit log level labels ──
  if (/\bDEBUG\b/.test(clean)) {
    return `\x1b[90m${clean}\x1b[0m`;   // gray
  }
  if (/\bERROR\b/.test(clean)) {
    return `\x1b[31m${clean}\x1b[0m`;    // red
  }

  // ── Non-verbose mode: color by content patterns ──

  // Warnings (group_assignment issues, skipping, etc.)
  if (/\bWARNING\b/.test(clean) || /\bSkipping\b/i.test(clean)) {
    return `\x1b[33m${clean}\x1b[0m`;    // yellow
  }
  // Module headers ("Processing module: ...")
  if (/^Processing module:/.test(clean.trim())) {
    return `\x1b[1;36m${clean}\x1b[0m`;  // bold cyan
  }
  // Status lines (connecting, starting, cleanup, etc.)
  if (/^(Target content|Connecting|Connected|Starting|Skipping calendar)/.test(clean.trim())) {
    return `\x1b[90m${clean}\x1b[0m`;    // gray — setup info
  }
  // Sync actions ("Syncing page:", "Syncing assignment:", "Uploading file:")
  if (/^\s+(Syncing|Uploading)/.test(clean)) {
    return `\x1b[36m${clean}\x1b[0m`;    // cyan
  }
  // Success / completion
  if (/\b(complete|success|done|Sync complete)\b/i.test(clean)) {
    return `\x1b[32m${clean}\x1b[0m`;    // green
  }
  // Indented detail lines (sub-messages like "No changes detected")
  if (/^\s{4,}/.test(clean)) {
    return `\x1b[90m${clean}\x1b[0m`;    // gray — minor detail
  }

  return clean;
}

// ── Sync menu (shown when clicking the status bar button) ────────────

/**
 * The sync menu. `courseRoot` is the course to sync when the caller knows it
 * (the Course Board does); without it the active editor's course is used.
 */
export async function showSyncMenu(extensionPath: string, courseRoot?: string): Promise<void> {
  // Build menu items
  const items: (vscode.QuickPickItem & { id: string })[] = [];

  // Action items at the top
  items.push({
    id: 'syncAll',
    label: '$(cloud-upload) Sync All Files',
    description: 'Sync the entire course to Canvas',
  });

  // Only show "Sync Current File" if a .qmd file is open
  const activeFile = vscode.window.activeTextEditor?.document;
  if (activeFile && activeFile.fileName.endsWith('.qmd')) {
    const fileName = path.basename(activeFile.fileName);
    items.push({
      id: 'syncFile',
      label: '$(file) Sync Current File',
      description: fileName,
    });
  }

  // Separator (using a disabled item with a line)
  items.push({
    id: 'separator',
    label: '',
    kind: vscode.QuickPickItemKind.Separator,
  });

  // Toggle options — checkmark shows which are active
  const check = (on: boolean) => (on ? '$(check)' : '     ');
  items.push({
    id: 'verbose',
    label: `${check(syncOptions.verbose)} Verbose output`,
    description: 'Show detailed debug output',
  });
  items.push({
    id: 'force',
    label: `${check(syncOptions.force)} Force re-render`,
    description: 'Ignore cache, re-render all files',
  });
  items.push({
    id: 'syncCalendar',
    label: `${check(syncOptions.syncCalendar)} Sync calendar`,
    description: 'Include calendar events',
  });
  items.push({
    id: 'checkDrift',
    label: `${check(syncOptions.checkDrift)} Check drift only`,
    description: 'Check for external Canvas edits (no sync)',
  });

  const picked = await vscode.window.showQuickPick(items, {
    placeHolder: 'Choose sync action or toggle options',
  });

  if (!picked) {
    return; // user pressed Escape
  }

  // Handle toggle options — flip the flag and re-show the menu
  switch (picked.id) {
    case 'verbose':
      syncOptions.verbose = !syncOptions.verbose;
      return showSyncMenu(extensionPath, courseRoot);
    case 'force':
      syncOptions.force = !syncOptions.force;
      return showSyncMenu(extensionPath, courseRoot);
    case 'syncCalendar':
      syncOptions.syncCalendar = !syncOptions.syncCalendar;
      return showSyncMenu(extensionPath, courseRoot);
    case 'checkDrift':
      syncOptions.checkDrift = !syncOptions.checkDrift;
      return showSyncMenu(extensionPath, courseRoot);
    case 'syncAll':
      return runSync(extensionPath, undefined, courseRoot);
    case 'syncFile':
      return runSync(extensionPath, activeFile!.fileName);
  }
}

// ── Sync a single file (called from right-click or command) ──────────

export async function syncFile(
  extensionPath: string,
  fileUri?: vscode.Uri
): Promise<void> {
  // fileUri comes from right-click context menu; fall back to active editor
  const filePath =
    fileUri?.fsPath ?? vscode.window.activeTextEditor?.document.fileName;

  if (!filePath || !filePath.endsWith('.qmd')) {
    vscode.window.showWarningMessage('No .qmd file selected.');
    return;
  }

  return runSync(extensionPath, filePath);
}

// ── Core sync execution ─────────────────────────────────────────────

export async function runSync(
  extensionPath: string,
  singleFile?: string,
  courseRoot?: string
): Promise<void> {
  // The course is the folder holding the file's config.toml, not the
  // workspace: the workspace may be a parent folder, or not open at all.
  // Sync All uses the active editor's course, else the workspace.
  if (singleFile && !findCourseRoot(singleFile)) {
    vscode.window.showErrorMessage(
      `${path.basename(singleFile)} is not inside a course: no config.toml in its folder or above it.`
    );
    return;
  }
  const anchor = singleFile ?? vscode.window.activeTextEditor?.document.fileName;
  const workspaceRoot =
    courseRoot || (anchor && findCourseRoot(anchor)) || getWorkspaceRoot();
  if (!workspaceRoot) {
    vscode.window.showErrorMessage('No workspace folder open.');
    return;
  }
  if (!(await ensureToken(workspaceRoot, true))) return;

  const pythonPath = resolvePython();
  if (!pythonPath) {
    const action = await vscode.window.showErrorMessage(
      'Python virtual environment not found. Run install.ps1 first, or configure cqs.pythonVenvPath in settings.',
      'Open Settings'
    );
    if (action === 'Open Settings') {
      vscode.commands.executeCommand(
        'workbench.action.openSettings',
        'cqs.pythonVenvPath'
      );
    }
    return;
  }

  const cqsRoot = resolveCqsRoot(extensionPath);
  const scriptPath = path.join(cqsRoot, 'sync_to_canvas.py');

  // Build the argument list based on current options
  const args = [scriptPath, workspaceRoot];

  if (singleFile) {
    // --only expects a relative path from the content dir
    const relativePath = path.relative(workspaceRoot, singleFile);
    args.push('--only', relativePath);
  }
  if (syncOptions.verbose) {
    args.push('--verbose');
  }
  if (syncOptions.force) {
    args.push('--force');
  }
  if (syncOptions.syncCalendar) {
    args.push('--sync-calendar');
  }
  if (syncOptions.checkDrift) {
    args.push('--check-drift');
  }

  // Close any previous sync terminal
  vscode.window.terminals
    .filter((t) => t.name === TERMINAL_NAME)
    .forEach((t) => t.dispose());

  setSyncing(true);

  // Build a description for the progress popup
  const syncTarget = singleFile ? path.basename(singleFile) : 'all files';
  const progressTitle = syncOptions.checkDrift
    ? `Checking drift (${syncTarget})`
    : `Syncing ${syncTarget} to Canvas`;

  vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: progressTitle,
      cancellable: true,
    },
    (progress, token) => {
      return new Promise<void>((resolveProgress) => {
        const writeEmitter = new vscode.EventEmitter<string>();
        const closeEmitter = new vscode.EventEmitter<number | void>();
        let proc: ReturnType<typeof spawn> | undefined;

        const killProc = () => {
          if (proc) {
            proc.kill();
            proc = undefined;
          }
        };

        token.onCancellationRequested(() => {
          killProc();
          writeEmitter.fire(`\x1b[33m⚠ Sync cancelled by user.\x1b[0m\r\n`);
          setSyncing(false);
          finishedEmitter.fire();
          resolveProgress();
        });

        const pty: vscode.Pseudoterminal = {
          onDidWrite: writeEmitter.event,
          onDidClose: closeEmitter.event,
          open() {
            // Show what command is being run
            const flagList = args.slice(2).join(' ');
            writeEmitter.fire(
              `\x1b[1m> ${progressTitle}\x1b[0m\r\n`
            );
            if (flagList) {
              writeEmitter.fire(`\x1b[90m  Flags: ${flagList}\x1b[0m\r\n`);
            }
            writeEmitter.fire('\r\n');

            proc = spawn(pythonPath, args, {
              cwd: workspaceRoot,
              env: { ...process.env, PYTHONIOENCODING: "utf-8" },
            });

            proc.stdout?.on('data', (data: Buffer) => {
              const lines = data.toString().split('\n');
              for (const line of lines) {
                if (line.length > 0) {
                  writeEmitter.fire(colorizeLine(line) + '\r\n');

                  const clean = line
                    .replace(/\x1b\[[0-9;]*m/g, '')
                    .replace(/\[\/?\w[\w\s]*\]/g, '');
                  if (/\bINFO\b/.test(clean)) {
                    const msg = clean.replace(/^.*?\bINFO\s+/, '').trim();
                    if (msg) {
                      progress.report({ message: msg });
                    }
                  }
                }
              }
            });

            proc.stderr?.on('data', (data: Buffer) => {
              const text = data.toString().replace(/\n/g, '\r\n');
              writeEmitter.fire(`\x1b[31m${text}\x1b[0m`);
            });

            proc.on('close', (code, signal) => {
              if (token.isCancellationRequested) {
                return; // already handled above
              }
              writeEmitter.fire('\r\n');
              if (signal) {
                writeEmitter.fire(`\x1b[33m⚠ Sync cancelled.\x1b[0m\r\n`);
              } else if (code === 0) {
                writeEmitter.fire(
                  `\x1b[32m✔ ${progressTitle} — done.\x1b[0m\r\n`
                );
                vscode.window.showInformationMessage(
                  `${progressTitle} — completed successfully.`
                );
              } else {
                writeEmitter.fire(
                  `\x1b[31m✖ Failed (exit code ${code}).\x1b[0m\r\n`
                );
                vscode.window.showErrorMessage(
                  `Sync failed (exit code ${code}). See terminal for details.`
                );
              }
              setSyncing(false);
              finishedEmitter.fire();
              resolveProgress();
            });

            proc.on('error', (err) => {
              writeEmitter.fire(
                `\x1b[31mError: ${err.message}\x1b[0m\r\n`
              );
              setSyncing(false);
              finishedEmitter.fire();
              resolveProgress();
              closeEmitter.fire(1);
            });
          },
          close() {
            killProc();
          },
        };

        const terminal = vscode.window.createTerminal({
          name: TERMINAL_NAME,
          pty,
        });
        terminal.show();
      });
    }
  );
}

// ── Syncing a list of files, in order ───────────────────────────────

/**
 * Sync `files` (course-relative) one after the other, in one terminal. Stops at
 * the first that fails, as a later file may link to it. Resolves to why it
 * stopped, or undefined when all went well. The sync options on the status bar
 * are for the user's own syncs, and are not used here.
 */
export async function syncFiles(
  extensionPath: string,
  courseRoot: string,
  files: string[],
  title: string
): Promise<string | undefined> {
  if (!files.length) return undefined;
  if (!(await ensureToken(courseRoot, true))) return 'Nothing was synced: there is no Canvas token.';
  const python = resolvePython();
  if (!python) {
    return 'Nothing was synced: the Python environment of CanvasQuartoSync was not found. Run its installer, or set cqs.pythonVenvPath.';
  }
  const script = path.join(resolveCqsRoot(extensionPath), 'sync_to_canvas.py');
  vscode.window.terminals.filter(t => t.name === TERMINAL_NAME).forEach(t => t.dispose());

  const write = new vscode.EventEmitter<string>();
  let running: ReturnType<typeof spawn> | undefined;
  let stopped = false;

  const syncOne = (file: string) => new Promise<boolean>((resolve) => {
    if (stopped) { resolve(false); return; }
    write.fire(`\x1b[1m> ${file}\x1b[0m\r\n`);
    const proc = spawn(python, [script, courseRoot, '--only', file], {
      cwd: courseRoot,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    });
    running = proc;
    const show = (chunk: string) => write.fire(chunk.replace(/\r?\n/g, '\r\n'));
    proc.stdout.setEncoding('utf8').on('data', show);
    proc.stderr.setEncoding('utf8').on('data', show);
    proc.on('error', (err) => { show(`${err.message}\n`); resolve(false); });
    proc.on('close', (code) => resolve(code === 0));
  });

  setSyncing(true);
  const why = await new Promise<string | undefined>((resolve) => {
    const terminal = vscode.window.createTerminal({
      name: TERMINAL_NAME,
      pty: {
        onDidWrite: write.event,
        async open() {
          write.fire(`\x1b[1m${title}\x1b[0m\r\n\r\n`);
          for (const file of files) {
            if (!(await syncOne(file))) {
              write.fire(`\r\n\x1b[31m✖ ${file} was not synced.\x1b[0m\r\n`);
              resolve(`${file} was not synced. The ${TERMINAL_NAME} terminal says why.`);
              return;
            }
          }
          write.fire('\r\n\x1b[32m✔ Done.\x1b[0m\r\n');
          resolve(undefined);
        },
        // Closing the terminal stops the sync.
        close() {
          stopped = true;
          running?.kill();
          resolve('The sync was stopped: its terminal was closed.');
        },
      },
    });
    terminal.show(true);
  });
  setSyncing(false);
  finishedEmitter.fire();
  return why;
}
