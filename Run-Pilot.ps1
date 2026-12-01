[CmdletBinding()]
param(
    [string] $OutputDirectory = $PSScriptRoot,
    [string] $RuntimeDirectory = (Join-Path $PSScriptRoot 'bin')
)

$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'src\reproduce.py'
$runnerArgs = @('-B', $runner, '--output-directory', $OutputDirectory, '--runtime-directory', $RuntimeDirectory)
$checkVersion = 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'

$launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
if ($launcher) {
    & $launcher.Source -3 -c $checkVersion
    if ($LASTEXITCODE -eq 0) {
        & $launcher.Source -3 @runnerArgs
        exit $LASTEXITCODE
    }
}

$python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue
if ($python) {
    & $python.Source -c $checkVersion
    if ($LASTEXITCODE -eq 0) {
        & $python.Source @runnerArgs
        exit $LASTEXITCODE
    }
}

throw 'Python 3.11 or newer is required to run the Windows pilot.'
