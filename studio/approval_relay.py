"""Codex 审批协议与单轮执行；审批决定只来自显式回应。"""
from copy import deepcopy
import time

METHODS = {'item/commandExecution/requestApproval': 'command',
           'item/fileChange/requestApproval': 'file'}
DECISIONS = {'accept', 'decline', 'cancel'}

class ApprovalError(ValueError):
    pass

class ApprovalRelay:
    def __init__(self):
        self._pending = {}

    def receive(self, message):
        if not isinstance(message, dict) or message.get('method') not in METHODS:
            raise ApprovalError('不支持的审批请求')
        request_id = message.get('id')
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
            raise ApprovalError('缺少有效请求 ID')
        if isinstance(request_id, str) and not request_id:
            raise ApprovalError('缺少有效请求 ID')
        params = message.get('params')
        if not isinstance(params, dict):
            raise ApprovalError('缺少审批参数')
        for key in ('itemId', 'threadId', 'turnId'):
            if not isinstance(params.get(key), str) or not params[key]:
                raise ApprovalError('缺少事件标识')
        stamp = params.get('startedAtMs')
        if isinstance(stamp, bool) or not isinstance(stamp, int):
            raise ApprovalError('缺少事件时间')
        key = (type(request_id), request_id)
        if key in self._pending:
            raise ApprovalError('重复请求 ID')
        event = {'id': request_id, 'type': METHODS[message['method']], 'params': deepcopy(params)}
        self._pending[key] = event
        return deepcopy(event)

    def respond(self, request_id, decision):
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
            raise ApprovalError('无效请求 ID')
        if not isinstance(decision, str) or decision not in DECISIONS:
            raise ApprovalError('不支持的决定')
        key = (type(request_id), request_id)
        if key not in self._pending:
            raise ApprovalError('请求不存在或已回应')
        del self._pending[key]
        return {'id': request_id, 'result': {'decision': decision}}

# 传输层不创建任务、不调用模型，也不替用户做审批决定。
import json
import queue
import subprocess
import threading

class TransportError(RuntimeError):
    pass

class AppServerTransport:
    def __init__(self, argv, *, cwd=None, env=None):
        self._process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._incoming = queue.Queue()
        self._write_lock = threading.Lock()
        self._relay = ApprovalRelay()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        try:
            while True:
                line = self._process.stdout.readline(1048577)
                if not line:
                    self._incoming.put(TransportError('服务器已断开'))
                    return
                if len(line) > 1048576 or not line.endswith(b'\n'):
                    raise TransportError('服务器消息超出限制或不完整')
                value = json.loads(line.decode('utf-8'))
                if not isinstance(value, dict):
                    raise TransportError('服务器消息不是对象')
                self._incoming.put(value)
        except (ValueError, UnicodeError, OSError, TransportError) as exc:
            self._incoming.put(TransportError('服务器消息读取失败：' + str(exc)))

    def send(self, message):
        payload = (json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode('utf-8')
        with self._write_lock:
            try:
                self._process.stdin.write(payload)
                self._process.stdin.flush()
            except (OSError, ValueError) as exc:
                raise TransportError('发送失败，审批结果未知') from exc

    def next_message(self, timeout=10):
        try:
            value = self._incoming.get(timeout=timeout)
        except queue.Empty as exc:
            raise TransportError('等待服务器超时') from exc
        if isinstance(value, Exception):
            raise value
        return value

    def initialize(self, timeout=10):
        self.send({'id': 'studio-init', 'method': 'initialize', 'params': {
            'clientInfo': {'name': 'quadbody_studio', 'version': '0.1.0'}}})
        response = self.next_message(timeout)
        if response.get('id') != 'studio-init' or 'error' in response or not isinstance(response.get('result'), dict):
            raise TransportError('初始化响应不匹配')
        self.send({'method': 'initialized'})
        return response['result']

    def receive_approval(self, message):
        return self._relay.receive(message)

    def reply_approval(self, request_id, decision):
        # 发送失败时不能安全判断对端是否收到，禁止再次自动发送。
        self.send(self._relay.respond(request_id, decision))

    def close(self):
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=3)
        for stream in (self._process.stdin, self._process.stdout):
            if stream:
                stream.close()
        self._reader.join(timeout=3)


