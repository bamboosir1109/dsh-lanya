# Keep the former schedule without starting a second set of timers.
param([switch]$Once, [switch]$List)
& (Join-Path $PSScriptRoot 'lanya-supervisor.ps1') -LegacySchedule @PSBoundParameters
