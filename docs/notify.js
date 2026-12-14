"use strict";
// 符合通知（#matches）與通知設定（#settings）兩頁；共用 app.js 的 window.APP
(() => {
  const $ = (id) => document.getElementById(id);
  const PAGE = 50;
  const STATE = { pending: "待寄送", sent: "已寄送", failed: "寄送失敗", skipped: "未寄送（寄送 Email 關閉）" };
  let A, started = false;

  // ---------- 頁面切換 ----------
  function route() {
    if (!started) return;
    const page = { "#matches": "matches", "#settings": "settings" }[location.hash] || "list";
    $("app").hidden = page !== "list";
    $("page-matches").hidden = page !== "matches";
    $("page-settings").hidden = page !== "settings";
    document.querySelectorAll("#nav a").forEach((a) => {
      if (a.dataset.page === page) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    if (page === "matches") loadMatches();
    if (page === "settings") loadSettings();
  }
  window.addEventListener("hashchange", route);
  const boot = () => { if (started) return; A = window.APP; started = true; route(); };
  window.addEventListener("app-start", boot);
  // 已登入時 app.js 載入就會 start()，比這個檔案早
  if (window.APP && !$("nav").hidden) setTimeout(boot);

  const errText = (e) => (e && e.message) || String(e);

  // ---------- 符合通知 ----------
  const MATCH_FIELDS = "source,listing_id,matched_at,status,attempts,sent_at,error," +
    "l:listings(source,listing_id,region,district,title,url,price,price_unit,kind,area_ping,floor," +
    "contact:listing_contacts(name,role,mobile,phone))";
  let mOffset = 0, mSeq = 0;

  function matchRow(m) {
    const { el } = A;
    const r = m.l || {};
    const tr = el("tr");
    const time = el("td", "num muted", A.fmtTime(m.matched_at));
    time.title = A.fullTime(m.matched_at);
    const place = el("td", "", A.REGIONS[r.region] || "");
    if (r.district) place.append(el("div", "sub", r.district));
    const title = el("td", "title");
    const open = el("button", "linkish", r.title || `#${m.listing_id}`);
    open.type = "button";
    open.addEventListener("click", () => A.openDetail({ ...r, source: m.source }));
    title.append(open, el("div", "sub", A.SOURCES[m.source] ? A.SOURCES[m.source].name : m.source));
    const price = el("td", "num price r", A.money(r));
    if (A.unit(r)) price.append(el("small", "", ` ${A.unit(r)}`));
    const ct = el("td", "who-cell");
    if (A.who(r.contact)) ct.append(el("div", "", A.who(r.contact)));
    A.phones(r.contact).forEach((n) => { const d = el("div"); d.append(A.tel(n)); ct.append(d); });
    const st = el("td", "");
    st.append(el("span", `state ${m.status}`, STATE[m.status] || m.status));
    if (m.status === "sent" && m.sent_at) {
      const t = el("div", "sub", A.fmtTime(m.sent_at));
      t.title = A.fullTime(m.sent_at);
      st.append(t);
    }
    if (m.error && m.status !== "sent") {
      st.append(el("div", "err", m.status === "pending" ? `已失敗 ${m.attempts} 次：${m.error}` : m.error));
    }
    if (m.status === "failed") {
      const b = el("button", "btn small", "重新寄送");
      b.type = "button";
      b.addEventListener("click", async () => {
        b.disabled = true;
        try { await A.rpc("notify_retry", { p_source: m.source, p_listing_id: m.listing_id }); loadMatches(); }
        catch (e) { b.disabled = false; alert(`重新寄送失敗：${errText(e)}`); }
      });
      const d = el("div");
      d.style.marginTop = "6px";
      d.append(b);
      st.append(d);
    }
    tr.append(time, place, title, price, el("td", "", r.kind), el("td", "num r", A.ping(r)), ct, st);
    return tr;
  }

  async function loadMatches(reset = true) {
    const my = ++mSeq;
    if (reset) mOffset = 0;
    const p = new URLSearchParams({ select: MATCH_FIELDS, order: "matched_at.desc,listing_id.desc", limit: PAGE, offset: mOffset });
    const status = $("nm-status").value;
    if (status) p.append("status", `eq.${status}`);
    try {
      const { data, total } = await A.api("notify_matches", p, { Prefer: "count=exact" });
      if (my !== mSeq) return;
      if (reset) $("nm-rows").replaceChildren();
      $("nm-rows").append(...data.map(matchRow));
      mOffset += data.length;
      $("nm-count").textContent = total ? `共 ${total.toLocaleString()} 筆，已顯示 ${mOffset.toLocaleString()} 筆` : "";
      $("nm-empty").hidden = !!total;
      if (!total) {
        const s = await A.rpc("notify_get").catch(() => null);
        $("nm-empty-text").textContent = s && !s.enabled
          ? "比對條件未開啟" : "還沒有符合的物件";
      }
      $("nm-more").hidden = !total || mOffset >= total;
      $("nm-rows").closest(".table-wrap").hidden = !total;
      const { total: failed } = await A.api("notify_matches",
        new URLSearchParams({ select: "listing_id", status: "eq.failed", limit: 1 }), { Prefer: "count=exact" });
      if (my === mSeq) $("nm-retry-all").hidden = !failed;
    } catch (e) {
      if (my === mSeq) $("nm-count").textContent = `讀取失敗：${errText(e)}`;
    }
  }
  $("nm-status").addEventListener("change", () => loadMatches());
  $("nm-more").addEventListener("click", () => loadMatches(false));
  $("nm-retry-all").addEventListener("click", async () => {
    const b = $("nm-retry-all");
    b.disabled = true;
    try {
      const n = await A.rpc("notify_retry", {});
      $("nm-count").textContent = `已把 ${n} 筆改回待寄送，下一輪爬蟲跑完後寄出`;
      loadMatches();
    } catch (e) { alert(`重新寄送失敗：${errText(e)}`); }
    finally { b.disabled = false; }
  });

  // ---------- 通知設定 ----------
  const nf = $("nf");
  let saved = null, kindRows = [], districtRows = [];

  const say = (t) => { $("nf-msg").textContent = t; $("nf-mail-msg").textContent = t; };
  const splitList = (s) => s.split(/[\n,，、;；]+/).map((x) => x.trim()).filter(Boolean);
  const checked = (box) => [...box.querySelectorAll("input:checked")].map((i) => i.value);
  const numOrNull = (v) => (v === "" || v == null ? null : Number(v));

  function checkbox(value, text, on) {
    const l = A.el("label", "check");
    const i = document.createElement("input");
    i.type = "checkbox";
    i.value = value;
    i.checked = on;
    l.append(i, ` ${text}`);
    return l;
  }

  function selectedRegions() { return checked($("nf-regions")).map(Number); }
  function selectedSource() { return (nf.querySelector("[name=source]:checked") || {}).value || ""; }

  // 類型：依「租屋／商用」列出資料庫裡有的；已勾選但現在沒有的也保留
  function renderKinds(keep) {
    const s = selectedSource();
    const names = [...new Set(kindRows.filter((k) => !s || k.source === s).map((k) => k.kind))].sort();
    keep.forEach((k) => { if (!names.includes(k)) names.push(k); });
    const box = $("nf-kinds");
    box.replaceChildren(...names.map((k) => checkbox(k, k, keep.includes(k))));
    if (!names.length) box.append(A.el("span", "muted", "尚無選項"));
  }

  // 行政區：選了縣市才列出，依縣市分組
  async function renderDistricts(keep) {
    const regions = selectedRegions();
    const box = $("nf-districts");
    if (!regions.length) {
      box.replaceChildren(A.el("span", "muted", "先選縣市"));
      return;
    }
    const need = regions.filter((r) => !districtRows.some((d) => d.region === r));
    if (need.length) {
      try {
        const { data } = await A.api("listing_districts", new URLSearchParams({
          select: "region,district", region: `in.(${need.join(",")})`, order: "district" }));
        districtRows.push(...data, ...need.map((r) => ({ region: r, district: null })));
      } catch { /* 讀不到選項時只顯示已勾選的 */ }
    }
    const nodes = [];
    const shown = new Set();
    regions.forEach((r) => {
      const names = [...new Set(districtRows.filter((d) => d.region === r && d.district).map((d) => d.district))];
      if (!names.length) return;
      nodes.push(A.el("h5", "", A.REGIONS[r]));
      names.forEach((n) => { if (!shown.has(n)) { shown.add(n); nodes.push(checkbox(n, n, keep.includes(n))); } });
    });
    const rest = keep.filter((n) => !shown.has(n));
    if (rest.length) {
      nodes.push(A.el("h5", "", "其他已選"));
      rest.forEach((n) => nodes.push(checkbox(n, n, true)));
    }
    if (!nodes.length) nodes.push(A.el("span", "muted", "尚無選項"));
    box.replaceChildren(...nodes);
  }

  function showTest(s) {
    const t = $("nf-test");
    if (s.test_requested_at && (!s.test_done_at || s.test_done_at < s.test_requested_at)) {
      t.textContent = "測試信等待寄出（下一輪爬蟲跑完）";
    } else if (s.test_done_at) {
      t.textContent = `測試信 ${A.fmtTime(s.test_done_at)}：${s.test_result || ""}`
        + (!s.test_ok && /^已寄給/.test(s.test_result || "") ? "（設定已改，請重新測試）" : "");
    } else t.textContent = "";
  }

  // 右上角「寄送 Email」按鈕顯示開或關
  function showState(s) {
    const st = $("nf-mail-state");
    st.className = `state ${s && s.send_enabled ? "sent" : "skipped"}`;
    st.textContent = s && s.send_enabled ? "開" : "關";
  }

  // 寄送 Email 要測試信成功才能打開；已經打開的可以關
  function sendGate(s) {
    const cb = nf.send_enabled;
    const allowed = !!(s && (s.test_ok || s.send_enabled));
    cb.disabled = !allowed;
    cb.closest("label").title = allowed ? "" : "測試信成功後才能打開";
  }

  function fill(s) {
    const f = s.filters || {};
    nf.enabled.checked = !!s.enabled;
    nf.send_enabled.checked = !!s.send_enabled;
    showState(s);
    sendGate(s);
    nf.recipients.value = (s.recipients || []).join("\n");
    nf.sender.value = s.sender || "";
    nf.key.value = "";
    nf.key.placeholder = s.key_set ? "已設定 ••••" : "";
    $("nf-regions").replaceChildren(...Object.keys(A.REGIONS).map(Number).sort((a, b) => a - b)
      .map((r) => checkbox(r, A.REGIONS[r], (f.regions || []).map(Number).includes(r))));
    (nf.querySelector(`[name=source][value="${f.source || ""}"]`) || {}).checked = true;
    ["price_min", "price_max", "area_min", "area_max"].forEach((k) => { nf[k].value = f[k] ?? ""; });
    nf.keywords.value = (f.keywords || []).join(", ");
    nf.exclude.value = (f.exclude || []).join(", ");
    $("nf-roles").querySelectorAll("input").forEach((i) => { i.checked = (f.poster_roles || []).includes(i.value); });
    nf.no_service_fee.checked = !!f.no_service_fee;
    renderKinds(f.kinds || []);
    renderDistricts(f.districts || []);
    showTest(s);
  }

  function collect() {
    const f = {
      regions: selectedRegions(),
      source: selectedSource() || null,
      kinds: checked($("nf-kinds")),
      districts: checked($("nf-districts")),
      price_min: numOrNull(nf.price_min.value), price_max: numOrNull(nf.price_max.value),
      area_min: numOrNull(nf.area_min.value), area_max: numOrNull(nf.area_max.value),
      keywords: splitList(nf.keywords.value),
      exclude: splitList(nf.exclude.value),
      poster_roles: checked($("nf-roles")),
      no_service_fee: nf.no_service_fee.checked,
    };
    // 沒填的不存，比較條件有沒有改時才不會因為空值格式不同而重設
    Object.keys(f).forEach((k) => {
      const v = f[k];
      if (v == null || v === false || (Array.isArray(v) && !v.length)) delete f[k];
    });
    return f;
  }

  async function loadSettings() {
    say("讀取中…");
    try {
      const [s, kinds] = await Promise.all([
        A.rpc("notify_get"),
        A.api("listing_kinds", new URLSearchParams({ select: "source,kind", order: "kind" })).then((r) => r.data).catch(() => []),
      ]);
      kindRows = kinds;
      saved = s;
      fill(s);
      say("");
    } catch (e) {
      // 讀不到設定時選項照樣列出，並說明原因（多半是還沒執行 setup-db 建立通知用的資料表）
      kindRows = await A.api("listing_kinds", new URLSearchParams({ select: "source,kind", order: "kind" }))
        .then((r) => r.data).catch(() => kindRows);
      fill({ filters: {} });
      const missing = /404/.test(errText(e));
      const msg = missing
        ? "資料庫需要更新：請到 GitHub Actions 執行 setup-db（reset 留空）"
        : `讀取設定失敗：${errText(e)}`;
      say(msg);
      $("nf-error").textContent = msg;
      $("nf-error").hidden = false;
      return;
    }
    $("nf-error").hidden = true;
  }

  $("nf-regions").addEventListener("change", () => renderDistricts(checked($("nf-districts"))));
  nf.addEventListener("change", (e) => { if (e.target.name === "source") renderKinds(checked($("nf-kinds"))); });

  nf.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = nf.querySelector("[type=submit]");
    const recipients = splitList(nf.recipients.value);
    const bad = recipients.filter((r) => !/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(r));
    if (bad.length) { say(`收件人格式不對：${bad.join("、")}`); return; }
    const sender = nf.sender.value.trim();
    let send = nf.send_enabled.checked, note = "";
    if (send) {
      // 收件人、寄件地址、金鑰改了，之前的測試信不算數：這次先關閉寄送，測試成功後再打開
      const norm = (a) => [...new Set(a.map((x) => x.toLowerCase()))].sort().join(",");
      const changed = !saved || norm(recipients) !== norm(saved.recipients || []) || sender !== (saved.sender || "")
        || nf.key.value.trim();
      if (!recipients.length || !sender || !(saved && saved.key_set) && !nf.key.value.trim()) {
        say("請先填好收件人、寄件地址和金鑰");
        return;
      }
      if (changed || !saved.test_ok) {
        send = false;
        note = "，設定有改，請重新寄測試信後再打開寄送";
      }
    }
    btn.disabled = true;
    say("儲存中…");
    try {
      if (nf.key.value.trim()) await A.rpc("notify_set_key", { p_key: nf.key.value.trim() });
      await A.rpc("notify_save", {
        p_enabled: nf.enabled.checked, p_send_enabled: send, p_recipients: recipients, p_sender: sender, p_filters: collect(),
      });
      saved = await A.rpc("notify_get");
      fill(saved);
      say(`已儲存${note}`);
    } catch (err) {
      say(/404/.test(errText(err))
        ? "儲存失敗：請先執行 setup-db"
        : `儲存失敗：${errText(err)}`);
    } finally {
      btn.disabled = false;
    }
  });

  $("nf-mail-btn").addEventListener("click", () => { $("nf-mail-msg").textContent = ""; $("nf-mail").showModal(); });
  $("nf-mail-close").addEventListener("click", () => $("nf-mail").close());
  $("nf-mail").addEventListener("click", (e) => { if (e.target === $("nf-mail")) $("nf-mail").close(); });

  $("nf-test-btn").addEventListener("click", async () => {
    const b = $("nf-test-btn");
    b.disabled = true;
    try {
      await A.rpc("notify_request_test");
      saved = await A.rpc("notify_get");
      showTest(saved);
      say("測試信已排入，有改動請先儲存");
    } catch (e) {
      say(`失敗：${errText(e)}`);
    } finally {
      b.disabled = false;
    }
  });
})();
