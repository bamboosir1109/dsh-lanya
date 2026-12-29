# Install code into <workdir>\napcat and <workdir>\<dataDir>\made.
# Existing local configuration, identity and persona are always protected.
# -Force updates code only; -WhatIf never creates files or directories.
# Keep this source ASCII-only for Windows PowerShell 5.1.
param(
    [string]$Target = '',
    [string]$DataDir = '',
    [ValidateSet('napcat', 'snowluma')][string]$QQBackend = '',
    [switch]$WhatIf,
    [switch]$Report,
    [switch]$CopyLegacySettings,
    [string]$ExpectedPlan = '',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$Repo = $PSScriptRoot
if (-not $Target) { $Target = Split-Path -Parent $Repo }
$Target = [IO.Path]::GetFullPath($Target).TrimEnd('\', '/')
if (-not $Target -or $Target -match '^[a-z]:$|^\\\\' -or -not [IO.Path]::IsPathRooted($Target)) {
    throw 'Choose a dedicated local workspace, not a drive root or network share.'
}
if (($Target + '\').StartsWith(($Repo + '\'), [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Keep workspace data outside the source package.'
}
if ($Report) { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) }
function Trace-Install([string]$Message) { if (-not $Report) { Write-Host $Message } }

# Check every path component, including an absent target's existing ancestors.
# Do not use wildcard-aware provider paths for file copies or temporary files.
$checkedDirs = @{}
function Get-InstallAttributes([string]$Path) {
    try { $attrs = [IO.File]::GetAttributes($Path) }
    catch [IO.FileNotFoundException] { return $null }
    catch [IO.DirectoryNotFoundException] { return $null }
    if ($attrs -band [IO.FileAttributes]::ReparsePoint) {
        throw ('A link or junction is not an installation destination: ' + $Path)
    }
    return $attrs
}
function Test-InstallDirectory([string]$Path) {
    if (-not $Path -or $checkedDirs[$Path]) { return }
    $parent = [IO.Path]::GetDirectoryName($Path)
    if ($parent) { Test-InstallDirectory $parent }
    $attrs = Get-InstallAttributes $Path
    if ($null -ne $attrs -and -not ($attrs -band [IO.FileAttributes]::Directory)) {
        throw ('Expected a directory: ' + $Path)
    }
    $checkedDirs[$Path] = $true
}
function Test-InstallFile([string]$Path) {
    Test-InstallDirectory ([IO.Path]::GetDirectoryName($Path))
    $attrs = Get-InstallAttributes $Path
    if ($null -ne $attrs -and ($attrs -band [IO.FileAttributes]::Directory)) {
        throw ('Expected a file: ' + $Path)
    }
    return $null -ne $attrs
}
function Get-ContentHash([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hash.ComputeHash($stream)) }
    finally { $hash.Dispose(); $stream.Dispose() }
}
Test-InstallDirectory $Target
$napcat = Join-Path $Target 'napcat'
$genericName = ([string][char]0x5927 + [char]0x80A5 + [char]0x9C7C)
$personaSuffix = ([string][char]0x4EBA + [char]0x8BBE + [char]0x6B63 + [char]0x6587)

function Read-Project([string]$file) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
    try {
        $doc = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($doc -isnot [pscustomobject]) { throw 'expected a JSON object' }
        return $doc
    } catch {
        throw ('Invalid project configuration: ' + $file + '. Repair it before installing.')
    }
}

# Match runtime precedence. Never create another project.json over an existing
# installation's settings, including the older napcat\config location.
$localProject = $null
$projectTarget = Join-Path $Target 'config\project.json'
foreach ($candidate in @((Join-Path $napcat 'config\project.json'), $projectTarget)) {
    if (Test-InstallFile $candidate) {
        $localProject = Read-Project $candidate
        $projectTarget = $candidate
        break
    }
}
$repoProject = Read-Project (Join-Path $Repo 'config\project.json')
if ($QQBackend -and $localProject) {
    $currentBackend = if ($localProject.qqBackend -and $localProject.qqBackend.provider) { [string]$localProject.qqBackend.provider } else { 'napcat' }
    if ($currentBackend -cne $QQBackend) {
        throw 'Existing backend selection is protected. Install code without -QQBackend, load the switching guard, then select the backend on the Components page.'
    }
}
$configuredName = if ($localProject -and $localProject.dataDirName) {
    [string]$localProject.dataDirName
} elseif ($localProject) {
    # An installation with a partial project file still uses the historical runtime default.
    $genericName
} elseif ($repoProject -and $repoProject.dataDirName) {
    [string]$repoProject.dataDirName
} else { $genericName }

