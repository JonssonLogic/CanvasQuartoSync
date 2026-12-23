import * as path from 'path';
import { spawn } from 'child_process';
import { resolveCqsRoot, resolvePython } from './venvResolver';

// ── Running one of the tool's scripts ───────────────────────────────
//
// The scripts answer the extension with one line on stdout, `TAG:{json}`.
// Everything else they print is for people, and goes to the log. Each view
// used to have its own copy of this; new ones should call runTool.

/** What a script answers. `success` and `error` are there whatever went wrong. */
export interface ToolResult {
  success: boolean;
  error: string;
  [key: string]: unknown;
}

export interface ToolOptions {
  /** Takes the lines that are not the answer, stderr included. */
  log?: (line: string) => void;
}

/**
 * Run `script` (a file in the CQS folder) for the course in `root`, and return
 * the JSON on its `tag:` line. Never rejects: a script that cannot start, or
 * says nothing, is a result with `success: false` and the reason in `error`.
 */
export function runTool(
  extensionPath: string,
  root: string,
  script: string,
  args: string[],
  tag: string,
  options: ToolOptions = {}
): Promise<ToolResult> {
  const python = resolvePython();
  if (!python) {
    return Promise.resolve({
      success: false,
      error: 'The Python environment of CanvasQuartoSync was not found. Run its installer, or set cqs.pythonVenvPath.',
    });
  }
  const scriptPath = path.join(resolveCqsRoot(extensionPath), script);
  return new Promise((resolve) => {
    const proc = spawn(python, [scriptPath, root, ...args], {
      cwd: root,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    });
    let stdout = '';
    let stderr = '';
    // Decoded by the stream, not per chunk: a chunk may end inside an "å".
    proc.stdout.setEncoding('utf8');
    proc.stderr.setEncoding('utf8');
    proc.stdout.on('data', (text: string) => { stdout += text; });
    proc.stderr.on('data', (text: string) => { stderr += text; });
    // Nobody can answer a question here, so a script that asks one gets an end of file.
    // One that never started has closed the pipe already.
    proc.stdin.on('error', () => undefined);
    proc.stdin.end();
    proc.on('error', (err) => resolve({ success: false, error: err.message }));
    proc.on('close', (code) => {
      const answer = readAnswer(stdout, tag);
      for (const line of [...answer.rest, ...stderr.split(/\r?\n/)]) {
        if (line.trim()) options.log?.(line);
      }
      resolve(answer.result ?? {
        success: false,
        error: lastLine(stderr) || lastLine(answer.rest.join('\n')) || `${script} ended with exit code ${code} and no answer.`,
      });
    });
  });
}

/** The answer on the `tag:` line, and the other lines. */
export function readAnswer(stdout: string, tag: string): { result?: ToolResult; rest: string[] } {
  const rest: string[] = [];
  let result: ToolResult | undefined;
  for (const line of stdout.split(/\r?\n/)) {
    if (!line.startsWith(tag + ':')) {
      rest.push(line);
      continue;
    }
    try {
      const doc = JSON.parse(line.slice(tag.length + 1));
      result = { ...doc, success: doc.success === true, error: String(doc.error ?? '') };
    } catch {
      rest.push(line);
    }
  }
  return { result, rest };
}

function lastLine(text: string): string {
  return text.split(/\r?\n/).map(l => l.trim()).filter(Boolean).pop() ?? '';
}
