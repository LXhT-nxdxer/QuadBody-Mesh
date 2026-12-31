"""Codex 受控全权参数映射；模拟进程，不调用真实客户端或模型。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import adapters

class Process:
    returncode=0
    def __init__(self,cmd,**kw):self.cmd,self.kw=cmd,kw;self.input=None
    def communicate(self,data,timeout):
        self.input=data
        rows=[{'type':'item.completed','item':{'type':'agent_message','text':'隔离模拟完成'}},{'type':'turn.completed','usage':{'input_tokens':1,'output_tokens':2}}]
        return ('\n'.join(map(json.dumps,rows)).encode(),b'')

class CodexPermissionTest(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.procs=[]
        self.req=adapters.InvokeRequest('MISSION','ITEM','user','codex','edit',self.root,'完成当前任务',allow_paths=['src/a.py'])
        def spawn(cmd,**kw):
            obj=Process(cmd,**kw);self.procs.append(obj);return obj
        for patcher in [patch.object(adapters,'resolve_codex_binary',return_value=self.root/'codex.exe'),patch.object(adapters.subprocess,'Popen',side_effect=spawn),patch.object(adapters,'snapshot_workspace',return_value={})]:
            patcher.start();self.addCleanup(patcher.stop)
    def run_adapter(self,limits):
        return adapters.CodexAdapter('codex',{'enabled':True},self.root,limits).invoke(self.req)
    def assert_sandbox(self,expected):
        cmd=self.procs[0].cmd;self.assertEqual(cmd[cmd.index('--sandbox')+1],expected)
        self.assertEqual(cmd[cmd.index('--ask-for-approval')+1],'never')
        self.assertEqual(len(self.procs),1)
    def test_default_edit_not_full(self):
        self.assertTrue(self.run_adapter({}).ok);self.assert_sandbox('workspace-write')
        self.assertIn('受控编辑模式',self.procs[0].input.decode())
    def test_default_read_only(self):
        self.req.mode='read-only';self.assertTrue(self.run_adapter({}).ok);self.assert_sandbox('read-only')
    def test_explicit_task_full(self):
        self.assertTrue(self.run_adapter({'studio_worker_full_access':True,'studio_single_call':True}).ok)
        self.assert_sandbox('danger-full-access')
        prompt=self.procs[0].input.decode();self.assertIn('按首脑已批准的计划执行',prompt);self.assertNotIn('受控编辑模式',prompt)
    def test_false_is_default(self):
        self.assertTrue(self.run_adapter({'studio_worker_full_access':False}).ok);self.assert_sandbox('workspace-write')
    def test_wrong_types_do_not_spawn(self):
        for value in ('true',1,None,[],{}):
            with self.subTest(value=value):
                with self.assertRaises(adapters.AdapterError):self.run_adapter({'studio_worker_full_access':value})
        self.assertFalse(self.procs)
    def test_full_readonly_denied(self):
        self.req.mode='read-only'
        with self.assertRaises(adapters.AdapterError):self.run_adapter({'studio_worker_full_access':True})
        self.assertFalse(self.procs)
    def test_unknown_mode_denied(self):
        self.req.mode='unexpected'
        with self.assertRaises(adapters.AdapterError):self.run_adapter({})
        self.assertFalse(self.procs)
    def test_disabled_never_starts(self):
        with self.assertRaises(adapters.AdapterError):
            adapters.CodexAdapter('codex',{'enabled':False},self.root,{'studio_worker_full_access':True}).invoke(self.req)
        self.assertFalse(self.procs)
if __name__=='__main__':unittest.main()