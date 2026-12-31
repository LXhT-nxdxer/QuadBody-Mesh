// 浏览器、侧栏和受控本机服务共用此协议。所有数值时间均为毫秒时间戳（elapsed 为秒）。
export type Id='claude'|'gemini'|'codex'|'dsh';
export type ClaudeSource='auto'|'claude-code'|'agy';
export const ids:Id[]=['claude','gemini','codex','dsh'];
export const names:Record<Id,string>={claude:'Claude',gemini:'Gemini',codex:'Codex',dsh:'DSH'};
export type Library='demo'|'live';
export type Route='home'|'compose'|'detail'|'usage'|'preferences'|'help';
export type Mode='read-only'|'edit';
export type Flow='legacy'|'leader_plan';
export type LeaderMode='request'|'assist'|'full';
export type ApprovalDecision='accept'|'decline'|'cancel';
export interface CapabilityInfo {
  member:Id; driver:string; legacyModes:string[]; leaderApprovalModes:LeaderMode[];
  workerFullAccess:boolean; approvalRelay:boolean; runtimeInterception:boolean;
  reasons:string[]; cliIndications:string[];
}
export interface CapabilitiesSnapshot {
  library:Library; simulated:boolean; members:CapabilityInfo[];
}
export interface PendingApproval {
  id:string|number; missionId?:string; itemId?:string; type:'command'|'file';
  actor:string; summary:string; detail:string; startedAtMs:number; status:string;
}
export interface Member { id:Id; role:string; model:string; effort:string }
export interface Agent extends Member {
  driver:string; enabled:boolean; available:boolean; status:string; reason:string;
  models:string[]; efforts:string[];
  sources?:Record<ClaudeSource,Agent>;
}
export interface Draft {
  title:string;goal:string;criteria:string;workspace:string;mode:Mode;allow:string[];controller:Id;members:Member[];
  flow?:Flow;leaderMode?:LeaderMode;analyst?:Id|null;
}
export interface TriageMemberRecommendation {
  id:Id;role:string;model:string;effort:string;reason:string;changed:boolean;
}
export interface TaskTriage {
  isHeavy:boolean;taskIntensity:string;summaryReason:string;needsModelUpgrade:boolean;
  members:TriageMemberRecommendation[];
}
export interface TaskAnalysis {
  status:'idle'|'running'|'ready'|'failed';
  stage:'idle'|'analyzing'|'triaging'|'done';
  analyst?:Id|null;
  refinedGoal:string;
  triage:TaskTriage|null;
  error:string;
  simulated:boolean;
  updatedAt:number;
}
export interface Item {
 id:string;actor:Id;title:string;state:string;round:number;model:string;effort:string;mode:Mode;result:string;error:string;
 files:string[];tokens:number|null;elapsed:number|null;deps:string[];prior?:string
}
export interface Task extends Omit<Draft,"leaderMode"> {
 id:string;version:number;state:string;created:number;updated:number;items:Item[];canComplete:boolean;warning?:string;
 pendingApprovals?:PendingApproval[];pendingApprovalCount?:number;flow?:'legacy'|'leader_plan';leaderMode?:'request'|'assist'|'full'|null;
 analyst?:Id|null;analysis?:TaskAnalysis|null;
}
export type Preferences={agents:{id:Id;enabled:boolean;model:string;effort:string}[];theme:'light'|'dark'|'system';reduceMotion:boolean;library:Library;shareTitles?:boolean;claudeSource?:ClaudeSource};
export interface Quota {id:Id;label:string;source:string;value:string;remainingPercent:number|null;updated:number|null}
export interface Snapshot {
 library:Library;agents:Agent[];tasks:Task[];prefs:Preferences;prefVersion:number;quota:Quota[];defaultWorkspace:string;
 setup:boolean;legacyCount:number; // 是否已确认首次偏好（演练始终true）
}
export type Action='approve'|'cancel'|'pause'|'resume'|'handoff'|'append'|'accept'|'rework'|'complete'|'decide_approval'|'delete'|'analyze';
export interface StudioProps {
 data:Snapshot; capabilities?:CapabilitiesSnapshot; compact:boolean; busy:boolean; online:boolean; error:string; notice:string; route:Route; task?:Task; dark:boolean;
 initialDraft?:Draft;
 navigate:(route:Route,id?:string)=>void;
 changeLibrary:(lib:Library)=>void; toggleTheme:()=>void; refresh:()=>void; dismiss:()=>void;
 submitDraft:(draft:Draft)=>Promise<void>; // 浏览器保存未执行方案并导航；侧栏保存草稿并打开浏览器
 reopenDraft?:(draft:Draft)=>void; // 从确认页返回新建页并保留已填草稿
 recommend:(goal:string)=>Promise<{members:Member[];controller:Id;reason:string}>; // 不调用模型
 chooseFolder:()=>Promise<string>; // 仅本机完整浏览器
 act:(task:Task,action:Action,fields?:{item?:string;note?:string;to?:Id;brief?:string;members?:Member[];requestId?:string|number;decision?:ApprovalDecision;analyst?:Id|null})=>Promise<void>;
 savePreferences:(prefs:Preferences)=>Promise<void>; refreshQuota:()=>Promise<void>;
 openInBrowser:(task?:Task,tree?:boolean)=>void; // 浏览器开独立任务树；侧栏跳到浏览器
 treeUrl:(task:Task,view:'tree'|'git'|'events')=>string;
}
export type ComposerProps=StudioProps;
export type TaskProps=StudioProps & {task:Task};
export interface ShellProps extends StudioProps {children?:import('react').ReactNode} // route=compose/detail 时由 Codex 注入 children，并传同样的props给两组件
export const effortLabel=(s:string)=>({off:'关闭',low:'低',medium:'中',high:'高',xhigh:'极高',max:'最高'} as Record<string,string>)[s]||s;
export const modelFamily=(a:Agent,m:string)=>a.driver==='agy'?m.replace(/-(?:low|medium|high|xhigh|max)$/,''):m;
// 模型选择值用族名，保存实际完整 ID；换思考强度时同步真实 ID，避免伪选择。
export const families=(a:Agent)=>Array.from(new Set(a.models.map(m=>modelFamily(a,m))));
export const levels=(a:Agent,family:string)=>a.driver==='agy'&&!a.models.includes(family)
 ?a.efforts.filter(e=>a.models.includes(family+'-'+e)):a.efforts;
