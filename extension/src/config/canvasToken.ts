import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import * as TOML from '@iarna/toml';
import { centralDir } from '../python/venvResolver';

// ── The Canvas API token (#74) ──────────────────────────────────────
//
// One token per user, in the CQS central folder beside the venv:
//   Linux    ~/.local/share/canvasquartosync/canvas_token
//   macOS    ~/Library/Application Support/CanvasQuartoSync/canvas_token
//   Windows  %LOCALAPPDATA%\CanvasQuartoSync\canvas_token
// Never in a course folder. The Python side (handlers/token_store.py) reads
// the same file, so a token saved here works for the next sync at once,
// without restarting anything.

export const TOKEN_FILENAME = 'canvas_token';

export function centralTokenPath(): string {
  return path.join(centralDir(), TOKEN_FILENAME);
}

/** The token in the central file, or undefined. */
export function readCentralToken(): string | undefined {
  try {
    const t = fs.readFileSync(centralTokenPath(), 'utf-8').trim();
    return t || undefined;
  } catch {
    return undefined;
  }
}

/** Save the token, readable by its owner only. Returns the path. */
export function writeCentralToken(token: string): string {
  const file = centralTokenPath();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, token.trim() + '\n', { encoding: 'utf-8', mode: 0o600 });
  if (process.platform !== 'win32') {
    fs.chmodSync(file, 0o600); // an older file keeps its mode through writeFileSync
  }
  return file;
}

/** Is there a token at all: env var or central file. */
export function hasToken(): boolean {
  return !!(process.env.CANVAS_API_TOKEN || readCentralToken());
}

/** canvas_api_url without a trailing / or /api/v1. */
export function apiBase(url: string): string {
  let u = url.trim().replace(/\/+$/, '');
  if (u.endsWith('/api/v1')) u = u.slice(0, -'/api/v1'.length);
  return u;
}

/** GET /api/v1/users/self. Resolves to the user's name, rejects with a readable message. */
export async function canvasUserName(url: string, token: string): Promise<string> {
  const endpoint = `${apiBase(url)}/api/v1/users/self`;
  let res: Response;
  try {
    res = await fetch(endpoint, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(15000),
    });
  } catch (e) {
    throw new Error(`Could not reach Canvas at ${apiBase(url)}: ${e instanceof Error ? e.message : String(e)}`);
  }
  if (res.status === 401) {
    throw new Error('Canvas rejected the token. Create a new one in Canvas: Account > Settings > New access token.');
  }
  if (!res.ok) {
    throw new Error(`Canvas answered ${res.status} for ${endpoint}`);
  }
  const user = await res.json() as { name?: string; id?: number };
  return user.name || String(user.id ?? 'unknown user');
}

/** canvas_api_url from a course's config.toml, if any. */
function courseUrl(root: string | undefined): string | undefined {
  if (!root) return undefined;
  try {
    const cfg = TOML.parse(fs.readFileSync(path.join(root, 'config.toml'), 'utf-8')) as Record<string, unknown>;
    const u = cfg.canvas_api_url;
    return typeof u === 'string' && u.trim() ? u : undefined;
  } catch {
    return undefined;
  }
}

export interface SetTokenOptions {
  /** The course whose canvas_api_url to test against. */
  root?: string;
  /** A Canvas address to test against, ahead of the course's. */
  url?: string;
}

/**
 * The "Canvas Quarto Sync: Set Canvas Token" command: a password box, a test call to
 * Canvas, then the save. Returns true when a token was saved.
 */
export async function setCanvasToken(opts: SetTokenOptions = {}): Promise<boolean> {
  let url = opts.url?.trim() || process.env.CANVAS_API_URL || courseUrl(opts.root);
  if (!url || url.includes('your-institution')) {
    url = await vscode.window.showInputBox({
      title: 'Set Canvas Token',
      prompt: 'Your Canvas address, to check the token against',
      placeHolder: 'https://yourschool.instructure.com',
      ignoreFocusOut: true,
      validateInput: v => /^https?:\/\/\S+$/.test(v.trim()) ? undefined : 'An address starting with https://',
    });
    if (!url) return false;
  }

  while (true) {
    const token = await vscode.window.showInputBox({
      title: 'Set Canvas Token',
      prompt: `Paste your Canvas API token (Canvas: Account > Settings > New access token). `
        + `It is saved for your user in ${centralTokenPath()}, never in the course folder.`,
      password: true,
      ignoreFocusOut: true,
      validateInput: v => v.trim() ? undefined : 'Paste the token',
    });
    if (!token) return false;

    let name: string;
    try {
      name = await vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title: 'Checking the token with Canvas…' },
        () => canvasUserName(url!, token.trim()));
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      const again = await vscode.window.showErrorMessage(`${msg} Nothing saved.`, 'Try again');
      if (again === 'Try again') continue;
      return false;
    }

    writeCentralToken(token);
    const env = process.env.CANVAS_API_TOKEN;
    if (env && env.trim() !== token.trim()) {
      vscode.window.showWarningMessage(
        `Signed in to Canvas as ${name}. Note: CANVAS_API_TOKEN is set in this VS Code environment `
        + 'with another token, and it overrides the saved one until it is removed.');
    } else {
      vscode.window.showInformationMessage(`Signed in to Canvas as ${name}.`);
    }
    return true;
  }
}

