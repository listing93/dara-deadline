# DARA on AWS Deadline Cloud：實驗程式

照「DARA 實驗操作手冊」使用，區域一律是 **ap-southeast-2（雪梨）**。

```
dara-deadline/
├─ requirements.txt          pip 套件（deadline CLI、boto3、pyyaml、matplotlib）
├─ config.example.json       複製成 config.json 後填寫（config.json 不要上傳）
├─ job_bundle/template.yaml  Open Job Description：Blender CPU 算圖，依 ChunkSize 切 task
├─ scripts/make_test_scene.py 產生 scenes/dara_test.blend（手冊 1.5）
└─ experiments/
   ├─ run.py                 check / estimate / smoke / exp01–04 / watch
   ├─ fleet.py               show / set-max N / zero
   └─ common.py              送 job、監控、計算指標
```

## 快速開始（Windows PowerShell）

```powershell
cd C:\Users\Sherry\Projects\dara-deadline
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python scripts/make_test_scene.py -- scenes/dara_test.blend
Copy-Item config.example.json config.json   # 再填 farm_id / queue_id / fleet_id / scene_file / 價格
aws sso login --profile dara
python experiments/run.py check
```

## 不花錢的指令

`check`、`estimate`、任何指令加 `--dry-run`、`fleet.py show`。

## 會花錢的指令（Fleet 會開機）

`smoke`、`exp01`–`exp04`。每次執行前先 `--dry-run` 看估算。每天收工：`python experiments/fleet.py zero`。

## 與手冊的對應與差異

| 手冊 | 這份程式 |
| --- | --- |
| `--repeat N` | 第 N 輪，標籤 `_rN`（不是跑 N 次） |
| EXP 01 | `exp01 --workers 1 2 4 --repeat 1`，chunk 1，用 job 的 maxWorkerCount 固定台數 |
| EXP 02 | `exp02 --chunk 1 5 10 --workers 4 --repeat 1` |
| EXP 03 | `exp03 --market spot on-demand --workers 4 --repeat 1`；每次只讓選到的 fleet 開機（另一個 max 設 0），要先填 `fleet_id_ondemand` |
| EXP 04 | `exp04 --scenario up down --repeat 1`；up：max 1，第一個 task 開始後 420 秒改 4；down：max 4，300 秒後改 1。`response_sec` = 改完到實際 worker 數到達目標的秒數 |
| 冷啟動 | 每個 job 送出前等 fleet worker 數 = 0（最多 30 分鐘） |
| 費用 | `est_cost_usd` = session 時間 × config 單價，不含開機前的時間，以 Billing 為準 |

## 配額限制：最多 4 台

這個帳號雪梨的 EC2 vCPU 配額是 **Spot 8、On-Demand 8**（兩者分開算），提高申請被拒絕。所以 worker 用 **c6a.large（2 vCPU）**，每個實驗最多 4 台：

| 實驗 | 台數 |
| --- | --- |
| EXP 01 | 1 / 2 / 4 |
| EXP 02 | 4 台，chunk 1 / 5 / 10 |
| EXP 03 | Spot 4 台 vs On-Demand 4 台 |
| EXP 04 | 1→4、4→1 |

- 每格大約 20 秒（c6a.xlarge 約 11 秒），**Samples 所有實驗都用同一個值**，不要中途調整。
- 配額不夠時 ASG 開不到預定台數但不會報錯。每次跑完如果 `peak_active` 少於預定台數，程式會在畫面上警告並寫進 `notes`，那一筆要重跑。
- 每次送 job 前，前一次的機器要完全關掉（`wait_cold` 會等 ASG 歸 0），否則可能開不到 4 台。

## 注意

- 本機 Blender 5.3 存的場景，worker 上的 conda Blender 版本若較舊可能打不開。smoke 失敗並出現讀檔錯誤時，把 `conda_packages` 改成 channel 上最新版（例如 `blender=5.2`），或改用相同版本的本機 Blender 重新產生場景。
- 這份程式已在沙盒做過語法、job template 驗證（chunk 1/5/10 分別產生 120/24/12 個 task）和指標計算測試，**還沒在真的 Deadline Cloud 上跑過**，第一次 smoke 可能需要小修。

