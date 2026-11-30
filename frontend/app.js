// DARA 前端：純 HTML/JS，不需要編譯。呼叫 API Gateway → API Lambda。
(() => {
  "use strict";
  const MOCK = new URLSearchParams(location.search).has("mock");
  const LS = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };
  const state = {
    api: (LS("dara.api") || (window.DARA_CONFIG && window.DARA_CONFIG.apiUrl) || "").replace(/\/$/, ""),
    token: LS("dara.token") || "",
    selected: null,
    timers: [],
    formDirty: false,
  };
  const $ = (s, el = document) => el.querySelector(s);
  const F = (name, el) => el.querySelector(`[data-f="${name}"]`);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const tfmt = (ts) => ts ? new Date(ts * 1000).toLocaleTimeString("zh-TW", { hour12: false }) : "-";
  const dfmt = (ts) => ts ? new Date(ts * 1000).toLocaleString("zh-TW", { hour12: false }) : "-";
  const money = (x) => (x === null || x === undefined) ? "-" : "$" + Number(x).toFixed(3);
  const mins = (s) => (s === null || s === undefined) ? "-" : (s / 60).toFixed(1) + " 分";
  const MODE_LABEL = { cost: "省錢優先", time: "省時優先", deadline: "Deadline（實驗）", budget: "Budget（實驗）", fixed: "固定台數（baseline）" };
  const modeLabel = (m) => MODE_LABEL[m] || m;

  // ------------------------------------------------------------ API
  async function api(path, opts = {}) {
    if (MOCK) return mock(path, opts);
    if (!state.api) throw new Error("尚未設定 API URL（右上角「設定」）");
    const r = await fetch(state.api + path, {
      method: opts.method || "GET",
      headers: { "content-type": "application/json", "x-dara-token": state.token },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }

  function setConn(ok, text) {
    const el = $("#conn");
    el.textContent = text;
    el.className = "pill " + (ok ? "ok" : "bad");
  }

  // ------------------------------------------------------------ job list
  async function loadJobs() {
    try {
      const data = await api("/jobs");
      setConn(true, MOCK ? "假資料模式" : "已連線");
      const list = $("#job-list");
      if (!data.jobs.length) { list.innerHTML = '<p class="empty">queue 裡還沒有 job</p>'; return; }
      list.innerHTML = data.jobs.map((j) => {
        const pct = j.total ? Math.round(j.done / j.total * 100) : 0;
        const pol = j.policy && j.policy.active ? `<span class="tag">DARA·${esc(modeLabel(j.policy.mode))}</span>` : "";
        return `<div class="job ${j.job_id === state.selected ? "sel" : ""}" data-id="${j.job_id}">
          <div class="top"><span class="name">${esc(j.name)}${pol}</span><span class="badge ${esc(j.status)}">${esc(j.status)}</span></div>
          <div class="bar"><i style="width:${pct}%"></i></div>
          <div class="meta">${j.done}/${j.total} tasks · 上限 ${j.max_workers ?? "-"} 台 · ${dfmt(j.created_ts)}</div>
        </div>`;
      }).join("");
      list.querySelectorAll(".job").forEach((el) => el.addEventListener("click", () => select(el.dataset.id)));
    } catch (e) {
      setConn(false, e.message);
      $("#job-list").innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    }
  }

  function select(id) {
    state.selected = id;
    state.formDirty = false;
    document.querySelectorAll(".job").forEach((el) => el.classList.toggle("sel", el.dataset.id === id));
    const root = $("#detail");
    root.innerHTML = "";
    root.appendChild($("#tpl-detail").content.cloneNode(true));
    bindForm(root);
    loadDetail();
  }

  // ------------------------------------------------------------ detail
  async function loadDetail() {
    if (!state.selected) return;
    const root = $("#detail");
    let d;
    try { d = await api(`/jobs/${state.selected}`); } catch (e) { F("form-msg", root).textContent = e.message; return; }
    const j = d.job, r = j.render, s = j.sessions, p = d.policy, pred = d.prediction;
    F("name", root).textContent = j.name;
    F("job_id", root).textContent = j.job_id;
    const st = F("status", root); st.textContent = j.task_run_status; st.className = "badge " + j.task_run_status;
    const pct = r.total ? r.done / r.total * 100 : 0;
    F("progress", root).textContent = `${r.done}/${r.total}（${pct.toFixed(0)}%）`;
    F("bar", root).style.width = pct + "%";
    F("workers", root).textContent = `${s.active} / ${j.max_workers ?? "-"}`;
    F("fleet", root).textContent = `執行中 task ${r.running}，失敗 ${r.failed}`;

    const deadline = p && p.deadline_ts;
    const est = p && p.confirmed_estimate;
    const etaEl = F("eta-vs", root);
    if (j.terminal) {
      F("eta", root).textContent = "已結束 " + tfmt(j.ended_at);
      if (deadline) {
        const ok = j.ended_at <= deadline;
        etaEl.textContent = ok ? "✓ 準時" : "✗ 超過 deadline"; etaEl.className = ok ? "ok" : "bad";
      } else if (est && est.predicted_finish_ts) {
        const diff = j.ended_at - est.predicted_finish_ts;
        etaEl.textContent = `開始時預估 ${tfmt(est.predicted_finish_ts)}（${diff >= 0 ? "晚 " : "早 "}${mins(Math.abs(diff))}）`; etaEl.className = "";
      } else { etaEl.textContent = ""; }
    } else if (pred) {
      F("eta", root).textContent = tfmt(pred.predicted_finish_ts);
      if (deadline) {
        const slack = deadline - pred.predicted_finish_ts;
        etaEl.textContent = `deadline ${tfmt(deadline)}（${slack >= 0 ? "餘 " : "超過 "}${mins(Math.abs(slack))}）`;
        etaEl.className = slack >= 0 ? "ok" : "bad";
      } else {
        etaEl.textContent = `剩約 ${mins(pred.predicted_remaining_sec)}` + (est ? `（開始時預估 ${tfmt(est.predicted_finish_ts)}）` : "");
        etaEl.className = "";
      }
    }
    const budget = p && p.budget_usd;
    const finalCost = j.terminal && p && p.final ? p.final.cost : null;
    F("cost", root).textContent = `${money(d.spent_cost)} / ${pred ? money(pred.predicted_cost) : money(finalCost)}`;
    const costEl = F("cost-vs", root);
    const costNotes = [];
    if (!d.price_per_worker_hour) costNotes.push("⚠ 尚未設定單價");
    else costNotes.push(`單價 $${d.price_per_worker_hour}/worker-hour`);
    if (est && est.predicted_cost !== undefined) costNotes.push(`開始時預估 ${money(est.predicted_cost)}`);
    if (budget) costNotes.push(`預算 ${money(budget)}`);
    costEl.textContent = costNotes.join(" · ");
    costEl.className = budget && pred && pred.predicted_cost > budget ? "bad" : "";

    // policy 狀態
    const ps = F("policy-state", root);
    const managed = !!(p && p.active);
    if (managed) {
      ps.innerHTML = `DARA 管理中：<b>${esc(modeLabel(p.mode))}</b>　worker ${p.min_workers}~${p.max_workers} 台` +
        (p.deadline_ts ? `　deadline ${dfmt(p.deadline_ts)}` : "") + (p.budget_usd ? `　budget $${p.budget_usd}` : "") +
        (est ? `<br>開始時預估：${est.n} 台、約 ${mins(est.predicted_remaining_sec)}、${money(est.predicted_cost)}` : "") +
        `<br>上次檢查 ${tfmt(p.last_tick_ts)}`;
    } else if (p && p.final) {
      const f = p.final;
      ps.innerHTML = `DARA 已結束（${esc(modeLabel(p.mode))}）：${esc(f.status)}　實際費用 ${money(f.cost)}` +
        (f.met_deadline === true ? "　✓ 準時" : f.met_deadline === false ? "　✗ 未準時" : "") +
        (f.finish_error_sec !== undefined ? `<br>和開始時預估相比：完成時間 ${f.finish_error_sec >= 0 ? "晚" : "早"} ${mins(Math.abs(f.finish_error_sec))}，費用差 ${money(f.cost_error_usd)}` : "");
    } else { ps.textContent = "目前沒有交給 DARA 管理（worker 上限固定不變）"; }
    F("stop", root).hidden = !managed;
    const startBtn = F("start", root);
    startBtn.disabled = j.terminal || state.busy;
    startBtn.textContent = j.terminal ? "job 已結束" : managed ? "重新選擇並開始" : "開始";
    if (p && !state.formDirty) fillForm(root, p);

    // 最新決策
    const last = [...d.logs].reverse().find((x) => x.candidates) || pred;
    const reasonEl = F("reason", root);
    if (last) {
      reasonEl.innerHTML = `${last.risk ? `<span class="risk">${esc(last.risk)}</span> ` : ""}${esc(last.reason || "")}` +
        `<br><span class="muted">task 預估 ${last.task_sec ? last.task_sec.toFixed(1) : "-"} 秒 · 模型 ${esc(last.model_version || "")}</span>`;
      const showOk = !!(deadline || budget);
      F("cands-head", root).innerHTML = `<tr><th>worker</th><th>預估還要</th><th>預測完成</th><th>預測費用</th>${showOk ? "<th>來得及</th><th>預算內</th>" : ""}</tr>`;
      const base = last.ts || Date.now() / 1000;
      F("cands", root).innerHTML = (last.candidates || []).map((c) => `<tr class="${c.n === last.n ? "chosen" : ""}">
        <td>${c.n} 台</td><td>${mins(c.finish_ts - base)}</td><td>${tfmt(c.finish_ts)}</td><td>${money(c.cost)}</td>
        ${showOk ? `<td class="${c.ok_deadline ? "yes" : "no"}">${c.ok_deadline ? "✓" : "✗"}</td>
        <td class="${c.ok_budget ? "yes" : "no"}">${c.ok_budget ? "✓" : "✗"}</td>` : ""}</tr>`).join("");
    }
    // CMF：controller 對 ASG 做了什麼（開機器 / 關閒置機器 / 錯誤）
    const asgText = (a) => !a ? "" : a.error ? `<br><span class="risk">ASG 錯誤：${esc(a.error)}</span>`
      : (a.actions && a.actions.length ? `<br><small>ASG：${esc(a.actions.join("；"))}</small>` : "");
    F("logs", root).innerHTML = [...d.logs].reverse().slice(0, 60).map((e) => `<tr>
      <td>${tfmt(e.ts)}</td><td>${e.n ?? "-"}${e.applied ? " ✎" : ""}</td><td>${e.active ?? "-"}</td>
      <td>${e.done ?? "-"}/${e.total ?? "-"}</td><td>${tfmt(e.predicted_finish_ts)}</td><td>${money(e.predicted_cost)}</td>
      <td class="no">${esc(e.risk || e.error || "")}</td><td class="wrap">${esc(e.reason || "")}${asgText(e.asg)}</td></tr>`).join("");
    drawChart(F("chart", root), d.logs, deadline, j);
  }

  // ------------------------------------------------------------ chart (inline SVG)
  function drawChart(el, logs, deadline, job) {
    const pts = logs.filter((e) => e.ts && e.total);
    if (pts.length < 2) { el.innerHTML = '<p class="empty">DARA 紀錄滿 2 分鐘後顯示圖表</p>'; return; }
    const W = 800, H = 220, L = 36, R = 40, T = 10, B = 24;
    const t0 = job.created_at || pts[0].ts;
    const t1 = Math.max(pts[pts.length - 1].ts, deadline || 0, pts[pts.length - 1].predicted_finish_ts || 0);
    const maxN = Math.max(2, ...pts.map((e) => Math.max(e.n || 0, e.active || 0)));
    const x = (t) => L + (t - t0) / (t1 - t0 || 1) * (W - L - R);
    const y = (n) => H - B - n / maxN * (H - T - B);
    const yp = (p) => H - B - p / 100 * (H - T - B);
    const stepPath = (key) => {
      let d = "";
      pts.forEach((e, i) => { const X = x(e.ts).toFixed(1), Y = y(e[key] || 0).toFixed(1); d += i ? ` H${X} V${Y}` : `M${X} ${Y}`; });
      return d;
    };
    const prog = pts.map((e, i) => `${i ? "L" : "M"}${x(e.ts).toFixed(1)} ${yp(e.done / e.total * 100).toFixed(1)}`).join(" ");
    let grid = "";
    for (let n = 0; n <= maxN; n += Math.max(1, Math.ceil(maxN / 4))) {
      grid += `<line x1="${L}" x2="${W - R}" y1="${y(n)}" y2="${y(n)}" stroke="var(--line)"/>
        <text x="${L - 6}" y="${y(n) + 4}" text-anchor="end" font-size="11" fill="var(--muted)">${n}</text>`;
    }
    for (const p of [0, 50, 100]) grid += `<text x="${W - R + 6}" y="${yp(p) + 4}" font-size="11" fill="var(--muted)">${p}%</text>`;
    const span = (t1 - t0) / 60;
    for (let m = 0; m <= span; m += Math.max(1, Math.ceil(span / 8))) {
      grid += `<text x="${x(t0 + m * 60)}" y="${H - 6}" text-anchor="middle" font-size="11" fill="var(--muted)">${m}m</text>`;
    }
    const dl = deadline ? `<line x1="${x(deadline)}" x2="${x(deadline)}" y1="${T}" y2="${H - B}" stroke="var(--c-dl)" stroke-dasharray="4 3"/>` : "";
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${grid}${dl}
      <path d="${prog}" fill="none" stroke="var(--c-prog)" stroke-width="2" stroke-dasharray="3 3"/>
      <path d="${stepPath("n")}" fill="none" stroke="var(--c-set)" stroke-width="2.5"/>
      <path d="${stepPath("active")}" fill="none" stroke="var(--c-act)" stroke-width="2"/></svg>`;
  }

  // ------------------------------------------------------------ policy form
  function fillForm(root, p) {
    const f = F("policy-form", root);
    if (p.mode === "cost" || p.mode === "time") f.mode.value = p.mode;
  }

  // 顯示 DARA 預估，等使用者按「確認開始」或「取消」
  function confirmEstimate(r) {
    const dlg = $("#confirm");
    const C = (k) => dlg.querySelector(`[data-c="${k}"]`);
    const e = r.estimate, o = r.other;
    C("mode").textContent = `${modeLabel(r.mode)} · 目前進度 ${r.progress.done}/${r.progress.total} tasks，` +
      `正在跑 ${r.progress.active} 台`;
    C("n").textContent = `${e.n} 台`;
    C("time").textContent = `約 ${mins(e.predicted_remaining_sec)}`;
    C("finish").textContent = `預計 ${tfmt(e.predicted_finish_ts)} 完成`;
    C("cost").textContent = r.price_per_worker_hour ? `約 ${money(e.predicted_cost)}` : "未設定單價";
    C("spent").textContent = r.price_per_worker_hour
      ? `含已花 ${money(r.spent_cost)}`
      : `約 ${(e.predicted_worker_sec / 3600).toFixed(2)} worker-hours`;
    const dt = o.predicted_remaining_sec - e.predicted_remaining_sec, dc = o.predicted_cost - e.predicted_cost;
    C("other").innerHTML = `對照「${esc(modeLabel(r.other_mode))}」：${o.n} 台、約 ${mins(o.predicted_remaining_sec)}、${money(o.predicted_cost)}` +
      (o.n === e.n ? "（兩種選擇結果相同）" :
        `（${dt >= 0 ? "慢" : "快"} ${mins(Math.abs(dt))}，${dc >= 0 ? "多花" : "省"} ${money(Math.abs(dc))}）`);
    return new Promise((resolve) => {
      dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true });
      dlg.returnValue = "";
      dlg.showModal();
      C("ok").focus();
    });
  }

  function bindForm(root) {
    const f = F("policy-form", root), msg = F("form-msg", root), btn = F("start", root);
    const say = (t, ok) => { msg.textContent = t; msg.className = "msg " + (ok === undefined ? "" : ok ? "ok" : "bad"); };
    f.addEventListener("change", () => { state.formDirty = true; });
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const mode = f.mode.value, label = btn.textContent;
      state.busy = true; btn.disabled = true; btn.textContent = "DARA 計算中…"; say("");
      try {
        const r = await api(`/jobs/${state.selected}/estimate`, { method: "POST", body: { mode } });
        btn.textContent = label;
        if (!(await confirmEstimate(r))) { say("已取消，沒有改變任何設定"); return; }
        btn.textContent = "套用中…";
        const p = await api(`/jobs/${state.selected}/policy`, { method: "PUT", body: { mode, estimate: r.estimate } });
        state.formDirty = false;
        say(`已開始：${p.decision && p.decision.reason ? p.decision.reason : "DARA 下一分鐘開始調整"}`, true);
        loadJobs();
      } catch (e) { say(e.message, false); }
      finally { state.busy = false; btn.disabled = false; btn.textContent = label; loadDetail(); }
    });
    F("stop", root).addEventListener("click", async () => {
      if (!window.confirm("停止 DARA？worker 上限會維持目前的數字，不再自動調整。")) return;
      try { await api(`/jobs/${state.selected}/policy`, { method: "DELETE" }); say("已停止 DARA，worker 上限維持目前數值", true); loadDetail(); loadJobs(); }
      catch (e) { say(e.message, false); }
    });
  }

  // ------------------------------------------------------------ settings
  function bindSettings() {
    const dlg = $("#settings");
    $("#btn-settings").addEventListener("click", () => { $("#set-api").value = state.api; $("#set-token").value = state.token; dlg.showModal(); });
    $("#set-save").addEventListener("click", () => {
      state.api = $("#set-api").value.trim().replace(/\/$/, "");
      state.token = $("#set-token").value.trim();
      LS("dara.api", state.api); LS("dara.token", state.token);
      loadJobs();
    });
    $("#btn-refresh").addEventListener("click", () => { loadJobs(); loadDetail(); });
  }

  // ------------------------------------------------------------ mock（?mock=1，給前端開發用）
  const mockDb = (() => {
    const now = Date.now() / 1000, mk = (i, name, status, done, total, maxw, policy) =>
      ({ job_id: "job-" + String(i).repeat(32).slice(0, 32), name, status, done, total, running: Math.min(maxw, total - done), failed: 0, max_workers: maxw, created_ts: now - 900 - i * 600, policy });
    const logs = [];
    for (let m = 0; m <= 14; m++) {
      const n = m < 2 ? 2 : m < 8 ? 4 : 3;
      logs.push({ ts: now - 900 + m * 60, n, active: m < 6 ? Math.min(n, Math.floor(m / 2) + 1) : n, done: Math.min(120, Math.max(0, (m - 4) * 7)), total: 120,
        predicted_finish_ts: now + 600 - m * 5, predicted_cost: 0.25 + m * 0.002, reason: `省時優先：${n} 台（假資料）`, applied: m === 2 || m === 8,
        asg: m === 0 ? { actions: ["開機器：desired 0 → 2"] } : m === 2 ? { actions: ["開機器：desired 2 → 4"] }
          : m === 8 ? { actions: ["關掉閒置機器 i-0abc123（假資料）"] } : { actions: [] } });
    }
    logs[logs.length - 1].candidates = [1, 2, 3, 4].map((n) => ({ n, finish_ts: now + 3000 / n, cost: 0.2 + n * 0.02, ok_deadline: n >= 3, ok_budget: n <= 4 }));
    logs[logs.length - 1].n = 3;
    const policy = { mode: "time", active: true, min_workers: 1, max_workers: 4, last_tick_ts: now - 20,
      confirmed_estimate: { n: 4, predicted_remaining_sec: 1500, predicted_finish_ts: now + 600, predicted_cost: 0.29 } };
    return { jobs: [mk(1, "DARA demo_time", "RUNNING", 70, 120, 3, policy), mk(2, "DARA exp01_w4_r1", "SUCCEEDED", 120, 120, 4, null), mk(3, "DARA new_job", "READY", 0, 120, 1, null)], logs, policy, now };
  })();
  async function mock(path, opts) {
    await new Promise((r) => setTimeout(r, 400));
    if (path === "/jobs") return { jobs: mockDb.jobs };
    const j = mockDb.jobs.find((x) => path.includes(x.job_id)) || mockDb.jobs[0];
    if (path.endsWith("/estimate")) {
      const now = Date.now() / 1000;
      const est = { cost: { n: 1, predicted_remaining_sec: 4500, predicted_finish_ts: now + 4500, predicted_cost: 0.253, predicted_worker_sec: 4554, reason: "省錢優先：1 台" },
        time: { n: 4, predicted_remaining_sec: 1425, predicted_finish_ts: now + 1425, predicted_cost: 0.318, predicted_worker_sec: 5724, reason: "省時優先：4 台" } };
      const other = opts.body.mode === "cost" ? "time" : "cost";
      return { mode: opts.body.mode, estimate: est[opts.body.mode], other_mode: other, other: est[other], spent_cost: 0, price_per_worker_hour: 0.2,
        progress: { done: j.done, total: j.total, active: 0, max_workers: j.max_workers } };
    }
    if (opts.method === "PUT") {
      j.policy = { mode: opts.body.mode, active: true, min_workers: 1, max_workers: 4, last_tick_ts: Date.now() / 1000, confirmed_estimate: opts.body.estimate };
      return { ok: true, decision: { reason: opts.body.estimate.reason } };
    }
    if (opts.method === "DELETE") { j.policy = Object.assign({}, j.policy, { active: false }); return { ok: true }; }
    const running = !["SUCCEEDED", "FAILED", "CANCELED"].includes(j.status);
    return {
      job: { job_id: j.job_id, name: j.name, task_run_status: j.status, terminal: !running, created_at: j.created_ts, ended_at: running ? null : mockDb.now - 60,
        max_workers: j.max_workers, render: { total: j.total, done: j.done, running: j.running, failed: 0 }, sessions: { active: j.max_workers, worker_sec: 2400 } },
      policy: j.policy, logs: j.policy ? mockDb.logs : [],
      prediction: running ? { predicted_finish_ts: mockDb.now + 560, predicted_remaining_sec: 560, predicted_cost: 0.28, reason: "（假資料）", task_sec: 21.5 } : null,
      price_per_worker_hour: 0.2, spent_cost: 0.133,
    };
  }

  // ------------------------------------------------------------ start
  bindSettings();
  loadJobs();
  setInterval(loadJobs, 20000);
  setInterval(loadDetail, 15000);
  if (!state.api && !MOCK) setConn(false, "請先設定 API URL");
})();
