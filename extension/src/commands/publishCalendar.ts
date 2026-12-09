import * as vscode from 'vscode';
import * as path from 'path';
import { resolvePython, resolveCqsRoot } from '../python/venvResolver';
import { loadConfig, resolveCourseRoot } from '../config/configLoader';
import { githubToken, runScript } from './githubRepo';
import { runSync } from './syncToCanvas';

/** Publish what the teacher sees, not the last saved version. */
async function saveSchedule(root: string): Promise<boolean> {
  const schedule = vscode.Uri.file(path.join(root, 'schedule.yaml')).fsPath;
  const open = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === schedule);
  if (open?.isDirty && !(await open.save())) {
    vscode.window.showErrorMessage('Could not save schedule.yaml, so the calendar was not published.');
    return false;
  }
  return true;
}

/** Sync schedule.yaml, and nothing else, to the Canvas calendar. */
export async function publishCalendarToCanvas(extensionPath: string): Promise<void> {
  const root = await resolveCourseRoot();
  if (!root || !(await saveSchedule(root))) return;
  await runSync(extensionPath, path.join(root, 'schedule.yaml'));
}

// ── Publish Calendar to Outlook ───────────────────────────────────────
//
// Runs ics_export.py --publish, the same code as `cqs ics --publish`, and
// then opens the subscription in Outlook. The subscription is made once;
// after that, publishing again is enough and Outlook fetches the changes.

const DESKTOP = 'Outlook on this computer';
const WEB = 'Outlook on the web';
const COPY = 'Copy link';

async function subscribe(where: string | undefined, url: string, name: string): Promise<void> {
  if (where === DESKTOP) {
    // Outlook registers webcal: and asks "add this Internet calendar?"
    const opened = await vscode.env.openExternal(vscode.Uri.parse(url.replace(/^https:/, 'webcal:')));
    if (!opened) {
      vscode.window.showWarningMessage(
        'No calendar app opened. See "Calendar in Outlook" under Documentation for the manual steps.');
    }
  } else if (where === WEB) {
    // The address is also on the clipboard, in case Outlook does not fill it in.
    await vscode.env.clipboard.writeText(url);
    const link = 'https://outlook.office.com/calendar/0/addfromweb?url=' +
      `${encodeURIComponent(url)}&name=${encodeURIComponent(name)}`;
    // As a string: a Uri would decode an "&" in the course name.
    await vscode.env.openExternal(link as unknown as vscode.Uri);
  } else if (where === COPY) {
    await vscode.env.clipboard.writeText(url);
  }
}

export async function publishCalendar(extensionPath: string): Promise<void> {
  const root = await resolveCourseRoot();
  if (!root) return;
  const python = resolvePython();
  if (!python) {
    vscode.window.showErrorMessage('Python virtual environment not found.');
    return;
  }

  const config = loadConfig(root);
  const ics = (config?.ics ?? {}) as { name?: string; gist?: string };
  const name = ics.name || config?.course_name || config?.course_code || path.basename(root);

  // First time: say what is published, and ask where the calendar should go.
  let where: string | undefined;
  if (!ics.gist) {
    where = await vscode.window.showInformationMessage(
      `Publish the calendar for ${name}?`,
      {
        modal: true,
        detail: 'schedule.yaml is put on a secret GitHub gist that Outlook subscribes to. ' +
                'The link is not listed anywhere, but anyone who has it can read the schedule.',
      },
      DESKTOP, WEB);
    if (!where) return;
  }

  const token = await githubToken(['gist']);
  if (!token) return;

  if (!(await saveSchedule(root))) return;

  const script = path.join(resolveCqsRoot(extensionPath), 'ics_export.py');
  const result = await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: 'Publishing the calendar...' },
    () => runScript(python, [script, root, '--publish'], root, token));
  const url = result.stdout.match(/https:\/\/gist\.githubusercontent\.com\/.*\S/)?.[0];
  if (result.code !== 0 || !url) {
    vscode.window.showErrorMessage(result.stderr.trim() || 'Could not publish the calendar.');
    return;
  }

  if (where) {
    await subscribe(where, url, name);
    vscode.window.showInformationMessage(
      `The calendar for ${name} is published. Confirm the subscription in Outlook.`);
  } else {
    const again = await vscode.window.showInformationMessage(
      `The calendar for ${name} is updated. Outlook fetches the changes by itself, ` +
      'which can take a day. Not subscribed yet?',
      DESKTOP, WEB, COPY);
    await subscribe(again, url, name);
  }
}