## Customer-managed fleet 模式（service-managed 被帳號擋住時用）

2026-11-28 實測：這個帳號 CreateFleet（service-managed）一律被擋，customer-managed 可以建。改用自己的 EC2 當 worker：

```powershell
# 部署：IAM role、無 inbound 的 Security Group、Launch Template、ASG（desired 0，不花錢）
aws cloudformation deploy --profile dara --region ap-southeast-2 --stack-name dara-cmf-spot `
  --template-file cmf/cmf-workers.yaml --capabilities CAPABILITY_IAM `
  --parameter-overrides FarmId=<farm-id> FleetId=<cmf-fleet-id> VpcId=<預設 VPC> SubnetIds=<一個子網> Market=spot QueueId=<queue-id>
```

- Worker 開機時自動安裝 Blender（預設 5.3.0，跟本機一樣）和 Deadline worker agent，約 3–5 分鐘。可用 `BlenderS3Uri` 改從雪梨的 S3 下載，開機時間比較穩定。
- 機型固定只用一種（預設 c6a.large，2 vCPU / 4 GiB），每次跑都是同一種 CPU。ASG 上限 4 台。
- **SubnetIds 只放一個子網**：放兩個以上時，EXP04 縮減後 ASG 可能自動在不同可用區域之間重新平衡，會先多開一台再關掉另一台，可能關到正在算圖的 worker；配額剛好 8 vCPU 時，多開的那一台也開不起來。
- 安全網：①每晚 02:00（台北）ASG 自動歸 0；②Lambda watchdog 每 10 分鐘檢查 queue，沒有進行中的 job 就把 ASG 設為 0；③每台機器最多活 24 小時。
- 降台數（EXP04 的 4→1）只關「手上沒有 task 的 worker」，不會關到正在算圖的機器。
- `config.json`：`fleet_id` 填 customer-managed fleet id，`asg_name` 填 stack 輸出的 AsgName，`conda_packages` 改成空字串 `""`（Blender 已裝在機器上，不用 conda）。
- `JobUser` / `JobGroup` 要和 Queue 設定的 run-as 使用者一致（預設 job-user）。
- **Queue 一定要先設 jobRunAsUser**（POSIX 使用者/群組 job-user，runAs=QUEUE_CONFIGURED_USER），否則 queue 和 fleet 無法關聯。
- **Fleet 的 vCPU 設成最少 2、最多 2，記憶體最低值不能超過機器實際回報的記憶體**：c6a.xlarge 名義 8 GiB，worker 實際回報約 7735 MiB，fleet 最低值設 8192 MiB 時 worker 會上線但永遠分不到工作（queue 顯示 SCHEDULING_BLOCKED）。c6a.large 名義 4 GiB，實際回報會少一點，建議設 **3072 MiB**（第一台上線後可以在 worker 詳細資料確認實際數字）。
- 本機 `~/.deadline/config` 的 `defaults.aws_profile_name` 要設成 `dara`，否則送 job 時可能出現「You must specify a region」。
- 實驗程式在有 `asg_name` 時自動切換：送 job 前把 ASG desired 設成台數、結束（或 Ctrl+C）時設回 0；EXP04 同時改 job 上限和 ASG desired。
- `instance_hours` = 台數 × 從開機到 job 結束的時間，`est_cost_usd` 用它乘單價。
- 單價（雪梨，2026-11 Price List）：c6a.large On-Demand 0.0999 美元/小時（xlarge 的一半），Spot 約 3–4 成；另加 Deadline CMF 每台每小時 0.015 美元、公有 IPv4 每台每小時 0.005 美元。`price_per_worker_hour` 建議填 spot 0.06、on-demand 0.12（Spot 以 EC2 Console 的 Spot 價格紀錄為準）。兩輪 EXP01–04 估計約 10–15 小時、2–3 美元。
- EXP03 的 On-Demand：再建一個 customer-managed fleet，用同一個範本 `Market=on-demand` 部署第二個 stack，填 `fleet_id_ondemand`、`asg_name_ondemand`。
- 收工：`python experiments/fleet.py zero`（ASG max/desired 設 0），並到 EC2 Console 確認沒有 dara-cmf-worker 在跑。
