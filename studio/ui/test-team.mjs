// 直接执行生产推荐逻辑，不请求网络、不启动客户端。
import {build} from 'esbuild';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
process.chdir(fileURLToPath(new URL('.',import.meta.url)));
const out=await build({entryPoints:['transport.ts'],bundle:true,write:false,format:'esm',target:'es2022'});
const {recommendation}=await import('data:text/javascript;base64,'+Buffer.from(out.outputFiles[0].contents).toString('base64'));
const list=JSON.parse(readFileSync('../../config.example.json','utf8')).agents;
const agents=Object.entries(list).map(([id,a])=>({id,role:id,model:a.default_model,effort:a.default_effort,enabled:true,available:true}));
const team=(goal,options=agents)=>recommendation({agents:options},goal);
const expected=[
 ['DSH 和 Gemini 共同完成，交给 DSH 统筹，不用 Codex。','dsh,gemini','dsh'],
 ['Gemini、Claude 评审，不要调用 Codex 和 DSH。','gemini,claude','gemini'],
 ['检查项目，由 Codex 指挥，DSH 复核。','codex,dsh','codex'],
 ['只让 DSH 完成，不要再调用 Gemini。','dsh','dsh'],
 ['让 Claude 和反重力一起做，由反重力作为主控。','claude,gemini','gemini'],
 ['这个任务没有用到 Codex，只用 DSH 及 Gemini。','dsh,gemini','dsh'],
 ['不使用 Codex 和 Claude，检查说明。','dsh,gemini','dsh'],
 ['让 Claude 负责审美，Gemini 拆解，Codex 作为主控。','claude,gemini,codex','codex'],
 ['设计首页配色','gemini,claude','gemini'],
 ['请改进程序的启动速度','codex,gemini','codex'],
 ['Use DSH and Gemini without Codex.','dsh,gemini','dsh'],
];
for(const [goal,ids,main] of expected){
 const result=team(goal);
 assert.equal(result.members.map(m=>m.id).join(','),ids,goal);
 assert.equal(result.controller,main,goal);
}
let pairs=0;
for(const a of agents)for(const b of agents)if(b.id!==a.id){
 const r=team(a.id+' 负责统筹，'+b.id+' 负责执行。');
 assert.equal(r.controller,a.id);assert.deepEqual(r.members.map(x=>x.id),[a.id,b.id]);
 pairs++;
}
assert.throws(()=>team('指定 Claude',agents.filter(a=>a.id!=='claude')),/不可用/);
assert.throws(()=>team('修复问题',[]),/启用/);
assert.throws(()=>team('不调用 Claude、Codex、Gemini、DSH'),/没有符合/);
assert.deepEqual(team('单独验证',agents.filter(a=>a.id==='dsh')).members.map(m=>m.id),['dsh']);
console.log('TEAM_OK named='+expected.length+' directed_pairs='+pairs+' guards=4');
