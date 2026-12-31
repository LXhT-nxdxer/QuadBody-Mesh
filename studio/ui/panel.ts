import { App } from '@modelcontextprotocol/ext-apps/app-with-deps';
import { type Channel, type LocationState } from './transport';
import type { CapabilitiesSnapshot, Library, Preferences, Snapshot } from './contract';
import { mount } from './app';

const app = new App({ name: 'QuadBody Studio', version: '1.0.0' }, {}, { autoResize: false });
const pending = new Map<string, string>();

type BridgeTool =
  | 'state'
  | 'capabilities'
  | 'command'
  | 'preferences'
  | 'quota'
  | 'picker'
  | 'draft'
  | 'link';

async function call<T>(tool: BridgeTool, args: Record<string, unknown>, timeout = 15000): Promise<T> {
  const reply = await app.callServerTool({ name: 'quadbody_' + tool, arguments: args }, { timeout });
  const body = reply.structuredContent as ({ code?: string; message?: string } & T) | undefined;
  if (reply.isError || !body) {
    const msg =
      (body && typeof body.message === 'string' && body.message) ||
      '请先运行「打开操控台.cmd」，并核对侧栏连接。';
    throw Object.assign(Error(msg), { code: body?.code });
  }
  return body;
}

async function launch(data: { url: string }) {
  if (
    !/^http:\/\/127\.0\.0\.1:\d{1,5}\/\?lib=(?:live|demo)(?:&task=studio-[a-f0-9]{16})?(?:&tree=1|&draft=[a-f0-9]{32})?(?:#key=[A-Za-z0-9_-]{20,64})?$/.test(
      data.url,
    )
  ) {
    throw Error('本机地址不正确。');
  }
  const result = await app.openLink({ url: data.url }, { timeout: 12000 });
  if (result?.isError) throw Error('浏览器打开失败。请检查宿主是否允许本机链接。');
}

type FullState = Snapshot & { revision?: string; unchanged?: boolean };
const cache: Partial<Record<Library, FullState>> = {};

const panel: Channel = {
  compact: false,
  async start(direct) {
    let initial: LocationState = { library: 'demo', route: 'home' };
    let connected = false;
    app.ontoolresult = (params) => {
      const opts: Record<string, unknown> = (params.structuredContent || {}) as Record<
        string,
        unknown
      >;
      const library: Library = opts.library === 'live' ? 'live' : 'demo';
      const id =
        typeof opts.id === 'string' && /^studio-[a-f0-9]{16}$/.test(opts.id) ? opts.id : undefined;
      initial = { library, route: id ? 'detail' : 'home', id };
      if (connected) direct(initial);
    };
    await app.connect(undefined, { timeout: 7500 });
    connected = true;
    return initial;
  },
  async state(library) {
    const prior = cache[library];
    const data = await call<FullState>('state', {
      library,
      ...(prior?.revision ? { since: prior.revision } : {}),
    });
    if (data.unchanged && prior && data.revision === prior.revision) return prior;
    if (data.library !== library) throw Error('侧栏库与服务返回值不一致。');
    cache[library] = data;
    return data;
  },
  capabilities: (library) => call<CapabilitiesSnapshot>('capabilities', { library }),
  watch(_lib, change) {
    const tick = () => {
      if (!document.hidden) change();
    };
    const timer = window.setInterval(tick, 950);
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', tick);
    };
  },
  async command(library, action, payload, expected) {
    const fingerprint = JSON.stringify([library, action, payload, expected]);
    const requestId = pending.get(fingerprint) || crypto.randomUUID();
    if (pending.size > 32) pending.clear();
    pending.set(fingerprint, requestId);
    try {
      const receipt = await call<{ id: string; version: number }>('command', {
        library,
        action,
        payload,
        requestId,
        ...(typeof expected === 'number' ? { expected } : {}),
      });
      pending.delete(fingerprint);
      delete cache[library];
      return receipt;
    } catch (e) {
      if ((e as { code?: string })?.code) pending.delete(fingerprint);
      throw e;
    }
  },
  async settings(library, prefs: Preferences, expected: number) {
    const out = await call('preferences', { library, prefs, expected });
    delete cache[library];
    return out;
  },
  async quota(library) {
    const out = await call('quota', { library }, 40000);
    delete cache[library];
    return out;
  },
  async folder(library) {
    return (await call<{ path: string }>('picker', { library }, 190000)).path;
  },
  async stage(library, draft) {
    await launch(await call('draft', { library, draft }));
  },
  async open(library, id, tree) {
    await launch(
      await call('link', {
        library,
        ...(id ? { id } : {}),
        ...(tree ? { tree } : {}),
        auth: true,
      }),
    );
  },
};

mount(panel);
