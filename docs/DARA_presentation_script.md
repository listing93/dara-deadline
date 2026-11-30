# DARA 期末報告：英文簡報講稿

> 每頁的英文講稿也放在投影片的「講者備註」裡，內容和本文件相同。
>
> **2026-11-30 更新**：已填入 EXP01–04 和模型的實測數字，資料來源是 `results/exp0*_summary.csv`、`results/report/report.md`、`dara/model.json`。新增第 10 頁「模型預測 vs 實測」。EXP05 還沒跑，結果仍是 `[__]`。

---

## 0. 總覽

講者分工依照 README 的 A/B 分工：
- **Speaker A** 負責帳號和實驗（EXP01–04、CMF、安全網）
- **Speaker B** 負責網頁和 DARA

| # | 投影片 | 講者 | 時間 | 學自範例的技巧 |
|---|---|---|---|---|
| 1 | Cover：DARA | B | 0:35 | 兩句話交代我們是誰、做什麼；用 *most importantly* 點出重點 |
| 2 | Motivation and Objectives | B | 1:10 | 左欄痛點、右欄目標，一對一對應；First / Second / Third |
| 3 | Three Building Blocks | A | 1:10 | 三欄並列；*Before diving into…* 預告 |
| 4 | System Architecture | B | 1:20 | 分層架構圖；*This is where the magic happens* |
| 5 | How DARA Decides, Every Minute | B | 1:35 | 五步驟；*Crucially… Why? Because…* |
| 6 | Key Cloud Design | A | 1:30 | 三大點，每點配具體數字；*We didn’t just…* |
| 7 | One Choice for the User | B | 0:40 | 把技術翻成使用者看到的東西 |
| 8 | Experiment Design: EXP 01–05 | A | 1:05 | 用表格取代 bullet；先講公平比較條件 |
| 9 | What EXP 01–04 Taught Us | A | 1:35 | 大數字加一句意義；**這是範例沒有、我們可以超越的地方** |
| 10 | DARA’s Model vs Real Runs | A | 1:05 | 預測和實測並排的長條圖：用證據說話 |
| 11 | EXP 05: DARA vs Fixed Workers | A | 1:20 | 先說計畫（模型預期），再放結果 |
| 12 | Challenges and Future Work | A | 1:10 | 誠實講限制：限制 → 原因 → 我們的做法 → 下一步 |
| 13 | Live Demo | B | 約 2:00 | Demo 證明前面說的設計真的會動 |
| 14 | Summary | B | 0:35 | *To summarize… not only… but also…*；邀請提問 |

- **總長**：講稿約 1,950 字。以每分鐘約 120 字計算，約 **16 分鐘**（含 Demo 旁白）。
- **分工**：Speaker A 約 9 分鐘，Speaker B 約 7 分鐘。
- **時間太長的話**：看第 4 節，有縮到 12 分鐘和 10 分鐘兩種版本。

---

## 1. 上台前還要填的地方

投影片和講稿裡剩下的 `[__]`、`[Name A]` 等方括號，都要換成真實資料。**沒有實驗數字之前，不要自己填估計值。**

| 位置 | 要填什麼 | 資料來源 |
|---|---|---|
| 投影片 1 | `[Name A] · [Name B]`、`[Course name] · [Date]` | — |
| 講稿 1 | `[team name]` | — |
| 講稿 2、3、5、6、7、12、13 | 換講者時的 `[Name A]`、`[Name B]` | — |
| 投影片 11 表格 | Fixed 2 / Fixed 4 / DARA 每格的「準時與否 · 費用」，共 9 格 | EXP05 紀錄表（每格取 2 次平均） |
| 投影片 11 結果框 | DARA 準時次數（共 6 次）、比 Fixed 4 省幾 %、完成時間誤差（分）、費用誤差（%） | EXP05 + 決策紀錄的 `finish_error_sec`、`cost_error_usd` |
| 講稿 11 最後一段 | 同上，`[Results:]` 那段 | 同上 |
| 講稿 13（Demo） | Demo 實際看到的 worker 數、分鐘、費用 | 照實際 Demo 填 |
| 講稿 14 | `[and EXP 05 results that show …]` | 依 EXP05 結果改寫。結果不如預期也照實說 |

