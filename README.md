# DARA：Deadline-Aware Resource Allocation for Cloud Rendering

在 **AWS Deadline Cloud** 上渲染 Blender 動畫時，DARA 會根據使用者給的 **deadline**、**budget** 和**即時進度**，每分鐘自動調整 job 的 worker 上限（`maxWorkerCount`）。目標是同一個 job 要準時完成，同時盡量省錢。

- 實驗操作手冊（EXP 01～05，含紀錄表）：[docs/EXPERIMENT_GUIDE.md](docs/EXPERIMENT_GUIDE.md)
- 本文件：系統架構、程式碼說明、部署方式

---

## 1. 系統架構

```mermaid
flowchart LR
  subgraph PC[組員電腦]
    RUN[experiments/run.py<br>實驗執行器]
    BS[Blender Submitter<br>或 deadline CLI]
  end

  subgraph WEB[網頁]
    U[瀏覽器] --> CF[CloudFront] --> S3W[(S3 靜態網頁)]
  end

  U -- HTTPS + x-dara-token --> APIGW[API Gateway<br>HTTP API]
  APIGW --> API[Lambda<br>dara.api]
  EB[EventBridge<br>每 1 分鐘] --> CTL[Lambda<br>dara.controller]

  API <--> DDB[(DynamoDB<br>policy / 決策紀錄 / 模型)]
  CTL <--> DDB
  RUN -- 登記 policy --> DDB

  subgraph DC[AWS Deadline Cloud]
    Q[Queue<br>+ conda 環境：Blender] --> FL[Service-managed Fleet<br>Spot / On-Demand<br>min 0 ~ max 4]
    JA[(S3 Job attachments<br>.blend / PNG / MP4)]
  end

  RUN -- bundle submit --> Q
  BS -- submit --> Q
  API -- GetJob / UpdateJob --> Q
  CTL -- ListTasks / ListSessions<br>UpdateJob maxWorkerCount --> Q
  FL <--> JA
```

### 和 Learner Lab 版本的差別

| 項目 | Learner Lab 版（舊） | 個人帳號版（現在） |
|---|---|---|
| Render farm | SQS + EC2 Auto Scaling 自己做 | **AWS Deadline Cloud**（Farm / Queue / Fleet） |
| Worker | 自己管 EC2、VPC、endpoint | **Service-managed fleet**，AWS 代管，不用 VPC |
| 安裝 Blender | 自己做 AMI / user data | Queue 的 **conda 環境**自動安裝 |
| DARA 調整的東西 | ASG desired capacity | Job 的 **maxWorkerCount**（`UpdateJob`） |
| 檔案傳輸 | 自己寫 S3 上傳下載 | **Job attachments** 自動處理 |
| IAM | 只能用 LabRole | CloudFormation 自建最小權限 role |

### 元件說明

| 元件 | 檔案 | 作用 |
|---|---|---|
| Job bundle | `bundles/blender_render/` | OpenJD 模板。**Render** step 每個 task 渲染 `ChunkSize` 格；**Encode** step 在 `MakeVideo=true` 時用 ffmpeg 接成 MP4 |
| 實驗執行器 | `experiments/run.py` | 送出 job、每 15 秒記錄狀態、跑完寫入摘要 CSV |
| 模型擬合 | `experiments/fit_model.py` | 從 EXP01/02/04 算出每格秒數、固定開銷、開機延遲、多台效率 |
| 分析出圖 | `experiments/analyze.py` | 產生 `results/report/report.md` 和圖 |
| Fleet 工具 | `experiments/fleet.py` | 看 fleet 狀態、切換 Spot / On-Demand、改最大 worker 數 |
| DARA 核心 | `dara/dara_core.py` | 純計算：預測 → 過濾 → 決策，可以離線測試 |
| Controller | `dara/controller.py` | Lambda，每分鐘對每個登記的 job 做一次決策並套用 |
| API | `dara/api.py` | Lambda，提供網頁需要的 REST API |
| 離線模擬器 | `dara/simulate.py` | 不用 AWS，模擬 job 執行過程來測試 DARA |
| 網頁 | `frontend/` | 純 HTML/JS，不用編譯。使用者選「省錢優先」或「省時優先」，先看預估再確認開始。網址加 `?mock=1` 可以用假資料開發 |
| 基礎設施 | `infra/dara-stack.yaml` | CloudFormation：DynamoDB、Lambda、HTTP API、EventBridge、S3、CloudFront |
| 部署 | `infra/deploy.ps1`、`infra/teardown.ps1` | 一鍵部署、暫停或刪除 |
| 共用 | `common/` | 設定檔讀取、Deadline Cloud API 包裝、DynamoDB 存取、CMF 的 ASG 調整（`asg.py`） |
| 測試場景 | `scripts/make_test_scene.py` | 用 Blender 產生固定的 120 格測試場景 |

