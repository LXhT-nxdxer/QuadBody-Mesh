import { analyzeGoal, names, type CapabilitiesSnapshot, type Draft, type Id, type Library, type Member, type Preferences,
         type Route, type Snapshot, type Task } from './contract';

export interface LocationState {library:Library;route:Route;id?:string;draft?:Draft;notice?:string}
export interface Channel {
 compact:boolean;
 start:(direct:(place:LocationState)=>void)=>Promise<LocationState>;
 state:(library:Library)=>Promise<Snapshot>;
 capabilities?:(library:Library)=>Promise<CapabilitiesSnapshot>;
 watch:(library:Library,change:()=>void)=>()=>void;
 command?:(library:Library,action:string,payload:object,expected?:number)=>Promise<{id:string;version:number}>;
 settings?:(library:Library,prefs:Preferences,expected:number)=>Promise<unknown>;
 quota?:(library:Library)=>Promise<unknown>;
 folder?:(library:Library)=>Promise<string>;
 stage?:(library:Library,draft:Draft)=>Promise<void>;
 open:(library:Library,id?:string,tree?:boolean)=>Promise<void>;
}
export const fromLink=(query:URLSearchParams, defaultLibrary:Library):LocationState=>{
 const lib=query.get('lib');
 const id=query.get('task')||undefined;
 const route=query.get('page');
 const page=route==='compose'||route==='usage'||route==='preferences'||route==='help'?route:'home';
 return {library:lib==='demo'||lib==='live'?lib:defaultLibrary,route:id?'detail':page,id};
};
export const routePath=(place:LocationState)=>{
 const q=new URLSearchParams({lib:place.library});
 if(place.route==='detail'&&place.id) q.set('task',place.id);
 else if(place.route!=='home')q.set('page',place.route);
 return '/?'+q;
};
export const treePath=(library:Library,id?:string)=>{
 const q=new URLSearchParams({lib:library});
 if(id)q.set('task',id);
 return '/tree?'+q;
};

// 推荐仅在当前设备做关键词匹配；不向模型或插件另行发送目标。
export function recommendation(data:Snapshot,goal:string):{members:Member[];controller:Id;reason:string}{
 const active=data.agents.filter(a=>a.available&&a.enabled);
 if(!active.length)throw Error('请先启用至少一位可用成员。');
 const {explicit,excluded,controller}=analyzeGoal(goal);
 const available=(id:Id)=>!excluded.has(id)&&active.some(a=>a.id===id);
 const absent=explicit.filter(id=>!available(id));
 if(absent.length)throw Error('指定的 '+absent.map(id=>names[id]).join('、')+' 不可用或已禁用，未替换成员。请先检查设置。');
 const design=/审美|视觉|界面|ui\b|布局|配色|风格|样式/i.test(goal);
 const audit=/核对|整理|审查|评审|检查|总结|资料|校对/.test(goal);
 const order:Id[]=design?['gemini','claude','codex','dsh']:audit?['dsh','codex','gemini','claude']:['codex','gemini','dsh','claude'];
 const chosen=explicit.length?explicit:order.filter(available).slice(0,2);
 if(!chosen.length)throw Error('没有符合要求的可用成员，原选择保持不变。');
 const members=chosen.map(id=>{
  const a=active.find(a=>a.id===id)!;
  return {id,role:a.role,model:a.model,effort:a.effort};
 });
 return {members,controller:controller&&chosen.includes(controller)?controller:chosen[0],
  reason:explicit.length?'仅推荐目标中点名的可用成员，请核对主控和分工。':'按目标关键词和本机可用成员推荐，未调用模型。'};
}

export const standardDraft=(d:Draft):Draft=>({
 ...d,criteria:d.criteria.trim()||'按任务目标逐项核对，给出可检查的结果，说明未完成事项。'
});

export const messageOf=(e:unknown)=>e instanceof Error?e.message:'操作失败，请核对最新状态。';
