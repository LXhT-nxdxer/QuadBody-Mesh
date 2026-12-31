import {useCallback, useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import Shell from './Shell';
import Composer from './Composer';
import TaskPage from './TaskPage';
import {type CapabilitiesSnapshot,type Library,type Route,type Snapshot,type StudioProps,type Preferences,type Draft} from './contract';
import {type Channel,type LocationState,fromLink,messageOf,recommendation,routePath,standardDraft,treePath} from './transport';

function Startup({error,retry}:{error:string;retry:()=>void}){
 const [copied,copy]=useState(false);
 return <main className="qbst-start" role="status">
  <strong>QuadBody Studio</strong>
  {error?<><p>{error}</p><p>先启动项目目录内的「打开操控台.cmd」，再重试。</p>
   <button type="button" onClick={retry}>重新连接</button>
   {navigator.clipboard&&<button type="button" onClick={()=>{navigator.clipboard.writeText('.\\打开操控台.cmd').then(()=>copy(true)).catch(()=>copy(false))}}>
    {copied?'已复制':'复制启动命令'}</button>}</>:<p>正在连接本机操控台…</p>}
 </main>;
}

function Console({channel}:{channel:Channel}){
 const [place,setPlace]=useState<LocationState>();
 const [data,setData]=useState<Snapshot>();
 const [capabilities,setCapabilities]=useState<CapabilitiesSnapshot>();
 const [online,setOnline]=useState(false);
 const [error,setError]=useState('');
 const [notice,setNotice]=useState('');
 const [busy,setBusy]=useState(false);
 const [manualTheme,override]=useState<boolean>();
 const [systemDark,setSystemDark]=useState(()=>matchMedia('(prefers-color-scheme:dark)').matches);
 const route=useRef<LocationState|undefined>(undefined);
 const loading=useRef<Promise<void>|null>(null);
 const serial=useRef(0);
 const active=useRef(false);
 const ready=useRef(false);
 const version=useRef<number|undefined>(undefined);
 const savedDraft=useRef<Draft|undefined>(undefined);
 const compact=channel.compact;
 const library=place?.library;

 const visit=useCallback((next:LocationState,mode:'push'|'replace'|'pop'='push')=>{
  if(next.library!==route.current?.library){
   serial.current++; loading.current=null;
   savedDraft.current=undefined;
   version.current=undefined;
   setData(undefined);setCapabilities(undefined);setOnline(false);
  }
  if(next.route==='preferences'&&route.current?.route!=='preferences')version.current=undefined;
  if(next.draft)savedDraft.current=next.draft;
  route.current=next;setPlace(next);setError('');setNotice(next.notice||'');
  if(!compact&&mode!=='pop'){
   const path=routePath(next);
   if(mode==='replace')history.replaceState(null,'',path);
   else if(path!==location.pathname+location.search)history.pushState(null,'',path);
  }
 },[compact]);

 const refresh=useCallback(async(force=false)=>{
  const lib=route.current?.library;
  if(!lib)return;
  if(loading.current){
   if(!force)return loading.current;
   await loading.current;
   if(route.current?.library!==lib)return;
  }
  const nth=++serial.current;
  const run=(async()=>{
   try{
    const snapshot=await channel.state(lib);
    if(serial.current!==nth||snapshot.library!==lib)return;
    setOnline(true);
    setError(old=>old.startsWith('连接中断：')?'':old);
    setData(prev=>prev&&JSON.stringify(prev)===JSON.stringify(snapshot)?prev:snapshot);
   }catch(e){
    if(serial.current===nth){setOnline(false);setError('连接中断：'+messageOf(e))}
   }
  })();
  loading.current=run;
  await run;
  if(serial.current===nth)loading.current=null;
 },[channel]);

 const begin=useCallback(async()=>{
  setError('');
  if(ready.current){await refresh(true);return}
  try{
   const initial=await channel.start(next=>visit(next,'replace'));
   ready.current=true;
   visit(initial,'replace');
  }catch(e){setError(messageOf(e))}
 },[channel,refresh,visit]);

 useEffect(()=>{void begin()},[begin]);
 useEffect(()=>{
  if(!library)return;
  void refresh();
  const stop=channel.watch(library,()=>void refresh());
  return ()=>stop();
 },[channel,library,refresh]);
 useEffect(()=>{
  if(!library||!channel.capabilities){
   setCapabilities(undefined);
   return;
  }
  let alive=true;
  channel.capabilities(library).then(caps=>{if(alive)setCapabilities(caps)}).catch(()=>{});
  return ()=>{alive=false};
 },[channel,library,data?.prefVersion]);
 useEffect(()=>{
  if(!notice)return;
  const timer=window.setTimeout(()=>setNotice(''),6400);
  return ()=>clearTimeout(timer);
 },[notice]);
 useEffect(()=>{
  const query=matchMedia('(prefers-color-scheme:dark)');
  const update=()=>setSystemDark(query.matches);
  query.addEventListener('change',update);
  const pop=()=>{if(!compact&&route.current)visit(fromLink(new URLSearchParams(location.search),route.current.library),'pop')};
  if(!compact)window.addEventListener('popstate',pop);
  return ()=>{query.removeEventListener('change',update);window.removeEventListener('popstate',pop)};
 },[compact,visit]);
 const dark=manualTheme??((data?.prefs.theme??'system')==='system'?systemDark:data?.prefs.theme==='dark');
 useEffect(()=>{
  document.documentElement.dataset.theme=dark?'dark':'light';
  document.documentElement.dataset.motion=data?.prefs.reduceMotion?'reduce':'full';
  document.documentElement.style.colorScheme=dark?'dark':'light';
 },[dark,data?.prefs.reduceMotion]);
 const task=data?.tasks.find(t=>t.id===place?.id);
 useEffect(()=>{
  if(data&&place?.route==='detail'&&!task&&data.library===place.library&&!busy&&!loading.current)
   visit({library:data.library,route:'home',notice:'该任务暂未找到。请核对任务库。'},'replace');
 },[task,place,data,busy,visit]);

 if(!data||!place||!library||data.library!==library){
  return <Startup error={error} retry={()=>{if(!ready.current&&compact)location.reload();else void begin()}}/>;
 }
 const openInBrowser:StudioProps['openInBrowser']=(target,tree)=>{
  channel.open(library,target?.id,tree).catch(e=>setError(messageOf(e)));
 };
 const navigate=(next:Route,id?:string)=>{
  if(compact&&(['usage','preferences','help'] as Route[]).includes(next)){openInBrowser();return}
  if(active.current)return;
  visit({library,route:next,id});
 };
 const work=async<T,>(fn:()=>Promise<T>,confirmation=''):Promise<T>=>{
  if(active.current)throw Error('上一项操作正在提交。');
  active.current=true;
  setBusy(true);setError('');setNotice('');
  try{
   const out=await fn();
   if(confirmation&&route.current?.library===library)setNotice(confirmation);
   return out;
  }catch(e){
   if(route.current?.library===library)setError(messageOf(e));
   if((e as {code?:string})?.code==='STALE_VERSION')await refresh(true);
   throw e;
  }finally{active.current=false;setBusy(false)}
 };
 if(place.route==='preferences'&&version.current===undefined)version.current=data.prefVersion;
 const savePreferences=async(prefs:Preferences)=>work(async()=>{
  if(!channel.settings)throw Error('请到浏览器设置。');
  await channel.settings(library,prefs,version.current??data.prefVersion);
  version.current=(version.current??data.prefVersion)+1;
  override(undefined);
  await refresh(true);
 },'偏好已保存在本机。已确认的任务不会自动换档。');
 const submitDraft:StudioProps['submitDraft']=async(draft)=>work(async()=>{
  const payload=standardDraft(draft);
  if(compact&&channel.stage){
   await channel.stage(library,payload);
   setNotice('草稿已送往浏览器，尚未发起任何模型调用。');
   return;
  }
  if(!data.setup){
   savedDraft.current=payload;
   visit({library,route:'preferences',notice:'已暂存当前草稿。请先核对并保存本机成员，再点新建任务返回草稿。'});
   return;
  }
  if(!channel.command)throw Error('请在浏览器生成方案。');
  const result=await channel.command(library,'create',payload);
  savedDraft.current=undefined;
  await refresh(true);
  if(route.current?.library===library)visit({library,route:'detail',id:result.id,notice:'方案已生成，核对后再确认开始。'});
 });
 const reopenDraft=(draft:Draft)=>{
  savedDraft.current=draft;
  visit({library,route:'compose',draft,notice:'已返回上一步，可继续修改方案。'});
 };
 const act:StudioProps['act']=async(t,action,fields)=>work(async()=>{
  if(!channel.command||compact)throw Error('请在浏览器确认。');
  await channel.command(library,action,{...fields,id:t.id},t.version);
  await refresh(true);
  if(action==='delete'&&route.current?.route==='detail'&&route.current?.id===t.id){
   visit({library,route:'home',notice:'任务记录已删除。'},'replace');
  }
 });
 const props:StudioProps={
  data,capabilities,compact,busy,online,error,notice,route:place.route,task,dark,initialDraft:savedDraft.current,
  navigate,changeLibrary:lib=>{if(!active.current&&lib!==library)visit({library:lib,route:'home'})},
  toggleTheme:()=>override(!dark),refresh:()=>{setError('');void refresh(true)},dismiss:()=>{setError('');setNotice('')},
  recommend:async goal=>recommendation(data,goal),
  chooseFolder:()=>work(async()=>channel.folder?channel.folder(library):''),
  submitDraft,reopenDraft,act,savePreferences,
  refreshQuota:()=>work(async()=>{if(channel.quota){await channel.quota(library);await refresh(true)}},'已核对本机可读取的额度。'),
  openInBrowser,treeUrl:(t,view)=>treePath(library,t.id)+'&embed=1&view='+view+'&theme='+
    (dark?'dark':'light')+'&still='+(data.prefs.reduceMotion?'1':'0')
 };
 return <Shell {...props} key={library}>
  {place.route==='compose'&&<Composer {...props}/>}
  {place.route==='detail'&&task&&<TaskPage {...props} key={task.id} task={task}/>}
 </Shell>;
}
export function mount(channel:Channel){
 createRoot(document.getElementById('root')!).render(<Console channel={channel}/>);
}
