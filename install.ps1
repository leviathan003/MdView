# mdview installer for Windows (PowerShell 5.1 and 7): private venv, `mdview` command, `cat` for markdown.
# From a checkout: powershell -ExecutionPolicy Bypass -File install.ps1    From the web: irm https://raw.githubusercontent.com/leviathan003/MdView/main/install.ps1 | iex
# Re-running upgrades in place. $env:MDVIEW_REPO overrides the repository URL.
$ErrorActionPreference = 'Stop'
$Repo = if ($env:MDVIEW_REPO) { $env:MDVIEW_REPO } else { 'https://github.com/leviathan003/MdView' }
$App = Join-Path $env:LOCALAPPDATA 'mdview'
function Say($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

$py = $null
foreach ($cmd in 'py -3', 'python', 'python3') {
    $exe, $pre = $cmd.Split(' ', 2)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    try {
        $found = & $exe @($pre | Where-Object { $_ }) -c 'import sys; assert sys.version_info >= (3, 9); print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { $py = "$found".Trim(); break }
    } catch { }
}
if (-not $py) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Say 'Python 3.9+ not found; installing Python 3.12 with winget'
        winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        Write-Host 'Python installed. Open a new PowerShell window and run the installer again.' -ForegroundColor Yellow
        return
    }
    throw 'Python 3.9+ is required: https://www.python.org/downloads/'
}

$Src = $PSScriptRoot
if (-not $Src -or -not (Test-Path (Join-Path $Src 'mdview\cli.py'))) {  # run via irm | iex: fetch the source zip
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('mdview-' + [guid]::NewGuid())
    New-Item -ItemType Directory $tmp | Out-Null
    Say "Downloading $Repo"
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest "$Repo/archive/refs/heads/main.zip" -OutFile "$tmp\src.zip" -UseBasicParsing
    Expand-Archive "$tmp\src.zip" -DestinationPath $tmp
    $Src = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
}

Say "Setting up $App"
New-Item -ItemType Directory -Force $App, "$App\bin" | Out-Null
$vpy = "$App\venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) {
    & $py -m venv "$App\venv"
    if ($LASTEXITCODE) { throw 'Creating the Python venv failed' }
}
& $vpy -m pip install -q --disable-pip-version-check -r "$Src\requirements.txt"
if ($LASTEXITCODE) { throw 'Installing dependencies failed' }
if (Test-Path "$App\mdview") { Remove-Item -Recurse -Force "$App\mdview" }
Copy-Item -Recurse "$Src\mdview" "$App\mdview"
# %LOCALAPPDATA% is expanded when it runs, so non-ASCII user names work
Set-Content -Encoding ascii "$App\bin\mdview.cmd" '@"%LOCALAPPDATA%\mdview\venv\Scripts\python.exe" -I "%LOCALAPPDATA%\mdview\mdview\__main__.py" %*'

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (($userPath -split ';') -notcontains "$App\bin") {
    [Environment]::SetEnvironmentVariable('Path', ((@($userPath, "$App\bin") | Where-Object { $_ }) -join ';'), 'User')
    Say "Added $App\bin to your PATH"
}
$env:Path = "$env:Path;$App\bin"

# `cat` hook. Start-Process keeps the real console, so mdview can tell it is printing to a terminal.
Set-Content -Encoding utf8 "$App\cat.ps1" @'
# mdview: `cat file.md` prints markdown files rendered, inline (`mdview -p`). Only when every argument is an
# existing .md/.markdown file and the output is the console; anything else goes to Get-Content as usual.
Remove-Item Alias:cat -Force -ErrorAction SilentlyContinue
function global:cat {
    $files = @($args | ForEach-Object { "$_" })
    $md = $files.Count -gt 0 -and -not ($files | Where-Object {
        $_ -like '-*' -or $_ -notmatch '\.(md|markdown)$' -or -not (Test-Path -LiteralPath $_ -PathType Leaf) })
    if ($md -and $MyInvocation.PipelinePosition -eq $MyInvocation.PipelineLength -and -not [Console]::IsOutputRedirected) {
        $app = Join-Path $env:LOCALAPPDATA 'mdview'
        $argv = @('-I', "`"$app\mdview\__main__.py`"", '-p') + @($files | ForEach-Object { "`"$((Resolve-Path -LiteralPath $_).Path)`"" })
        Start-Process -FilePath "$app\venv\Scripts\python.exe" -ArgumentList $argv -NoNewWindow -Wait
    } else {
        Get-Content @args
    }
}
'@
$docs = [Environment]::GetFolderPath('MyDocuments')
foreach ($prof in "$docs\WindowsPowerShell\profile.ps1", "$docs\PowerShell\profile.ps1") {
    New-Item -ItemType Directory -Force (Split-Path $prof) | Out-Null
    if (-not (Test-Path $prof) -or -not (Select-String -LiteralPath $prof -SimpleMatch 'mdview\cat.ps1' -Quiet)) {
        Add-Content -LiteralPath $prof ("`n" + '. "$env:LOCALAPPDATA\mdview\cat.ps1"  # mdview')
        Say "Added the cat hook to $prof"
    }
}
# Profiles only load when scripts are allowed; RemoteSigned for this user is the usual setting.
$cu = Get-ExecutionPolicy -Scope CurrentUser
$lm = Get-ExecutionPolicy -Scope LocalMachine
if ($cu -eq 'Undefined' -and $lm -in 'Undefined', 'Restricted', 'AllSigned') {
    try { Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force; Say 'Set execution policy to RemoteSigned for your user (needed for the profile hook)' }
    catch { Write-Warning "Could not change the execution policy; the cat hook needs: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned" }
}

& $vpy -I "$App\mdview\__main__.py" --selftest | Out-Null
if ($LASTEXITCODE) { throw "Self-test failed; run: mdview --selftest" }
Say "Installed mdview $(& $vpy -I "$App\mdview\__main__.py" --version). Open a new terminal, then:"
Write-Host '    mdview README.md    # interactive viewer: TOC, clickable links, images, math, mermaid'
Write-Host '    cat README.md       # prints markdown files rendered, right here; anything else is the usual cat'
