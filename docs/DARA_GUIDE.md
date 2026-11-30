# DARA 實作手冊（CMF 雪梨版）

這份給 **B（做 DARA 的人）**，從拿到權限到跑完 EXP05，照順序做就好。

已經做好的部分（不用再做）：

- **模型**：用 EXP01～04 的資料擬合好，在 `dara/model.json`
- **Controller**：會一起調整朋友的 Auto Scaling group（ASG），只關閒置的機器，不會中斷 task
- **`run.py`**：有填 `asg_name` 就自動改用朋友的 job bundle 和場景
- **網頁**：決策紀錄會顯示「ASG：開機器 / 關掉閒置機器」

---

## 目錄

0. [全部流程一覽](#0-全部流程一覽)
1. [請朋友準備（A 做）](#1-請朋友準備a-做)
2. [你的電腦準備](#2-你的電腦準備)
3. [本機先試（不花錢）](#3-本機先試不花錢)
4. [模型（已完成）](#4-模型已完成)
5. [部署 DARA](#5-部署-dara)
6. [網頁測試：第一次真的開機器](#6-網頁測試第一次真的開機器)
7. [EXP05：DARA vs 固定台數](#7-exp05dara-vs-固定台數)
8. [分析與收工](#8-分析與收工)
9. [疑難排解](#9-疑難排解)

---

## 0. 全部流程一覽

| 步驟 | 誰做 | 大約時間 | 花費 |
|---|---|---|---|
| 1. 開權限、給設定值和場景檔 | A | 15 分鐘 | 0 |
| 2. 你的電腦準備 | B | 20 分鐘 | 0 |
| 3. 本機先試 | B | 10 分鐘 | 0 |
| 5. 部署 DARA | B | 10～15 分鐘 | 幾乎 0 |
| 6. 網頁測試（10 格的小 job） | A + B | 20 分鐘 | < 0.01 美金 |
| 7. EXP05（18 次） | A + B | 約 5 小時，可以分兩天 | 約 1 美金 |
| 8. 分析與收工 | B | 30 分鐘 | 0 |

DARA 每分鐘做的事：

```
讀 job 進度 → 預測 1～4 台各要多久、多少錢 → 選台數
  → 改 job 的 maxWorkerCount
  → 調整 ASG：要加就調高 desired；要減就只關閒置的機器
  → 寫決策紀錄（網頁看得到）
```

---

## 1. 請朋友準備（A 做）

### 1.1 幫你開一個 IAM 使用者

在 A 的 AWS 帳號操作：

1. **IAM** → **Users** → **Create user**
2. User name 填 `dara-b`，勾 **Provide user access to the AWS Management Console** → 選 **I want to create an IAM user**
3. 設一組初始密碼，勾 **Users must create a new password at next sign-in**
4. **Permissions** → **Attach policies directly**，二選一：

| 做法 | 勾選的政策 | 說明 |
|---|---|---|
| **簡單**（課程專案常用） | `AdministratorAccess` | 做完實驗把這個使用者刪掉 |
| **範圍小一點** | `PowerUserAccess`，加上下面的內嵌政策 | PowerUserAccess 不能動 IAM，但部署 DARA 要建一個 Lambda 用的 role，所以要另外開這幾個權限 |

**內嵌政策**：建好使用者後，**Permissions** → **Add permissions** → **Create inline policy** → 切到 **JSON**，貼上後命名 `DaraDeploy`：

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DaraStackRoles",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole", "iam:DeleteRole", "iam:GetRole", "iam:PassRole",
        "iam:TagRole", "iam:UntagRole",
        "iam:PutRolePolicy", "iam:GetRolePolicy", "iam:DeleteRolePolicy",
        "iam:AttachRolePolicy", "iam:DetachRolePolicy",
        "iam:ListRolePolicies", "iam:ListAttachedRolePolicies"
      ],
      "Resource": "arn:aws:iam::*:role/dara-*"
    },
    {
      "Sid": "OwnPasswordAndKeys",
      "Effect": "Allow",
      "Action": [
        "iam:ChangePassword", "iam:GetUser",
        "iam:CreateAccessKey", "iam:DeleteAccessKey", "iam:ListAccessKeys", "iam:UpdateAccessKey"
      ],
      "Resource": "arn:aws:iam::*:user/${aws:username}"
    },
    {
      "Sid": "PasswordPolicy",
      "Effect": "Allow",
      "Action": "iam:GetAccountPasswordPolicy",
      "Resource": "*"
    }
  ]
}
```

5. 把 **Console sign-in URL、使用者名稱、初始密碼**私下傳給 B，不要貼在群組

### 1.2 給 B 這些設定值和檔案

從 A 的 `dara-deadline/config.json` 和 CMF stack 的輸出抄給 B：

| 項目 | 在哪裡 | 範例 |
|---|---|---|
| `farm_id` | config.json | `farm-xxxx` |
| `queue_id` | config.json | `queue-xxxx` |
| `fleet_id` | config.json（**Spot** 那個） | `fleet-xxxx` |
| `asg_name` | config.json（**Spot** 那個） | `dara-cmf-WorkerASG-xxxx` |
| `samples` | config.json | 例如 `32` |
| **場景檔** | `dara-deadline/scenes/dara_test.blend` | EXP01～04 用的**同一個檔案** |

> 場景和 Samples 一定要和 EXP01～04 一樣，模型的「每格 11.38 秒」才準。

### 1.3 約好時間

- **EXP05 期間，A 不要用同一個 ASG 跑別的實驗**，兩邊會搶機器
- **避開台灣時間凌晨 2 點**：朋友的 CMF 設定每天 02:00 會把機器全部關掉（NightlyZero）

---

## 2. 你的電腦準備

### 2.1 登入 AWS console、建立 access key

1. 用 A 給的網址登入，照指示改密碼
2. 右上角使用者名稱 → **Security credentials** → **Access keys** → **Create access key**
3. 用途選 **Command Line Interface (CLI)** → 建立 → **Download .csv file**

> access key 只會顯示這一次。.csv 放在專案資料夾**以外**的地方，不要傳給別人。

### 2.2 安裝工具

**AWS CLI v2**：下載安裝檔 https://awscli.amazonaws.com/AWSCLIV2.msi ，裝完**重開 PowerShell**，確認版本：

```powershell
aws --version
```

**Python 套件**（boto3、Deadline Cloud CLI、matplotlib），在專案根目錄執行：

```powershell
pip install -r requirements.txt
```

```powershell
deadline --version
```

### 2.3 設定 AWS CLI 的 profile

```powershell
aws configure --profile dara
```

依序輸入（自己貼，不要給別人看）：

| 問題 | 輸入 |
|---|---|
| AWS Access Key ID | .csv 裡的 Access key ID |
| AWS Secret Access Key | .csv 裡的 Secret access key |
| Default region name | `ap-southeast-2` |
| Default output format | `json` |

確認登入成功（會顯示 `user/dara-b`）：

```powershell
aws sts get-caller-identity --profile dara
```

> README 和實驗手冊寫的 `aws sso login` 是給 SSO 帳號用的。你用 access key，**不需要**執行它。

### 2.4 填 config.json

```powershell
Copy-Item config.example.json config.json
```

用記事本或 VS Code 打開 `config.json`，改這幾個欄位：

| 欄位 | 填什麼 |
|---|---|
| `region` | `ap-southeast-2`（已經預設好） |
| `profile` | `dara` |
| `farm_id`、`queue_id`、`fleet_id`、`asg_name` | 1.2 節 A 給的值 |
| `scene_file` | 把 A 給的場景放到 `scenes/dara_test.blend`，這裡填 `C:/Users/MIAT/AWS_project/scenes/dara_test.blend` |
| `samples` | 和 A 一樣 |
| `conda_packages` | `""`（空字串：Blender 已經裝在機器上） |
| `frame_start`、`frame_end` | `1`、`120` |
| `price_per_worker_hour` | spot `0.06`、on-demand `0.12`（已經預設好） |
| `fleet_market` | `spot` |

> `config.json` 之後會存 API token，已經在 `.gitignore` 裡，**不要上傳到 GitHub**。

### 2.5 檢查設定

```powershell
python experiments/run.py check
```

應該看到：

```
✓ fleet ...：min=0 max=4 status=ACTIVE
✓ 可以讀取 queue（最近 5 個 job）
✓ ASG dara-cmf-WorkerASG-xxxx：desired=0 max=4 機器 0 台
✓ 設定看起來沒問題
```

---

## 3. 本機先試（不花錢）

這一節不會連 AWS。

**單元測試**（三個都要顯示 `OK`）：

```powershell
python tests/test_dara_core.py
```

```powershell
python tests/test_lambdas.py
```

```powershell
python tests/test_asg.py
```

**模型估算**：

```powershell
python experiments/run.py estimate --workers 1 2 3 4
```

應該看到（chunk 1、120 格）：

| 台數 | 預估分鐘 | 預估費用 |
|---|---|---|
| 1 | 34.2 | $0.035 |
| 2 | 18.1 | $0.038 |
| 3 | 12.6 | $0.041 |
| 4 | 10.4 | $0.046 |

**模擬 DARA 跑一個 job**（假的 job，不花錢，用擬合好的模型）：

```powershell
python dara/simulate.py --deadline-min 14.2
```

最後一行應該是 `'met_deadline': True`。再試一次「實際比模型慢」（每個 task 20 秒，模型以為 16.3 秒），會看到 DARA 中途從 3 台加到 4 台補救，最後還是準時：

```powershell
python dara/simulate.py --deadline-min 14.2 --true-task-sec 20
```

**網頁假資料**：

```powershell
python -m http.server 8000 --directory frontend
```

瀏覽 http://localhost:8000/?mock=1 ，點一個 job，決策紀錄的「理由」欄會出現「ASG：開機器 …」。看完在 PowerShell 按 `Ctrl+C` 關掉。

---

## 4. 模型（已完成）

`dara/model.json` 已經用 EXP01～04 擬合好：

| 參數 | 值 | 意思 |
|---|---|---|
| `sec_per_frame` | 11.38 | 每格渲染秒數 |
| `chunk_overhead_sec` | 4.96 | 每個 task 的固定開銷（載入場景） |
| `boot_sec` | 94 | 送出到第一格開始（範圍 81～154 秒） |
| `efficiency` | 1 台 1.0、2 台 0.99、4 台 0.925 | 4 台是 3.7 倍速，不是 4 倍 |
| `price_per_worker_hour` | 0.06 | Spot |
| 回測誤差 | 4.1% | 預測 EXP01/02 的總時間 |

**A 之後如果給你原始 CSV**（`dara-deadline/results/exp01_summary.csv` 等四個檔）：放進 `results/` 蓋掉現在的，再擬合一次：

```powershell
python experiments/fit_model.py
```

部署之後如果模型有更新，要加 `--upload`，controller 下一分鐘就會用新模型：

```powershell
python experiments/fit_model.py --upload
```

---

## 5. 部署 DARA

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\deploy.ps1
```

畫面上要看到 **`CMF 模式：DARA 會調整 ASG ...`**。沒看到代表 `config.json` 的 `asg_name` 沒填。

腳本會依序做 5 件事，第一次約 5～10 分鐘：

1. 打包 Lambda 程式碼
2. 建立部署用的 S3 bucket
3. 產生 API token，存進 `config.json`
4. CloudFormation 建立 DynamoDB、2 個 Lambda、API Gateway、EventBridge（每分鐘觸發）、網頁
5. 上傳 `dara/model.json`

**新帳號 CloudFront 還不能用**（錯誤訊息有 "must be verified"）：改用下面這行，網頁改在本機開（見第 6 節）。

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\deploy.ps1 -NoCloudFront
```

**部署完確認**：

- [ ] `config.json` 自動多了 `dara_table`、`api_url`、`api_token`、`site_url`
- [ ] 瀏覽器打開 `<api_url>/health`，看到 `{"ok": true, ...}`
- [ ] AWS console → **Lambda** → `dara-ControllerFunction-xxxx` → **Monitor** → **View CloudWatch logs**：每分鐘有一筆，沒有錯誤

---

## 6. 網頁測試：第一次真的開機器

**1. 打開網頁**

- 有 CloudFront：打開 `config.json` 的 `site_url`
- 用 `-NoCloudFront` 部署：執行下面這行，再開 http://localhost:8000

```powershell
python -m http.server 8000 --directory frontend
```

按右上角「**設定**」，貼上 `config.json` 的 `api_token`。

**2. 送出一個 10 格的小 job**（另開一個 PowerShell）：

```powershell
python experiments/run.py smoke --no-cold
```

> CMF 上這個 job 送出後會**停在等待**，因為還沒有人開機器。這是正常的，下一步交給 DARA。

**3. 交給 DARA**

網頁左邊點這個 job → 「DARA 自動調整」選 **省時優先** → **開始** → 看預估（幾台、幾分鐘、多少錢）→ **確認開始**。

**4. 確認**（這一步最重要）：

- [ ] 決策紀錄出現「**ASG：開機器：desired 0 → N**」
- [ ] AWS console → **EC2** → **Auto Scaling groups** → 你的 ASG：Desired capacity 變成 N，Instances 開始出現
- [ ] 約 1.5～2.5 分鐘後 task 開始跑（`run.py` 的視窗會看到 done 增加）
- [ ] 最後幾格時，決策紀錄出現「**關掉閒置機器**」
- [ ] **job 結束後 1～2 分鐘內，ASG 的機器回到 0 台**（沒回到 0 會一直收錢，見第 9 節）

**5. 再測一次省錢優先**：再送一個 smoke job，改選「**省錢優先**」，比較兩次的台數、時間和費用，填進 `docs/EXPERIMENT_GUIDE.md` 7.4 節的「網頁測試紀錄」。

---

## 7. EXP05：DARA vs 固定台數

**問題**：在相同的 deadline 下，DARA 能不能和固定 4 台一樣準時，但更省錢？

### 7.1 Deadline 和 budget（已經用 EXP01 算好）

| 數值 | 來源 | 值 |
|---|---|---|
| T2 | EXP01 2 台的平均 total_sec | 1081.9 秒 |
| T4 | EXP01 4 台的平均 total_sec | 623.4 秒 |
| C4 | EXP01 4 台的平均 est_cost_usd | $0.0419 |

| 等級 | 公式 | `--deadline-min` | 模型預測 DARA 會選 | 預期結果 |
|---|---|---|---|---|
| loose | 1.3 × T2 | **23.4** | 2 台（約 18 分鐘） | 三種都準時，DARA 和 fixed2 一樣便宜、比 fixed4 便宜 |
| medium | (T2 + T4) ÷ 2 | **14.2** | 3 台（約 12.6 分鐘） | fixed2 來不及；DARA 準時且比 fixed4 便宜 |
| tight | 1.1 × T4 | **11.4** | 4 台（約 10.4 分鐘） | fixed2 來不及；DARA 一開始就用滿 4 台 |
| budget | 1.5 × C4 | **0.063**（三個等級都一樣） | | |

> tight 只比 4 台的預測多 1 分鐘，加上 10% 安全邊際後算「來不及」，所以 DARA 會顯示 `DEADLINE_AT_RISK` 並直接用 4 台。這是預期中的，報告時可以拿來說明 DARA 怎麼處理「怎樣都很趕」的情況。
>
> EXP05 的費用用 session 時間計算（不含開機），會比 EXP01 的 est_cost_usd 低，所以 budget 通常不會卡住。報告時說明這一點即可。

### 7.2 執行

共 3 個等級 × 3 種方法 × 2 次 = **18 次**。每一次會自動：

1. 等 ASG 的機器回到 0 台（冷啟動，結果才公平）
2. 送出 job，登記到 DARA，馬上開機器
3. DARA 每分鐘調整台數，`run.py` 每 15 秒印一次進度
4. 結束後寫進 `results/exp05_summary.csv`，DARA 決策紀錄寫進 `results/exp05/<label>_dara_log.csv`

**一次一個**（建議第一次這樣跑，確認沒問題）：

```powershell
python experiments/run.py exp05 --class loose --method fixed2 --deadline-min 23.4 --budget 0.063 --repeat 1
```

```powershell
python experiments/run.py exp05 --class loose --method fixed4 --deadline-min 23.4 --budget 0.063 --repeat 1
```

```powershell
python experiments/run.py exp05 --class loose --method dara --deadline-min 23.4 --budget 0.063 --repeat 1
```

medium 和 tight 把 `--class` 和 `--deadline-min` 換成 7.1 節的值。

**第一輪 9 次一口氣跑完**（約 2.5 小時，跑第二輪時把 `--repeat 1` 改成 `--repeat 2`）：

```powershell
$plan = @{ loose = 23.4; medium = 14.2; tight = 11.4 }
foreach ($cls in "loose", "medium", "tight") {
  foreach ($m in "fixed2", "fixed4", "dara") {
    python experiments/run.py exp05 --class $cls --method $m --deadline-min $($plan[$cls]) --budget 0.063 --repeat 1
  }
}
```

**中途按了 Ctrl+C**：只是停止監控，job 和 DARA 都會繼續跑。要接回監控：

```powershell
python experiments/run.py watch --exp exp05 --label <label> --job-id <job-id>
```

> 用 watch 接回的那次，`met_deadline` 不會自動填，要對照 deadline 自己判斷。

**執行中**可以開網頁看 DARA 的即時決策和預測圖，展示時很好用。

### 7.3 紀錄

紀錄表和「跑完後回答」的問題在 `docs/EXPERIMENT_GUIDE.md` 第 8 節，數字從 `results/exp05_summary.csv` 抄。

---

## 8. 分析與收工

### 8.1 產生報告

```powershell
python experiments/analyze.py
```

報告在 `results/report/report.md`，EXP01～05 的表格都會整理好。有裝 matplotlib 時也會產生圖。

### 8.2 每天收工

1. 確認機器都關了（`機器 0 台`）：

```powershell
python experiments/run.py check
```

2. 暫停 DARA controller（不會刪資料）：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Pause
```

隔天要繼續時：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Resume
```

### 8.3 全部做完

1. 確認 `results/` 已經備份（這個資料夾不會上傳 GitHub）
2. 刪除 DARA 的所有資源（DynamoDB 的決策紀錄也會刪掉）：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Delete
```

3. 請 A 刪除 `dara-b` 這個 IAM 使用者（access key 會一起失效）

---

## 9. 疑難排解

| 狀況 | 原因 | 怎麼辦 |
|---|---|---|
| `aws` 不是內部或外部命令 | AWS CLI 沒裝好，或 PowerShell 沒重開 | 重開 PowerShell；還是不行就重裝 |
| `deadline` 不是內部或外部命令 | Python 套件沒裝 | `pip install -r requirements.txt` |
| deploy 出現 `AccessDenied ... iam:CreateRole` | 權限少了 1.1 節的內嵌政策 | 請 A 加上 `DaraDeploy` 內嵌政策 |
| deploy 出現 CloudFront "must be verified" | 新帳號還沒開通 CloudFront | 加 `-NoCloudFront` 重跑 |
| deploy 出現 `'cp950' codec can't decode` | 繁中 Windows 用 cp950 讀範本裡的中文 | 已修好（`deploy.ps1` 會指定 UTF-8），用最新版再跑一次 |
| 網頁右上角一直顯示 `Failed to fetch` | 舊版 API 把瀏覽器的 CORS 預檢請求當成沒帶 token 擋掉 | 已修好，用最新版重新部署一次 |
| 機器開了好幾分鐘，job 一直沒開始算 | 機器關掉後 worker 紀錄會以 STOPPED 留在 fleet，而且照樣佔 fleet 的 4 個名額，新機器註冊不進來 | 新版 DARA 和 `run.py exp05` 開機器前會自動清掉；決策紀錄會寫「清掉 N 筆已停止的 worker 紀錄」 |
| 按「確認開始」後機器沒開 | 決策紀錄有「ASG 錯誤」，或部署時沒有 `CMF 模式` 那行 | 有 ASG 錯誤：把錯誤訊息貼給我。沒有 CMF 模式：填好 `asg_name`、`fleet_id` 再部署一次 |
| ASG 的機器突然全部被關 | 朋友的 watchdog（queue 沒有進行中的 job 時才會關），或凌晨 2 點的 NightlyZero | 避開凌晨 2 點；job 進行中 watchdog 不會動 |
| task 失敗，log 說找不到 Blender 或打不開場景 | `conda_packages` 不是空字串，或場景不是 A 的那個 | `conda_packages` 改成 `""`；場景用 A 給的檔案 |
| 送出時出現 `CondaPackages` 參數錯誤 | Deadline CLI 不接受空字串參數 | 把錯誤訊息貼給我 |
| job 結束後機器沒有關 | job 結束時 queue 還有別的 job，或 controller 出錯 | 手動關掉（下面的指令），再看 CloudWatch 的 controller log |
| 決策紀錄一直「還有 N 台多出來的機器在算圖」 | 正在算圖的機器要等手上的 task 做完 | 正常，1～2 分鐘內會關掉；超過 5 分鐘再檢查 |

**手動把機器全部關掉**（把 `<asg_name>` 換成 config.json 的值）：

```powershell
aws autoscaling set-desired-capacity --auto-scaling-group-name <asg_name> --desired-capacity 0 --profile dara --region ap-southeast-2
```
