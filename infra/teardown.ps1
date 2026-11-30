# 收工 / 拆除
#   .\infra\teardown.ps1 -Pause     # 暫停 DARA controller（保留資料，之後 -Resume 再開）
#   .\infra\teardown.ps1 -Resume    # 重新啟用 controller
#   .\infra\teardown.ps1 -Delete    # 刪除整個 DARA stack（DynamoDB 紀錄也會刪掉！請先匯出實驗結果）
param([switch]$Pause, [switch]$Resume, [switch]$Delete, [string]$StackName = "dara")
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$cfg = Get-Content "$Root\config.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$p = @("--region", $cfg.region); if ($cfg.profile) { $p += @("--profile", $cfg.profile) }

function Get-Output($key) {
  (& aws cloudformation describe-stacks --stack-name $StackName @p --query "Stacks[0].Outputs[?OutputKey=='$key'].OutputValue" --output text).Trim()
}

if ($Pause -or $Resume) {
  $rule = Get-Output "ControllerRuleName"
  if ($Pause) { & aws events disable-rule --name $rule @p; Write-Host "已暫停 DARA controller（$rule）" }
  else { & aws events enable-rule --name $rule @p; Write-Host "已啟用 DARA controller（$rule）" }
  exit 0
}

if ($Delete) {
  $ans = Read-Host "確定要刪除 stack '$StackName'？DynamoDB 裡的 DARA 紀錄會一起刪除（輸入 yes 繼續）"
  if ($ans -ne "yes") { Write-Host "取消"; exit 0 }
  $bucket = Get-Output "SiteBucketName"
  if ($bucket -and $bucket -ne "None") { & aws s3 rm "s3://$bucket" --recursive @p | Out-Null }
  & aws cloudformation delete-stack --stack-name $StackName @p
  & aws cloudformation wait stack-delete-complete --stack-name $StackName @p
  Write-Host "已刪除 stack $StackName。部署用的 bucket dara-artifacts-* 可以在 S3 Console 手動刪除。"
  exit 0
}

Write-Host "請指定 -Pause、-Resume 或 -Delete"
