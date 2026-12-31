import type {CapabilitiesSnapshot, Draft, Library, Snapshot} from './contract';
import {type Channel, fromLink, treePath} from './transport';
import {mount} from './app';

let csrf='';
const pending=new Map<string,string>();

async function send<T>(path:string, body?:unknown,timeout=12000):Promise<T>{
 const headers:Record<string,string>={};
 if(body!==undefined)headers['Content-Type']='application/json';
 if(csrf)headers['X-QuadBody-CSRF']=csrf;
 let response:Response;
 try{
  response=await fetch('/api/'+path,{method:body===undefined?'GET':'POST',headers,
   body:body===undefined?undefined:JSON.stringify(body),cache:'no-store',credentials:'same-origin',
   signal:AbortSignal.timeout(timeout),redirect:'error'});
 }catch{
  throw Error('本机服务没有响应。请检查「打开操控台.cmd」窗口，并刷新核对最新状态。');
 }
 const reply=await response.json();
 if(!response.ok||!reply.ok)throw Object.assign(Error(reply.message||'操作未生效，请刷新。'),{code:reply.code});
 return reply.data;
}

function watch(lib:Library,change:()=>void){
 const feed=new EventSource('/api/events?lib='+lib);
 let lastSignal=0;
 const refresh=()=>{lastSignal=Date.now();change()};
 feed.onmessage=refresh;
 const timer=window.setInterval(()=>{
  if(!document.hidden && (feed.readyState!==EventSource.OPEN||Date.now()-lastSignal>30000))refresh();
 },1300);
 const onVisible=()=>{if(!document.hidden)refresh()};
 document.addEventListener('visibilitychange',onVisible);
 return ()=>{feed.close();clearInterval(timer);document.removeEventListener('visibilitychange',onVisible)};
}

const web:Channel={
 compact:false,
 async start(){
  const hash=new URLSearchParams(location.hash.slice(1));
  const key=hash.get('key')||'';
  const query=new URLSearchParams(location.search);
  // 地址栏只保留页面定位；不持久化、记录或转发一次性启动口令。
  if(location.hash)history.replaceState(null,'',location.pathname+location.search);
  const auth=await send<{csrf:string;library:Library}>('session',{key});
  csrf=auth.csrf;
  const place=fromLink(query,auth.library);
  if(query.get('tree')==='1'){
   location.replace(treePath(place.library,place.id));return place;
  }
  const draft=query.get('draft');
  if(draft){
   try{
    place.draft=await send<Draft>('draft',{library:place.library,key:draft});
    place.route='compose';
    place.notice='已从侧栏带入草稿。请核对项目、成员、模型和权限；当前尚未执行。';
   } catch {place.notice='草稿已过期或已被领取，请从侧栏重新发送。'}
  }
  return place;
 },
 state:lib=>send<Snapshot>('state?lib='+lib),
 capabilities:lib=>send<CapabilitiesSnapshot>('capabilities?lib='+lib),
 watch,
 async command(library,action,payload,expected){
  const fingerprint=JSON.stringify([library,action,payload,expected]);
  const requestId=pending.get(fingerprint)||crypto.randomUUID();
  if(pending.size>32)pending.clear();
  pending.set(fingerprint,requestId);
  try{
   const receipt=await send<{id:string;version:number}>('command',{library,action,payload,expected,requestId});
   pending.delete(fingerprint);return receipt;
  }catch(e){
   // 响应丢失时，下一次相同提交复用请求 ID；服务端先查回执再检查版本。
   if((e as {code?:string})?.code)pending.delete(fingerprint);
   throw e;
  }
 },
 settings:(library,prefs,expected)=>send('preferences',{library,prefs,expected}),
 quota:library=>send('quota',{library},36000),
 folder:async library=>(await send<{path:string}>('picker',{library},190000)).path,
 async open(lib,id,tree){
  const target=tree?treePath(lib,id):'/?lib='+lib+(id?'&task='+encodeURIComponent(id):'');
  window.open(target,'_blank','noopener,noreferrer');
 }
};
mount(web);
