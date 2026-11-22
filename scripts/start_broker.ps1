[CmdletBinding()]
param(
    [string]$Config,
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {
    throw '未找到项目 .venv Python，请先完成第6章环境配置。'
}
$brokerArguments = @('-m', 'src.common.broker')
if ($PSBoundParameters.ContainsKey('Config')) {
    if ([string]::IsNullOrWhiteSpace($Config)) { throw 'Config 不能是空路径。' }
    $brokerArguments += @('--config', $Config)
}
if ($CheckOnly) { $brokerArguments += '--check' }
else { $brokerArguments += '--start' }

$brokerExitCode = 1
Push-Location -LiteralPath $project
try {
    & $python @brokerArguments
    $brokerExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $brokerExitCode
