param(
    [string]$InstallerPath = 'C:\Users\MO85\Desktop\OpenCode Desktop Installer (1).exe',
    [string]$TargetRoot = 'D:\Pro',
    [switch]$SkipInstall
)

$ErrorActionPreference = 'Stop'

function Write-Section($text) {
    Write-Host "`n=== $text ===" -ForegroundColor Cyan
}

function Ensure-Dir($path) {
    if (-not (Test-Path -LiteralPath $path)) {
        New-Item -ItemType Directory -Path $path -Force | Out-Null
    }
}

function Copy-IfExists($source, $destRoot) {
    if (Test-Path -LiteralPath $source) {
        $leaf = Split-Path $source -Leaf
        $dest = Join-Path $destRoot $leaf
        Write-Host "Copying: $source -> $dest"
        robocopy $source $dest /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        return [pscustomobject]@{ Source = $source; Destination = $dest; Status = 'copied' }
    }
    return [pscustomobject]@{ Source = $source; Destination = $null; Status = 'missing' }
}

$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupRoot = Join-Path $TargetRoot "OpenCode-Migration-Backup-$timestamp"
$programTarget = Join-Path $TargetRoot 'OpenCode'
$reportPath = Join-Path $backupRoot 'migration-report.txt'

Write-Section 'Preparing target folders'
Ensure-Dir $TargetRoot
Ensure-Dir $backupRoot
Ensure-Dir $programTarget

Write-Section 'Collecting legacy data paths'
$paths = @(
    'C:\Users\MO85\AppData\Local\Programs\@opencode-aidesktop',
    'C:\Users\MO85\AppData\Local\@opencode-aidesktop',
    'C:\Users\MO85\AppData\Roaming\@opencode-aidesktop',
    'C:\Users\MO85\AppData\Local\OpenCode',
    'C:\Users\MO85\AppData\Roaming\OpenCode',
    'C:\Users\MO85\.sorin',
    'C:\Users\MO85\.config'
)

$results = foreach ($p in $paths) { Copy-IfExists $p $backupRoot }

Write-Section 'Searching additional OpenCode folders'
$extraMatches = @()
$searchRoots = @($env:LOCALAPPDATA, $env:APPDATA)
foreach ($root in $searchRoots) {
    if (Test-Path -LiteralPath $root) {
        $extraMatches += Get-ChildItem -LiteralPath $root -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match 'open|opencode' } |
            Select-Object FullName, Name
    }
}

$extraMatches | Format-Table -AutoSize | Out-String | Tee-Object -FilePath $reportPath -Append | Out-Null

if (-not $SkipInstall) {
    Write-Section 'Checking installer'
    if (-not (Test-Path -LiteralPath $InstallerPath)) {
        throw "Installer not found: $InstallerPath"
    }

    Write-Section 'Launching installer'
    Write-Host 'The installer will open. If it allows custom path selection, choose:' -ForegroundColor Yellow
    Write-Host "  $programTarget" -ForegroundColor Green
    Write-Host 'Complete the installation, then return to this script window.' -ForegroundColor Yellow

    Start-Process -FilePath $InstallerPath
    Read-Host 'Press Enter after the installation has fully completed'
}
else {
    Write-Section 'Installation skipped by flag'
}

Write-Section 'Post-install guidance'
$guidance = @(
    "1. Launch OpenCode once from the new installation path, then close it.",
    "2. Compare any newly created AppData folders with the backup under:",
    "   $backupRoot",
    "3. Restore only user data folders first: settings, local storage, session data, IndexedDB, databases.",
    "4. Avoid overwriting updater/runtime binaries unless the app fails without them.",
    "5. If activation or memory does not return, use the backup to restore the matching Roaming/Local data folders."
)
$guidanceText = $guidance -join "`r`n"
$guidanceText | Tee-Object -FilePath $reportPath -Append | Out-Null

Write-Section 'Summary'
$results | Format-Table -AutoSize
Write-Host "Report saved to: $reportPath" -ForegroundColor Green
Write-Host "Program target: $programTarget" -ForegroundColor Green
Write-Host "Backup root: $backupRoot" -ForegroundColor Green