LEADER_MODE_POLICY = {
    'request': {'approvalPolicy': 'on-request', 'sandbox': 'read-only'},
    'assist': {'approvalPolicy': 'on-request', 'sandbox': 'workspace-write'},
    'full': {'approvalPolicy': 'never', 'sandbox': 'danger-full-access'},
}


def _agent_text(item):
    """仅提取助手消息，忽略命令输出、用户输入等其他条目。"""
    if not isinstance(item, dict):
        return ''
    if item.get('type') not in ('agentMessage', 'agent_message') and item.get('role') != 'assistant':
        return ''
    text = item.get('text') or item.get('content')
    if isinstance(text, list):
        return ''.join(p['text'] for p in text if isinstance(p, dict) and isinstance(p.get('text'), str))
    return text if isinstance(text, str) else ''


def _turn_text(turn):
    for field in ('finalResponse', 'outputText', 'lastAgentMessage', 'text', 'answer'):
        text = turn.get(field)
        if isinstance(text, str) and text:
            return text
    items = turn.get('items') or turn.get('output') or []
    if isinstance(items, str):
        return items
    if isinstance(items, list):
        for item in reversed(items):
            text = _agent_text(item)
            if text:
                return text
    return ''


def run_codex_app_server_turn(argv, *, cwd, env, prompt, mission_id, item_id, actor,
                              broker, leader_mode, timeout, transport_factory=AppServerTransport):
    """单独启动一轮，握手、等待审批和输出共用一个截止时间。"""
    if not isinstance(leader_mode, str) or leader_mode not in LEADER_MODE_POLICY:
        raise ApprovalError('无效首脑审批方式')
    deadline = time.monotonic() + timeout
    transport = None
    try:
        transport = transport_factory(argv, cwd=cwd, env=env)
        transport.initialize(timeout=min(10, timeout))
        transport.send({'id': 'studio-thread', 'method': 'thread/start',
                        'params': {'cwd': str(cwd), **LEADER_MODE_POLICY[leader_mode]}})
        thread_id = turn_id = None
        deltas = []
        answer = ''
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            msg = transport.next_message(timeout=remaining)
            method = msg.get('method')
            if not method:
                if msg.get('id') not in ('studio-thread', 'studio-turn'):
                    continue
                if 'error' in msg:
                    return False, '', 1, 'APP_SERVER_RPC', '客户端拒绝启动会话或轮次。'
                result = msg.get('result')
                if not isinstance(result, dict):
                    raise TransportError('启动响应格式错误')
                if msg['id'] == 'studio-thread':
                    if thread_id is not None:
                        raise TransportError('重复会话响应')
                    thread_id = result.get('threadId') or (result.get('thread') or {}).get('id')
                    if not isinstance(thread_id, str) or not thread_id:
                        raise TransportError('缺少会话 ID')
                    transport.send({'id': 'studio-turn', 'method': 'turn/start', 'params': {
                        'threadId': thread_id, 'input': [{'type': 'text', 'text': prompt}]}})
                else:
                    turn_id = result.get('turnId') or (result.get('turn') or {}).get('id')
                continue

            params = msg.get('params') or {}
            if thread_id is None:
                continue
            if not isinstance(params, dict):
                raise TransportError('通知参数格式错误')
            if params.get('threadId', thread_id) != thread_id:
                raise TransportError('会话 ID 不匹配')
            if turn_id and params.get('turnId', turn_id) != turn_id:
                raise TransportError('轮次 ID 不匹配')
            if method in METHODS:
                # 部分客户端未带时间戳；用本地接收时间，保留原请求 ID 和事件标识。
                if 'startedAtMs' not in params:
                    msg = dict(msg, params=dict(params, startedAtMs=time.time_ns() // 1_000_000))
                broker.register_transport(mission_id, item_id, actor, transport, msg)
            elif method == 'item/agentMessage/delta':
                if isinstance(params.get('delta'), str):
                    deltas.append(params['delta'])
            elif method == 'item/completed':
                text = _agent_text(params.get('item', params))
                if text:
                    # 完整消息覆盖增量；首脑严格 JSON 回执不能拼入之前的进度说明。
                    answer = text
                    deltas.clear()
            elif method == 'turn/completed':
                turn = params.get('turn') or params
                if not isinstance(turn, dict) or (turn_id and turn.get('id', turn_id) != turn_id):
                    raise TransportError('轮次结束响应不匹配')
                status = turn.get('status', params.get('status', 'completed'))
                if status != 'completed' or turn.get('error') or params.get('error'):
                    return False, '', 1, 'APP_SERVER_TURN', '客户端轮次失败或已中断。'
                answer = _turn_text(turn) or _turn_text(params) or ''.join(deltas) or answer
                if not answer.strip():
                    return False, '', 1, 'EMPTY_ANSWER', '客户端未返回助手消息。'
                return True, answer, 0, None, None
    except TimeoutError:
        return False, '', 1, 'TIMEOUT', '等待服务器超时'
    except (TransportError, ApprovalError, OSError) as exc:
        code = 'TIMEOUT' if time.monotonic() >= deadline else 'APP_SERVER_ERROR'
        return False, '', 1, code, str(exc)
    finally:
        try:
            broker.cancel_item(mission_id, item_id)
        finally:
            if transport is not None:
                transport.close()


class ApprovalBroker:
    """按任务隔离审批；仅显式决定可以调用答复函数。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._pending = {}
        self._version = 0

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    @staticmethod
    def _key(mission_id, request_id):
        if type(request_id) not in (str, int) or request_id == '':
            raise ApprovalError('无效请求 ID')
        return mission_id, request_id

    def register_transport(self, mission_id, item_id, actor, transport, message):
        return self.register(mission_id, item_id, actor, transport.receive_approval(message),
                             transport.reply_approval)

    def register(self, mission_id, item_id, actor, event, responder) -> dict:
        from context_hub import sanitize_text

        if not isinstance(event, dict) or not callable(responder):
            raise ApprovalError('无效审批请求')
        key = self._key(mission_id, event.get('id'))
        kind, params = event.get('type'), event.get('params')
        if kind not in METHODS.values() or not isinstance(params, dict) or type(params.get('startedAtMs')) is not int:
            raise ApprovalError('无效审批事件')
        # 只展示审核必需的字段，不透传原始协议参数。
        label = '执行命令' if kind == 'command' else '修改文件'
        fields = ('command', 'cwd', 'reason') if kind == 'command' else ('grantRoot', 'path', 'reason')
        detail = '\n'.join(f'{name}: {sanitize_text(str(params[name]))}' for name in fields if params.get(name))
        row = dict(id=key[1], missionId=mission_id, itemId=item_id, type=kind,
                   actor=sanitize_text(actor), summary=label, detail=detail,
                   startedAtMs=params['startedAtMs'], status='pending')
        with self._lock:
            if key in self._pending:
                raise ApprovalError('重复请求 ID')
            self._pending[key] = (row, responder)
            self._version += 1
            return row.copy()

    def pending_for(self, mission_id) -> list[dict]:
        with self._lock:
            return [row.copy() for (mid, _), (row, _) in self._pending.items() if mid == mission_id]

    def resolve(self, mission_id, request_id, decision) -> dict:
        if not isinstance(decision, str) or decision not in DECISIONS:
            raise ApprovalError('不支持的决定')
        key = self._key(mission_id, request_id)
        with self._lock:
            if key not in self._pending:
                raise ApprovalError('请求不存在或已回应')
            row, responder = self._pending[key]
            responder(request_id, decision)
            del self._pending[key]
            self._version += 1
            return dict(row, status='resolved', decision=decision)

    def _discard(self, matches):
        with self._lock:
            for key, (row, _) in list(self._pending.items()):
                if matches(row):
                    del self._pending[key]
            self._version += 1

    def cancel_item(self, mission_id, item_id):
        self._discard(lambda row: row['missionId'] == mission_id and row['itemId'] == item_id)

    def clear_mission(self, mission_id):
        self._discard(lambda row: row['missionId'] == mission_id)

    def clear(self):
        self._discard(lambda row: True)
