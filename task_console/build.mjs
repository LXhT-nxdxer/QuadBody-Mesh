// 将前端、样例和第三方许可证都嵌入同一个页面；用户只需 Python，无需 npm 服务。
import { build } from 'esbuild';
import { readFileSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
process.chdir(fileURLToPath(new URL('.', import.meta.url)));
const read = (file) => readFileSync(file, 'utf8');
const examples = JSON.stringify(
  JSON.parse(
    execFileSync(process.env.PYTHON || 'python', ['-X', 'utf8', '-B', 'mesh.py', 'tree', '--demo'], {
      cwd: '..',
      encoding: 'utf8',
    }),
  ),
).replaceAll('<', '\\u003c');
const deps = ['react', 'react-dom', 'scheduler'];
const notice = deps
  .map(
    (x) =>
      x +
      ' ' +
      JSON.parse(read('node_modules/' + x + '/package.json')).version +
      '\n' +
      read('node_modules/' + x + '/LICENSE'),
  )
  .join('\n')
  .replaceAll('--', '- -');
const result = await build({
  entryPoints: ['app.tsx'],
  outfile: 'out/bundle.js',
  bundle: true,
  write: false,
  target: 'es2022',
  jsx: 'automatic',
  charset: 'utf8',
  minify: true,
  legalComments: 'none',
  define: { 'process.env.NODE_ENV': '"production"' },
});
const data = (ext) => result.outputFiles.find((x) => x.path.endsWith(ext)).text.trim();
const page = [
  '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
  '<meta name="viewport" content="width=device-width, initial-scale=1">',
  '<meta name="referrer" content="no-referrer"><meta name="qb-token" content="__QB_VIEW_TOKEN__">',
  '<title>任务进度树 · QuadBody Mesh</title>',
  '<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 32 32%22%3E%3Crect width=%2232%22 height=%2232%22 rx=%228%22 fill=%22%23273358%22/%3E%3Cpath d=%22M10 6v20M10 17Q22 17 22 6M10 16Q22 16 22 26%22 stroke=%22%23a7e7ed%22 stroke-width=%223%22 fill=%22none%22/%3E%3C/svg%3E">',
  '<style>' + data('.css') + '</style></head>',
  '<body><div id="root"></div><noscript>请启用 JavaScript 以查看交互式任务进度树。</noscript>',
  '<script type="application/json" id="examples">' + examples + '</script>',
  '<script>' + data('.js').replace(/<\/script/gi, '<\\/script') + '</script>',
  '<!--\n' + notice + '\n--></body></html>\n',
].join('\n');
if (page.split('__QB_VIEW_TOKEN__').length !== 2) throw Error('访问标记异常');
writeFileSync('index.html', page);
console.log('Built task_console/index.html (' + Buffer.byteLength(page) + ' bytes)');