### 資料夾結構

```
AWS_project/
├─ README.md                  ← 本文件（架構與部署）
├─ docs/EXPERIMENT_GUIDE.md   ← 實驗操作手冊 + 紀錄表
├─ config.example.json        ← 複製成 config.json 後填入
├─ requirements.txt
├─ bundles/blender_render/    ← Deadline Cloud job 模板
├─ common/                    ← 共用程式
├─ dara/                      ← DARA 核心、controller、API、模擬器、model.json
├─ experiments/               ← run.py、fit_model.py、analyze.py、fleet.py
├─ frontend/                  ← 網頁
├─ infra/                     ← CloudFormation + 部署腳本
├─ scripts/                   ← 產生測試場景
├─ tests/                     ← 單元測試（不需要 AWS）
├─ results/                   ← （執行後產生）實驗 CSV、報告
└─ renders/                   ← （執行後產生）下載的渲染結果
```

---

## 2. DARA 怎麼做決定

每分鐘一次，對每個交給 DARA 管理的 job：

1. **收集狀態**：用 `GetJob`、`ListSteps`、`ListTasks`、`ListSessions` 取得已完成和執行中的 task、每個 task 的實際秒數、目前在跑的 worker 數，以及已經花掉的 worker 秒數。
2. **預測**：對每個候選 worker 數 `n`（例如 1～4），模擬剩下的 task 怎麼分給 worker：
   - 一個 task 的秒數 = 模型值（`chunk_overhead_sec + chunk × sec_per_frame`）和**實際觀察值的中位數**加權平均。完成的 task 越多，越相信實際值。
   - 新增的 worker 要等 `boot_sec`（開機 + conda 安裝）才會接 task。
   - 調低上限時，worker 做完手上的 task 才離開（EXP04 會驗證這點）。
   - 預測費用 = 已花的 worker 秒數 + 未來的 worker 秒數（含 `idle_tail_sec`），乘上單價。
3. **過濾**：預測完成時間加 10% 安全邊際後仍超過 deadline 的刪掉；超過 budget 的刪掉。
4. **決定**：

   **網頁上給使用者的兩種選擇**

   | 模式 | 網頁名稱 | 規則 |
   |---|---|---|
   | `cost` | 省錢優先 | 總費用最低。費用和最低值差 5% 以內的選項中，選最快的 |
   | `time` | 省時優先 | 最快完成。時間和最短值差 5% 以內的選項中，選最便宜的（例如只剩 3 個 task 時，不會開 4 台） |

   5% 是 `model.json` 的 `priority_tolerance`。單價還沒設定時，DARA 改用 worker 秒數比較費用，所以省錢優先仍然有效。

   **實驗用的模式**（EXP05 由 `run.py` 設定，網頁上不會出現在選項裡）

   - `deadline`：在來得及且不超預算的選項中，選**最便宜**的。
   - `budget`：在預算內的選項中，選**最快**的。
   - `fixed`：固定 worker 數，只記錄預測（baseline）。
   - 沒有選項符合時，選最接近目標的那個，並標記 `DEADLINE_AT_RISK` 或 `BUDGET_AT_RISK`。
5. **套用並記錄**：數字有變才呼叫 `UpdateJob(maxWorkerCount)`。兩次調整之間有 3 分鐘冷卻時間，避免來回震盪；但如果目前的設定會趕不上 deadline，可以立即加 worker。每次決策都寫進 DynamoDB，網頁和 EXP05 的預測誤差分析都讀這份紀錄。

模型參數在 `dara/model.json`，由 `experiments/fit_model.py` 根據實驗結果自動更新：

