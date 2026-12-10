param([string]$Kalamar, [string]$StateDir = (Join-Path $env:LOCALAPPDATA 'Kalamar-Nextendo'),
      [switch]$NoShortcut, [switch]$NoLaunch)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
function Select-File($title, $filter, $suggested) {
    if ($suggested -and (Test-Path -LiteralPath $suggested -PathType Leaf)) { return $suggested }
    $dialog = New-Object Windows.Forms.OpenFileDialog
    $dialog.Title = $title
    $dialog.Filter = $filter
    try {
        if ($dialog.ShowDialog() -ne 'OK') { throw 'Setup cancelled.' }
        return $dialog.FileName
    } finally { $dialog.Dispose() }
}
function Publish-File($source, $destination) {
    $next = "$destination.new"
    Copy-Item -LiteralPath $source -Destination $next -Force
    if ([IO.File]::Exists($destination)) { [IO.File]::Replace($next, $destination, "$destination.previous") }
    else { [IO.File]::Move($next, $destination) }
}
try {
    if (!$Kalamar) {
        $picker = New-Object Windows.Forms.FolderBrowserDialog
        $picker.Description = 'Kalamar-Nextendo: select your Kalamar game installation (contains tools and work).'
        $picker.ShowNewFolderButton = $false
        try {
            if ($picker.ShowDialog() -ne 'OK') { exit 0 }
            $Kalamar = $picker.SelectedPath
        } finally { $picker.Dispose() }
    }
    $Kalamar = (Resolve-Path -LiteralPath $Kalamar).Path
    $candidates = @($Kalamar, (Join-Path $Kalamar 'Build'))
    if ((Split-Path (Split-Path $Kalamar -Parent) -Leaf) -eq 'work') {
        $candidates += (Split-Path (Split-Path $Kalamar -Parent) -Parent)
    }
    $Kalamar = $candidates | Where-Object {Test-Path -LiteralPath (Join-Path $_ 'tools/python/python.exe')} | Select-Object -First 1
    if (!$Kalamar) { throw 'Select the Kalamar game installation containing tools/python/python.exe and work.' }
    foreach ($required in 'tools/bin/ninja.exe','tools/llvm/bin/clang.exe','tools/deps','work/xlate/totk_xlate.exe') {
        if (!(Test-Path -LiteralPath (Join-Path $Kalamar $required))) { throw "Missing Kalamar component: $required" }
    }
    $version = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'VERSION')).Trim()
    if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid edition version.' }
    [IO.Directory]::CreateDirectory($StateDir) | Out-Null
    $guard = [IO.File]::Open((Join-Path $StateDir 'setup.lock'),'OpenOrCreate','ReadWrite','None')
    $editions = [IO.Directory]::CreateDirectory((Join-Path $StateDir 'editions')).FullName
    $dest = Join-Path $editions $version
    if (!(Test-Path -LiteralPath $dest)) {
        $stage = Join-Path $editions ([Guid]::NewGuid().ToString('N'))
        [IO.Directory]::CreateDirectory($stage) | Out-Null
        foreach ($name in 'engine','bridge','vendor','resources','kit','Kalamar-Nextendo.exe','Kalamar-Nextendo.ico','prepare.py','engine-revision','VERSION','Start.ps1','Setup.ps1','LICENSE','README.md') {
            Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $stage -Recurse
        }
    } else { $stage = $dest }
    $gameRelease = Get-Content -LiteralPath (Join-Path $stage 'bridge/game-version.json') -Raw | ConvertFrom-Json
    $gameVersion = $gameRelease.version
    $prepareArgs = @('-E','-s','-B','-u', (Join-Path $stage 'prepare.py'), $Kalamar)
    $activeVersion = Join-Path $StateDir 'version.txt'
    if (Test-Path -LiteralPath $activeVersion) {
        $installed = (Get-Content -LiteralPath $activeVersion -Raw).Trim()
        if ($installed -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid installed edition version.' }
        $receipt = Get-Content -LiteralPath (Join-Path $editions "$installed/installation.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        if (!$receipt.profile) { throw 'The installed edition has no player profile on record.' }
        $prepareArgs += '--previous-profile', $receipt.profile
    } elseif (!(Test-Path -LiteralPath (Join-Path $Kalamar 'nextendo-community/profile'))) {
        $games = Get-ChildItem -LiteralPath (Join-Path $Kalamar 'work') -Directory -Filter 'splatoon3-*'
        :profiles foreach ($relative in 'qa-profile','userdata/profile') {
            foreach ($game in $games) {
                $candidate = Join-Path $game.FullName $relative
                $uidPath = Join-Path $candidate 'account.uid'
                if (!(Test-Path -LiteralPath $uidPath -PathType Leaf)) { continue }
                $uid = [IO.File]::ReadAllBytes($uidPath)
                if ($uid.Length -ne 16) { continue }
                [array]::Reverse($uid)
                $slot = [BitConverter]::ToString($uid).Replace('-','').ToLowerInvariant()
                if (!(Test-Path -LiteralPath (Join-Path $candidate "save/$slot/save.dat") -PathType Leaf)) { continue }
                $choice = [Windows.Forms.MessageBox]::Show("Import this saved character into Kalamar-Nextendo?`n`n$candidate`n`nClose the game before importing. Choose No to skip this save.", 'Kalamar-Nextendo', 'YesNoCancel')
                if ($choice -eq 'Cancel') { throw 'Setup cancelled.' }
                if ($choice -eq 'Yes') {
                    $prepareArgs += '--import-profile', $candidate
                    break profiles
                }
            }
        }
    }
    if (!(Test-Path (Join-Path $Kalamar "work/splatoon3-$gameVersion/exefs/main")) -and !(Test-Path (Join-Path $Kalamar "nextendo-community/game-$gameVersion/exefs/main"))) {
        $manifest = Join-Path $Kalamar 'kalamar-install.json'
        $install = if (Test-Path -LiteralPath $manifest) { Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json }
        $prepareArgs += '--base', (Select-File 'Select your Splatoon 3 base game' 'NSP|*.nsp' $install.base_nsp)
        $savedUpdate = if ($install.target -eq $gameRelease.target) { $install.update_nsp }
        $prepareArgs += '--update', (Select-File "Select your Splatoon 3 $gameVersion update" 'NSP|*.nsp' $savedUpdate)
        $prepareArgs += '--keys', (Select-File 'Select your keys file' 'Keys|*.keys|All files|*.*' $install.prod_keys)
    }
    Write-Host 'Preparing your local game. The first installation may take several minutes.'
    & (Join-Path $Kalamar 'tools/python/python.exe') @prepareArgs
    if ($LASTEXITCODE -ne 0) { throw 'The game could not be prepared. See the setup output above.' }
    if ($stage -ne $dest) { [IO.Directory]::Move($stage,$dest) }
    $settings = Join-Path $StateDir 'launcher-data/config.json'
    $official = Join-Path $Kalamar 'kalamar-install.json'
    if (!(Test-Path -LiteralPath $settings) -and (Test-Path -LiteralPath $official)) {
        $target = (Get-Content -LiteralPath $official -Raw -Encoding UTF8 | ConvertFrom-Json).target
        $game = Get-ChildItem -LiteralPath (Join-Path $Kalamar 'work') -Directory -Filter 'splatoon3-*' | Where-Object {
            $info = Join-Path $_.FullName 'lift/target.json'
            (Test-Path -LiteralPath $info) -and (Test-Path -LiteralPath (Join-Path $_.FullName 'build/splat3.exe')) -and
                (Get-Content -LiteralPath $info -Raw | ConvertFrom-Json).target -eq $target
        } | Select-Object -First 1
        if ($game) {
            [IO.Directory]::CreateDirectory((Split-Path $settings)) | Out-Null
            [IO.File]::WriteAllText($settings, (@{root=$game.FullName} | ConvertTo-Json))
        }
    }
    Publish-File (Join-Path $dest 'Start.ps1') (Join-Path $StateDir 'Start.ps1')
    Publish-File (Join-Path $dest 'Kalamar-Nextendo.ico') (Join-Path $StateDir 'Kalamar-Nextendo.ico')
    $pointer = Join-Path $StateDir 'version.txt'
    Publish-File (Join-Path $dest 'VERSION') $pointer
    if (!$NoShortcut) {
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'Kalamar-Nextendo.lnk'))
        $link.TargetPath = Join-Path $PSHOME 'powershell.exe'
        $link.Arguments = '-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $StateDir 'Start.ps1') + '"'
        $link.IconLocation = (Join-Path $StateDir 'Kalamar-Nextendo.ico') + ',0'
        $link.WorkingDirectory = $StateDir
        $link.Save()
    }
    if (!$NoLaunch) { Start-Process -FilePath (Join-Path $dest 'Kalamar-Nextendo.exe') -WorkingDirectory $dest }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally { if ($guard) { $guard.Dispose() } }
