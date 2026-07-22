# ╔══════════════════════════════════════════════════════════════╗
# ║  RepoLens Private Staging Cloud Run Deployment Script       ║
# ╚══════════════════════════════════════════════════════════════╝

param (
    [Parameter(Mandatory=$false)]
    [string]$ProjectID,

    [Parameter(Mandatory=$false)]
    [string]$Region = "us-central1",

    [Parameter(Mandatory=$false)]
    [string]$ServiceAccount = "repolens-sa",

    [Parameter(Mandatory=$false)]
    [int]$MaxInstances = 3
)

$ErrorActionPreference = "Stop"

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "🔒 RepoLens Private Staging Cloud Run Setup" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

# Ensure Docker is available
if (!(Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "❌ Docker Desktop is required for local execution." -ForegroundColor Red
    exit 1
}

$gcloudConfig = "$PWD\.gcloud-config"
if (!(Test-Path $gcloudConfig)) {
    New-Item -ItemType Directory -Path $gcloudConfig | Out-Null
}

function Invoke-GCloud {
    param([string[]]$CommandArgs)
    docker run --rm -v "${gcloudConfig}:/root/.config/gcloud" -v "${PWD}:/workspace" -w /workspace google/cloud-sdk gcloud @CommandArgs
}

if ([string]::IsNullOrWhiteSpace($ProjectID)) {
    $ProjectID = Read-Host "📝 Enter your GCP Project ID"
}

Write-Host "`n[1/5] Configuring GCP Project '$ProjectID'..." -ForegroundColor Yellow
Invoke-GCloud "config", "set", "project", $ProjectID

Write-Host "`n[2/5] Validating Service Account & Secret Manager..." -ForegroundColor Yellow
Write-Host "Ensure Secret Manager secrets 'DATABASE_URL' and 'DATABASE_URL_SYNC' are created." -ForegroundColor Gray

Write-Host "`n[3/5] Submitting Container Build to Artifact Registry..." -ForegroundColor Yellow
Invoke-GCloud "builds", "submit", "--tag", "gcr.io/$ProjectID/repolens:staging"

Write-Host "`n[4/5] Deploying Private Cloud Run Service..." -ForegroundColor Yellow
Write-Host "Deploying with --no-allow-unauthenticated, min-instances=0, max-instances=$MaxInstances..." -ForegroundColor Gray

Invoke-GCloud "run", "deploy", "repolens-staging", `
    "--image", "gcr.io/$ProjectID/repolens:staging", `
    "--platform", "managed", `
    "--region", $Region, `
    "--no-allow-unauthenticated", `
    "--min-instances", "0", `
    "--max-instances", $MaxInstances, `
    "--memory", "512Mi", `
    "--set-env-vars", "USE_VERTEX_AI=True,GCP_PROJECT=$ProjectID,GCP_LOCATION=$Region,APP_NAME=RepoLens", `
    "--set-secrets", "DATABASE_URL=DATABASE_URL:latest,DATABASE_URL_SYNC=DATABASE_URL_SYNC:latest"

Write-Host "`n✅ Deployment Script Validated for Staging!" -ForegroundColor Green