// ── Asking for the token when there is none ─────────────────────────

/** canvas_token_path in a course's config.toml when it points nowhere on this computer. */
export function deadTokenPath(root: string | undefined): string | undefined {
  if (!root) return undefined;
  try {
    const cfg = TOML.parse(fs.readFileSync(path.join(root, 'config.toml'), 'utf-8')) as Record<string, unknown>;
    const rel = cfg.canvas_token_path;
    if (typeof rel !== 'string' || !rel.trim()) return undefined;
    return fs.existsSync(path.resolve(root, rel)) ? undefined : rel;
  } catch {
    return undefined;
  }
}

/** Why there is no token, in words for the person who has to fix it. */
function whyNoToken(root: string | undefined): string {
  const dead = deadTokenPath(root);
  return dead
    ? `This course's config.toml points to a Canvas token at ${dead}, which is not on this computer.`
    : 'No Canvas token is saved for your user on this computer.';
}

/** No token from any source for this course: env var, central file, or a canvas_token_path that exists. */
export function needsToken(root: string | undefined): boolean {
  return !hasToken() && !(root && oldTokenFile(root));
}

/** Answered "Later" once: ask no more on its own this session (the board keeps its button). */
let declined = false;

/**
 * Before anything that needs Canvas: when no token is found (env var, central
 * file, or a canvas_token_path that exists), ask for it at once. Resolves to
 * true when a token is there afterwards.
 *
 * `required`: the action cannot run without one (a sync), so ask even after
 * a "Later". Otherwise (opening the board) ask only once a session.
 */
export async function ensureToken(root: string | undefined, required: boolean): Promise<boolean> {
  if (!needsToken(root)) return true;
  if (declined && !required) return false;
  const pick = await vscode.window.showWarningMessage(
    `${whyNoToken(root)} Save yours once, for all your courses?`,
    { modal: required }, 'Set Canvas token', ...(required ? [] : ['Later']));
  if (pick !== 'Set Canvas token') {
    declined = true;
    return false;
  }
  return setCanvasToken({ root });
}

// ── Migration from canvas_token_path ────────────────────────────────

const MIGRATION_KEY = 'cqs.tokenMigrationOffered';

/** The file a course's deprecated canvas_token_path points at, if it exists. */
export function oldTokenFile(root: string): string | undefined {
  try {
    const cfg = TOML.parse(fs.readFileSync(path.join(root, 'config.toml'), 'utf-8')) as Record<string, unknown>;
    const rel = cfg.canvas_token_path;
    if (typeof rel !== 'string' || !rel.trim()) return undefined;
    const file = path.resolve(root, rel);
    return fs.existsSync(file) && fs.statSync(file).isFile() ? file : undefined;
  } catch {
    return undefined;
  }
}

/** Delete the canvas_token_path line from config.toml, keeping the rest as written. */
export function removeTokenPathKey(root: string): boolean {
  const cfg = path.join(root, 'config.toml');
  if (!fs.existsSync(cfg)) return false;
  const lines = fs.readFileSync(cfg, 'utf-8').split(/(?<=\n)/);
  const kept = lines.filter(l => !/^\s*canvas_token_path\s*=/.test(l));
  if (kept.length === lines.length) return false;
  fs.writeFileSync(cfg, kept.join(''), 'utf-8');
  return true;
}

/**
 * Once per course: when config.toml still names a token file that exists and
 * no central token is saved, offer to copy it there, then to remove the key.
 * Resolves to true when a token was copied.
 */
export async function offerTokenMigration(context: vscode.ExtensionContext, root: string): Promise<boolean> {
  if (readCentralToken()) return false;
  const old = oldTokenFile(root);
  if (!old) return false;
  const offered = context.globalState.get<string[]>(MIGRATION_KEY, []);
  if (offered.includes(root)) return false;
  await context.globalState.update(MIGRATION_KEY, [...offered, root]);

  const copy = await vscode.window.showInformationMessage(
    `This course's config.toml points to a Canvas token in ${old}. The token belongs to you, `
    + `not the course: copy it to ${centralTokenPath()}, where every course finds it?`,
    'Copy token', 'Not now');
  if (copy !== 'Copy token') return false;
  const token = fs.readFileSync(old, 'utf-8').trim();
  if (!token) {
    vscode.window.showWarningMessage(`${old} is empty. Use the command "Set Canvas Token" instead.`);
    return false;
  }
  writeCentralToken(token);

  const remove = await vscode.window.showInformationMessage(
    'Token copied. Remove canvas_token_path from config.toml? The course folder no longer needs it.',
    'Remove', 'Keep');
  if (remove === 'Remove' && removeTokenPathKey(root)) {
    vscode.window.showInformationMessage('Removed canvas_token_path from config.toml.');
  }
  return true;
}
