# Start the independent React workbench and API with the configured real chat service.
param(
  [int]$Port,
  [string]$DataDir,
  [int]$MaxRequests,
  [switch]$BuildFrontend
)

$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'Start-TemporalMemory-Next.ps1') -Live @PSBoundParameters