| 參數 | 意義 | 來源 |
|---|---|---|
| `sec_per_frame` | 一格的渲染秒數 | EXP02 線性擬合的斜率 |
| `chunk_overhead_sec` | 每個 task 的固定開銷（載入場景等） | EXP02 線性擬合的截距 |
| `boot_sec` | 從要求到新 worker 開始第一個 task | EXP01 首個 task 延遲、EXP04 擴充恢復時間 |
| `efficiency` | 多台時每台的相對效率 | EXP01 |
| `idle_tail_sec` | 每個 session 除了 task 之外還計費的秒數 | EXP01/02 |
| `price_per_worker_hour` | 每台 worker 每小時單價 | config.json（依 pricing 頁或帳單） |

---

## 3. API 規格

Base URL 是部署後的 `ApiUrl`。除了 `/health` 之外，所有請求都要帶 header `x-dara-token: <config.json 的 api_token>`。

| Method | Path | 說明 |
|---|---|---|
| GET | `/health` | 健康檢查 |
| GET | `/jobs` | queue 裡最近 30 個 job，附上 DARA 設定 |
| GET | `/jobs/{jobId}` | 詳細狀態、DARA 設定、決策紀錄、即時預測、已花費用 |
| POST | `/jobs/{jobId}/estimate` | `{"mode": "cost"}` 或 `"time"`：估算 worker 數、剩餘時間、總費用，同時附上另一種模式的對照。**不會改任何設定** |
| PUT | `/jobs/{jobId}/policy` | 交給 DARA 管理，會立刻執行一次決策 |
| DELETE | `/jobs/{jobId}/policy` | 停止 DARA 管理，worker 上限維持目前數值 |
| POST | `/jobs/{jobId}/max-workers` | 手動設定上限 `{"n": 4}` |
| GET | `/model` | 目前的模型 |

### 網頁的操作流程

```mermaid
sequenceDiagram
  participant U as 使用者
  participant W as 網頁
  participant A as API Lambda
  U->>W: 選「省錢優先」或「省時優先」，按「開始」
  W->>A: POST /jobs/{id}/estimate {mode}
  A-->>W: 幾台 worker、約幾分鐘、約多少錢（含另一種模式的對照）
  W->>U: 顯示預估視窗
  alt 確認開始
    U->>W: 確認開始
    W->>A: PUT /jobs/{id}/policy {mode, estimate}
    A-->>W: 立刻套用第一次決策，之後 controller 每分鐘調整
  else 取消
    U->>W: 取消（不改任何設定）
  end
```

網頁送出的 `PUT /policy` body：

```json
{ "mode": "cost", "estimate": { "n": 1, "predicted_remaining_sec": 4500, "predicted_finish_ts": 1795800000, "predicted_cost": 0.253 } }
```

`estimate` 是使用者按「確認開始」時看到的預估，會存成 `confirmed_estimate`。job 結束後，controller 會算出實際結果和這個預估差多少（`finish_error_sec`、`cost_error_usd`），網頁也會顯示出來。

實驗腳本（EXP05）用的 body 則是：`{"mode": "deadline", "deadline_min": 30, "budget_usd": 1.5, "min_workers": 1, "max_workers": 4}`。`fixed` 模式要另外帶 `fixed_workers`。

worker 上限預設 1～4 台（帳號的 EC2 vCPU 配額是 8，等於 4 台 2 vCPU 的 worker），可以用 Lambda 環境變數 `MAX_WORKERS` 調整。

### DynamoDB（單一資料表）

| pk | sk | 內容 |
|---|---|---|
| `JOB#<jobId>` | `POLICY` | mode、deadline_ts、budget_usd、worker 範圍、active、last_decision、final |
| `JOB#<jobId>` | `LOG#<epoch>` | 每分鐘的決策：n、active、done/total、預測完成、預測費用、理由、候選方案（30 天後自動刪除） |
| `MODEL` | `CURRENT` | 目前使用的模型 JSON |

---

## 4. 部署網頁和 DARA

前提：已完成實驗手冊的「一次性準備」（Deadline Cloud farm、AWS CLI 登入、`config.json`）。

