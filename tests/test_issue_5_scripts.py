import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_deploy_context_reaches_kubectl(tmp_path):
    log = tmp_path / 'calls'
    for name in ('kubectl', 'helm'):
        command = tmp_path / name
        command.write_text('#!/bin/bash\necho "' + name + ' $*" >> "$CALL_LOG"\n' + ('[[ "$*" != *cluster-info* ]]\n' if name == 'kubectl' else 'exit 0\n'))
        command.chmod(0o755)
    env = {**os.environ, 'PATH': f'{tmp_path}:' + os.environ['PATH'], 'CALL_LOG': str(log)}
    subprocess.run(['bash', str(ROOT / 'incident-detection/scripts/deploy.sh'), 'dev', '--context', 'chosen'], env=env, capture_output=True)
    assert 'kubectl --context chosen cluster-info' in log.read_text()


def test_ui_config_honors_ports(tmp_path):
    source = (ROOT / 'dashboard/frontend/vite.config.js').read_text()
    assert 'process.env.UI_PORT' in source
    assert 'process.env.API_PORT' in source


def test_cd_rejects_multiple_changed_services(tmp_path):
    workflow = (ROOT / '.github/workflows/remediation-cd.yml').read_text()
    script = workflow.split('        run: |\n', 1)[1].split('\n  build-push:', 1)[0]
    script = '\n'.join(line[10:] for line in script.splitlines())
    script = script.replace('${{ github.event_name }}', 'push').replace('${{ inputs.service }}', '')
    git = tmp_path / 'git'
    git.write_text('#!/bin/sh\nprintf "src/payment/a\\nsrc/checkout/b\\n"\n')
    git.chmod(0o755)
    env = {**os.environ, 'PATH': f'{tmp_path}:' + os.environ['PATH'], 'GITHUB_OUTPUT': str(tmp_path / 'output')}
    result = subprocess.run(['bash', '-e', '-c', script], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert 'multiple' in result.stdout.lower()