**已經填好、不用再改**：投影片 3、5、6、8、9、10、14 的實測數字，以及第 11 頁的 deadline、預算和 DARA 預定的台數。

> **Demo 前務必確認**：在 customer-managed fleet（CMF）模式下，worker 是 EC2 Auto Scaling group 開出來的。`dara/controller.py` 除了改 `maxWorkerCount`，也會調整 ASG 的機器台數（見 `common/asg.py`）：加台數時提高 desired capacity，減台數時只關「開機中或閒置（沒有 session）」的機器。但**只有在 controller Lambda 設了環境變數 `ASG_NAME` 和 `FLEET_ID` 時才會做**。

### 這次填進去的數字和出處

| 數字 | 投影片 | 出處 |
|---|---|---|
| 每格約 16 s（chunk 1 的平均 task 16.3–16.5 s） | 3 | EXP01 `avg_task_sec` |
| Spot $0.06 / On-Demand $0.12 每 worker-hour | 3 | EXP03 價格 |
| 新 worker 約 90 s 才開始第一個 task | 5 | `model.json` `boot_sec` = 94 |
| 4 台比 1 台快 3.3×（34.5 → 10.4 分），渲染部分 3.7× | 9 | `report.md` EXP01 |
| 1 → 4 台費用只多 21%（$0.0346 → 約 $0.042），時間少 70% | 9 | EXP01 `est_cost_usd` |
| chunk 10 比 chunk 1：總時間 −22%、費用 −20%；每個 task 約 5 s 固定開銷 | 9 | EXP02、`model.json` |
| Spot 比 On-Demand 便宜 44%（$0.0437 vs $0.0785），0 次中斷；第一個 task 晚約 1 分鐘 | 9 | EXP03 |
| 1 → 4：新 worker 93.5 / 94.6 s 後開始，吞吐量 3.5 → 14.1 task/分；4 → 1：38.8 / 44.9 s 生效，沒中斷 task | 9 | EXP04 |
| 模型 vs 實測：1 台 34.2 / 34.5、2 台 18.1 / 18.0、4 台 10.4 / 10.4 分 | 10 | `run_log.txt`、`report.md` |
| task = 4.96 s + chunk × 11.38 s；boot 94 s（14 次量測，81–154 s）；效率 1.00 / 0.99 / 0.925 | 10 | `model.json` |
| 回測誤差 MAPE 4.1%；EXP01 在 1% 內；EXP02 低估 3–16% | 10 | `model.json` `backtest_mape_pct` |
| Deadline：loose 23.4、medium 14.2、tight 11.4 分；預算 $0.063 | 11 | T2 = 1081.9 s、T4 = 623.4 s、C4 = $0.0419 |
| DARA 預定：loose 2 台（≈18.1 分）、medium 3 台（≈12.6 分）、tight 4 台（≈10.4 分，標為 at risk） | 11 | `results/run_log.txt` |

---

## 2. 逐頁英文講稿

### Slide 1 — Cover　［Speaker B · 0:35］

Hi everyone, we are [team name]. Our project is DARA, which stands for Deadline-Aware Resource Allocation for cloud rendering. As the name suggests, our goal is to render a Blender animation before its deadline, while spending as little money as possible.
In this presentation, we will walk you through our motivation, the system we built on AWS, and most importantly, how DARA decides how many render workers to use — and whether it really works.

> 技巧：開場 30 秒交代四件事。*As the name suggests* 用專案名稱帶出目標；*most importantly* 告訴老師重點在哪。

### Slide 2 — Motivation and Objectives　［Speaker B · 1:10］

Let’s start with why we built this. A 3D animation has many frames, and every frame takes time to render, so we split the frames across many cloud workers. But choosing the number of workers is hard.
First, if we use too few workers, the job misses its deadline. Second, if we use too many, we pay for startup and idle time. Third, most tools ask the user to guess a fixed number before the job starts — and that number never changes.
Here are our objectives. We want to meet the deadline, stay within the budget, and adjust the workers every minute based on live progress.
So our core question is: for the same render job, can DARA finish on time more often, or cost less while still meeting the deadline?
*[Hand-off]* Next, [Name A] will introduce the three building blocks we use.

