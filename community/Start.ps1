# Desktop entry point. A failed check or setup leaves the current edition playable.
$ErrorActionPreference = 'Stop'
$state = $PSScriptRoot
function Current-Version {
    $v = (Get-Content -LiteralPath (Join-Path $state 'version.txt') -Raw).Trim()
    if ($v -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid installed edition.' }
    return $v
}
function Update-Edition($installed) {
    $marker = Join-Path $state 'last-check.txt'
    if ((Test-Path -LiteralPath $marker) -and (Get-Item -LiteralPath $marker).LastWriteTimeUtc -gt [DateTime]::UtcNow.AddHours(-12)) { return }
    $api = 'https://api.github.com/repos/yurimg31/Kalamar-Nextendo/releases'
    $headers = @{'User-Agent'='Kalamar-Nextendo';'Accept'='application/vnd.github+json'}
    $releases = Invoke-RestMethod -Uri "$api`?per_page=30" -Headers $headers -TimeoutSec 5
    $release = $releases | Where-Object { !$_.draft -and $_.tag_name -match '^nextendo-v\d+\.\d+\.\d+$' } |
        Sort-Object { [version]$_.tag_name.Substring(10) } -Descending | Select-Object -First 1
    if ($release -and [version]$release.tag_name.Substring(10) -gt [version]$installed) {
        $asset = @($release.assets | Where-Object name -eq 'Kalamar-Nextendo-Windows-x64.zip')
        $url = "https://github.com/yurimg31/Kalamar-Nextendo/releases/download/$($release.tag_name)/Kalamar-Nextendo-Windows-x64.zip"
        if ($asset.Count -ne 1 -or $asset[0].browser_download_url -cne $url -or $asset[0].digest -notmatch '^sha256:[a-f0-9]{64}$') { throw 'Release asset failed verification.' }
        $temp = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'))
        [IO.Directory]::CreateDirectory($temp) | Out-Null
        try {
            $zip = Join-Path $temp 'edition.zip'
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip -TimeoutSec 180
            if (('sha256:' + (Get-FileHash $zip -Algorithm SHA256).Hash.ToLowerInvariant()) -cne $asset[0].digest) { throw 'Download digest mismatch.' }
            Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $temp 'package')
            $package = Join-Path $temp 'package'
            if ((Get-Content -LiteralPath (Join-Path $package 'VERSION') -Raw).Trim() -cne $release.tag_name.Substring(10)) { throw 'Edition version mismatch.' }
            $receipt = Get-Content -LiteralPath (Join-Path $state "editions/$installed/installation.json") -Raw -Encoding UTF8 | ConvertFrom-Json
            & (Join-Path $PSHOME 'powershell.exe') -NoProfile -ExecutionPolicy Bypass -File (Join-Path $package 'Setup.ps1') -Kalamar $receipt.kalamar -StateDir $state -NoLaunch
            if ($LASTEXITCODE -ne 0) { throw 'Setup failed; keeping the installed edition.' }
        } finally {
            $root = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
            if ([IO.Path]::GetFullPath($temp).StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path -Leaf $temp) -match '^[a-f0-9]{32}$') { Remove-Item -LiteralPath $temp -Recurse -Force }
        }
    }
    [IO.File]::WriteAllText($marker, [DateTime]::UtcNow.ToString('o'))
}
try { Update-Edition (Current-Version) }
catch { [IO.File]::WriteAllText((Join-Path $state 'update.log'), $_.Exception.Message) }
$app = Join-Path $state ('editions/' + (Current-Version))
Start-Process -FilePath (Join-Path $app 'Kalamar-Nextendo.exe') -WorkingDirectory $app
