# Keep both local panel listeners available from the works task.
# Use the same server as start-all so every page has a same-origin API.
param(
  [ValidateRange(1,65535)][int]$Port,
  [ValidateSet('127.0.0.1')][string]$Bind = '127.0.0.1'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'project_conf.ps1')
$ports = Get-ProjectPanelPorts
if (-not $PSBoundParameters.ContainsKey('Port')) { $Port = $ports.Works }
if ($Port -eq $ports.Api) { throw 'The works port must differ from panelPort' }

$runtime = Join-Path (Get-ProjectWorkDir) 'napcat'
$panel = Join-Path $runtime 'lanya-panel-server.py'
if (-not (Test-Path -LiteralPath $panel -PathType Leaf)) {
  throw 'Missing lanya-panel-server.py. Repair the installation before starting the works server.'
}
$logPath = Join-Path (Get-ProjectDataDir) 'made-server.log'
function Write-PanelLog([string]$Message) {
  $line = '[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $Message
  try { Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 } catch { }
  Write-Output $line
}

function Test-PanelListener([int]$Number) {
  return @((netstat -ano) | Select-String (':' + $Number + '\s+.*LISTENING')).Count -gt 0
}

$failed = $false
foreach ($number in @($ports.Api, $Port)) {
  if (Test-PanelListener $number) {
    Write-PanelLog ('listener present on ' + $number + ', skip')
    continue
  }
  Write-PanelLog ('starting panel on http://' + $Bind + ':' + $number + '/')
  Start-Process -FilePath 'python' -ArgumentList ('"' + $panel + '" --port ' + $number) -WindowStyle Hidden
  for ($i = 0; $i -lt 10; $i++) {
    Start-Sleep -Seconds 1
    if (Test-PanelListener $number) { break }
  }
  if ($i -eq 10) {
    Write-PanelLog ('failed to start listener on ' + $number)
    $failed = $true
  }
}
if ($failed) { exit 1 }
