"use strict";
(() => {
  const { SUPABASE_URL = "", SUPABASE_ANON_KEY = "" } = window.CONFIG || {};
  const $ = (id) => document.getElementById(id);
  const PAGE = 48;
  const EXPORT_MAX = 10000;
  const DAY = 24 * 60 * 60 * 1000;
  const SCHEDULE_MIN = 10; // 與 .github/workflows/scrape.yml 的 cron 一致
  const DISTRICTS = "中正區 大同區 中山區 松山區 大安區 萬華區 信義區 士林區 北投區 內湖區 南港區 文山區".split(" ");
  // 與 scraper/listings.py 的 SOURCES 一致
  const SOURCES = {
    rent: { name: "租屋", url: "https://rent.591.com.tw/list?region=1&sort=posttime_desc" },
    business: { name: "商用", url: "https://business.591.com.tw/list?type=1&region=1&kind=5&sort=posttime_desc" },
  };

  if (!/^https:\/\//.test(SUPABASE_URL) || !SUPABASE_ANON_KEY || /YOUR_/.test(SUPABASE_URL + SUPABASE_ANON_KEY)) {
    $("setup").hidden = false;
    $("run-text").textContent = "尚未設定";
    return;
  }

  const base = SUPABASE_URL.replace(/\/+$/, "");
  const headers = { apikey: SUPABASE_ANON_KEY };
  if (SUPABASE_ANON_KEY.startsWith("eyJ")) headers.Authorization = `Bearer ${SUPABASE_ANON_KEY}`;

  const form = $("filters");
  let source = "rent", offset = 0, seq = 0, seededAt = Infinity, timer;
  let view = localStorage.getItem("view") === "table" ? "table" : "cards";

  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const notice = (msg) => { $("notice").textContent = msg; $("notice").hidden = !msg; };
  const link = (url, text, cls) => {
    const a = el("a", cls, text);
    if (/^https:\/\//.test(url)) a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  };

  async function api(path, params, extra = {}) {
    const res = await fetch(`${base}/rest/v1/${path}?${params}`, { headers: { ...headers, ...extra } });
    if (!res.ok) throw new Error(`Supabase 回應 ${res.status}`);
    return { data: await res.json(), total: Number((res.headers.get("content-range") || "").split("/")[1]) };
  }

  const FIELDS = "listing_id,title,url,price,price_unit,kind,area_ping,floor,address,district,updated_text,first_seen_at," +
    "cover:raw->>cover,layout:raw->>layoutStr,near:raw->surrounding,fitment:raw->>fitment_name";

  function query(limit, from) {
    const f = Object.fromEntries(new FormData(form));
    const p = new URLSearchParams({ select: FIELDS, source: `eq.${source}`, limit, offset: from });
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

  // ---------- 格式化 ----------
  const ago = (t) => {
    const m = Math.max(0, Math.floor((Date.now() - new Date(t)) / 60000));
    if (m < 1) return "剛剛";
    if (m < 60) return `${m} 分鐘前`;
    if (m < 1440) return `${Math.floor(m / 60)} 小時前`;
    return `${Math.floor(m / 1440)} 天前`;
  };
  const hhmm = (t) => new Date(t).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
  const fmtTime = (t) => new Date(t).toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  const fullTime = (t) => new Date(t).toLocaleString("zh-TW", { hour12: false });
  const money = (r) => (r.price == null ? "面議" : Number(r.price).toLocaleString());
  const unit = (r) => (r.price == null ? "" : r.price_unit || "元");
  const ping = (r) => (r.area_ping == null ? "" : `${Number(r.area_ping)} 坪`);
  const nearText = (r) => (r.near && r.near.desc ? `${r.near.desc} ${r.near.distance || ""}`.trim() : "");
  const isNew = (r) => {
    const seen = new Date(r.first_seen_at).getTime();
    return Date.now() - seen < DAY && seen > seededAt; // 首次建庫那批不算新上架
  };

  const ICON = {
    pin: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
    train: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="3" width="14" height="13" rx="3"/><path d="M5 10h14M8 20l-2 2M16 20l2 2M9 13h.01M15 13h.01"/></svg>',
    home: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11 12 3l9 8v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/></svg>',
  };
  const withIcon = (cls, icon, text) => {
    const p = el("p", cls);
    p.innerHTML = ICON[icon];
    p.append(el("span", "", text));
    return p;
  };

  // ---------- 卡片 ----------
  function card(r) {
    const c = el("article", "card");
    const thumb = link(r.url, null, "thumb");
    thumb.tabIndex = -1;
    thumb.setAttribute("aria-hidden", "true");
    const ph = el("span", "ph");
    ph.innerHTML = ICON.home;
    thumb.append(ph);
    if (/^https:\/\//.test(r.cover || "")) {
      const img = new Image();
      img.loading = "lazy";
      img.decoding = "async";
      img.alt = "";
      img.referrerPolicy = "no-referrer";
      img.onerror = () => img.remove();
      img.src = r.cover;
      thumb.append(img);
    }
    if (isNew(r)) thumb.append(el("span", "badge new", "24h 新上架"));
    if (r.kind) thumb.append(el("span", "badge kind", r.kind));

    const body = el("div", "body");
    const price = el("div", "price", money(r));
    if (unit(r)) price.append(el("small", "", ` ${unit(r)}`));
    const h = el("h3");
    h.append(link(r.url, r.title));
    const specs = el("p", "specs");
    [r.layout, ping(r), r.floor, r.fitment].filter(Boolean).forEach((s) => specs.append(el("span", "", s)));
    body.append(price, h, specs);
    if (r.address) body.append(withIcon("meta", "pin", r.address));
    if (nearText(r)) body.append(withIcon("meta", "train", nearText(r)));

    const foot = el("div", "card-foot");
    const seen = el("span", "", `首次看到 ${ago(r.first_seen_at)}`);
    seen.title = fullTime(r.first_seen_at);
    foot.append(seen, el("span", "", r.updated_text ? `591：${r.updated_text}` : ""));
    body.append(foot);
    c.append(thumb, body);
    return c;
  }

  // ---------- 列表 ----------
  function row(r) {
    const tr = el("tr");
    const title = el("td", "title");
    if (isNew(r)) title.append(el("span", "badge new inline", "24h 新上架"));
    title.append(link(r.url, r.title));
    if (r.layout || r.fitment) title.append(el("div", "sub", [r.layout, r.fitment].filter(Boolean).join("・")));
    const price = el("td", "num price r", money(r));
    if (unit(r)) price.append(el("small", "", ` ${unit(r)}`));
    const time = el("td", "num muted", ago(r.first_seen_at));
    time.title = `首次看到：${fullTime(r.first_seen_at)}｜591：${r.updated_text || "—"}`;
    const addr = el("td", "addr", r.address);
    if (nearText(r)) addr.append(el("div", "sub", nearText(r)));
    tr.append(title, price, el("td", "", r.kind), el("td", "num r", ping(r)), el("td", "num", r.floor), addr, time);
    return tr;
  }

  function setView(v) {
    view = v;
    localStorage.setItem("view", v);
    document.querySelectorAll("[data-view]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.view === v));
    $("cards").hidden = v !== "cards";
    $("table-wrap").hidden = v !== "table" || !$("rows").children.length;
  }

  function skeleton() {
    $("cards").replaceChildren(...Array.from({ length: 8 }, () => {
      const c = el("article", "card skeleton");
      c.append(el("div", "thumb"), el("div", "body"));
      c.lastChild.append(el("div", "bar w40"), el("div", "bar w90"), el("div", "bar w70"), el("div", "bar w50"));
      return c;
    }));
  }

  async function load(reset = true) {
    const my = ++seq;
    if (reset) {
      offset = 0;
      if (view === "cards") skeleton();
    }
    $("more").disabled = true;
    $("list").setAttribute("aria-busy", "true");
    try {
      const { data, total } = await api("listings", query(PAGE, offset), { Prefer: "count=exact" });
      if (my !== seq) return;
      if (reset) { $("rows").replaceChildren(); $("cards").replaceChildren(); }
      $("rows").append(...data.map(row));
      $("cards").append(...data.map(card));
      offset += data.length;
      $("count").textContent = total ? `共 ${total.toLocaleString()} 筆，已顯示 ${offset.toLocaleString()} 筆` : "";
      $("empty").hidden = !!total;
      $("more").hidden = !total || offset >= total;
      $("export").disabled = !total;
      $("export").dataset.total = total || 0;
      setView(view);
      notice("");
    } catch (e) {
      if (my === seq) {
        if (reset) $("cards").replaceChildren();
        notice(`讀取物件失敗：${e.message}`);
      }
    } finally {
      if (my === seq) {
        $("more").disabled = false;
        $("list").removeAttribute("aria-busy");
      }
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

  // ---------- 更新狀態 ----------
  let lastRun = null;
  function nextRun() {
    const d = new Date();
    d.setSeconds(0, 0);
    d.setMinutes(Math.floor(d.getMinutes() / SCHEDULE_MIN) * SCHEDULE_MIN + SCHEDULE_MIN);
    return d;
  }
  function showNext() {
    const running = lastRun && lastRun.status === "running" && Date.now() - new Date(lastRun.started_at) < 20 * 60000;
    const n = nextRun();
    const mins = Math.max(1, Math.ceil((n - Date.now()) / 60000));
    $("next").textContent = running ? "正在更新中…" : `下次預計 ${hhmm(n)} 更新（約 ${mins} 分鐘後）`;
    $("next").title = "依每 10 分鐘的排程推算；GitHub 排程常會延遲幾分鐘";
  }
  async function loadRun() {
    try {
      const { data } = await api("scrape_runs", "select=id,started_at,finished_at,status&order=started_at.desc&limit=1");
      const r = data[0];
      lastRun = r || null;
      const stale = r && r.status === "running" && Date.now() - new Date(r.started_at) > 20 * 60000;
      const state = !r ? "none" : stale ? "bad" : r.status === "failed" ? "bad" : r.status === "running" ? "busy" : "ok";
      const text = !r ? "尚未執行過" : stale ? "中斷" : { success: "成功", failed: "失敗", running: "執行中" }[r.status] || r.status;
      $("run-text").textContent = r ? `最近更新 ${fmtTime(r.finished_at || r.started_at)}・${text}` : text;
      $("run").dataset.state = state;
      if (r) $("run").title = `開始：${fullTime(r.started_at)}${r.finished_at ? `\n結束：${fullTime(r.finished_at)}` : ""}`;
    } catch {
      $("run-text").textContent = "無法讀取執行狀態";
      $("run").dataset.state = "bad";
    }
    showNext();
  }

  async function loadSeed() {
    try {
      const { data } = await api("scrape_runs", "select=finished_at&status=eq.success&order=started_at.asc&limit=1");
      if (data[0]) seededAt = new Date(data[0].finished_at).getTime();
    } catch { /* 沒有基準時不標示新上架 */ }
  }

  $("refresh").addEventListener("click", async () => {
    const btn = $("refresh"), label = btn.querySelector(".label");
    const say = (msg) => { $("refresh-msg").textContent = msg; };
    const before = lastRun && lastRun.id;
    btn.disabled = true;
    btn.classList.add("spinning");
    label.textContent = "觸發中…";
    say("");
    try {
      const res = await fetch(`${base}/functions/v1/trigger-scrape`, { method: "POST", headers });
      const body = await res.json().catch(() => ({}));
      say(body.message && body.ok !== undefined ? body.message : `更新失敗（${res.status}），Edge Function 可能尚未部署`);
      if (!res.ok) return;
      label.textContent = "更新中…";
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
      btn.classList.remove("spinning");
      label.textContent = "立即更新";
    }
  });

  // ---------- 匯出 Excel ----------
  $("export").addEventListener("click", async () => {
    const btn = $("export"), label = btn.querySelector("span");
    const total = Math.min(Number(btn.dataset.total) || 0, EXPORT_MAX);
    if (!total) return;
    btn.disabled = true;
    const s = source;
    try {
      const all = [];
      while (all.length < total) {
        label.textContent = `匯出中 ${Math.round((all.length / total) * 100)}%`;
        const { data } = await api("listings", query(Math.min(1000, total - all.length), all.length));
        if (!data.length) break;
        all.push(...data);
      }
      const columns = [
        { header: "物件編號", width: 11 }, { header: "標題", width: 46 }, { header: "租金", width: 11 },
        { header: "單位", width: 8 }, { header: "類型", width: 11 }, { header: "格局", width: 10 },
        { header: "坪數", width: 8 }, { header: "樓層", width: 10 }, { header: "行政區", width: 8 },
        { header: "地址", width: 28 }, { header: "附近", width: 20 }, { header: "裝潢", width: 10 },
        { header: "591 更新", width: 14 }, { header: "首次看到", width: 18 }, { header: "連結", width: 34 },
      ];
      const rows = all.map((r) => [
        r.listing_id, r.title, r.price == null ? "面議" : Number(r.price), r.price_unit, r.kind, r.layout,
        r.area_ping == null ? null : Number(r.area_ping), r.floor, r.district, r.address, nearText(r), r.fitment,
        r.updated_text, fullTime(r.first_seen_at), r.url,
      ]);
      const blob = window.XLSX_LITE.build(SOURCES[s].name, columns, rows);
      const d = new Date(), pad = (n) => String(n).padStart(2, "0");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `591-${s}-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}.xlsx`;
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
      notice(Number(btn.dataset.total) > EXPORT_MAX ? `資料超過 ${EXPORT_MAX.toLocaleString()} 筆，只匯出前 ${EXPORT_MAX.toLocaleString()} 筆，請縮小篩選範圍。` : "");
    } catch (e) {
      notice(`匯出失敗：${e.message}`);
    } finally {
      btn.disabled = false;
      label.textContent = "匯出 Excel";
    }
  });

  // ---------- 切換 ----------
  function select(s) {
    source = s;
    document.querySelectorAll("[role=tab]").forEach((t) => {
      const on = t.dataset.source === s;
      t.setAttribute("aria-selected", on);
      if (on) $("list").setAttribute("aria-labelledby", t.id);
    });
    $("source-link").href = SOURCES[s].url;
    $("source-link").textContent = `591 ${SOURCES[s].name}・台北市・最新排序 ↗`;
    $("source-link").title = SOURCES[s].url;
    form.kind.replaceChildren(new Option("全部", ""));
    loadKinds();
    load();
  }

  document.querySelectorAll("[role=tab]").forEach((t) => t.addEventListener("click", () => select(t.dataset.source)));
  document.querySelectorAll("[data-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 300); });
  form.addEventListener("reset", () => setTimeout(load));
  $("empty-reset").addEventListener("click", () => form.reset());
  $("more").addEventListener("click", () => load(false));

  form.district.append(...DISTRICTS.map((d) => new Option(d, d)));
  $("app").hidden = false;
  $("refresh").disabled = false;
  setView(view);
  loadRun();
  setInterval(loadRun, 60000);
  setInterval(showNext, 15000);
  loadSeed().then(() => select("rent"));
})();