if ($DataDir -and $localProject -and $DataDir -cne $configuredName) {
    throw 'DataDir differs from existing project.json. Update that local setting explicitly before installing.'
}
if (-not $localProject -and -not $DataDir -and [IO.Directory]::Exists($napcat)) {
    throw 'Existing napcat folder without project.json. Supply the existing role folder name with -DataDir.'
}
if (-not $DataDir) { $DataDir = $configuredName }

# A data directory is a single child name, never a path outside Target.
if ([string]::IsNullOrWhiteSpace($DataDir) -or $DataDir -in '.', '..', 'napcat', 'snowluma', 'config', '.dsh', '.git', 'node_modules' -or
    [IO.Path]::IsPathRooted($DataDir) -or $DataDir.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
    $DataDir.StartsWith('-') -or $DataDir.EndsWith('.') -or $DataDir.EndsWith(' ') -or
    $DataDir -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)') {
    throw 'DataDir must be a single folder name under Target, distinct from napcat, snowluma and config.'
}
$data = Join-Path $Target $DataDir

# Existing historical persona/identity filenames must not be shadowed by new
# templates. Only a fresh installation gets napcat\persona.md.
$personaTarget = Join-Path $napcat 'persona.md'
foreach ($candidate in @($personaTarget,
    (Join-Path $data ($DataDir + '-' + $personaSuffix + '.md')),
    (Join-Path $napcat ($DataDir + '-' + $personaSuffix + '.md')))) {
    if (Test-InstallFile $candidate) { $personaTarget = $candidate; break }
}

