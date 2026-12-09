import * as vscode from 'vscode';

// ── Documentation: Calendar in Outlook ────────────────────────────────

let panel: vscode.WebviewPanel | undefined;

export function openOutlookHelp(): void {
  if (panel) {
    panel.reveal();
    return;
  }
  panel = vscode.window.createWebviewPanel(
    'cqs.outlookHelp', 'Calendar in Outlook', vscode.ViewColumn.One,
    { enableCommandUris: ['cqs.publishCalendar'] });
  panel.onDidDispose(() => { panel = undefined; });
  panel.webview.html = HTML;
}

const HTML = /* html */ `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
  <title>Calendar in Outlook</title>
  <style>
    body { font-family: var(--vscode-font-family); font-size: 14px; line-height: 1.6;
           max-width: 680px; margin: 0 auto; padding: 24px 32px 48px; }
    h1 { font-weight: 600; }
    h2 { font-size: 17px; margin-top: 32px; }
    li { margin: 4px 0; }
    .sv { color: var(--vscode-descriptionForeground); }
    .btn { display: inline-block; padding: 6px 14px; border-radius: 3px; text-decoration: none;
           background: var(--vscode-button-background); color: var(--vscode-button-foreground); }
    .btn:hover { background: var(--vscode-button-hoverBackground); color: var(--vscode-button-foreground); }
  </style>
</head>
<body>
  <h1>Calendar in Outlook</h1>
  <p>Outlook can subscribe to the course schedule in <code>schedule.yaml</code>. You subscribe once.
     After that, publish again when the schedule has changed, and Outlook fetches the changes.</p>
  <p><a class="btn" href="command:cqs.publishCalendar">Publish Calendar to Outlook</a></p>
  <p>The button publishes the calendar and opens the subscription in Outlook.
     If Outlook does not open, subscribe by hand as below.</p>

  <h2>1. Get the link</h2>
  <p>Click the button above again and choose <b>Copy link</b> in the notification.
     Or run <code>cqs ics --publish</code> in a terminal, which prints the link.</p>

  <h2>2. Subscribe</h2>
  <p><b>New Outlook and Outlook on the web</b></p>
  <ol>
    <li>Open the calendar and choose <b>Add calendar</b> <span class="sv">(Lägg till kalender)</span>.</li>
    <li>Choose <b>Subscribe from web</b> <span class="sv">(Prenumerera från webben)</span>.</li>
    <li>Paste the link, name the calendar and choose <b>Import</b> <span class="sv">(Importera)</span>.</li>
  </ol>
  <p><b>Classic Outlook for Windows</b></p>
  <ol>
    <li>Choose <b>File &gt; Account Settings &gt; Account Settings</b>
        <span class="sv">(Arkiv &gt; Kontoinställningar)</span>.</li>
    <li>Open the <b>Internet Calendars</b> tab <span class="sv">(Internetkalendrar)</span>
        and choose <b>New</b> <span class="sv">(Nytt)</span>.</li>
    <li>Paste the link, choose <b>Add</b> <span class="sv">(Lägg till)</span> and name the calendar.</li>
  </ol>

  <h2>Good to know</h2>
  <ul>
    <li>Outlook decides when to fetch changes. On the web it can take more than 24 hours.</li>
    <li>Only the person who published the calendar first can update it.</li>
    <li>Anyone who has the link can read the schedule.</li>
    <li>Publishing does not change the calendar in Canvas.</li>
  </ul>
</body>
</html>`;
