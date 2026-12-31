"""项目内受预算守护的 DSH 桥接入口；现有全局桥接脚本保持不变。"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from .dsh_budget_watch import gate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--task-file', type=Path, required=True)
    parser.add_argument('--mode', choices=('review', 'edit'), default='review')
    parser.add_argument('--allow', action='append', default=[])
    args = parser.parse_args()
    allowed, reason = gate(args.state, time.time())
    if not allowed:
        print(reason, file=sys.stderr)
        return 2
    bridge = Path(os.environ.get('USERPROFILE', str(Path.home()))) / '.agents' / 'skills' / 'agent-bridge' / 'bridge.py'
    if not bridge.is_file():
        print('找不到本机 DSH 桥接脚本。', file=sys.stderr)
        return 2
    cmd = [sys.executable, '-3.14'] if Path(sys.executable).name.lower() == 'py.exe' else [sys.executable]
    cmd += ['-X', 'utf8', '-B', str(bridge), '--from', 'codex', '--mode', args.mode,
            '--workspace', str(args.workspace), '--task-file', str(args.task_file)]
    for path in args.allow:
        cmd += ['--allow', path]
    return subprocess.run(cmd, check=False).returncode


if __name__ == '__main__':
    raise SystemExit(main())
