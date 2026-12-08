# Starts the CVO dashboard on the LAN, detached from any console.
# Reads the Insights key from .insights-key (git-ignored) so it never appears on a command line.
$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $dir
if (Test-Path ".insights-key") {
    $env:INSIGHTS_API_KEY = (Get-Content ".insights-key" -Raw).Trim()
}
$py = "C:\Users\Administrator\AppData\Local\Programs\Python\Python315\python.exe"
& $py server.py --lan --port 80 *>> "server.log"
