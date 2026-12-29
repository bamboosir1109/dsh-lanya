# Start every runtime piece of Lanya. Idempotent: if something is already up it
# is left alone. Called at logon from the Startup folder, and safe to run by hand.
#
# Everything here runs hidden - no console windows popping up at login.

param([ValidateSet('External', 'Plugin')][string]$Scheduler = 'External')

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if ($env:LANYA_WORKDIR) { $root = Join-Path $env:LANYA_WORKDIR 'napcat' }
$log = Join-Path $root 'start-all.log'

function Note($msg) {
  $line = '[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg
  try { Add-Content -Path $log -Value $line -Encoding UTF8 } catch { }
}

function Test-Port($p) {
  return ((netstat -ano | Select-String (':' + $p + ' .*LISTENING')).Count -gt 0)
}

function Test-Script($name) {
  $c = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and $_.CommandLine -like ('*' + $name + '*') -and
    $_.CommandLine -notlike '*Get-CimInstance*'
  }
  return ($c | Measure-Object).Count -gt 0
}

# NOTE: never name a parameter $args - it is a PowerShell automatic
# variable and the caller's value is silently ignored.
function Spawn($exe, $argv, $label) {
  try {
    $quoted = @($argv | ForEach-Object {
      if ($_ -match '[\s"]') { '"' + ([string]$_).Replace('"', '\"') + '"' } else { [string]$_ }
    })
    Start-Process -FilePath $exe -ArgumentList $quoted -WindowStyle Hidden
    Note ('started ' + $label)
  } catch {
    Note ('FAILED to start ' + $label + ': ' + $_.Exception.Message)
  }
}

Note '--- start-all begin ---'

# 1. The same script serves the operator UI and API on both configured ports.
. (Join-Path $root 'project_conf.ps1')
$panelPorts = Get-ProjectPanelPorts
$panelScript = Join-Path $root 'lanya-panel-server.py'
if (-not (Test-Port $panelPorts.Api)) {
  Spawn 'python' @($panelScript, '--port', [string]$panelPorts.Api) ('panel-api:' + $panelPorts.Api)
}
if (-not (Test-Port $panelPorts.Works)) {
  Spawn 'python' @($panelScript, '--port', [string]$panelPorts.Works) ('panel-static:' + $panelPorts.Works)
}

# 2. Supervisor - it is what drives budget, chats, steal, greet, memory, bili.
#    Without it nothing periodic happens at all.
if ($Scheduler -eq 'External' -and -not (Test-Script 'lanya-supervisor.ps1')) {
  Spawn 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden',
        '-File', (Join-Path $root 'lanya-supervisor.ps1')) 'supervisor'
}

# 3. Autonomous one-cycle work is owned by the selected scheduler.
# Plugin mode requires schedulerEnabled=true in the actual loaded DSH plugin.
# This launcher never changes plugin configuration or stops an existing scheduler.
$daemons = @(
  @{ n = 'groupwatch.ps1';  f = 'groupwatch.ps1' },
  @{ n = 'voicedaemon.ps1'; f = 'voicedaemon.ps1' },
  @{ n = 'browserd.py';     f = 'browserd.py'; py = $true }
)
foreach ($d in $daemons) {
  if (Test-Script $d.f) { continue }
  $p = Join-Path $root $d.f
  if (-not (Test-Path $p)) { Note ('missing: ' + $d.f); continue }
  if ($d.py) {
    Spawn 'python' @($p) $d.f
  } else {
    Spawn 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden',
          '-File', $p) $d.f
  }
}

# The backend has its own checked lifecycle. Never inject NapCat merely because
# these shared service scripts live in the historic napcat directory.
if (-not (Test-Script 'qq-backend-heal.ps1')) {
  Spawn 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden',
    '-File', (Join-Path $root 'qq-backend-heal.ps1')) 'selected QQ backend check'
}

Note '--- start-all done ---'