> 技巧：*Let’s start with why we built this.* 是轉場句；用 First / Second / Third 列舉；最後拋出「核心問題」，第 11 頁會回答它。

### Slide 3 — Three Building Blocks　［Speaker A · 1:10］

Before diving into our architecture, let me quickly introduce the three building blocks we use.
The first is AWS Deadline Cloud, a managed render farm service. A job is split into tasks, and every job has a setting called maxWorkerCount — the maximum number of workers that can work on it. This is the knob DARA turns.
The second is EC2 Auto Scaling with Spot instances. Our workers run in an Auto Scaling group that we manage ourselves. In our setup, a Spot worker costs 6 cents per hour — half the On-Demand price — but AWS can take it back at any time.
The third is Blender. Our test scene has 120 frames, and each frame takes about 16 seconds on one worker. Frames are grouped into chunks, and each frame is saved as a PNG image.
*[Hand-off]* Now, [Name B] will walk you through our architecture.

> 技巧：*Before diving into…, let me quickly introduce…* 是範例原句。每一項都用一句話說明「跟 DARA 的關係」，例如 *This is the knob DARA turns.*

### Slide 4 — System Architecture　［Speaker B · 1:20］

Now, let’s look at the core of this project: our system architecture. As you can see in the diagram, we split the system into four layers.
The first is the frontend layer. The web page is a static site on S3, delivered through CloudFront.
The second is the API layer. The browser calls API Gateway, and a Lambda function reads the job status, makes estimates, and saves the user’s choice into DynamoDB.
The third is the control layer. This is where the magic happens. EventBridge triggers the DARA controller every minute. It reads the job’s progress, predicts the finish time and the cost, and updates the job’s maxWorkerCount. Because our fleet is customer-managed, it also sets the Auto Scaling group’s desired capacity, so the machines follow the decision.
The last is the render layer: AWS Deadline Cloud with a customer-managed fleet, which is an EC2 Auto Scaling group of up to four c6a.large workers. Scene files and rendered frames move through S3 job attachments.

> 技巧：*Now, let’s look at the core of this project.* 標示重點。用 The first / second / third / last 帶著聽眾照著圖走一遍。

### Slide 5 — How DARA Decides, Every Minute　［Speaker B · 1:35］

Next, I would like to explain how DARA makes a decision. Every minute, it runs five steps.
First, it gathers the state: how many tasks are done, how long each one actually took, and how many workers are running.
Second, it predicts. For every option from one to four workers, it estimates the finish time and the total cost. A new worker needs about 90 seconds before its first task, so DARA includes that delay.
Third, it filters. Any option that misses the deadline — even with a 10 percent safety margin — or goes over the budget is removed.
Fourth, it decides. In Save Cost mode, it picks the cheapest option. In Save Time mode, it picks the fastest one. If two options are within 5 percent, it takes the faster or the cheaper one.
Finally, it applies the decision and writes the reason into a log.
Crucially, there is a three-minute cooldown between changes. Why? Because without it, the worker count would keep jumping up and down. The only exception is when the deadline is at risk — then DARA can add workers immediately.
*[Hand-off]* Now, [Name A] will explain how we keep this system cheap and safe.

> 技巧：*Crucially, … Why? Because …* 是範例裡最好用的自問自答。每個數字（1 分鐘、10%、5%、3 分鐘）都配一個原因。

### Slide 6 — Key Cloud Design　［Speaker A · 1:30］

Next, I would like to introduce some specific cloud configurations we implemented to keep this system cheap and safe.
The first is scaling. Our account has a quota of 8 vCPUs, so we use at most four c6a.large workers, each with 2 vCPUs. The fleet minimum is zero, so when there is no job, we pay nothing. When DARA scales down, only booting or idle workers are removed, so we never stop a frame in the middle. In EXP 04, scaling down never interrupted a running task.
The second is cost safety. We didn’t just trust ourselves to turn things off. We added three safety nets: the Auto Scaling group goes back to zero every night at 2 a.m., a watchdog Lambda checks the queue every 10 minutes, and every instance lives at most 24 hours.
The third is security. Every service uses its own least-privilege IAM role created by CloudFormation, every API call needs a token, and the workers accept no inbound traffic at all.
*[Hand-off]* Back to [Name B], who will show what the user actually sees.

