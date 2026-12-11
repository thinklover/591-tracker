"use strict";
(() => {
  const { SUPABASE_URL = "", SUPABASE_ANON_KEY = "" } = window.CONFIG || {};
  const $ = (id) => document.getElementById(id);
  const PAGE = 50;
  const DAY = 24 * 60 * 60 * 1000;
  const DISTRICTS = "中正區 大同區 中山區 松山區 大安區 萬華區 信義區 士林區 北投區 內湖區 南港區 文山區".split(" ");

  if (!/^https:\/\//.test(SUPABASE_URL) || !SUPABASE_ANON_KEY || /YOUR_/.test(SUPABASE_URL + SUPABASE_ANON_KEY)) {
    $("setup").hidden = false;
    $("run").textContent = "尚未設定";
    return;
  }

  const base = SUPABASE_URL.replace(/\/+$/, "");
  const headers = { apikey: SUPABASE_ANON_KEY };
  if (SUPABASE_ANON_KEY.startsWith("eyJ")) headers.Authorization = `Bearer ${SUPABASE_ANON_KEY}`;

  const form = $("filters");
  let source = "rent", offset = 0, seq = 0, seededAt = Infinity, timer;

  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const notice = (msg) => { $("notice").textContent = msg; $("notice").hidden = !msg; };

  async function api(path, params, extra = {}) {
    const res = await fetch(`${base}/rest/v1/${path}?${params}`, { headers: { ...headers, ...extra } });
    if (!res.ok) throw new Error(`Supabase 回應 ${res.status}`);
    return { data: await res.json(), total: Number((res.headers.get("content-range") || "").split("/")[1]) };
  }

  function query() {
    const f = Object.fromEntries(new FormData(form));
    const p = new URLSearchParams({
      select: "listing_id,title,url,price,price_unit,kind,area_ping,floor,address,updated_text,first_seen_at",
      source: `eq.${source}`, limit: PAGE, offset,
    });
    if (f.district) p.append("district", `eq.${f.district}`);
    if (f.kind) p.append("kind", `eq.${f.kind}`);
    if (f.pmin) p.append("price", `gte.${f.pmin}`);
    if (f.pmax) p.append("price", `lte.${f.pmax}`);
    if (f.amin) p.append("area_ping", `gte.${f.amin}`);
    if (f.amax) p.append("area_ping", `lte.${f.amax}`);
    const q = f.q.replace(/["\\*%_]/g, " ").trim();
    if (q) p.append("or", `(title.ilike."*${q}*",address.ilike."*${q}*")`);
    const newest = "first_seen_at.desc,listing_id.desc";
    p.append("order", f.sort === "new" ? newest : `${f.sort}.nullslast,${newest}`);
    return p;
  }

  const ago = (t) => {
    const m = Math.max(0, Math.floor((Date.now() - new Date(t)) / 60000));
    if (m < 1) return "剛剛";
    if (m < 60) return `${m} 分鐘前`;
    if (m < 1440) return `${Math.floor(m / 60)} 小時前`;
    return `${Math.floor(m / 1440)} 天前`;
  };
  const fmtTime = (t) => new Date(t).toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });

  function row(r) {
    const tr = el("tr");
    const title = el("td", "title");
    const seen = new Date(r.first_seen_at).getTime();
    // 首次建庫那批不算新上架
    if (Date.now() - seen < DAY && seen > seededAt) title.append(el("span", "tag", "24 小時內新上架"));
    const a = el("a", "", r.title);
    if (/^https:\/\//.test(r.url)) a.href = r.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    title.append(a);
    const time = el("td", "num", ago(r.first_seen_at));
    time.title = `首次看到：${new Date(r.first_seen_at).toLocaleString("zh-TW")}｜591：${r.updated_text || "—"}`;
    tr.append(
      title,
      el("td", "num price", r.price == null ? "面議" : `${Number(r.price).toLocaleString()} ${r.price_unit || "元"}`),
      el("td", "", r.kind),
      el("td", "num", r.area_ping == null ? "" : `${Number(r.area_ping)} 坪`),
      el("td", "num", r.floor),
      el("td", "", r.address),
      time,
    );
    return tr;
  }

  async function load(reset = true) {
    const my = ++seq;
    if (reset) offset = 0;
    $("more").disabled = true;
    try {
      const { data, total } = await api("listings", query(), { Prefer: "count=exact" });
      if (my !== seq) return;
      if (reset) $("rows").replaceChildren();
      $("rows").append(...data.map(row));
      offset += data.length;
      $("count").textContent = total ? `共 ${total.toLocaleString()} 筆，顯示 ${offset.toLocaleString()} 筆` : "沒有符合條件的物件";
      $("more").hidden = offset >= total;
      notice("");
    } catch (e) {
      if (my === seq) notice(`讀取物件失敗：${e.message}`);
    } finally {
      if (my === seq) $("more").disabled = false;
    }
  }

  async function loadKinds() {
    const s = source;
    try {
      const { data } = await api("listing_kinds", new URLSearchParams({ select: "kind", source: `eq.${s}`, order: "kind" }));
      if (s !== source) return;
      form.kind.replaceChildren(new Option("全部", ""), ...data.map((d) => new Option(d.kind, d.kind)));
    } catch { /* 篩選選單載入失敗不影響列表 */ }
  }

  let lastRun = null;
  async function loadRun() {
    try {
      const { data } = await api("scrape_runs", "select=id,started_at,finished_at,status&order=started_at.desc&limit=1");
      const r = data[0];
      lastRun = r || null;
      const stale = r && r.status === "running" && Date.now() - new Date(r.started_at) > 20 * 60000;
      const text = !r ? "尚未執行過" : stale ? "中斷" : { success: "成功", failed: "失敗", running: "執行中" }[r.status] || r.status;
      $("run").textContent = r ? `最近更新：${fmtTime(r.finished_at || r.started_at)}（${text}）` : text;
      $("run").classList.toggle("bad", !!r && (r.status === "failed" || stale));
    } catch (e) {
      $("run").textContent = "無法讀取執行狀態";
    }
  }

  async function loadSeed() {
    try {
      const { data } = await api("scrape_runs", "select=finished_at&status=eq.success&order=started_at.asc&limit=1");
      if (data[0]) seededAt = new Date(data[0].finished_at).getTime();
    } catch { /* 沒有基準時不標示新上架 */ }
  }

  $("refresh").addEventListener("click", async () => {
    const btn = $("refresh");
    const before = lastRun && lastRun.id;
    const say = (msg) => { $("refresh-msg").textContent = msg; };
    btn.disabled = true;
    btn.textContent = "觸發中…";
    say("正在觸發更新…");
    try {
      const res = await fetch(`${base}/functions/v1/trigger-scrape`, { method: "POST", headers });
      const body = await res.json().catch(() => ({}));
      say(body.message && body.ok !== undefined ? body.message : `更新失敗（${res.status}），Edge Function 可能尚未部署`);
      if (!res.ok) return;
      btn.textContent = "更新中…";
      for (let i = 0; i < 24; i++) {
        await new Promise((r) => setTimeout(r, 15000));
        await loadRun();
        if (lastRun && lastRun.id !== before && lastRun.status !== "running") {
          await loadSeed();
          await load();
          say("");
          break;
        }
      }
    } catch {
      say("無法連線到更新服務，Edge Function 可能尚未部署");
    } finally {
      btn.disabled = false;
      btn.textContent = "立即更新";
    }
  });

  function select(s) {
    source = s;
    document.querySelectorAll("[role=tab]").forEach((t) => {
      const on = t.dataset.source === s;
      t.setAttribute("aria-selected", on);
      if (on) $("list").setAttribute("aria-labelledby", t.id);
    });
    form.kind.replaceChildren(new Option("全部", ""));
    loadKinds();
    load();
  }

  document.querySelectorAll("[role=tab]").forEach((t) => t.addEventListener("click", () => select(t.dataset.source)));
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 300); });
  form.addEventListener("reset", () => setTimeout(load));
  $("more").addEventListener("click", () => load(false));

  form.district.append(...DISTRICTS.map((d) => new Option(d, d)));
  $("app").hidden = false;
  $("refresh").disabled = false;
  loadRun();
  setInterval(loadRun, 60000);
  loadSeed().then(() => select("rent"));
})();
