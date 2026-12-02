# DARA 實驗操作手冊（EXP 01～05）

> 照這份文件一步一步做，每做完一次實驗就填一次紀錄表。
> 每個實驗跑完，腳本都會在畫面印出「請把以下數字填進實驗紀錄表」，直接照抄即可。
> 原始數據會自動存到 `results/`，所以紀錄表就算漏填，之後也能從 CSV 補回來。

## 目錄

- [0. 分工與時程](#0-分工與時程)
- [1. 一次性準備](#1-一次性準備)
- [2. 每次實驗的共同流程](#2-每次實驗的共同流程)
- [3. EXP 01：平行加速](#3-exp-01平行加速)
- [4. EXP 02：Chunk 大小](#4-exp-02chunk-大小)
- [5. EXP 03：Spot vs On-Demand 成本](#5-exp-03spot-vs-on-demand-成本)
- [6. EXP 04：執行中動態調整](#6-exp-04執行中動態調整)
- [7. 建立模型並部署 DARA](#7-建立模型並部署-dara)
- [8. EXP 05：DARA vs 固定 worker](#8-exp-05dara-vs-固定-worker)
- [9. 分析與出圖](#9-分析與出圖)
- [10. 收工與清理](#10-收工與清理)
- [11. 疑難排解](#11-疑難排解)
- [附錄 A：實驗日誌範本](#附錄-a實驗日誌範本)
- [附錄 B：產生 MP4（展示用）](#附錄-b產生-mp4展示用)

---

## 0. 分工與時程

| 誰 | 負責 | 交出去的東西 |
|---|---|---|
| **A** | 開帳號、建 farm、EXP01～04 | `results/` 資料夾（CSV）、填好的紀錄表 |
| **B** | 網頁、DARA、部署 | 部署好的網址、`dara/model.json` |
| A + B | EXP05、分析、報告 | `results/report/` |

```
A: 第1節準備 → smoke → EXP01 → EXP02 ─(交 results/)─→ EXP03 → EXP04 ─→ ┐
B: 網頁（?mock=1）+ DARA（simulate.py）───────→ fit_model → 第7節部署 ────→ ┴→ 一起做 EXP05 → 第9節分析
```

**同一時間只能有一個人跑實驗**。兩個人共用同一個 fleet，同時跑的話，兩個 job 會搶 worker，數據就不準了。

---

## 1. 一次性準備

### 1.1 AWS 帳號與 Deadline Cloud（A 做）

帳號註冊、MFA、Budgets 這些在之前的步驟已經說明過，這裡只列出 Farm 的建議設定。

> **帳號必須是付費方案（Paid plan）。** AWS 新帳號的免費方案（Free plan）不支援 Deadline Cloud：Farm 和 Queue 建得起來，但建立 Fleet 會失敗，出現 `We are unable to process your request for createfleet`。到 Console 右上角帳號選單 → **Upgrade plan**（或 Billing and Cost Management 首頁的升級按鈕）升級即可。升級後剩下的免費 credits 會繼續折抵帳單，直到到期；超過 credits 的部分才會從信用卡扣款，所以 **Budgets 警示一定要先設好**。

| 項目 | 設定 |
|---|---|
| Region | `us-west-2`（Oregon），之後所有東西都建在這區 |
| Farm 名稱 | `dara-farm` |
| Queue 名稱 | `dara-queue` |
| Queue：job attachments bucket | 讓精靈自動建立 |
| Queue：service role | 讓精靈自動建立 |
| Queue：queue environment | **勾選預設的 conda 環境**（用來安裝 Blender） |
| Fleet 名稱 | `dara-fleet-spot` |
| Fleet 類型 | Service-managed |
| OS / 加速器 | Linux / CPU（不要 GPU） |
| vCPU | **最少 2、最多 2**（固定規格，每次實驗才有可比性） |
| 記憶體 | 4～8 GiB |
| Instance market type | **Spot** |
| Worker 數 | **min 0**、max 4 |

> **台數上限是 4 台。** 這個帳號的 EC2 vCPU 配額是 Spot 8、On-Demand 8（兩者分開算），提高申請被拒絕，所以 worker 改用 2 vCPU 的機型，每個實驗最多 4 台：EXP01 1／2／4 台、EXP02 4 台、EXP03 各 4 台、EXP04 1→4 和 4→1，DARA 的範圍是 1～4 台。每格大約 20 秒，Samples 所有實驗都用同一個值。
>
> 這個帳號的 service-managed fleet 目前建不起來，實際是用 customer-managed fleet（雪梨 ap-southeast-2、c6a.large）跑實驗，部署和指令見 `dara-deadline/README.md`。下面各節的實驗設計、紀錄表和問題兩邊通用。

建好之後：

- [ ] Farm 的 **Access management**：把 A 和 B 的 IAM Identity Center 使用者都加進去（Owner）
- [ ] **Service Quotas** → AWS Deadline Cloud：確認 fleet 的 worker 上限 ≥ 4，不夠就申請提高（可能要等幾天）
- [ ] **Budgets**：設月預算警示，通知信寄給 A 和 B 兩個人
- [ ] 記下 **Farm ID**、**Queue ID**、**Fleet ID**（Console 上可以看到，格式是 `farm-xxxx`）

### 1.2 安裝工具（A 和 B 都要）

| 工具 | 安裝方式 | 用途 |
|---|---|---|
| Python 3.11 以上 | https://www.python.org | 跑所有腳本 |
| AWS CLI v2 | https://aws.amazon.com/cli/ | 登入、部署 |
| Blender（本機） | https://www.blender.org | 只用來產生測試場景 |
| Deadline Cloud monitor | Deadline Cloud Console → Downloads | 看 job、看 log |

在專案資料夾安裝 Python 套件：

```powershell
pip install -r requirements.txt
```

### 1.3 AWS CLI 登入（A 和 B 都要）

```powershell
aws configure sso
```

依照提示輸入：

- SSO start URL：IAM Identity Center 的 **AWS access portal URL**（IAM Identity Center 首頁就看得到）
- SSO region：`us-west-2`（或你開 Identity Center 的那一區）
- 選擇帳號和 `AdministratorAccess` 角色
- Default region：`us-west-2`
- **Profile name：`dara`**（後面的腳本都用這個名字）

之後每天開始工作前先登入一次（登入大約 8～12 小時後會過期）：

```powershell
aws sso login --profile dara
```

### 1.4 填寫 config.json

```powershell
Copy-Item config.example.json config.json
```

用下面的指令查 ID，再填進 `config.json`：

```powershell
deadline farm list --profile dara
```

```powershell
deadline queue list --profile dara --farm-id <farm-id>
```

```powershell
deadline fleet list --profile dara --farm-id <farm-id>
```

| 欄位 | 填什麼 |
|---|---|
| `region` | `us-west-2` |
| `profile` | `dara` |
| `farm_id` / `queue_id` / `fleet_id` | 上面查到的 ID |
| `fleet_id_ondemand` | 先留空，EXP03 再填 |
| `scene_file` | 測試場景的完整路徑（下一步會產生） |
| `price_per_worker_hour.spot` / `.on-demand` | 依 [Deadline Cloud pricing](https://aws.amazon.com/deadline-cloud/pricing/) 頁面上你的 fleet 規格（4 vCPU、Linux）的每小時價格填入。**不填的話所有費用都會算成 0** |

`config.json` 裡會有 API token，**不要上傳到 GitHub**（`.gitignore` 已經排除了）。

### 1.5 產生測試場景

所有實驗都用**同一個場景**，結果才能互相比較：

```powershell
blender -b --factory-startup --python scripts/make_test_scene.py -- scenes/dara_test.blend
```

如果 `blender` 不在 PATH，改用完整路徑，例如 `& "C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"`。

### 1.6 檢查設定

```powershell
python experiments/run.py check
```

全部打勾 ✓ 才繼續。如果出現 ✗，請看 [第 11 節疑難排解](#11-疑難排解)。

### 1.7 Smoke test：平台測試（渲染 10 格、1 台 worker）

```powershell
python experiments/run.py smoke
```

這一步要確認：

- [ ] 最後狀態是 `SUCCEEDED`
- [ ] 在 Deadline Cloud monitor 打開這個 job → 任一個 task → **Logs**，找到 Blender 版本（例如 `Blender 5.0.1`），填在下面的表格
- [ ] 把 `config.json` 的 `conda_packages` 改成固定版本，例如 `blender=5.0`，避免學期中途版本更新造成結果不一致
- [ ] 看 `avg_task_sec`：**目標是每格 10～30 秒**。太快就把 `config.json` 的 `samples` 調高（例如 64），太慢就調低（例如 16），再跑一次 smoke
- [ ] 下載結果確認畫面正常：

```powershell
deadline job download-output --profile dara --farm-id <farm-id> --queue-id <queue-id> --job-id <job-id> --yes
```

PNG 會下載到 `renders/smoke_xxx/`。

**Smoke 紀錄**

| 日期 | job id | 狀態 | Blender 版本 | samples | avg_task_sec | first_task_latency_sec | 備註 |
|---|---|---|---|---|---|---|---|
| | | | | | | | |
| | | | | | | | |

**定案的實驗參數**（之後所有實驗都不能再改）

| 參數 | 值 |
|---|---|
| Blender 版本（conda_packages） | |
| samples | |
| 解析度 | 640 × 360 |
| 格數 | 1～120 |
| Fleet 規格 | 4 vCPU、___ GiB、Spot |
| 每 worker-hour 單價（spot / on-demand） | $____ / $____ |

---

## 2. 每次實驗的共同流程

### 開始前

- [ ] 確認沒有其他人正在跑實驗（在群組說一聲）
- [ ] 登入：`aws sso login --profile dara`
- [ ] 到 Billing → **Credits** 記下目前剩餘的額度（填在附錄 A 的日誌）
- [ ] 電腦設定成**不要睡眠**：設定 → 系統 → 電源 → 睡眠設為「永不」，並接上電源
- [ ] 用 `--dry-run` 先看估算的時間和費用，例如：

```powershell
python experiments/run.py exp01 --workers 4 --repeat 1 --dry-run
```

### 執行中

- 腳本預設會先**等 fleet 縮到 0 台**再送出 job（冷啟動），讓每次實驗的起點都一樣。這段等待可能要 5～15 分鐘，是正常的
- 畫面每 15 秒印一行：`max`=設定的上限、`active`=實際在做這個 job 的 worker、`fleet`=fleet 總 worker 數、`done`=完成的 task 數
- 中途按 Ctrl+C **只會停止監控，job 不會被取消**。之後可以用 `watch` 接回來：

```powershell
python experiments/run.py watch --exp exp01 --label exp01_w4_r1 --job-id job-xxxx
```

### 結束後

- [ ] 把畫面最後印出的數字填進該實驗的紀錄表
- [ ] 狀態不是 `SUCCEEDED` 的話，在備註寫原因（到 monitor 看 log）
- [ ] 記下 Credits 剩餘額度
- [ ] 一天的實驗結束後，把 `results/` 資料夾壓縮備份到雲端硬碟，分享給組員

### 自動產生的檔案

| 檔案 | 內容 |
|---|---|
| `results/expXX_summary.csv` | 每次實驗一列，就是紀錄表的數字 |
| `results/expXX/<label>.csv` | 每 15 秒一筆的時間序列 |
| `results/exp05/<label>_dara_log.csv` | DARA 每分鐘的決策和預測誤差 |
| `results/run_log.txt` | 所有操作的紀錄 |

### 欄位說明（所有紀錄表共用）

| 欄位 | 意義 |
|---|---|
| `first_task_latency_sec` | job 建立 → 第一個 task 開始。包含 worker 開機和 conda 安裝 Blender |
| `render_sec` | 第一個 task 開始 → 最後一個 task 結束 |
| `total_sec` | job 建立 → job 結束（使用者實際等待的時間） |
| `avg_task_sec` / `p90_task_sec` | 每個 task 的平均秒數 / 第 90 百分位秒數 |
| `worker_hours` | 所有 worker 處理這個 job 的時間總和 |
| `est_cost_usd` | worker_hours × 單價（估計值，真正的費用以帳單為準） |
| `utilization` | task 實際執行時間 ÷ worker 時間，越接近 1 代表浪費越少 |
| `peak_active` | 實際同時在跑的最多 worker 數 |
| `retries` / `failed_tasks` | 重試次數 / 最終失敗的 task 數 |

---

## 3. EXP 01：平行加速

**問題**：worker 越多，時間能縮短多少？費用會增加多少？

| 設定 | 值 |
|---|---|
| Worker | 1、2、4（固定） |
| Chunk size | 1 |
| 格數 | 120 |
| 重複 | 每種 2 次，共 6 次 |

**準備**：確認 fleet 上限至少 4 台：

```powershell
python experiments/fleet.py set-max 4
```

**執行**（建議第 1 輪全部跑完再跑第 2 輪，不要同一種設定連續跑兩次，降低時段造成的偏差）：

```powershell
python experiments/run.py exp01 --workers 1 2 4 --repeat 1
```

```powershell
python experiments/run.py exp01 --workers 1 2 4 --repeat 2
```

一個指令會依序跑 3 個 job。1 台 worker 的那次最久，預估時間可以先用 `python experiments/run.py estimate` 查。也可以拆開一次只跑一種，例如 `--workers 4`。

**EXP 01 紀錄表**

| label | 日期時間 | job id | 狀態 | first_task_latency_sec | render_sec | total_sec | avg_task_sec | worker_hours | est_cost_usd | utilization | peak_active | retries | 備註 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| exp01_w1_r1 | | | | | | | | | | | | | |
| exp01_w2_r1 | | | | | | | | | | | | | |
| exp01_w4_r1 | | | | | | | | | | | | | |
| exp01_w1_r2 | | | | | | | | | | | | | |
| exp01_w2_r2 | | | | | | | | | | | | | |
| exp01_w4_r2 | | | | | | | | | | | | | |

**跑完後回答**（寫報告用）：

1. 2 台和 4 台的加速比是多少？和理想值 2、4 差多少？差距主要來自哪裡（開機時間、task 分配不均、最後一批 task 的長尾）？
2. 「只算渲染時間」和「總時間」的加速比差多少？這個差距就是開機延遲的影響。
3. 費用是否隨 worker 數增加？增加了幾 %？

---

## 4. EXP 02：Chunk 大小

**問題**：每個 task 渲染幾格最好？chunk 小，載入場景的開銷變大；chunk 大，最後會有少數 worker 拖很久（長尾）。

| 設定 | 值 |
|---|---|
| Chunk size | 1、5、10 |
| Worker | 4（固定） |
| 重複 | 每種 2 次，共 6 次 |

```powershell
python experiments/run.py exp02 --chunk 1 5 10 --workers 4 --repeat 1
```

```powershell
python experiments/run.py exp02 --chunk 1 5 10 --workers 4 --repeat 2
```

**EXP 02 紀錄表**

| label | 日期時間 | job id | 狀態 | tasks | total_sec | render_sec | avg_task_sec | 每格秒數 (=avg_task_sec÷chunk) | worker_hours | est_cost_usd | utilization | 備註 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| exp02_c1_w4_r1 | | | | 120 | | | | | | | | |
| exp02_c5_w4_r1 | | | | 24 | | | | | | | | |
| exp02_c10_w4_r1 | | | | 12 | | | | | | | | |
| exp02_c1_w4_r2 | | | | 120 | | | | | | | | |
| exp02_c5_w4_r2 | | | | 24 | | | | | | | | |
| exp02_c10_w4_r2 | | | | 12 | | | | | | | | |

**跑完後回答**：

1. 每格秒數隨 chunk 變大而下降多少？這代表每個 task 的固定開銷大約幾秒？（`fit_model.py` 會用線性擬合自動算出來）
2. chunk 10 只有 12 個 task 給 4 台 worker，最後一輪有沒有 worker 閒置？`utilization` 有沒有變差？（120、24、12 個 task 都能被 4 整除，所以差異主要來自每個 task 的固定開銷，不要直接歸因到長尾）
3. 之後 EXP05 要用哪個 chunk size？預設是 1，如果 EXP02 顯示 5 明顯比較好，就**在 EXP05 全部改用 `--chunk 5`**，並在報告中說明原因。

> **A 做到這裡，就把 `results/` 資料夾交給 B**，讓 B 先擬合模型（第 7 節）。

---

## 5. EXP 03：Spot vs On-Demand 成本

**問題**：Spot 比 On-Demand 便宜多少？會不會因為中斷而重試，反而變慢？

### 5.1 建立 On-Demand fleet（只做一次）

Deadline Cloud Console → `dara-farm` → **Fleets** → Create fleet：

- 名稱 `dara-fleet-od`，**除了 Instance market type 選 On-Demand 之外，其他設定都和 `dara-fleet-spot` 一樣**（2 vCPU、相同記憶體、min 0、max 4）
- 和 `dara-queue` 建立關聯
- 把 Fleet ID 填到 `config.json` 的 `fleet_id_ondemand`

確認兩個 fleet 都在：

```powershell
python experiments/fleet.py status
```

### 5.2 執行

腳本會自動切換由哪個 fleet 接工作，跑完會切回 Spot。

| 設定 | 值 |
|---|---|
| Market | spot、on-demand |
| Worker | 4 |
| Chunk | 1（或 EXP02 選定的值） |
| 重複 | 每種 2 次，共 4 次 |

```powershell
python experiments/run.py exp03 --market spot --workers 4 --repeat 1
```

```powershell
python experiments/run.py exp03 --market on-demand --workers 4 --repeat 1
```

```powershell
python experiments/run.py exp03 --market spot --workers 4 --repeat 2
```

```powershell
python experiments/run.py exp03 --market on-demand --workers 4 --repeat 2
```

（選做）混合：`--market both` 會讓兩個 fleet 同時接工作。

**EXP 03 紀錄表**

| label | 日期時間 | job id | 狀態 | total_sec | worker_hours | 單價 | est_cost_usd | retries | failed_tasks | 有沒有 Spot 中斷 | 備註 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| exp03_spot_w4_r1 | | | | | | | | | | | |
| exp03_on-demand_w4_r1 | | | | | | | | | | | |
| exp03_spot_w4_r2 | | | | | | | | | | | |
| exp03_on-demand_w4_r2 | | | | | | | | | | | |

**和實際帳單比對**：Cost Explorer 大約要 24 小時後才會出現數字。隔天到 Billing → **Cost Explorer**，篩選 Service = `AWS Deadline Cloud`、Granularity = Daily，把當天的實際費用填進下表，和 `est_cost_usd` 的加總比較：

| 日期 | 當天跑的實驗 | est_cost_usd 加總 | Cost Explorer 實際 | 誤差 % |
|---|---|---|---|---|
| | | | | |
| | | | | |

`retries > 0` 時，到 monitor 看那個 task 的 log，判斷是不是 Spot 中斷造成的（log 會顯示 worker 被中斷，或 session 異常結束）。

---

## 6. EXP 04：執行中動態調整

**問題**：job 跑到一半改 worker 上限，實際 worker 數多久才會跟上？這個「恢復時間」就是 DARA 決定要多早加 worker 的依據。

| 設定 | 值 |
|---|---|
| 擴充 | 1 → 4 |
| 縮減 | 4 → 1 |
| 切換時機 | 進度 30% |
| 重複 | 每種 2 次，共 4 次 |

```powershell
python experiments/run.py exp04 --from 1 --to 4 --repeat 1
```

```powershell
python experiments/run.py exp04 --from 4 --to 1 --repeat 1
```

```powershell
python experiments/run.py exp04 --from 1 --to 4 --repeat 2
```

```powershell
python experiments/run.py exp04 --from 4 --to 1 --repeat 2
```

執行中會看到 `進度 30%，把 worker 上限從 1 改成 4`，之後實際 worker 數達到目標時會印出恢復時間。

**EXP 04 紀錄表**

| label | 日期時間 | job id | switch_t_sec | reached_t_sec | recovery_sec | tasks_per_min_before | tasks_per_min_after | total_sec | retries | 縮減時 task 有沒有被中斷 | 備註 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| exp04_1to4_r1 | | | | | | | | | | — | |
| exp04_4to1_r1 | | | | | | | | | | | |
| exp04_1to4_r2 | | | | | | | | | | — | |
| exp04_4to1_r2 | | | | | | | | | | | |

**跑完後回答**：

1. 擴充（1→4）的恢復時間是幾秒？和 EXP01 的 `first_task_latency_sec` 差不多嗎？
2. 縮減（4→1）時，多出來的 worker 是做完手上的 task 才離開，還是立刻被中斷？（`retries` = 0 代表沒有被中斷）大約幾秒後 active 降到 1？
3. 切換前後的吞吐量（tasks/分）比例，接近 4:1 = 4 倍嗎？

`analyze.py` 會畫出每次實驗的「設定上限 vs 實際 worker」時間圖，適合放進報告。

---

## 7. 建立模型並部署 DARA

> 用朋友的 CMF（雪梨）時，第 7、8 節改照 **`docs/DARA_GUIDE.md`** 做：裡面有開權限、`config.json` 要填的值、已經算好的 EXP05 deadline，以及 CMF 才有的檢查項目。

### 7.1 擬合模型（B 做，需要 A 的 `results/`）

```powershell
python experiments/fit_model.py
```

畫面會印出：

- task 時間 = `固定開銷 + chunk × 每格秒數`
- 開機延遲中位數
- 多台效率
- **回測**：用模型預測 EXP01 每一次的總時間，和實際值比較，最後印出 MAPE（平均絕對誤差 %）

**模型紀錄**

| 模型版本 | sec_per_frame | chunk_overhead_sec | boot_sec | idle_tail_sec | efficiency | 回測 MAPE % | 使用的資料 |
|---|---|---|---|---|---|---|---|
| | | | | | | | EXP01 __ 筆、EXP02 __ 筆、EXP04 __ 筆 |

MAPE 超過 20% 時，先檢查 EXP01 有沒有異常的那一次（例如失敗或 Spot 中斷），在 `results/exp01_summary.csv` 把那一列的 `status` 改成別的值，`fit_model.py` 只會使用 `SUCCEEDED` 的列。

### 7.2 部署（B 做）

```powershell
aws sso login --profile dara
```

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\deploy.ps1
```

新帳號如果出現 CloudFront 帳號驗證錯誤，改加 `-NoCloudFront`，網頁改在本機開（詳見 README 第 4 節）。

部署完成後，`config.json` 會自動填好 `dara_table`、`api_url`、`api_token`。

### 7.3 上傳擬合好的模型

```powershell
python experiments/fit_model.py --upload
```

之後只要模型有更新（例如多跑了幾次實驗），就再執行一次這個指令。controller 下一分鐘就會改用新模型，不用重新部署。

### 7.4 在網頁上測試 DARA（A + B）

1. 打開 deploy 印出的網址，按「設定」→ 貼上 `config.json` 的 `api_token`
2. 送出一個小 job：`python experiments/run.py smoke --no-cold`
3. 在網頁左側點這個 job → 在「DARA 自動調整」選 **省時優先** → 按「開始」
4. 跳出「DARA 預估」視窗，顯示幾台 worker、約幾分鐘、約多少錢，以及省錢優先的對照。先按「**取消**」，確認沒有任何設定被改變
5. 再按一次「開始」→「**確認開始**」
6. 確認：
   - [ ] DARA 狀態顯示「管理中：省時優先」和開始時的預估
   - [ ] 「最新一次決策」出現候選方案表，每分鐘多一筆決策紀錄
   - [ ] Worker 上限有被改掉（Deadline Cloud monitor 裡 job 的 Max workers 也會跟著變）
   - [ ] job 結束後，DARA 狀態顯示「已結束」，並列出實際完成時間和費用與開始時預估的差距
7. 再送一個 smoke job，改用 **省錢優先** 測一次，比較兩次的 worker 數、時間和費用
8. CloudWatch → Log groups → `/aws/lambda/dara-ControllerFunction-xxx`：確認沒有錯誤

**網頁測試紀錄**

| job id | 選擇 | 預估 worker | 預估時間（分） | 預估費用 | 實際時間（分） | 實際費用 | 時間誤差 | 費用誤差 | 備註 |
|---|---|---|---|---|---|---|---|---|---|
| job-d8ec6fef… | 省時優先 | 4 | 2.45 | $0.0132 | 12.61 | $0.0031 | +415% | −77% | 舊的 STOPPED worker 紀錄佔滿 fleet 名額，機器空等約 10 分鐘才開始算，時間**不能**當正常結果；清掉後 10 格約 70 秒算完（之後 DARA 已改成自動清） |
| job-cee71f8e… | 省錢優先 | 1 | 4.29 | $0.0053 | 4.33 | $0.0029 | +0.9% | −46% | DARA 先自動清掉 3 筆舊紀錄再開 1 台；中途改成 2 台。實際費用只算 session 時間（不含開機和閒置），所以比預估低 |

> 網頁只提供「省錢優先」和「省時優先」兩個選項。EXP05 需要的 deadline 模式和固定台數，由下一節的 `run.py` 直接設定，不經過網頁。

---

## 8. EXP 05：DARA vs 固定 worker

**問題**：在相同的 deadline 和 budget 下，DARA 能不能比固定 worker 數**更常準時**，或在準時的前提下**更省錢**？

### 8.1 計算 deadline 和 budget（用 EXP01 的結果）

從 `results/exp01_summary.csv` 取平均值（相同 chunk size）：

| 數值 | 來源 | 填入 |
|---|---|---|
| T2 = 2 台的平均 total_sec | EXP01 w2 | 1081.9 秒 |
| T4 = 4 台的平均 total_sec | EXP01 w4 | 623.4 秒 |
| C4 = 4 台的平均 est_cost_usd | EXP01 w4 | $0.0419 |

| Deadline 等級 | 公式 | 分鐘（÷60，四捨五入） | 預期結果 |
|---|---|---|---|
| loose（寬鬆） | 1.3 × T2 | 23.4 | fixed2、fixed4 都來得及，DARA 應該比 fixed4 便宜 |
| medium（中等） | (T2 + T4) ÷ 2 | 14.2 | fixed2 來不及，DARA 應該比 fixed4 便宜 |
| tight（嚴格） | 1.1 × T4 | 11.4 | fixed2 來不及；DARA 最多也只有 4 台，重點看它有沒有及早加到 4 台而準時 |
| **Budget（全部相同）** | 1.5 × C4 | $0.063 | |

### 8.2 執行

共 3 個 deadline × 3 種方法 × 2 次 = **18 次**。建議順序：同一個 deadline 等級的三種方法輪流跑，再換下一個等級。

```powershell
python experiments/run.py exp05 --class loose --method fixed2 --deadline-min <loose> --budget <B> --repeat 1
```

```powershell
python experiments/run.py exp05 --class loose --method fixed4 --deadline-min <loose> --budget <B> --repeat 1
```

```powershell
python experiments/run.py exp05 --class loose --method dara --deadline-min <loose> --budget <B> --repeat 1
```

把 `<loose>`、`<B>` 換成 8.1 算出的數字。`medium`、`tight` 依此類推，再全部跑一次 `--repeat 2`。

如果 EXP02 決定用 chunk 5，每個指令都要加 `--chunk 5`。

說明：

- deadline 從**送出 job 的那一刻**開始算
- 三種方法都會登記到 DARA，所以網頁上都看得到。`fixed2`、`fixed4` 用 fixed 模式（只記錄預測、不調整），`dara` 用 deadline 模式，worker 範圍 1～4
- 執行中可以開網頁看 DARA 的即時決策（展示時很好用）

**EXP 05 紀錄表**

| label | 日期時間 | job id | deadline_min | budget | total_sec | 準時（met_deadline） | finish_vs_deadline_sec | est_cost_usd | 預算內 | worker_hours | peak_active | 備註 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| exp05_loose_fixed2_r1 | 11-30 22:37 | job-da2a892c… | 23.4 | $0.063 | 1090 | ✅ | −316 | $0.0331 | ✅ | 0.551 | 2 | |
| exp05_loose_fixed4_r1 | 11-30 22:56 | job-8975d40f… | 23.4 | $0.063 | 644 | ✅ | −761 | $0.0333 | ✅ | 0.555 | 4 | |
| exp05_loose_dara_r1 | 11-30 23:07 | job-67eff793… | 23.4 | $0.063 | 1349 | ✅ | −56 | $0.0335 | ✅ | 0.558 | 3 | 1 個 task 重跑 |
| exp05_medium_fixed2_r1 | 11-30 23:31 | job-47daa75b… | 14.2 | $0.063 | 1083 | ❌ | +230 | $0.0329 | ✅ | 0.549 | 2 | |
| exp05_medium_fixed4_r1 | 11-30 23:49 | job-f9f8f549… | 14.2 | $0.063 | 609 | ✅ | −243 | $0.0333 | ✅ | 0.555 | 4 | |
| exp05_medium_dara_r1 | 12-01 00:00 | job-f7c416c4… | 14.2 | $0.063 | 842 | ✅ | −10 | $0.0336 | ✅ | 0.560 | 4 | 1 個 task 重跑 |
| exp05_tight_fixed2_r1 | 12-01 00:15 | job-a02b6fc3… | 11.4 | $0.063 | 1108 | ❌ | +423 | $0.0332 | ✅ | 0.554 | 2 | |
| exp05_tight_fixed4_r1 | 12-01 00:35 | job-506f61cb… | 11.4 | $0.063 | 608 | ✅ | −77 | $0.0332 | ✅ | 0.553 | 4 | |
| exp05_tight_dara_r1 | 12-01 00:46 | job-ba2207d0… | 11.4 | $0.063 | 672 | ✅ | −12 | $0.0331 | ✅ | 0.552 | 4 | |
| exp05_loose_fixed2_r2 | 12-01 00:58 | job-2db57344… | 23.4 | $0.063 | 1155 | ✅ | −250 | $0.0327 | ✅ | 0.546 | 2 | 機器 166 秒才開始算（平常約 100 秒） |
| exp05_loose_fixed4_r2 | 12-01 01:17 | job-95466d6d… | 23.4 | $0.063 | 632 | ✅ | −773 | $0.0329 | ✅ | 0.548 | 4 | |
| exp05_loose_dara_r2 | 12-01 01:29 | job-492f570f… | 23.4 | $0.063 | 1310 | ✅ | −95 | $0.0335 | ✅ | 0.558 | 3 | 機器 162 秒才開始算 |
| exp05_medium_fixed2_r2 | 12-01 02:05 | job-b75b652d… | 14.2 | $0.063 | 1089 | ❌ | +237 | $0.0331 | ✅ | 0.551 | 2 | 等 02:00 的 NightlyZero 過了才送出 |
| exp05_medium_fixed4_r2 | 12-01 02:24 | job-3ee8cab4… | 14.2 | $0.063 | 614 | ✅ | −238 | $0.0330 | ✅ | 0.551 | 4 | |
| exp05_medium_dara_r2 | 12-01 02:35 | job-8559db8f… | 14.2 | $0.063 | 832 | ✅ | −20 | $0.0335 | ✅ | 0.558 | 4 | 1 個 task 重跑 |
| exp05_tight_fixed2_r2 | 12-01 02:49 | job-84999955… | 11.4 | $0.063 | 1090 | ❌ | +406 | $0.0330 | ✅ | 0.550 | 2 | |
| exp05_tight_fixed4_r2 | 12-01 03:08 | job-9d2bfcdd… | 11.4 | $0.063 | 644 | ✅ | −40 | $0.0335 | ✅ | 0.558 | 4 | |
| exp05_tight_dara_r2 | 12-01 03:19 | job-860b769f… | 11.4 | $0.063 | 792 | ❌ | +108 | $0.0333 | ✅ | 0.555 | 4 | 機器 282 秒才開始算（平常約 100 秒）；算圖本身 509 秒，和 fixed4 差不多 |

> 完整 job id 在 `results/exp05_summary.csv`。18 次全部 SUCCEEDED，沒有失敗的 task。所有機器都是 Spot（c6a.large，$0.06/小時）。

**DARA 決策觀察**（只有 dara 的那幾次要填，從網頁或 `results/exp05/*_dara_log.csv` 看）

「最後一次預測誤差」= 預測完成時間 − 實際完成時間；負數代表預測得比實際早。

| label | 初始 worker 數 | 調整了幾次 | 最多用到幾台 | 有沒有出現 AT_RISK | 最後一次預測完成時間的誤差（秒） | 觀察 |
|---|---|---|---|---|---|---|
| exp05_loose_dara_r1 | 2 | 3（2→3→2→1） | 3 | 沒有 | −25 | 送出約 4 分鐘後判斷 2 台會太趕，加到 3 台；進度領先後慢慢減到 1 台，最後早 56 秒完成 |
| exp05_medium_dara_r1 | 4 | 3（4→3→2→1） | 4 | 沒有 | −11 | 先開滿 4 台，送出約 5 分鐘後開始逐步減台，最後早 10 秒完成 |
| exp05_tight_dara_r1 | 4 | 1（4→3） | 4 | 有（前 7 分鐘） | −15 | 一開始就判斷可能來不及，直接開 4 台；進度追上後警示解除，最後 2 分鐘才減台 |
| exp05_loose_dara_r2 | 2 | 3（2→3→2→1） | 3 | 沒有 | −4 | 機器 162 秒才開始算，DARA 送出約 5 分鐘後加到 3 台補回來 |
| exp05_medium_dara_r2 | 4 | 2（4→3→2） | 4 | 沒有 | −13 | 和 r1 幾乎一樣，最後早 20 秒完成 |
| exp05_tight_dara_r2 | 4 | 1（4→1，job 快結束時） | 4 | 有（整段） | −14 | 機器 282 秒才開始算，開頭就晚了約 3 分鐘，4 台全速也追不回，晚 108 秒 |

**跑完後回答**：

1. 每個 deadline 等級下，三種方法的準時率和平均費用各是多少？（`analyze.py` 會自動彙整）

   | deadline | fixed2 準時／費用 | fixed4 準時／費用 | DARA 準時／費用 |
   |---|---|---|---|
   | loose 23.4 分 | 2/2，$0.0329 | 2/2，$0.0331 | 2/2，$0.0335 |
   | medium 14.2 分 | 0/2，$0.0330 | 2/2，$0.0332 | 2/2，$0.0336 |
   | tight 11.4 分 | 0/2，$0.0331 | 2/2，$0.0334 | 1/2，$0.0332 |
   | **合計準時** | **2/6** | **6/6** | **5/6** |

2. loose 和 medium：DARA 比 fixed4 省了幾 %？有沒有犧牲準時率？
   - **沒有省**，反而貴約 1%（loose $0.0335 vs $0.0331；medium $0.0336 vs $0.0332）。準時率沒有犧牲（4 次都準時）
   - 原因：費用只算機器實際算圖的 session 時間，而 4 台的效率還有 0.925，總工作量幾乎固定，所以台數多少，費用都差不多
   - 改用「機器註冊在 fleet 的時間」（含閒置）來算，DARA 也貴 2～3%（loose 2083 vs 2038 秒、medium 2103 vs 2032 秒）。原因是減台時機器要等手上的 task 做完，controller 也只有每分鐘檢查一次，會多出一點閒置時間
   - DARA 的好處在別的地方：loose 最多只用 3 台（fixed4 是 4 台），可以讓出配額給其他 job；medium 時 fixed2 會來不及，DARA 自己選到夠用的台數
3. tight：DARA 的上限和 fixed4 一樣是 4 台，它有沒有一樣準時？如果沒有，是不是太晚加到 4 台？
   - 2 次裡 1 次準時（早 12 秒），fixed4 是 2 次都準時
   - **不是太晚加到 4 台**：兩次都是一開始就判斷可能來不及（AT_RISK），直接開 4 台
   - r2 晚 108 秒，是因為機器 282 秒才開始算。算圖本身 509 秒，和 fixed4 差不多。tight 本來就很邊緣，fixed4 r2 也只早 40 秒
4. 預測誤差：job 剛開始時（進度 0～25%）和快結束時（75～100%）的誤差差多少？
   - 0～25%：平均誤差 161 秒；75～100%：平均誤差 19 秒（25～50% 為 161 秒、50～75% 為 98 秒）
   - 剛開始誤差大，主要是機器開機到開始算的時間不固定（這次 93～282 秒）；開始算之後，每格的時間很穩定（約 16.3 秒），預測就準了
5. DARA 失敗的案例，原因是什麼？（模型低估開機時間？Spot 中斷？冷卻時間太長？）
   - 唯一沒準時的是 tight r2，原因是**模型低估了開機時間**：模型用 94 秒（EXP01～04 是 81～154 秒），這次實際 282 秒
   - 不是 Spot 中斷（沒有重試、沒有失敗的 task），也不是冷卻時間（DARA 一開始就開 4 台，沒有調整）
   - DARA 為了不多開機器，會把完成時間排得很接近 deadline（這 6 次只留 10～95 秒），所以開機一慢就來不及。改進方向：開機時間改用比較保守的值（例如過去紀錄的 90 百分位），或選台數時多留一段安全時間

---

## 9. 分析與出圖

```powershell
python experiments/analyze.py
```

會產生 `results/report/report.md`（所有實驗的彙整表格）和這些圖：

| 圖 | 內容 |
|---|---|
| `exp01.png` | 加速比 vs worker 數（含理想線）、每次費用 |
| `exp02.png` | 總時間、每格秒數 vs chunk size |
| `exp04_*.png` | 設定上限 vs 實際 worker 的時間圖 |
| `exp05.png` | 各 deadline 等級的準時率和平均費用 |

在 VS Code 或 GitHub 上打開 `report.md` 就能直接看到表格和圖。報告建議的結構：EXP01→02→03→04 建立模型 → 模型回測誤差 → EXP05 結果 → 限制與未來改進。

---

## 10. 收工與清理

### 每天結束時

- [ ] 確認沒有還在跑的 job：在 monitor 裡把不要的 job **Cancel**
- [ ] `python experiments/fleet.py status`：確認 worker 已經歸 0（沒有 job 後幾分鐘就會自動縮到 0）
- [ ] （選做）沒有要用網頁時暫停 controller：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Pause
```

### 全部實驗做完後

1. 備份 `results/` 資料夾
2. 刪除 DARA stack：

```powershell
powershell -ExecutionPolicy Bypass -File .\infra\teardown.ps1 -Delete
```

3. Deadline Cloud Console：刪除 fleet → queue → farm
4. S3 Console：清空並刪除 job attachments bucket 和 `dara-artifacts-*` bucket
5. Budgets、Cost Explorer：確認之後幾天沒有新的費用

---

## 11. 疑難排解

| 症狀 | 處理方式 |
|---|---|
| 建立 Fleet 失敗：`We are unable to process your request for createfleet. Please reach out to your support representative.`（Farm、Queue 都正常） | 帳號還在免費方案（Free plan），不支援 Deadline Cloud。升級成 Paid plan 後重建 fleet（見 1.1 節）。已經是付費方案還是失敗，或剛註冊帳號還在驗證中，就開 Support case（Account and billing 類，免費） |
| `找不到 deadline 指令` | `pip install "deadline[gui]"`，然後重開 PowerShell |
| `ExpiredToken`、`Token has expired`、`SSO session` 相關錯誤 | `aws sso login --profile dara`。如果是監控中途過期，重新登入後腳本會自動繼續（它每 15 秒會重試） |
| Job 一直 `READY`，沒有 worker | `python experiments/fleet.py status`：fleet max 是不是 0？queue 關聯是不是 `ACTIVE`？Service Quotas 夠不夠？Spot 容量不足時可以先改用 On-Demand fleet |
| Task 失敗 `FAILED` | monitor → job → 失敗的 task → **Logs** 看錯誤 |
| Log 出現 `blender: command not found` | Queue 沒有 conda queue environment，或 `conda_packages` 打錯。到 Queue → Queue environments 確認 |
| Log 出現找不到 .blend | `config.json` 的 `scene_file` 路徑錯，或檔案不存在 |
| `NOT_COMPATIBLE` | Fleet 的 OS 或硬體不符合。這個模板沒有特別要求，通常是 fleet 被設成 Windows |
| 中文顯示亂碼 | 先執行 `$env:PYTHONUTF8=1` 再跑腳本 |
| `.ps1` 無法執行（執行原則） | 用 `powershell -ExecutionPolicy Bypass -File .\infra\deploy.ps1` |
| 部署時 CloudFront 帳號驗證錯誤 | 加 `-NoCloudFront`，或開 Support case 請 AWS 驗證帳號 |
| 網頁顯示 `token 錯誤` | 「設定」裡的 token 要和 `config.json` 的 `api_token` 完全一樣 |
| 網頁顯示 `Failed to fetch` | API URL 填錯，或 stack 還沒部署完成 |
| DARA 一直沒有改 worker 數 | 網頁上看決策理由：可能在冷卻中（3 分鐘），或目前的數字已經是最佳值。CloudWatch 看 controller log |
| `est_cost_usd` 全部是 0 | `config.json` 的 `price_per_worker_hour` 沒填 |
| 實驗中途電腦睡眠 | 重開後用 `watch` 指令接回（job 在雲端會繼續跑），並在備註寫明 |

---

## 附錄 A：實驗日誌範本

每一個實驗時段複製一份，記錄在共用文件中。

```
日期：          操作者：
開始時 Credits 剩餘：$          結束時 Credits 剩餘：$          差額：$
今天跑的實驗（label）：
-
-
異常狀況（失敗、Spot 中斷、電腦睡眠、手動取消...）：
-
其他觀察：
-
```

## 附錄 B：產生 MP4（展示用）

做實驗時 `MakeVideo` 都是 `false`，避免影響時間量測。展示時如果要一支 MP4，有兩種做法：

**做法 1：在雲端由 Encode step 產生**（需要 conda-forge 的 ffmpeg）

```powershell
deadline bundle submit bundles/blender_render --yes --profile dara --farm-id <farm-id> --queue-id <queue-id> --name "DARA demo" -p BlendFile=<完整路徑>\dara_test.blend -p OutputDir=<完整路徑>\renders\demo -p MakeVideo=true -p "CondaPackages=blender ffmpeg" -p "CondaChannels=deadline-cloud conda-forge"
```

完成後用 `deadline job download-output` 下載，`renders/demo/video.mp4` 就是成品。如果 Encode step 失敗（例如 conda-forge 無法使用），改用做法 2。

**做法 2：下載 PNG 後在自己電腦上接**

```powershell
winget install Gyan.FFmpeg
```

```powershell
ffmpeg -framerate 24 -start_number 1 -i renders\demo\frame_%04d.png -c:v libx264 -pix_fmt yuv420p renders\demo\video.mp4
```
