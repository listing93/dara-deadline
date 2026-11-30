# 部署 DARA（DynamoDB + Lambda + API Gateway + EventBridge + 網頁）
# 用法（在專案根目錄的 PowerShell）：
#   .\infra\deploy.ps1                    # 第一次部署 / 更新程式碼
#   .\infra\deploy.ps1 -NoCloudFront      # 新帳號 CloudFront 還沒開通時用（網頁改在本機開）
# 需要：AWS CLI v2、Python、已執行 aws sso login --profile <profile>
param(
  [switch]$NoCloudFront,
  [string]$StackName = "dara"
)
$ErrorActionPreference = "Stop"
# 範本裡有中文註解；繁中 Windows 預設用 cp950 讀檔會失敗，所以指定 UTF-8
$env:AWS_CLI_FILE_ENCODING = "UTF-8"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Read-DaraConfig { Get-Content "$Root\config.json" -Raw -Encoding UTF8 | ConvertFrom-Json }
function Save-DaraConfig($cfg) {
  $json = $cfg | ConvertTo-Json -Depth 6
  [IO.File]::WriteAllText("$Root\config.json", $json, (New-Object Text.UTF8Encoding $false))
}
function Invoke-Aws {
  $argsList = @($args) + @("--region", $cfg.region)
  if ($cfg.profile) { $argsList += @("--profile", $cfg.profile) }
  $out = & aws @argsList
  if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') 失敗" }
  return $out
}

if (-not (Test-Path "$Root\config.json")) { throw "找不到 config.json，請先複製 config.example.json 並填好" }
$cfg = Read-DaraConfig
foreach ($k in "region", "farm_id", "queue_id") {
  if (-not $cfg.$k -or "$($cfg.$k)" -like "*請填入*") { throw "config.json 的 $k 還沒填" }
}

# 1) 打包 Lambda 程式碼（dara + common + 最新版 boto3）
Write-Host "== 1/5 打包 Lambda ==" -ForegroundColor Cyan
$build = "$Root\build\lambda"
if (Test-Path "$Root\build") { Remove-Item "$Root\build" -Recurse -Force }
New-Item -ItemType Directory -Force $build | Out-Null
Copy-Item "$Root\common" "$build\common" -Recurse
Copy-Item "$Root\dara" "$build\dara" -Recurse
Get-ChildItem $build -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
python -m pip install --quiet --disable-pip-version-check --upgrade boto3 -t $build
if ($LASTEXITCODE -ne 0) { throw "pip install boto3 失敗" }

# 2) 放部署檔的 S3 bucket
Write-Host "== 2/5 準備部署用 S3 bucket ==" -ForegroundColor Cyan
$account = (Invoke-Aws sts get-caller-identity --query Account --output text).Trim()
$artifacts = "dara-artifacts-$account-$($cfg.region)"
$profileArgs = @(); if ($cfg.profile) { $profileArgs = @("--profile", $cfg.profile) }
$ErrorActionPreference = "Continue"
& aws s3api head-bucket --bucket $artifacts --region $cfg.region @profileArgs 2>$null | Out-Null
$exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = "Stop"
if (-not $exists) {
  if ($cfg.region -eq "us-east-1") { Invoke-Aws s3api create-bucket --bucket $artifacts | Out-Null }
  else { Invoke-Aws s3api create-bucket --bucket $artifacts --create-bucket-configuration "LocationConstraint=$($cfg.region)" | Out-Null }
  Write-Host "已建立 $artifacts"
}

# 3) API token（只產生一次，存在 config.json）
if (-not $cfg.api_token) {
  $bytes = New-Object byte[] 24; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $token = ([Convert]::ToBase64String($bytes)) -replace '[+/=]', ''
  $cfg | Add-Member -NotePropertyName api_token -NotePropertyValue $token -Force
  Save-DaraConfig $cfg
}

# 4) CloudFormation
Write-Host "== 3/5 CloudFormation package / deploy（第一次約 5~10 分鐘，CloudFront 比較久）==" -ForegroundColor Cyan
$price = 0
if ($cfg.price_per_worker_hour) { $price = $cfg.price_per_worker_hour.($cfg.fleet_market) }
$cf = if ($NoCloudFront) { "false" } else { "true" }
# customer-managed fleet：DARA 也要開/關 ASG 的機器（config.json 的 asg_name、fleet_id）
$cmfArgs = @()
if ($cfg.asg_name) {
  if (-not $cfg.fleet_id) { throw "config.json 有 asg_name 但沒有 fleet_id（DARA 要用它判斷哪台機器閒置）" }
  $cmfArgs = @("AsgName=$($cfg.asg_name)", "FleetId=$($cfg.fleet_id)")
  Write-Host "CMF 模式：DARA 會調整 ASG $($cfg.asg_name)"
}
Invoke-Aws cloudformation package --template-file "$Root\infra\dara-stack.yaml" --s3-bucket $artifacts `
  --s3-prefix $StackName --output-template-file "$Root\build\packaged.yaml" | Out-Null
Invoke-Aws cloudformation deploy --template-file "$Root\build\packaged.yaml" --stack-name $StackName `
  --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset `
  --parameter-overrides "FarmId=$($cfg.farm_id)" "QueueId=$($cfg.queue_id)" "ApiToken=$($cfg.api_token)" `
  "PricePerWorkerHour=$price" "EnableCloudFront=$cf" @cmfArgs `
  --tags project=dara

$outputs = Invoke-Aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].Outputs" --output json | ConvertFrom-Json
$o = @{}; foreach ($x in $outputs) { $o[$x.OutputKey] = $x.OutputValue }

# 5) 網頁
Write-Host "== 4/5 更新網頁設定 ==" -ForegroundColor Cyan
$js = "// 由 infra/deploy.ps1 產生`nwindow.DARA_CONFIG = {`n  apiUrl: `"$($o.ApiUrl)`"`n};`n"
[IO.File]::WriteAllText("$Root\frontend\config.js", $js, (New-Object Text.UTF8Encoding $false))
if ($o.SiteBucketName) {
  Invoke-Aws s3 sync "$Root\frontend" "s3://$($o.SiteBucketName)" --delete | Out-Null
}

# 上傳目前的模型（DARA controller 會讀 DynamoDB 裡的模型）
Write-Host "== 5/5 上傳模型 dara/model.json ==" -ForegroundColor Cyan
python "$Root\experiments\upload_model.py" --table $o.TableName
if ($LASTEXITCODE -ne 0) { Write-Warning "模型上傳失敗，controller 會先用打包進去的 model.json" }

$cfg | Add-Member -NotePropertyName dara_table -NotePropertyValue $o.TableName -Force
$cfg | Add-Member -NotePropertyName api_url -NotePropertyValue $o.ApiUrl -Force
$siteUrl = ""; if ($o.SiteUrl) { $siteUrl = $o.SiteUrl }
$cfg | Add-Member -NotePropertyName site_url -NotePropertyValue $siteUrl -Force
Save-DaraConfig $cfg

Write-Host ""
Write-Host "部署完成" -ForegroundColor Green
Write-Host "  API URL  : $($o.ApiUrl)"
if ($o.SiteUrl) { Write-Host "  網頁     : $($o.SiteUrl)（CloudFront 第一次可能要等幾分鐘才生效）" }
else { Write-Host "  網頁     : 在專案根目錄執行 python -m http.server 8000 --directory frontend，再開 http://localhost:8000" }
Write-Host "  API token: 在 config.json 的 api_token（第一次開網頁時貼到「設定」）"