> 技巧：範例第 5 頁「Key Cloud Technical」的寫法：三大點，每點都有具體數字。*We didn’t just … We …* 表示「我們有想過，不是只用預設值」。

### Slide 7 — One Choice for the User　［Speaker B · 0:40］

For the user, all of this is just one choice on a web page: Save Cost or Save Time.
Before anything starts, the page shows an estimate — how many workers, how many minutes, and how much money — next to the other mode, so the user can compare. Nothing changes until the user confirms. Then DARA takes over.
After the job finishes, the page shows how close the estimate was to the real result.
*[Hand-off]* Next, [Name A] will present our experiments.

> 技巧：把前面的技術翻成使用者聽得懂的話（*For the user, all of this is just one choice…*）。

### Slide 8 — Experiment Design: EXP 01–05　［Speaker A · 1:05］

Next is our experiments. To build a reliable model and to test DARA fairly, we ran five experiments. All of them use the same Blender scene, the same worker type — c6a.large Spot, unless we say otherwise — and the same region, Sydney. Each setting was run twice.
EXP 01 measures the speedup with one, two, and four workers. EXP 02 changes the chunk size, from one to ten frames per task. EXP 03 compares Spot and On-Demand workers. EXP 04 changes the worker limit in the middle of a job, to see how fast the fleet responds.
These four experiments give us the numbers for DARA’s model.
Finally, EXP 05 is the real test: DARA against a fixed two-worker setup and a fixed four-worker setup, under loose, medium, and tight deadlines.

> 技巧：先講「公平比較條件」（same scene, same worker, same region, run twice），聽眾才會相信後面的數字。

### Slide 9 — What EXP 01–04 Taught Us　［Speaker A · 1:35］

Here is what we learned from the first four experiments.
First, with four workers, the job finished 3.3 times faster than with one worker — from 34.5 minutes down to 10.4. The render part alone was 3.7 times faster. The gap comes from a fixed startup of about 90 seconds in every run. And here is the good news: going from one to four workers cost only 21 percent more, while the time dropped by 70 percent.
Second, chunk size matters. With 10 frames per task instead of 1, the total time dropped by 22 percent and the cost by 20 percent, because every task has about 5 seconds of fixed overhead.
Third, Spot was 44 percent cheaper than On-Demand, with zero interruptions in our runs. The only downside: the first task started about one minute later.
Fourth, when we raised the limit from one to four, the new workers started rendering after about 94 seconds, and the throughput went up four times. When we lowered it from four to one, it took effect in about 40 seconds, and no running task was interrupted.
These numbers go directly into DARA’s model.

> 技巧：每個數字都配一句「所以呢」（*The gap comes from…*、*because…*、*The only downside…*）。*here is the good news* 讓聽眾注意到最有說服力的一點。

### Slide 10 — DARA’s Model vs Real Runs　［Speaker A · 1:05］

But how good is this model? This chart compares the model’s predictions with our real runs. For one, two, and four workers, the model predicted 34.2, 18.1, and 10.4 minutes. We measured 34.5, 18.0, and 10.4.
The model itself is simple. Each task takes about 5 seconds of overhead plus 11.4 seconds per frame, and a new worker needs about 94 seconds before its first task.
Across all the runs we fitted, the average error is 4.1 percent. The biggest misses were in EXP 02, where the model was 3 to 16 percent too optimistic, because those runs waited about 150 seconds for the first task.
That’s exactly why DARA keeps a 10 percent safety margin, and why it trusts the real task times more and more as the job runs.

> 技巧：*But how good is this model?* 是自問自答。誠實講最大誤差在哪、原因是什麼，再連回設計（10% 安全邊際）：缺點變成設計理由。

### Slide 11 — EXP 05: DARA vs Fixed Workers　［Speaker A · 1:20］

