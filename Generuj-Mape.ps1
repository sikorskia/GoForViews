[CmdletBinding()]
param(
    [Parameter(Position=0)][ValidateNotNullOrEmpty()][string]$Miejsce = 'Tuchow',
    [Parameter(Position=1)][ValidateRange(0.1, 100)][double]$Promien = 10,
    [ValidateRange(-90,90)][double]$Lat,
    [ValidateRange(-180,180)][double]$Lon,
    [ValidateRange(5,100)][int]$Zasieg = 5,
    [ValidateSet('srtm','hybrid','classic')][string]$Model = 'srtm',
    [switch]$Offline,
    [switch]$BezOtwierania
)
$ErrorActionPreference = 'Stop'
if ($PSBoundParameters.ContainsKey('Lat') -xor $PSBoundParameters.ContainsKey('Lon')) {
    throw 'Podaj razem -Lat i -Lon.'
}
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$culture = [Globalization.CultureInfo]::InvariantCulture
$options = @('generuj', $Miejsce, '--promien', $Promien.ToString($culture),
    '--drogi', 'wszystkie', '--zasieg', $Zasieg, '--model', $Model, '--json')
if ($PSBoundParameters.ContainsKey('Lat')) {
    $options += @('--lat', $Lat.ToString($culture), '--lon', $Lon.ToString($culture))
}
if ($Offline) { $options += '--offline' }
Push-Location -LiteralPath $PSScriptRoot
try {
    $raw = & $python -X utf8 widoki.py @options
    if ($LASTEXITCODE -ne 0) { throw "Nie udalo sie wygenerowac analizy. $raw" }
    $result = $raw | ConvertFrom-Json
    Write-Host "Pobrania: $($result.downloads)   Nowe obliczenia: $($result.new)   Z cache: $($result.cached)"
    $label = $Miejsce -replace '[^\p{L}\p{N}._-]', '_'
    $file = "$label-$($Promien.ToString($culture))km-$($result.id.Substring(0,10)).html"
    $temp = [guid]::NewGuid().ToString() + '.html'
    $extras = @()
    if (-not $Offline) { $extras += '--miejscowosci' }
    $export = & $python -X utf8 widoki.py eksport $result.id $temp --podklad --json @extras
    if ($LASTEXITCODE -ne 0) { throw "Blad eksportu HTML. $export" }
    $path = Join-Path $PSScriptRoot $file
    Move-Item -LiteralPath $temp -Destination $path -Force
    Write-Output $path
    if (-not $BezOtwierania) { Invoke-Item -LiteralPath $path }
} finally {
    Pop-Location
}
