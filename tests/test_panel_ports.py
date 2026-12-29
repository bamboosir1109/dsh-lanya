"""Exercise panel entry points in an isolated workspace, without registering tasks."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


@unittest.skipUnless(os.name == 'nt' and shutil.which('powershell.exe'), 'Windows PowerShell')
class PanelPortTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='panel-ports-')
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name) / 'test workspace'
        self.tools = self.work / 'napcat'
        self.tools.mkdir(parents=True)
        (self.work / 'character').mkdir()
        (self.tools / 'lanya-panel-server.py').touch()
        shutil.copyfile(SCRIPTS / 'project_conf.ps1', self.tools / 'project_conf.ps1')
        self.conf = self.work / 'config' / 'project.json'
        self.conf.parent.mkdir()
        self.conf.write_text(json.dumps(dict(panelPort=29461, panelStaticPort=29462,
                                             dataDirName='character')), encoding='utf-8')

    def run_script(self, code):
        target = self.tools / 'test.ps1'
        target.write_text(code, encoding='utf-8-sig')
        env = {k: v for k, v in os.environ.items() if not k.startswith('LANYA_')}
        env['LANYA_WORKDIR'] = str(self.work)
        env['LANG'] = 'C.UTF-8'
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(target)],
                                cwd=self.tools, env=env, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        return result.stdout.decode(errors='replace').strip().splitlines()

    def test_launch_and_task_actions_use_the_same_two_configured_ports(self):
        text = (SCRIPTS / 'start-all.ps1').read_text(encoding='utf-8-sig')
        region = text[text.index('# 1. The same script'):text.index('# 2. Supervisor')]
        tasks = (SCRIPTS / 'ensure-tasks.ps1').read_text(encoding='utf-8-sig')
        # Evaluate only the two argument expressions. Never invoke the task scheduler.
        args = [line.strip().removeprefix('-Argument ') for line in tasks.splitlines()
                if line.strip().startswith('-Argument ') and 'lanya-panel-server.py' in line]
        self.assertEqual(len(args), 2)
        self.assertIn('$panelPorts = Get-ProjectPanelPorts', tasks)
        self.assertNotIn('Start-Process', region)
        lines = self.run_script("""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$root = $PSScriptRoot
$napcat = $root
function Test-Port($p) { return $p -eq $busy }
function Spawn($exe,$argv,$label) {
  if ($exe -ne 'python' -or $argv.Count -ne 3 -or $argv[0] -ne (Join-Path $root 'lanya-panel-server.py') -or
      $argv[1] -ne '--port') { throw 'unexpected launcher' }
  Write-Output ($label + ' ' + $argv[2])
}
foreach ($busy in @(0,29461,29462)) {
""" + region + "}\n" + "\n".join('Write-Output ' + expr for expr in args))
        self.assertEqual(lines[:4], ['panel-api:29461 29461', 'panel-static:29462 29462',
                                     'panel-static:29462 29462', 'panel-api:29461 29461'])
        self.assertEqual(len(lines), 6)
        for line, port in zip(lines[4:], (29461, 29462)):
            match = re.fullmatch(r'"([^"]+)" --port (\d+)', line)
            self.assertIsNotNone(match)
            self.assertTrue(Path(match[1]).samefile(self.tools / 'lanya-panel-server.py'))
            self.assertEqual(int(match[2]), port)

    def test_invalid_or_duplicate_ports_fail_before_launch(self):
        lines = self.run_script("""
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'project_conf.ps1')
foreach ($bad in @(0,-1,65536,29462,$null,$true,2.2,'29461 --flag',' 55','00080')) {
  $script:ProjectConfCache = @{panelPort = $bad; panelStaticPort = 29462}
  try { $null = Get-ProjectPanelPorts } catch { Write-Output 'rejected'; continue }
  throw 'unsafe port was accepted'
}
$script:ProjectConfCache = @{panelPort = 1; panelStaticPort = 65535}
$ports = Get-ProjectPanelPorts
Write-Output ($ports.Api + $ports.Works)
""")
        self.assertEqual(lines, ['rejected'] * 10 + ['65536'])

    def test_works_recovery_uses_both_configured_listeners_without_static_fallback(self):
        source = (SCRIPTS / 'made-server.ps1').read_text(encoding='utf-8-sig')
        self.assertNotIn('-m http.server', source)
        # Stub every side effect in the temporary copy, including port checks.
        self.assertEqual(len(re.findall(r'(?i)\bStart-Process\b', source)), 1)
        code = source.replace('Start-Process', 'Start-FixtureProcess').replace('netstat -ano', 'Get-FixtureListeners')
        code = code.replace('Start-Sleep -Seconds 1', '$null = 1')
        marker = "$ErrorActionPreference = 'Stop'"
        code = code.replace(marker, marker + """
$script:seen = @()
function Start-FixtureProcess($FilePath,$ArgumentList,$WindowStyle) {
  if ($FilePath -ne 'python' -or $WindowStyle -ne 'Hidden') { throw 'launcher' }
  $script:seen += ($ArgumentList -split ' ')[-1]
  Write-Output ('start ' + $script:seen[-1])
}
function Get-FixtureListeners {
  foreach ($item in $script:seen) { Write-Output ('127.0.0.1:' + $item + ' 0.0.0.0:0 LISTENING') }
}
""")
        self.assertEqual([x for x in self.run_script(code) if x.startswith('start ')],
                         ['start 29461', 'start 29462'])