# The package lists every deployable program. Do not pick up local helpers,
# logs or scratch scripts merely because their extensions look familiar.
$map = @()
$manifest = Join-Path $Repo 'config\install-files.json'
if (-not (Test-InstallFile $manifest)) { throw 'Missing program manifest.' }
$programs = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
if ($programs -isnot [array]) { throw 'Expected a program list.' }
foreach ($key in 'server/panel-server.py', 'scripts/project_conf.py', 'scripts/project_conf.ps1',
    'scripts/mind.py', 'scripts/start-all.ps1', 'prompts/groupwatch.prompt.txt', 'panel/panel.html') {
    if ($key -cnotin $programs) { throw ('Program manifest is incomplete: ' + $key) }
}
foreach ($rel in $programs) {
    if ($rel -isnot [string] -or $rel -cnotmatch '^(server|scripts|prompts|panel)/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(py|ps1|cmd|mjs|txt|html|css|js)$') {
        throw 'Invalid program manifest entry.'
    }
    $name = [IO.Path]::GetFileName($rel)
    if ($rel -ceq 'server/panel-server.py') { $name = 'lanya-panel-server.py' }
    if ($rel -ceq 'panel/panel.html') { $name = 'lanya-panel.html' }
    $dest = if ($rel.StartsWith('panel/')) { Join-Path $data ('made\' + $name) } else { Join-Path $napcat $name }
    $map += @{ From = (Join-Path $Repo $rel); To = $dest; Protected = $false }
}
# Ship a real offline browser game, separate from historical solver scripts.
# The fixed source list cannot walk browser profiles or overwrite other works.
foreach ($name in 'index.html', 'game.js', 'app.js') {
    $map += @{ From = (Join-Path $Repo ('games\2048\' + $name)); To = (Join-Path $data ('made\2048\' + $name)); Protected = $false }
}
foreach ($name in 'SKILL.md', 'references\qq.md', 'references\meituan.md') {
    $map += @{ From = (Join-Path $Repo ('skills\lanya-mobile-gui\' + $name));
        To = (Join-Path $Target ('.dsh\skills\lanya-mobile-gui\' + $name)); Protected = $false }
}
$map += @(
    @{ From = (Join-Path $Repo 'config\project.json'); To = $projectTarget; Protected = $true; Project = $true },
    @{ From = (Join-Path $Repo 'docs\persona.example.md'); To = $personaTarget; Protected = $true },
    @{ From = (Join-Path $Repo 'docs\config.example.json'); To = (Join-Path $data 'lanya-config.json'); Protected = $true; Legacy = (Join-Path $data 'dafeiyu-config.json') },
    @{ From = (Join-Path $Repo 'docs\tunables.example.json'); To = (Join-Path $data 'lanya-tunables.json'); Protected = $true; Legacy = (Join-Path $data 'dafeiyu-tunables.json') }
)

$version = (Read-Project (Join-Path $Repo 'package.json')).version
if (-not $version) { throw 'Missing package version.' }
Trace-Install ('dsh-lanya ' + $version)
Trace-Install ('target : ' + $Target)
Trace-Install ('data   : ' + $data)

# Resolve the complete plan before creating a single folder. A release can
# contain both brand-new and updated files in a previously installed workspace.
$destinations = @{}
$plan = @()
$protectedCount = $identical = $skipped = $updates = $copied = 0
$legacyCount = $migrations = 0
foreach ($entry in $map) {
    if (-not (Test-InstallFile $entry.From)) { throw ('Missing package file: ' + $entry.From) }
    if ($destinations.ContainsKey($entry.To)) { throw ('Duplicate destination: ' + $entry.To) }
    $destinations[$entry.To] = $true
    $exists = Test-InstallFile $entry.To
    $legacyExists = $entry.Legacy -and (Test-InstallFile $entry.Legacy)
    if ($legacyExists -and -not $exists) {
        $legacyCount++
        if ($CopyLegacySettings) {
            # The original stays in place. Never merge, print, or replace
            # personal settings, even during an explicitly forced upgrade.
            [void](Read-Project $entry.Legacy)
            $entry.From = $entry.Legacy
            $entry.Migration = $true
            $migrations++
        }
    }
    if ($entry.Protected -and ($exists -or ($legacyExists -and -not $entry.Migration))) {
        Trace-Install ('  protect ' + $entry.To)
        $protectedCount++
        continue
    }
    if ($exists) {
        $entry.Original = Get-ContentHash $entry.To
        if ($entry.Original -ceq (Get-ContentHash $entry.From)) { $identical++; continue }
        if (-not $Force) {
            Trace-Install ('  skip    ' + $entry.To + ' (use -Force to update code)')
            $skipped++
            continue
        }
        if ((Get-InstallAttributes $entry.To) -band [IO.FileAttributes]::ReadOnly) {
            throw ('Read-only program cannot be updated: ' + $entry.To)
        }
        $updates++
    }
    $entry.InputHash = Get-ContentHash $entry.From
    if ($WhatIf) { Trace-Install ('  would   ' + $entry.From + ' -> ' + $entry.To) }
    $plan += $entry
}
$folders = @('made', 'notes', 'diary', 'people', 'memes', 'chats') | ForEach-Object { Join-Path $data $_ }
foreach ($folder in $folders) { Test-InstallDirectory $folder }

# Bind the interactive confirmation to this plan, including program hashes.
# A different source, change of destination or concurrent edit requires review.
$details = @($version, $Target, $DataDir, $QQBackend, [bool]$Force, [bool]$CopyLegacySettings,
    $protectedCount, $identical, $skipped, $updates, $legacyCount)
foreach ($entry in $plan) { $details += @($entry.To, $entry.Original, $entry.InputHash) }
$algorithm = [Security.Cryptography.SHA256]::Create()
try {
    $signature = [Text.Encoding]::UTF8.GetBytes(($details -join [char]0))
    $planId = [BitConverter]::ToString($algorithm.ComputeHash($signature)).Replace('-', '').ToLowerInvariant()
} finally { $algorithm.Dispose() }
if ($ExpectedPlan -and $ExpectedPlan -cne $planId) {
    throw 'Installation plan changed. Check the workspace and run preview again.'
}
if ($skipped -and $Report -and -not $WhatIf) {
    throw 'Choose update mode to avoid a mixed installation.'
}
if (-not $WhatIf) {
    # Stage next to the destination, commit by rename/replace, and retain
    # originals through the last copy. Preserve a separately edited file.
    $id = [Guid]::NewGuid().ToString('N')
    $committed = New-Object System.Collections.Stack
    $stages = New-Object System.Collections.ArrayList
    $checkedDirs = @{}
    try {
        foreach ($folder in $folders) {
            Test-InstallDirectory $folder
            [void][IO.Directory]::CreateDirectory($folder)
        }
        foreach ($entry in $plan) {
            $parent = [IO.Path]::GetDirectoryName($entry.To)
            Test-InstallDirectory $parent
            [void][IO.Directory]::CreateDirectory($parent)
            $stage = $entry.To + '.' + $id + '.new'
            if ($entry.Project) {
                $initialProject = Read-Project $entry.From
                $initialProject | Add-Member -NotePropertyName dataDirName -NotePropertyValue $DataDir -Force
                if ($QQBackend) {
                    if (-not $initialProject.qqBackend) { $initialProject | Add-Member -NotePropertyName qqBackend -NotePropertyValue ([pscustomobject]@{}) }
                    $initialProject.qqBackend | Add-Member -NotePropertyName provider -NotePropertyValue $QQBackend -Force
                }
                $bytes = [Text.Encoding]::UTF8.GetBytes(($initialProject | ConvertTo-Json -Depth 20))
                $stream = [IO.File]::Open($stage, [IO.FileMode]::CreateNew)
                [void]$stages.Add($stage)
                try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
            } else {
                [IO.File]::Copy($entry.From, $stage, $false)
                [void]$stages.Add($stage)
            }
            $entry.Stage = $stage
            $entry.Written = Get-ContentHash $stage
            if (-not $entry.Project -and $entry.Written -cne $entry.InputHash) {
                throw 'Package file changed while staging. Run preview again.'
            }
        }
        $checkedDirs = @{}
        foreach ($entry in $plan) {
            $exists = Test-InstallFile $entry.To
            if ($entry.Original) {
                if (-not $exists -or $entry.Original -cne (Get-ContentHash $entry.To)) {
                    throw 'A destination changed after inspection. Check the workspace before retrying.'
                }
                $entry.Backup = $entry.To + '.' + $id + '.original'
                [IO.File]::Replace($entry.Stage, $entry.To, $entry.Backup)
            } else {
                if ($entry.Migration -and (-not (Test-InstallFile $entry.Legacy) -or
                    $entry.InputHash -cne (Get-ContentHash $entry.Legacy))) {
                    throw 'Original settings changed while staging. Run preview again.'
                }
                if ($exists -or ($entry.Legacy -and -not $entry.Migration -and (Test-InstallFile $entry.Legacy))) {
                    throw 'A destination appeared during installation. Check the workspace before retrying.'
                }
                [IO.File]::Move($entry.Stage, $entry.To)
            }
            $committed.Push($entry)
            $copied++
            Trace-Install ('  copy    ' + $entry.To)
        }
    } catch {
        $failure = $_
        $checkedDirs = @{}
        foreach ($entry in $committed) {
            try {
                if (-not (Test-InstallFile $entry.To) -or $entry.Written -cne (Get-ContentHash $entry.To)) {
                    throw 'Destination changed during rollback.'
                }
                if ($entry.Backup) { [IO.File]::Replace($entry.Backup, $entry.To, $entry.Stage) }
                else { [IO.File]::Delete($entry.To) }
            } catch { Write-Warning ('Check incomplete rollback at ' + $entry.To) }
        }
        throw $failure
    } finally {
        foreach ($stage in $stages) {
            try { if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) } }
            catch { Write-Warning ('Remove leftover stage at ' + $stage) }
        }
    }
    foreach ($entry in $committed) {
        if ($entry.Backup) {
            try { [IO.File]::Delete($entry.Backup) }
            catch { Write-Warning ('Check saved program at ' + $entry.Backup) }
        }
    }
}

if ($Report) {
    [pscustomobject]@{
        plan = $planId; legacy = $legacyCount; migrations = $migrations
        version = $version; preview = [bool]$WhatIf; created = $plan.Count - $updates; updated = $updates
        protected = $protectedCount; unchanged = $identical; skipped = $skipped; copied = $copied; role = $DataDir
    } | ConvertTo-Json -Compress
} else {
    Write-Host ('Plan: {0} new, {1} updated, {2} unchanged, {3} protected, {4} skipped.' -f ($plan.Count - $updates), $updates, $identical, $protectedCount, $skipped)
    if ($legacyCount -and -not $CopyLegacySettings) {
        Write-Host 'Older local settings were preserved. Back up and use -CopyLegacySettings to also populate missing current files.'
    }
    Write-Host ($copied.ToString() + ' file(s) copied. Existing local settings and persona are protected.')
    Write-Host 'Next: read docs/INSTALL.md; configure identity and external dependencies before starting.'
    Write-Host 'Code copying does not restart running processes or update an installed DSH plugin.'
}