```powershell
aws sso login --profile dara
```

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\deploy.ps1
```

腳本會做這些事：

1. 打包 `dara/` 和 `common/` 加上最新版 boto3
2. 建立部署用的 S3 bucket
3. 產生 API token，存進 `config.json`
4. 用 CloudFormation 建立所有資源，第一次約 5～10 分鐘
5. 上傳網頁，並寫好 `frontend/config.js`
6. 上傳 `dara/model.json` 到 DynamoDB

完成後會印出網頁網址。第一次打開網頁時，按右上角的「設定」，貼上 `config.json` 裡的 `api_token`。

> 用朋友的 CMF（雪梨）做 DARA：從開權限、部署到 EXP05 的完整步驟在 **`docs/DARA_GUIDE.md`**。

**customer-managed fleet（CMF，雪梨 `dara-deadline/` 那套）**：

在 CMF 上，worker 是 EC2 Auto Scaling group（ASG）開的機器，只改 job 的 `maxWorkerCount` 不會多開或關掉任何機器。所以部署前要在 `config.json` 填好這幾項，值可以從 `dara-deadline/config.json` 抄過來：

| 欄位 | 填什麼 |
|---|---|
| `region` | `ap-southeast-2` |
| `farm_id`、`queue_id` | 和實驗用的一樣 |
| `fleet_id` | Spot fleet 的 ID，DARA 用它判斷哪台機器閒置 |
| `asg_name` | Spot fleet 的 ASG 名稱 |

填了 `asg_name`，`deploy.ps1` 就會讓 controller 每分鐘一起調整 ASG（程式在 `common/asg.py`）：

- **加台數**：把 ASG 的 desired 調到 DARA 決定的台數，需要時順便調高 MaxSize。
- **減台數**：只關還在開機的機器，或沒有開著 session 的機器。正在算圖的機器等它做完手上的 task，下一分鐘再關，不會中斷 task。
- **最後幾個 task**：機器台數不超過還沒做完的 task 數，多的機器提早關。
- **job 結束**：queue 裡沒有其他 job 在跑，才把機器全部關掉。

限制：同一個 ASG 一次只讓 DARA 管一個 job。兩個 job 同時跑時，DARA 只看自己那個 job 需要幾台。

**新帳號 CloudFront 還不能用時**（錯誤訊息類似 "Your account must be verified before you can add new CloudFront resources"）：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\deploy.ps1 -NoCloudFront
```

這時網頁改在本機開：

```powershell
python -m http.server 8000 --directory frontend
```

然後瀏覽 http://localhost:8000 。

**更新程式碼**：改完 `dara/` 或 `frontend/` 後，重跑 `deploy.ps1` 即可。

**暫停、恢復或刪除**：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Pause
```

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Resume
```

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Delete
```

`-Delete` 會連 DynamoDB 裡的紀錄一起刪掉，請先確認實驗 CSV 都已經在 `results/` 裡。

### 費用

| 項目 | 何時計費 | 說明 |
|---|---|---|
| Deadline Cloud worker | worker 開著的時候 | **主要費用**。Fleet min = 0，沒有 job 時不計費 |
| Job attachments（S3） | 一直 | 渲染結果放久了會累積，做完實驗要清 |
| Lambda、API Gateway、DynamoDB、EventBridge | 每次呼叫 | Controller 每月約 4.3 萬次，在免費額度內 |
| CloudFront | 流量 | 幾乎為 0 |

這個架構沒有 NAT Gateway、Load Balancer、RDS 這類「放著就收錢」的資源。

---

## 5. 本機開發（不需要 AWS、不花錢）

```powershell
python -m unittest discover tests
```

```powershell
python dara/simulate.py --deadline-min 30 --price 0.2
```

```powershell
python -m http.server 8000 --directory frontend
```

- `tests/test_dara_core.py`：決策邏輯，以及用模擬器完整跑一個 job 的閉迴路測試
- `tests/test_lambdas.py`：用假的 Deadline Cloud 和 DynamoDB 測試 API 和 controller
- 開網頁時在網址加上 `?mock=1`（http://localhost:8000/?mock=1）就會用假資料，B 可以先做畫面

## 6. 分工建議

| 階段 | A（帳號 + 實驗） | B（網頁 + DARA） |
|---|---|---|
| 第 1 週 | 開帳號、建 farm、smoke test | 用 `?mock=1` 改網頁；用 `simulate.py` 調 DARA |
| 第 2 週 | EXP01、EXP02 → 交 `results/` | 跑 `fit_model.py`，部署 `deploy.ps1` |
| 第 3 週 | EXP03、EXP04 | 用 smoke job 在網頁上測試 DARA |
| 第 4 週 | 一起跑 EXP05、`analyze.py`、寫報告 | |
