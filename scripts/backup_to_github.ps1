<#
.SYNOPSIS
    Safely back up the GCD Contributor Workbench repository to GitHub (origin/main).
    Windows PowerShell 5.1 compatible.
.DESCRIPTION
    Verifies git status, refuses to stage or push .env, *.db, *.sqlite, *.sqlite3,
    data/, uploads/, or suspected API keys, commits staged changes, and pushes to origin/main.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$CommitMessage = "",
    [string]$Remote = "origin",
    [string]$Branch = "main"
)

$ErrorActionPreference = "Stop"

function Test-ForbiddenPath {
    param([string]$Path)
    if ($Path -match '(^|[\\/])\.env\.example$') {
        return $false
    }
    if ($Path -match '(^|[\\/])\.env($|\.)' -or
        $Path -match '\.(db|sqlite|sqlite3)$' -or
        $Path -match '^(data|uploads)[\\/]') {
        return $true
    }
    return $false
}

function Test-SuspectedSecretContent {
    param([string]$FilePath)
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        return $false
    }
    if ($FilePath -match '(^|[\\/])(scripts|\.github)[\\/]' -or
        $FilePath -match '(^|[\\/])backend[\\/]tests[\\/]') {
        return $false
    }
    $content = Get-Content -LiteralPath $FilePath -Raw -ErrorAction SilentlyContinue
    if ([string]::IsNullOrEmpty($content)) {
        return $false
    }
    $patterns = @(
        'AIza[0-9A-Za-z_-]{20,}',
        'ghp_[0-9A-Za-z]{20,}',
        'sk-[0-9A-Za-z]{20,}',
        'GEMINI_API_KEY\s*=\s*["'']?[0-9A-Za-z_-]{12,}'
    )
    foreach ($pattern in $patterns) {
        if ($content -cmatch $pattern) {
            return $true
        }
    }
    return $false
}

# Ensure we are inside a git repository
git rev-parse --is-inside-work-tree | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Not inside a git repository."
    exit 1
}

# Check already-tracked files for forbidden entries
$trackedFiles = git ls-files
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to list tracked files."
    exit 1
}
foreach ($tracked in $trackedFiles) {
    if (Test-ForbiddenPath -Path $tracked) {
        Write-Error "Refusing to proceed: forbidden file is tracked by git: $tracked"
        exit 1
    }
}

# Inspect working tree status
$statusLines = git status --porcelain
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to read git status."
    exit 1
}

if (-not $statusLines) {
    Write-Host "Working tree is clean. Nothing to commit."
    exit 0
}

$candidateFiles = @()
foreach ($line in $statusLines) {
    if ($line.Length -lt 4) { continue }
    $pathPart = $line.Substring(3).Trim()
    if ($pathPart -match ' -> ') {
        $pathPart = ($pathPart -split ' -> ')[-1].Trim()
    }
    $pathPart = $pathPart.Trim('"')

    if (Test-ForbiddenPath -Path $pathPart) {
        Write-Error "Refusing to stage/push forbidden file: $pathPart"
        exit 1
    }
    if (Test-SuspectedSecretContent -FilePath $pathPart) {
        Write-Error "Refusing to stage/push suspected API key in file: $pathPart"
        exit 1
    }
    $candidateFiles += $pathPart
}

if ([string]::IsNullOrWhiteSpace($CommitMessage)) {
    $timestamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    $CommitMessage = "backup: automated workbench snapshot ($timestamp)"
}

if ($DryRun) {
    Write-Host "[DRY RUN] Safety checks passed for $($candidateFiles.Count) file(s):"
    foreach ($f in $candidateFiles) {
        Write-Host "  - $f"
    }
    Write-Host "[DRY RUN] Would run: git add -A; git commit -m `"$CommitMessage`"; git push $Remote $Branch"
    exit 0
}

git add -A
if ($LASTEXITCODE -ne 0) {
    Write-Error "git add failed."
    exit 1
}

git commit -m $CommitMessage
if ($LASTEXITCODE -ne 0) {
    Write-Error "git commit failed."
    exit 1
}

git push $Remote $Branch
if ($LASTEXITCODE -ne 0) {
    Write-Error "git push failed."
    exit 1
}

Write-Host "Backup successfully pushed to $Remote/$Branch."
