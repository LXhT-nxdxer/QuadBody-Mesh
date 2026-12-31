// 占用同一个本机服务，无需用户安装 Node；仅修改源码时才要重建。
import {build} from 'esbuild';
import {readFileSync,writeFileSync,mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {resolve} from 'node:path';
process.chdir(fileURLToPath(new URL('.',import.meta.url)));
const read=path=>readFileSync(path,'utf8');
const replaceOnce=(text,before,after)=>{
 if(text.split(before).length!==2)throw Error('原任务树结构发生变化，需核对：'+before);
 return text.replace(before,()=>after);
};
function notices(deps){
 return deps.map(name=>{
  const path='node_modules/'+name+'/';
  return name+' '+JSON.parse(read(path+'package.json')).version+'\n'+read(path+'LICENSE');
 }).join('\n').replaceAll('--','- -');
}
const treePlugin={
 name:'embed-original-map',
 setup(ctx){
  ctx.onLoad({filter:/task_console[\\/]app\.tsx$/},args=>{
   let s=read(args.path);
   // 复用原始任务树组件与轮询协议，不改写原入口，不重复顶栏、侧栏和页签。
   s=replaceOnce(s,"useState<Tab>(mobile ? 'git' : 'tree')",
    "useState<Tab>(qbParams.get('view')==='events'?'log':qbParams.get('view')==='git'?'git':'tree')");
   s=replaceOnce(s,"localStorage.getItem('qb-theme') === 'dark'","qbParams.get('theme') === 'dark'");
   s=replaceOnce(s,"localStorage.getItem('qb-reduce-flow') === 'yes'","qbParams.get('still') === '1'");
   s=replaceOnce(s,"localStorage.setItem('qb-theme', dark ? 'dark' : 'light');","void 0;");
   s=replaceOnce(s,"localStorage.setItem('qb-reduce-flow', next ? 'yes' : 'no');","void 0;");
   s=replaceOnce(s,"const offline = location.protocol === 'file:' || !token || token.startsWith('__');","const offline=false;");
   s=replaceOnce(s,'const events: Record<string, string> = {',
    "const events: Record<string, string> = {STUDIO_APPROVED:'已确认协作方案',STUDIO_SCOPE_REDUCED:'移交后收回原主控编辑权',");
   return {loader:'tsx',contents:"const qbParams=new URLSearchParams(location.search);\n"+s};
  });
 }
};
const startStyle='html,body,#root{margin:0;width:100%;height:100%;min-width:0}html[data-motion=reduce] *,html[data-motion=reduce] *::before,html[data-motion=reduce] *::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}.qbst-start{font:14px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;max-width:560px;margin:auto;padding:8vh 24px}.qbst-start strong{font-size:20px}.qbst-start button{border-radius:6px;min-height:36px;margin:4px;padding:0 12px;cursor:pointer}';
const embedStyle='.app>header,.app>.shell>aside,.app .overview,.app main>.alert:not([role=alert]),.app .toolbar>nav,.app .toolbar>.vline{display:none!important}.app .shell main{padding:0;gap:0}.app .panel{border:none;box-shadow:none;border-radius:0}.app .toolbar{min-height:38px;padding:5px 9px;overflow-x:auto}.app .toolbar>*{flex-shrink:0}';
async function bundle(entry,file,kind){
 const tree=kind==='tree', panel=kind==='panel';
 const result=await build({entryPoints:[entry],outfile:'out/entry.js',bundle:true,write:false,
  target:'es2022',jsx:'automatic',charset:'utf8',minify:true,legalComments:'inline',
  define:{'process.env.NODE_ENV':'"production"'},nodePaths:[resolve('node_modules')],
  // 侧栏 SDK 会在调试输出中记录完整的消息参数，生产构建不保留这些日志。
  pure:panel?['console.debug']:[],plugins:tree?[treePlugin]:[]});
 const data=ext=>result.outputFiles.find(o=>o.path.endsWith(ext)).text.trim();
 const deps=['react','react-dom','scheduler'];
 if(!tree)deps.push('lucide-react');
 if(panel)deps.push('@modelcontextprotocol/ext-apps');
 const html=[
  '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
  '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer">',
  tree?'<meta name="qb-token" content="__QB_VIEW_TOKEN__">':'',
  '<title>'+(tree?'任务进度树':'操控台')+' · QuadBody Mesh</title>',
  '<style>'+data('.css').replace(/<\/style/gi,'<\\/style')+(tree?embedStyle:startStyle)+'</style></head>',
  '<body><div id="root"></div><noscript>请允许本机页面使用 JavaScript。</noscript>',
  tree?'<script type="application/json" id="examples">{"missions":[]}</script>':'',
  '<script>'+data('.js').replace(/<\/script/gi,'<\\/script')+'</script>',
  '<!--\n'+notices(deps)+'\n--></body></html>\n',
 ].join('\n');
 if(tree&&html.split('__QB_VIEW_TOKEN__').length!==2)throw Error('只读访问标记异常。');
 writeFileSync(file,html);
 console.log('Built '+file+' '+Buffer.byteLength(html)+' bytes');
}
await bundle('../../task_console/app.tsx','../tree.html','tree');
if(!process.argv.includes('--tree')){
 await bundle('web.ts','../index.html','web');
 mkdirSync('../plugin',{recursive:true});
 await bundle('panel.ts','../plugin/panel.html','panel');
}