Now, EXP 05: the real test of DARA. We set three deadlines from the EXP 01 results: loose is 23.4 minutes, medium is 14.2 minutes, and tight is 11.4 minutes. The budget is 6.3 cents for every run.
Before running, we already know what DARA plans to do.
With the loose deadline, the model says two workers are enough, at about 18 minutes, so DARA should be cheaper than fixed four.
With the medium deadline, fixed two should be too slow — it needs 18 minutes — so DARA plans three workers, at about 12.6 minutes.
With the tight deadline, even four workers are predicted to need 10.4 minutes. That is inside the deadline, but not inside our 10 percent safety margin, so DARA uses all four workers and flags the job as at risk.
[Results:] Overall, DARA met [__] out of 6 deadlines and cost [__] percent less than fixed four. Its finish-time prediction was within [__] minutes, and its cost prediction within [__] percent.

> 計畫部分（deadline、預算、DARA 預定的台數）是真實數字，可以直接講。`[Results:]` 那段等 EXP05 跑完再改寫。如果實際結果跟計畫不同（例如 fixed 2 其實趕上了 medium），就照實說，再說明原因。

### Slide 12 — Challenges and Future Work　［Speaker A · 1:10］

Before we conclude, we want to be honest about the challenges we faced.
Our first plan used the AWS Learner Lab, but it blocks Deadline Cloud: we didn’t have the permission to create a render farm. So we moved to our own AWS account.
Then, creating a service-managed fleet was also blocked, so we built a customer-managed fleet on our own EC2 Auto Scaling group.
Finally, our request for more vCPU quota was rejected, so every experiment uses at most four workers.
Despite this, the whole control loop works end to end, from the web page to the render farm.
Our next steps are testing with larger fleets, choosing the chunk size automatically, mixing Spot and On-Demand workers, and scheduling several jobs on one fleet.
*[Hand-off]* Finally, [Name B] will show you a short demo.

> 技巧：範例 Future work 的四段式：限制 → 原因 → 我們的做法 → *Despite this, …* 正面收尾 → 下一步。

### Slide 13 — Live Demo　［Speaker B · 約 2:00］

Thank you, [Name A]. Now let me show you a short demo.
Here is our web page. This is the job list from our Deadline Cloud queue. I pick this job and choose Save Cost.
Before anything starts, the page shows the estimate: [__] workers, about [__] minutes, and about $[__]. Next to it, Save Time would need [__] workers and cost $[__].
I click Confirm. Now DARA takes over.
As you can see, at minute [__], the predicted finish time got too close to the deadline, so DARA raised the limit from [__] to [__] workers. The decision log shows the reason for every change.
In the Deadline Cloud console, you can see the new workers start rendering.
When the job finishes, the page compares the estimate with the real result: the finish time was off by [__] minutes, and the cost by [__] percent.
That’s the demo.

> 技巧：範例的 Demo 用字幕證明「CPU 超過 50% 就會擴展」，我們的 Demo 則證明「DARA 會照 deadline 調整 worker 數」。
> - 算圖要好幾分鐘，現場可以**先播錄好的影片**，再快轉到調整的那一刻。
> - 準備一份錄影當備案，以防網路或 AWS 太慢。
> - 新 worker 大約 90 秒才會開始算圖（EXP04），影片可以在這段等待時剪掉。

### Slide 14 — Summary　［Speaker B · 0:35］

To summarize, DARA is a deadline- and budget-aware controller for cloud rendering on AWS Deadline Cloud.
We have demonstrated not only a working system, from the web page to the render farm, but also a model that predicts real render times within about 4 percent — [and EXP 05 results that show …].
That concludes our presentation. Thank you for listening — we’re happy to take any questions.

> 技巧：*To summarize, … not only … but also …*。結尾用 *That concludes our presentation*，不要用範例那句 *Thanks for your listening*。

---

## 3. Q&A 預備（可能被問的問題）

**Q1. Why not just use the fleet’s own auto scaling?**
> The fleet’s auto scaling only follows how many tasks are waiting, so it would always use the maximum number of workers. It doesn’t know the deadline or the budget. DARA adds that knowledge: it limits each job to the number of workers it actually needs.

（中文要點：內建的自動擴展只看排隊的 task 數，不知道 deadline 和預算。）