export function pickConfig(a:Agent,family:string,effort:string){
 const valid=levels(a,family);const level=valid.includes(effort)?effort:valid.includes(a.effort)?a.effort:valid[0]||'';
 return {model:a.models.includes(family)?family:family+'-'+level,effort:level};
}
export const counts=(t:Task)=>{
 const items=t.items.filter(i=>!['REWORK_REQUESTED','CANCELLED'].includes(i.state));
 const n=(s:string)=>items.filter(i=>i.state===s).length;
 return {total:items.length,accepted:n('ACCEPTED'),running:n('RUNNING'),review:n('READY_FOR_REVIEW'),check:n('CHECK_REQUIRED'),queued:n('QUEUED')};
};
export const needs=(t:Task)=>!['CANCELLED','COMPLETED'].includes(t.state)&&(t.state==='PENDING_APPROVAL'||t.state==='CHECK_REQUIRED'||(t.pendingApprovals?.length??t.pendingApprovalCount??0)>0||counts(t).review>0||counts(t).check>0||t.canComplete);
export const tasksUsage=(tasks:Task[])=>{
 const items=tasks.flatMap(t=>t.items).filter(i=>!['QUEUED','RUNNING'].includes(i.state)&&(i.state!=='CANCELLED'||i.tokens!=null));
 const known=items.filter(i=>i.tokens!=null);return {tokens:known.length?known.reduce((x,i)=>x+(i.tokens||0),0):null,known:known.length,total:items.length};
};

// 本机关键词匹配共用一个规则，创建与审批时显示相同的排除提示。
export function analyzeGoal(goal:string){
 const patterns:Record<Id,string>={
  codex:'codex', gemini:'gemini|反重力|antigravity', claude:'claude|克劳德',dsh:'dsh|deepseek|深度求索',
 };
 const explicit:Id[]=[],excluded=new Set<Id>();
 let controller:Id|undefined;
 const q=goal.toLowerCase();
 const mentioned:{id:Id;index:number}[]=[];
 for(const id of Object.keys(patterns) as Id[]){
  const pattern='(?:'+patterns[id]+')';
  const hit=q.match(new RegExp(pattern,'i'));
  if(!hit)continue;
  const avoid='(?:不用|不要|不能|不许|禁止|别|没有|不|无须|无需|排除|禁用|除去|不再|do not|without|exclude|no)\\s*(?:再|额外|让|用|请|需要|选|选用|调用|加入|拉上|使用|派给|包括|邀请|用到|安排|call\\s+|use\\s+){0,3}\\s*';
  const peer='(?:'+Object.values(patterns).join('|')+')';
  const also='(?:\\s*(?:、|和|或|与|以及|\\+)\\s*)';
  if(new RegExp(avoid+'(?:'+peer+also+'){0,3}'+pattern+'|'+pattern+'\\s*(?:不用|不参与|不加入|不需要参与|不参加|除外)').test(q)){
   excluded.add(id);continue;
  }
  mentioned.push({id,index:hit.index??0});
  if(new RegExp(pattern+'\\s*(?:来|作为|当|做|负责|担任|是)?\\s*(?:主控|主导|协调|统筹|指挥|带队|牵头)|(?:主控|统筹|指挥)\\s*(?:是|为|交给|[:：])?\\s*'+pattern).test(q))controller=id;
 }
 for(const {id} of mentioned.sort((a,b)=>a.index-b.index))explicit.push(id);
 return {explicit,excluded,controller};
}
export const excludedMembers=(goal:string):Id[]=>[...analyzeGoal(goal).excluded];
