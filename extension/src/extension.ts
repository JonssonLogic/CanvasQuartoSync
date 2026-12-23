import * as vscode from 'vscode';
import { showSyncMenu, syncFile } from './commands/syncToCanvas';
import { openPreview } from './commands/openPreview';
import { initCourse } from './commands/initCourse';
import { importFromCanvas } from './commands/importFromCanvas';
import { diffWithCanvas } from './commands/diffWithCanvas';
import { purgeCourse } from './commands/purgeCourse';
import { createGithubRepo, inviteToGithub } from './commands/githubRepo';
import { publishCalendar, publishCalendarToCanvas } from './commands/publishCalendar';
import { createStatusBar, updateVisibility, dispose as disposeStatusBar } from './providers/statusBar';
import { createToggleButtons, registerToggleCommands } from './providers/syncOptions';
import { registerSidebarViews } from './providers/sidebarTreeView';
import { openNewProjectPanel } from './providers/newProjectPanel';
import { openCourseBoard } from './providers/courseBoardPanel';
import { openCalendar } from './providers/calendarPanel';
import { openExams } from './providers/examsPanel';
import { openOutlookHelp } from './providers/outlookHelpPanel';
import { openGradeRollupPanel } from './providers/gradeRollupPanel';
import { showWelcomeIfNeeded } from './providers/welcomePanel';
import { registerTerminalPath } from './providers/terminalPath';
import { checkForUpdate, runUpdate } from './commands/updateCheck';
import * as fs from 'fs';
import * as path from 'path';
import { ensureToken, needsToken, setCanvasToken, SetTokenOptions } from './config/canvasToken';
import { getCourseRoot, getWorkspaceRoot } from './config/configLoader';

export function activate(context: vscode.ExtensionContext) {
  const version = context.extension.packageJSON?.version ?? 'unknown';
  console.log(`CanvasQuartoSync v${version} activated`);

  // cqs in the integrated terminals, without restarting VS Code
  registerTerminalPath(context);

  // Sidebar tree views (Project / Sync / Tools / Documentation)
  registerSidebarViews(context);

  // Status bar — main sync button + toggle buttons for flags
  const statusBar = createStatusBar();
  context.subscriptions.push(statusBar);
  const toggleButtons = createToggleButtons();
  for (const btn of toggleButtons) {
    context.subscriptions.push(btn);
  }
  context.subscriptions.push(...registerToggleCommands());

  // Commands
  context.subscriptions.push(
    vscode.commands.registerCommand('cqs.setCanvasToken', (opts?: SetTokenOptions) =>
      setCanvasToken(opts ?? { root: getCourseRoot() })
    ),
    vscode.commands.registerCommand('cqs.newProject', () =>
      openNewProjectPanel(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.syncToCanvas', () =>
      showSyncMenu(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.syncFile', (uri?: vscode.Uri) =>
      syncFile(context.extensionPath, uri)
    ),
    vscode.commands.registerCommand('cqs.openPreview', () =>
      openPreview(context)
    ),
    vscode.commands.registerCommand('cqs.initCourse', () =>
      initCourse(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.importFromCanvas', () =>
      importFromCanvas(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.diffWithCanvas', () =>
      diffWithCanvas(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.purgeCourse', () =>
      purgeCourse(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.openCourseBoard', (course?: unknown) =>
      openCourseBoard(context, course)
    ),
    // The panel's old name. Kept so keybindings and scripts that call it work.
    vscode.commands.registerCommand('cqs.showModuleStructure', (course?: unknown) =>
      openCourseBoard(context, course)
    ),
    vscode.commands.registerCommand('cqs.openCalendar', (course?: unknown) =>
      openCalendar(context, course)
    ),
    vscode.commands.registerCommand('cqs.openExams', (course?: unknown) =>
      openExams(context, course)
    ),
    vscode.commands.registerCommand('cqs.publishCalendar', () =>
      publishCalendar(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.publishCalendarToCanvas', () =>
      publishCalendarToCanvas(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.openOutlookHelp', openOutlookHelp),
    vscode.commands.registerCommand('cqs.showGradeRollup', () =>
      openGradeRollupPanel(context.extensionPath)
    ),
    vscode.commands.registerCommand('cqs.createGithubRepo', () =>
      createGithubRepo(context)
    ),
    vscode.commands.registerCommand('cqs.inviteToGithub', () =>
      inviteToGithub(context)
    ),
    vscode.commands.registerCommand('cqs.checkForUpdates', () =>
      checkForUpdate(context, true)
    ),
    vscode.commands.registerCommand('cqs.update', () => runUpdate())
  );

  // A new release? Asked once a day, a little after start-up so it does not
  // compete with opening the course.
  const updateTimer = setTimeout(() => { void checkForUpdate(context, false); }, 15000);

  // A course opened on a computer with no Canvas token for this user (or a
  // config.toml whose canvas_token_path points nowhere here): ask for it now,
  // not at the first failed sync (#74).
  const wsRoot = getWorkspaceRoot();
  if (wsRoot && fs.existsSync(path.join(wsRoot, 'config.toml')) && needsToken(wsRoot)) {
    void ensureToken(wsRoot, false);
  }
  context.subscriptions.push({ dispose: () => clearTimeout(updateTimer) });

  // Welcome tab on first activation (if no config.toml)
  // Auto-open the Course Board if this is a course workspace
  const folders = vscode.workspace.workspaceFolders;
  if (folders) {
    const isCourse = async () => {
      for (const marker of ['config.toml', '_modules.yml']) {
        try {
          await vscode.workspace.fs.stat(vscode.Uri.joinPath(folders[0].uri, marker));
          return true;
        } catch { /* not this one */ }
      }
      return false;
    };
    isCourse().then((yes) => {
      if (yes) {
        // A course folder: the Course Board is the main panel. It opens even
        // when config.toml is incomplete, and says what to fix.
        openCourseBoard(context);
      } else {
        // No config.toml — show welcome for first-time setup
        showWelcomeIfNeeded(context);
      }
    });
  } else {
    showWelcomeIfNeeded(context);
  }

  // Re-check status bar visibility when workspace folders change
  context.subscriptions.push(
    vscode.workspace.onDidChangeWorkspaceFolders(() => updateVisibility())
  );
}

export function deactivate() {
  disposeStatusBar();
}
