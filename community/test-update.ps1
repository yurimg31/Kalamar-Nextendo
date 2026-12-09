# Exercise the actual desktop entry point with a local release and no GitHub requests.
$ErrorActionPreference = 'Stop'
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
$fixture = Join-Path $tempRoot ('klm-update-' + [Guid]::NewGuid().ToString('N'))
$old = Join-Path $fixture 'editions/0.1.0'
$source = Join-Path $fixture 'payload'
[IO.Directory]::CreateDirectory($old) | Out-Null
[IO.Directory]::CreateDirectory($source) | Out-Null
try {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Start.ps1') -Destination $fixture
    [IO.File]::WriteAllText((Join-Path $old 'installation.json'),'{"kalamar":"C:\\fixture"}')
    [IO.File]::WriteAllText((Join-Path $fixture 'version.txt'),'0.1.0')
    [IO.File]::WriteAllText((Join-Path $source 'VERSION'),'0.1.1')
    [IO.File]::WriteAllText((Join-Path $source 'Setup.ps1'), @'
param($Kalamar,$StateDir,[switch]$NoLaunch)
if (!$NoLaunch -or $Kalamar -ne 'C:\fixture') { exit 1 }
[IO.File]::WriteAllText((Join-Path $StateDir 'version.txt'),'0.1.1')
'@)
    $archive = Join-Path $fixture 'edition.zip'
    Compress-Archive -Path "$source/*" -DestinationPath $archive
    $asset = @{ name='Kalamar-Nextendo-Windows-x64.zip'; digest=('sha256:' + ('0' * 64));
                browser_download_url='https://github.com/yurimg31/Kalamar-Nextendo/releases/download/nextendo-v0.1.1/Kalamar-Nextendo-Windows-x64.zip' }
    function Invoke-RestMethod { @(@{tag_name='nextendo-v0.1.1'; draft=$false; assets=@($asset)}) }
    function Invoke-WebRequest { param([switch]$UseBasicParsing,$Uri,$OutFile,$TimeoutSec) Copy-Item -LiteralPath $archive -Destination $OutFile }
    $witness = Join-Path $fixture 'launched.txt'
    function Start-Process { param($FilePath,$WorkingDirectory) [IO.File]::WriteAllText($witness, [IO.Path]::GetFullPath($FilePath)) }
    & (Join-Path $fixture 'Start.ps1')
    if ([IO.File]::ReadAllText($witness) -ne [IO.Path]::GetFullPath((Join-Path $old 'Kalamar-Nextendo.exe'))) { throw 'Corrupt release replaced the installed edition' }
    $asset.digest = 'sha256:' + (Get-FileHash $archive).Hash.ToLowerInvariant()
    & (Join-Path $fixture 'Start.ps1')
    if ([IO.File]::ReadAllText($witness) -ne [IO.Path]::GetFullPath((Join-Path $fixture 'editions/0.1.1/Kalamar-Nextendo.exe'))) { throw 'Verified update was not selected' }
    'Desktop updater passed rollback and promotion checks.'
} finally {
    if ([IO.Path]::GetFullPath($fixture).StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path $fixture -Leaf) -match '^klm-update-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $fixture -Recurse -Force
    }
}