**Q2. What happens if a Spot worker is taken back?**
> In our runs it never happened: EXP 03 had zero interruptions and zero retries. If it does happen, the task on that worker is retried on another worker — we allow up to two retries per task. And because DARA re-predicts every minute from the workers that are really running, it can raise the limit if the deadline becomes at risk.

**Q3. How do you calculate the cost?**
> Worker hours times the price per worker hour. For c6a.large in Sydney, we use 6 cents per hour for Spot and 12 cents for On-Demand, including the Deadline Cloud fee and the public IPv4 address. One full 120-frame job costs only about 3 to 4 cents on Spot, and EXP 01 to 03 cost about 70 cents in total.

（中文要點：單價來自 `config.json`，以 Billing 實際帳單為準。EXP04 的費用沒有記錄，所以只說 EXP 01–03。）

**Q4. How accurate are the predictions?**
> Very close for EXP 01 — within 1 percent — and 4.1 percent on average across all the runs we fitted. The biggest error was in EXP 02, up to 16 percent, because the first task started late. That’s why DARA keeps a 10 percent safety margin and trusts the real task times more as the job runs. [In EXP 05, the finish-time error was [__] minutes and the cost error [__] percent.]

**Q5. Why only four workers?**
> Our account’s vCPU quota in Sydney is 8, and our request for more was rejected. Four c6a.large workers use exactly 8 vCPUs, so the 8-worker run in EXP 01 could not be executed. DARA itself has no such limit — it is just a setting.

**Q6. Why isn’t the speedup 4× with four workers?**
> Every run pays a fixed startup of about 90 seconds before the first task. The rendering part alone was 3.7 times faster, very close to linear. Startup is why the total is 3.3 times.

**Q7. Would DARA work for a bigger studio?**
> The decision logic is the same for any number of workers, and the controller is a small Lambda function, so it scales easily. Scheduling many jobs that share one fleet is our next step.

---

## 4. 時間太長的話

目前約 16 分鐘。依序刪減：

**縮到約 12 分鐘（省約 4 分鐘）**
1. **刪 Slide 7（One Choice for the User）**：Demo 會實際展示，省 40 秒。
2. **Slide 9 只講三個數字**（3.3×、44%、94 s），chunk 那段改成一句 *Bigger chunks were 22% faster.*，省 40 秒。
3. **Slide 10 只講第一段和 4.1% 那句**，省 30 秒。
4. **Slide 6 只講 Scaling 和 Security**，安全網改成一句 *We also added three cost safety nets.*，省 40 秒。
5. **Demo 改播 60 秒的剪輯版**（像範例一樣加英文字幕），省 1 分鐘。

**再縮到約 10 分鐘（再省約 2 分鐘）**
6. **Slide 3 每項只講一句**：例如 *Deadline Cloud runs the render farm, and maxWorkerCount is the knob DARA turns.*，省 40 秒。
7. **Slide 5 只講五個步驟的名稱和 cooldown 那句**，省 40 秒。
8. **Slide 9 和 10 合併**：只保留 Slide 10 的長條圖，三個重點數字用口頭講，省 40 秒。

## 5. 練習提醒

- **語速**：範例講者約每分鐘 116 字，清楚不趕。我們也照這個速度練。
- **換頁時機**：講到轉場句（*Next…*、*Now, let’s look at…*）的那一刻換頁，範例講者就是這樣做的。
- **常見錯誤**：
  - 冠詞要記得加（*the* frontend layer）。
  - 第三人稱動詞加 -s（the user upload**s**）。
  - 結尾說 *Thank you for listening*，不要說 *Thanks for your listening*。
- **數字唸法**：
  - *3.3×* 唸作「three point three times」。
  - *34.5 minutes* 唸作「thirty-four point five minutes」。
  - *$0.063* 說成 *6.3 cents* 比較好懂。
- **術語發音**：
  - *c6a.large* 唸作「c-six-a dot large」。
  - *vCPU* 唸作「v-C-P-U」。
  - *maxWorkerCount* 唸作「max worker count」。
  - *MAPE* 唸作「mape」，或直接說 *average error*。
