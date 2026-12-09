import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { installDir } from '../python/venvResolver';

/**
 * Tells the teacher when a new release is out, and updates on request.
 *
 * The check asks GitHub for the latest release (a public repo: no login, and
 * once a day is far inside the 60 calls an hour GitHub allows). The update
 * itself is the same script a teacher would run by hand: update.ps1 on
 * Windows, install.sh elsewhere (it pulls when the install already exists).
 * Both update the Python side and install the release's .vsix, so one run
 * covers the whole tool. It runs in a terminal, so the teacher sees it work.
 */

const REPO = 'JonssonLogic/CanvasQuartoSync';
const LAST_CHECK_KEY = 'cqs.update.lastCheck';
const AVAILABLE_KEY = 'cqs.update.available';
const DAY_MS = 24 * 60 * 60 * 1000;

export interface AvailableUpdate {
  version: string;
  url: string;
}

const changed = new vscode.EventEmitter<void>();
/** Fires when an update is found, so an open Course Board can show its button. */
export const onDidChangeUpdate = changed.event;

function currentVersion(context: vscode.ExtensionContext): string {
  return String(context.extension.packageJSON?.version ?? '0.0.0');
}

/** 1, 0 or -1, comparing the numbers only ("v0.18.0" and "0.18.0" agree). */
function compareVersions(a: string, b: string): number {
  const nums = (v: string) => v.replace(/^v/, '').split(/[-+]/)[0].split('.').map(n => parseInt(n, 10) || 0);
  const x = nums(a), y = nums(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] || 0) - (y[i] || 0);
    if (d) return d > 0 ? 1 : -1;
  }
  return 0;
}

/**
 * A build from dev-deploy.ps1 carries a BUILD stamp in the install folder
 * (install.ps1 and update.ps1 delete it). Its version number is the last
 * release's, but its code is newer: offering that release as an update would
 * replace the developer's own work.
 */
function isDevBuild(): boolean {
  return !!process.env.CANVAS_QUARTO_SYNC_DIR || fs.existsSync(path.join(installDir(), 'BUILD'));
}

/** The update waiting to be installed, if any. */
export function availableUpdate(context: vscode.ExtensionContext): AvailableUpdate | undefined {
  const u = context.globalState.get<AvailableUpdate>(AVAILABLE_KEY);
  return u && compareVersions(u.version, currentVersion(context)) > 0 ? u : undefined;
}

async function fetchLatest(): Promise<AvailableUpdate> {
  const res = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
    headers: { Accept: 'application/vnd.github+json', 'User-Agent': 'CanvasQuartoSync-VSCode' },
    signal: AbortSignal.timeout(10000),
  });
  if (!res.ok) throw new Error(`GitHub answered ${res.status}`);
  const body = await res.json() as { tag_name?: string; html_url?: string };
  if (!body.tag_name) throw new Error('GitHub sent no release');
  return {
    version: body.tag_name.replace(/^v/, ''),
    url: body.html_url || `https://github.com/${REPO}/releases/latest`,
  };
}

/**
 * Checks for a new release. On activation (manual false) it runs at most once
 * a day, never for a dev build, and stays silent unless there is news. From
 * the command it always runs and always answers.
 */
export async function checkForUpdate(context: vscode.ExtensionContext, manual: boolean): Promise<void> {
  if (!manual) {
    if (isDevBuild()) return;
    const last = context.globalState.get<number>(LAST_CHECK_KEY, 0);
    if (Date.now() - last < DAY_MS) {
      // Checked today: a release found then is still worth a reminder.
      const waiting = availableUpdate(context);
      if (waiting) void offerUpdate(context, waiting);
      return;
    }
  }

  let latest: AvailableUpdate;
  try {
    latest = await fetchLatest();
  } catch (e) {
    if (manual) {
      vscode.window.showErrorMessage(`Could not check for updates: ${e instanceof Error ? e.message : String(e)}`);
    }
    return;
  }
  await context.globalState.update(LAST_CHECK_KEY, Date.now());
  const current = currentVersion(context);

  if (compareVersions(latest.version, current) > 0) {
    await context.globalState.update(AVAILABLE_KEY, latest);
    changed.fire();
    void offerUpdate(context, latest);
  } else {
    await context.globalState.update(AVAILABLE_KEY, undefined);
    changed.fire();
    if (manual) {
      const dev = isDevBuild() ? ' This is a development build.' : '';
      vscode.window.showInformationMessage(`CanvasQuartoSync ${current} is the latest version.${dev}`);
    }
  }
}

async function offerUpdate(context: vscode.ExtensionContext, u: AvailableUpdate): Promise<void> {
  const pick = await vscode.window.showInformationMessage(
    `CanvasQuartoSync ${u.version} is available (you have ${currentVersion(context)}).`,
    'Update', "What's new", 'Later');
  if (pick === 'Update') {
    runUpdate();
  } else if (pick === "What's new") {
    void vscode.env.openExternal(vscode.Uri.parse(u.url));
  }
}

/**
 * Runs the update script in a terminal. The script from the install folder
 * when it is there; the published one-liner otherwise, as on the README.
 */
export function runUpdate(): void {
  const dir = installDir();
  let terminal: vscode.Terminal;
  if (process.platform === 'win32') {
    const script = path.join(dir, 'update.ps1');
    const args = fs.existsSync(script)
      ? ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script]
      : ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
        `irm https://raw.githubusercontent.com/${REPO}/main/update.ps1 | iex`];
    terminal = vscode.window.createTerminal({ name: 'CanvasQuartoSync update', shellPath: 'powershell.exe', shellArgs: args });
  } else {
    const script = path.join(dir, 'install.sh');
    const args = fs.existsSync(script)
      ? [script]
      : ['-c', `curl -fsSL https://raw.githubusercontent.com/${REPO}/main/install.sh | bash`];
    terminal = vscode.window.createTerminal({ name: 'CanvasQuartoSync update', shellPath: 'bash', shellArgs: args });
  }
  terminal.show();
  // The new extension only runs after a reload, and the terminal cannot tell
  // us reliably when the script is done: the teacher can, from its output.
  void vscode.window.showInformationMessage(
    'Updating CanvasQuartoSync in the terminal. When it says "Restart VS Code", reload the window.',
    'Reload Window',
  ).then((pick) => {
    if (pick === 'Reload Window') void vscode.commands.executeCommand('workbench.action.reloadWindow');
  });
}
