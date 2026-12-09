import * as esbuild from 'esbuild';
import * as fs from 'node:fs';

// The Course Board draws its icons with VS Code's own icon font (codicons).
// The package lives in node_modules, which the .vsix leaves out, so copy the
// stylesheet and the font next to the bundle.
fs.mkdirSync('dist/codicons', { recursive: true });
for (const f of ['codicon.css', 'codicon.ttf']) {
  fs.copyFileSync('node_modules/@vscode/codicons/dist/' + f, 'dist/codicons/' + f);
}

const production = process.argv.includes('--production');
const watch = process.argv.includes('--watch');

const ctx = await esbuild.context({
  entryPoints: ['src/extension.ts'],
  bundle: true,
  format: 'cjs',
  platform: 'node',
  target: 'es2020',
  outfile: 'dist/extension.js',
  external: ['vscode'],
  sourcemap: !production,
  minify: production,
  logLevel: 'info',
});

if (watch) {
  await ctx.watch();
  console.log('Watching for changes...');
} else {
  await ctx.rebuild();
  await ctx.dispose();
}
