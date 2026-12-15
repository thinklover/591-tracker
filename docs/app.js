"use strict";
(() => {
  const { SUPABASE_URL = "", SUPABASE_ANON_KEY = "" } = window.CONFIG || {};
  const $ = (id) => document.getElementById(id);
  const PAGE = 48;
  const EXPORT_MAX = 10000;
  const EXPORT_BATCH = 200; // 含完整詳情，每批不要太大
  const DAY = 24 * 60 * 60 * 1000;
  // list 與 params 須與 scraper/listings.py 的 SOURCES、SORT_LATEST 一致（爬蟲實際抓的網址）
  const SOURCES = {
    rent: { name: "租屋", list: "https://rent.591.com.tw/list", params: {} },
    business: { name: "商用", list: "https://business.591.com.tw/list", params: { type: 1, kind: 5 } },
  };
  const SORT_LATEST = "posttime_desc";
  const previewUrl = (s, r) =>
    `${SOURCES[s].list}?${new URLSearchParams({ ...SOURCES[s].params, region: r, sort: SORT_LATEST })}`;
  function showPreviewUrl() {
    if (!source || !region) return;
    const a = $("preview-url");
    a.href = a.textContent = previewUrl(source, region);
    a.title = `${REGIONS[region]}・${SOURCES[source].name}：爬蟲抓的 591 列表（第 1 頁）`;
  }
  // 與 scraper/regions.py 一致（tests/test_regions.py 會檢查）
  const REGIONS = {
    1: "台北市", 2: "基隆市", 3: "新北市", 4: "新竹市", 5: "新竹縣", 6: "桃園市", 7: "苗栗縣",
    8: "台中市", 10: "彰化縣", 11: "南投縣", 12: "嘉義市", 13: "嘉義縣", 14: "雲林縣", 15: "台南市",
    17: "高雄市", 19: "屏東縣", 21: "宜蘭縣", 22: "台東縣", 23: "花蓮縣", 24: "澎湖縣", 25: "金門縣",
    26: "連江縣",
  };
  // 排程分組；cron 為 UTC，與 scraper/regions.py 一致（scripts/591-trigger.sh（Linux cron）啟動各分組的時間）
  const GROUPS = {
    "taipei": { name: "台北市", cron: "5,35 * * * *", regions: [1] },
    "new-taipei": { name: "新北市", cron: "5,35 * * * *", regions: [3] },
    "taoyuan": { name: "桃園市", cron: "5,35 * * * *", regions: [6] },
    "taichung": { name: "台中市", cron: "5,35 * * * *", regions: [8] },
    "tainan": { name: "台南市", cron: "5,35 * * * *", regions: [15] },
    "kaohsiung": { name: "高雄市", cron: "5,35 * * * *", regions: [17] },
    "north": { name: "北部其他", cron: "5,35 * * * *", regions: [2, 4, 5, 7, 21] },
    "south": { name: "中南東其他", cron: "5,35 * * * *", regions: [10, 11, 13, 12, 14, 19, 23, 22, 24, 25, 26] },
  };
  const groupOf = (r) => Object.values(GROUPS).find((g) => g.regions.includes(r));
  const cronParts = (cron) => {
    const [min, hour] = cron.split(" ");
    return { minutes: min.split(",").map(Number), every: hour === "*" ? 1 : Number(hour.split("/")[1]) };
  };
  const everyText = (cron) => {
    const { minutes, every } = cronParts(cron);
    if (every > 1) return `每 ${every} 小時`;
    return minutes.length > 1 ? `每 ${60 / minutes.length} 分鐘` : "每小時";
  };

  if (!/^https:\/\//.test(SUPABASE_URL) || !SUPABASE_ANON_KEY || /YOUR_/.test(SUPABASE_URL + SUPABASE_ANON_KEY)) {
    $("setup").hidden = false;
    $("run-text").textContent = "尚未設定";
    return;
  }

  const base = SUPABASE_URL.replace(/\/+$/, "");

  // ---------- 登入（帳號密碼存在資料庫的 app_users，見 supabase/schema.sql） ----------
  const AUTH_KEY = "591-session";
  let session = null;
  try { session = JSON.parse(localStorage.getItem(AUTH_KEY)); } catch { /* 壞掉的資料當作未登入 */ }
  if (session && (!session.token || new Date(session.expires_at) < new Date())) session = null;

  class AuthError extends Error {}

  const baseHeaders = () => {
    const h = { apikey: SUPABASE_ANON_KEY };
    if (SUPABASE_ANON_KEY.startsWith("eyJ")) h.Authorization = `Bearer ${SUPABASE_ANON_KEY}`;
    if (session) h["x-session"] = session.token;
    return h;
  };

  async function rpc(name, body = {}) {
    const res = await fetch(`${base}/rest/v1/rpc/${name}`, {
      method: "POST",
      headers: { ...baseHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`Supabase 回應 ${res.status}`);
    const text = await res.text();
    return text ? JSON.parse(text) : null;
  }

  async function signIn(username, password) {
    const d = await rpc("login", { p_username: username, p_password: password });
    if (!d || !d.token) throw new AuthError("帳號或密碼錯誤");
    session = d;
    localStorage.setItem(AUTH_KEY, JSON.stringify(d));
  }

  function signOut() {
    const done = () => { session = null; localStorage.removeItem(AUTH_KEY); location.reload(); };
    if (session) rpc("logout").catch(() => {}).finally(done);
    else done();
  }

  // 登入失效（過期、改密碼、被登出）時資料表會回傳空的，所以另外確認
  async function checkSession() {
    try {
      if ((await rpc("session_ok")) === false) signOut();
    } catch { /* 連線問題不登出 */ }
  }

  const form = $("filters");
  let source = "rent", offset = 0, seq = 0, seededAt = Infinity, timer;
  let region = Number(localStorage.getItem("region")) || 1;
  if (!REGIONS[region]) region = 1;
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
    if (!session) throw new AuthError("請先登入");
    const res = await fetch(`${base}/rest/v1/${path}?${params}`, { headers: { ...baseHeaders(), ...extra } });
    if (!res.ok) throw new Error(`Supabase 回應 ${res.status}`);
    return { data: await res.json(), total: Number((res.headers.get("content-range") || "").split("/")[1]) };
  }

  const FIELDS = "listing_id,region,title,url,price,price_unit,kind,area_ping,floor,address,district,updated_text,first_seen_at," +
    "cover:raw->>cover,layout:raw->>layoutStr,near:raw->surrounding,fitment:raw->>fitment_name," +
    "contact:listing_contacts(name,role,company,mobile,phone,line)," +
    "info:listing_details(status,posted_at,deposit:detail->>deposit,publish_text:detail->>publish_text)";

  const EXPORT_FIELDS = FIELDS.replace("publish_text:detail->>publish_text)", "publish_text:detail->>publish_text,detail,fetched_at)");

  function query(limit, from) {
    const f = Object.fromEntries(new FormData(form));
    const p = new URLSearchParams({ select: FIELDS, source: `eq.${source}`, region: `eq.${region}`, limit, offset: from });
    if (f.district) p.append("district", `eq.${f.district}`);
    if (f.kind) p.append("kind", `eq.${f.kind}`);
    if (f.seen) p.append("first_seen_at", `gte.${new Date(Date.now() - f.seen * 86400000).toISOString()}`);
    if (f.pmin) p.append("price", `gte.${f.pmin}`);
    if (f.pmax) p.append("price", `lte.${f.pmax}`);
    if (f.amin) p.append("area_ping", `gte.${f.amin}`);
    if (f.amax) p.append("area_ping", `lte.${f.amax}`);
    const q = f.q.replace(/["\\*%_]/g, " ").trim();
    if (q) p.append("or", `(title.ilike."*${q}*",address.ilike."*${q}*")`);
    // 591：最後一次在 591「最新」列表看到的時間。爬蟲照 591 的順序反向寫入，同一批內也與 591 一致
    const latest = "last_seen_at.desc,first_seen_at.desc,listing_id.desc";
    const order = { "591": latest, new: "first_seen_at.desc,listing_id.desc" }[f.sort];
    p.append("order", order || `${f.sort}.nullslast,${latest}`);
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
    user: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
    phone: '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/></svg>',
  };
  const withIcon = (cls, icon, text) => {
    const p = el("p", cls);
    p.innerHTML = ICON[icon];
    p.append(el("span", "", text));
    return p;
  };

  // ---------- 刊登者 ----------
  const tel = (n) => {
    const a = el("a", "tel", n);
    a.href = `tel:${n.replace(/[^\d+]/g, "")}`;
    return a;
  };
  const who = (c) => (c ? [c.name, c.role].filter(Boolean).join("・") : "");
  const phones = (c) => (c ? [c.mobile, c.phone].filter(Boolean) : []);
  function contactLine(r, cls = "contact") {
    const c = r.contact;
    if (!c || (!who(c) && !phones(c).length)) return null;
    const p = el("p", cls);
    p.innerHTML = ICON.user;
    if (who(c)) p.append(el("span", "who", who(c)));
    phones(c).forEach((n) => p.append(tel(n)));
    return p;
  }
  const opener = (r, cls, content) => {
    const b = el("button", cls);
    b.type = "button";
    if (typeof content === "string") b.textContent = content;
    else if (content) b.append(content);
    b.addEventListener("click", () => openDetail(r));
    return b;
  };

  // ---------- 卡片 ----------
  function card(r) {
    const c = el("article", "card");
    const thumb = opener(r, "thumb");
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
    h.append(opener(r, "linkish", r.title));
    const specs = el("p", "specs");
    [r.layout, ping(r), r.floor, r.fitment].filter(Boolean).forEach((s) => specs.append(el("span", "", s)));
    body.append(price, h, specs);
    if (r.address) body.append(withIcon("meta", "pin", r.address));
    if (nearText(r)) body.append(withIcon("meta", "train", nearText(r)));
    const cl = contactLine(r);
    if (cl) body.append(cl);

    const foot = el("div", "card-foot");
    const seen = el("span", "", `首次看到 ${ago(r.first_seen_at)}`);
    seen.title = fullTime(r.first_seen_at);
    foot.append(seen, el("span", "", r.updated_text ? r.updated_text : ""));
    body.append(foot);
    c.append(thumb, body);
    return c;
  }

  // ---------- 列表 ----------
  function row(r) {
    const tr = el("tr");
    const title = el("td", "title");
    if (isNew(r)) title.append(el("span", "badge new inline", "24h 新上架"));
    title.append(opener(r, "linkish", r.title));
    if (r.layout || r.fitment) title.append(el("div", "sub", [r.layout, r.fitment].filter(Boolean).join("・")));
    const price = el("td", "num price r", money(r));
    if (unit(r)) price.append(el("small", "", ` ${unit(r)}`));
    const time = el("td", "num muted", ago(r.first_seen_at));
    time.title = `首次看到：${fullTime(r.first_seen_at)}｜更新：${r.updated_text || "—"}`;
    const addr = el("td", "addr", r.address);
    if (nearText(r)) addr.append(el("div", "sub", nearText(r)));
    const ct = el("td", "who-cell");
    if (who(r.contact)) ct.append(el("div", "", who(r.contact)));
    phones(r.contact).forEach((n) => { const d = el("div"); d.append(tel(n)); ct.append(d); });
    tr.append(title, price, el("td", "", r.kind), el("td", "num r", ping(r)), el("td", "num", r.floor), addr, ct, time);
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

  // 類型與行政區選單依目前的來源與縣市產生
  async function loadOptions(view, field, select) {
    const s = source, r = region;
    try {
      const { data } = await api(view, new URLSearchParams({ select: field, source: `eq.${s}`, region: `eq.${r}`, order: field }));
      if (s !== source || r !== region) return;
      select.replaceChildren(new Option("全部", ""), ...data.map((d) => new Option(d[field], d[field])));
    } catch { /* 篩選選單載入失敗不影響列表 */ }
  }

  // ---------- 更新狀態 ----------
  let lastRun = null, runTitle = "";
  function nextRun() {
    const { minutes, every } = cronParts(groupOf(region).cron);
    const d = new Date();
    d.setSeconds(0, 0);
    for (let i = 0; i < 3 * 24 * 60; i++) {
      d.setTime(d.getTime() + 60000);
      if (minutes.includes(d.getUTCMinutes()) && d.getUTCHours() % every === 0) return d;
    }
    return d;
  }
  function showNext() {
    const running = lastRun && lastRun.status === "running" && Date.now() - new Date(lastRun.started_at) < 20 * 60000;
    const n = nextRun();
    const mins = Math.max(1, Math.ceil((n - Date.now()) / 60000));
    $("next").textContent = running ? "正在更新中…" : `下次預計 ${hhmm(n)} 更新（約 ${mins} 分鐘後）`;
    $("run").title = [runTitle, $("sub").textContent, $("next").textContent].filter(Boolean).join("\n");
  }
  async function loadRun() {
    const rg = region;
    try {
      const { data } = await api("scrape_runs", new URLSearchParams({
        select: "id,started_at,finished_at,status", regions: `cs.{${rg}}`, order: "started_at.desc", limit: 1 }));
      if (rg !== region) return;
      const r = data[0];
      lastRun = r || null;
      const stale = r && r.status === "running" && Date.now() - new Date(r.started_at) > 20 * 60000;
      const state = !r ? "none" : stale ? "bad" : r.status === "failed" ? "bad" : r.status === "running" ? "busy" : "ok";
      const text = !r ? "尚未執行過" : stale ? "中斷" : { success: "成功", failed: "失敗", running: "執行中" }[r.status] || r.status;
      $("run-text").textContent = r ? `${fmtTime(r.finished_at || r.started_at)}・${text}` : text;
      $("run").dataset.state = state;
      runTitle = r ? `${REGIONS[rg]}最近更新\n開始：${fullTime(r.started_at)}${r.finished_at ? `\n結束：${fullTime(r.finished_at)}` : ""}` : "";
    } catch {
      $("run-text").textContent = "無法讀取執行狀態";
      $("run").dataset.state = "bad";
    }
    showNext();
  }

  // 每個縣市第一次成功抓取的那批不算「新上架」
  async function loadSeed() {
    const rg = region;
    seededAt = Infinity;
    try {
      const { data } = await api("scrape_runs", new URLSearchParams({
        select: "finished_at", status: "eq.success", regions: `cs.{${rg}}`, order: "started_at.asc", limit: 1 }));
      if (rg === region && data[0]) seededAt = new Date(data[0].finished_at).getTime();
    } catch { /* 沒有基準時不標示新上架 */ }
  }

  // ---------- 詳情 ----------
  const DETAIL_FIELDS = "listing_id,title,url,price,price_unit,kind,area_ping,floor,address,updated_text,first_seen_at," +
    "listing_details(fetched_at,posted_at,status,detail),listing_contacts(name,role,company,mobile,phone,line)";
  let detailSeq = 0;

  function section(title, ...children) {
    const sec = el("section", "d-sec");
    sec.append(el("h4", "", title), ...children.filter(Boolean));
    return sec;
  }
  function pairs(list) {
    if (!list || !list.length) return null;
    const dl = el("dl", "d-pairs");
    list.forEach(({ label, value }) => {
      const item = el("div");
      item.append(el("dt", "", label), el("dd", "", value));
      dl.append(item);
    });
    return dl;
  }
  function chips(list) {
    if (!list || !list.length) return null;
    const p = el("p", "chips");
    list.forEach((t) => p.append(el("span", "chip", t)));
    return p;
  }

  function renderDetail(r, d, c) {
    const box = $("detail-body");
    const head = el("div", "d-head");
    const price = el("div", "price", money(r));
    if (unit(r)) price.append(el("small", "", ` ${unit(r)}`));
    head.append(price, el("h3", "", r.title));
    const specs = el("p", "specs");
    [r.kind, ping(r), r.floor].filter(Boolean).forEach((x) => specs.append(el("span", "", x)));
    head.append(specs);
    if (r.address) head.append(withIcon("meta", "pin", r.address));
    const nodes = [head];

    // 刊登者
    const cbox = el("div", "d-contact");
    if (c && (who(c) || c.company || phones(c).length || c.line)) {
      const name = el("p", "d-name");
      name.innerHTML = ICON.user;
      name.append(el("strong", "", c.name || "（未提供姓名）"));
      if (c.role) name.append(el("span", "badge kind inline", c.role));
      cbox.append(name);
      if (c.company) cbox.append(el("p", "muted", c.company));
      const acts = el("p", "d-acts");
      phones(c).forEach((n) => {
        const a = tel(n);
        a.className = "btn call";
        a.insertAdjacentHTML("afterbegin", ICON.phone);
        acts.append(a);
      });
      if (c.line) acts.append(/^https:\/\//.test(c.line) ? link(c.line, "LINE", "btn ghost") : el("span", "chip", `LINE：${c.line}`));
      if (acts.children.length) cbox.append(acts);
      if (d && d.service_fee != null) cbox.append(el("p", "muted small", d.service_fee ? "需付仲介服務費" : "免仲介服務費"));
    } else {
      cbox.append(el("p", "muted", d ? "未提供刊登者資料" : "詳情尚未抓取，排程會在接下來幾次更新時補上。"));
    }
    nodes.push(cbox);

    if (d) {
      if (d.photos && d.photos.length) {
        const strip = el("div", "d-photos");
        d.photos.forEach((u) => {
          if (!/^https:\/\//.test(u)) return;
          const a = link(u, null, "");
          const img = new Image();
          img.loading = "lazy";
          img.alt = "";
          img.referrerPolicy = "no-referrer";
          img.src = u;
          a.append(img);
          strip.append(a);
        });
        nodes.push(strip);
      }
      const facts = [];
      if (d.deposit) facts.push({ label: "押金", value: d.deposit });
      if (d.publish_text) facts.push({ label: "刊登", value: d.publish_text });
      if (r.posted_at) facts.push({ label: "刊登時間", value: fullTime(r.posted_at) });
      if (d.community) facts.push({ label: "社區", value: d.community });
      nodes.push(section("基本資料", pairs([...facts, ...(d.attributes || [])])));
      if (d.costs && d.costs.length) nodes.push(section("費用", pairs(d.costs)));
      if (d.facilities && d.facilities.length) nodes.push(section("提供設備", chips(d.facilities)));
      if (d.rules && d.rules.length) nodes.push(section("租住說明", pairs(d.rules)));
      if (d.tags && d.tags.length) nodes.push(section("特色", chips(d.tags)));
      if (d.description) nodes.push(section("屋況介紹", el("p", "d-desc", d.description)));
      if (d.nearby && d.nearby.length) {
        const ul = el("ul", "d-near");
        d.nearby.forEach((n) => ul.append(el("li", "", [n.type, n.name, n.distance].filter(Boolean).join("・"))));
        nodes.push(section("周邊", ul));
      }
    }
    const links = el("p", "d-links");
    links.append(link(r.url, "原始頁面 ↗", "btn"));
    if (d && d.lat && d.lng) links.append(link(`https://www.google.com/maps?q=${d.lat},${d.lng}`, "Google 地圖 ↗", "btn ghost"));
    nodes.push(links);
    box.replaceChildren(...nodes);
  }

  async function openDetail(r) {
    const my = ++detailSeq;
    const dlg = $("detail");
    $("detail-body").replaceChildren(el("p", "muted", "讀取中…"));
    if (!dlg.open) dlg.showModal();
    try {
      const p = new URLSearchParams({ select: DETAIL_FIELDS, source: `eq.${r.source || source}`, listing_id: `eq.${r.listing_id}` });
      const { data } = await api("listings", p);
      if (my !== detailSeq) return;
      const x = data[0] || r;
      const info = x.listing_details;
      const d = info && info.detail ? info.detail : null;
      x.posted_at = info && info.posted_at;
      renderDetail(x, d, x.listing_contacts || r.contact);
    } catch (e) {
      if (my === detailSeq) $("detail-body").replaceChildren(el("p", "notice", `讀取詳情失敗：${e.message}`));
    }
  }
  $("detail-close").addEventListener("click", () => $("detail").close());
  $("detail").addEventListener("click", (e) => { if (e.target === $("detail")) $("detail").close(); });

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
        const p = query(Math.min(EXPORT_BATCH, total - all.length), all.length);
        p.set("select", EXPORT_FIELDS);
        const { data } = await api("listings", p);
        if (!data.length) break;
        all.push(...data);
      }
      const MAX_CELL = 32000; // Excel 單一儲存格上限 32767 字
      const cut = (t) => (t && t.length > MAX_CELL ? `${t.slice(0, MAX_CELL)}…` : t || null);
      const pairText = (list) => (list && list.length ? list.map((x) => `${x.label}：${x.value}`).join("；") : null);
      const det = (r) => (r.info && r.info.detail) || null;
      const base = [
        { header: "物件編號", width: 11 }, { header: "標題", width: 46 }, { header: "租金", width: 11 },
        { header: "單位", width: 8 }, { header: "類型", width: 11 }, { header: "格局", width: 10 },
        { header: "坪數", width: 8 }, { header: "樓層", width: 10 }, { header: "縣市", width: 8 }, { header: "行政區", width: 8 },
        { header: "地址", width: 28 }, { header: "附近", width: 20 }, { header: "裝潢", width: 10 },
        { header: "刊登者", width: 12 }, { header: "身份", width: 8 }, { header: "公司", width: 22 },
        { header: "手機", width: 14 }, { header: "電話", width: 14 }, { header: "LINE", width: 30 },
        { header: "押金", width: 14 }, { header: "刊登時間", width: 18 },
        { header: "更新", width: 14 }, { header: "首次看到", width: 18 }, { header: "連結", width: 34 },
      ];
      // 屋況資料（屋齡、權狀坪數、最短租期…）每個項目一欄，名稱與上面重複的略過
      const taken = new Set(base.map((c) => c.header));
      const attrNames = [];
      all.forEach((r) => (det(r)?.attributes || []).forEach(({ label }) => {
        if (!taken.has(label) && !attrNames.includes(label)) attrNames.push(label);
      }));
      const columns = [
        ...base,
        ...attrNames.map((h) => ({ header: h, width: Math.max(10, h.length * 2 + 4) })),
        { header: "費用", width: 30 }, { header: "提供設備", width: 30 }, { header: "租住說明", width: 30 },
        { header: "特色", width: 20 }, { header: "仲介服務費", width: 10 }, { header: "社區", width: 16 },
        { header: "周邊", width: 40 }, { header: "屋況介紹", width: 60 }, { header: "照片數", width: 8 },
        { header: "照片連結", width: 40 }, { header: "地圖", width: 34 }, { header: "詳情狀態", width: 10 },
      ];
      const rows = all.map((r) => {
        const d = det(r) || {};
        const attrs = Object.fromEntries((d.attributes || []).map((x) => [x.label, x.value]));
        const status = !r.info ? "尚未抓取" : { gone: "已下架", error: "無法解析" }[r.info.status] || (r.info.detail ? "已抓取" : r.info.status);
        return [
          r.listing_id, r.title, r.price == null ? "面議" : Number(r.price), r.price_unit, r.kind, r.layout,
          r.area_ping == null ? null : Number(r.area_ping), r.floor, REGIONS[r.region] || null, r.district, r.address,
          nearText(r), r.fitment,
          ...((c) => [c.name, c.role, c.company, c.mobile, c.phone, c.line])(r.contact || {}),
          r.info && r.info.deposit, r.info && r.info.posted_at ? fullTime(r.info.posted_at) : null,
          r.updated_text, fullTime(r.first_seen_at), r.url,
          ...attrNames.map((h) => attrs[h] ?? null),
          pairText(d.costs), (d.facilities || []).join("、") || null, pairText(d.rules),
          (d.tags || []).join("、") || null,
          d.service_fee == null ? null : d.service_fee ? "需付" : "免付",
          d.community || null,
          (d.nearby || []).map((n) => [n.type, n.name, n.distance].filter(Boolean).join(" ")).join("；") || null,
          cut(d.description), d.photos ? d.photos.length : null, cut((d.photos || []).join("\n")),
          d.lat && d.lng ? `https://www.google.com/maps?q=${d.lat},${d.lng}` : null,
          status,
        ];
      });
      const blob = window.XLSX_LITE.build(`${REGIONS[region]}${SOURCES[s].name}`, columns, rows);
      const d = new Date(), pad = (n) => String(n).padStart(2, "0");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `591-${s}-r${region}-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}.xlsx`;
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
  function select(s, reload = true) {
    source = s;
    showPreviewUrl();
    document.querySelectorAll("[role=tab]").forEach((t) => {
      const on = t.dataset.source === s;
      t.setAttribute("aria-selected", on);
      if (on) $("list").setAttribute("aria-labelledby", t.id);
    });
    if (!reload) return;
    refreshOptions();
    load();
  }

  function refreshOptions() {
    form.kind.replaceChildren(new Option("全部", ""));
    form.district.replaceChildren(new Option("全部", ""));
    loadOptions("listing_kinds", "kind", form.kind);
    loadOptions("listing_districts", "district", form.district);
  }

  function selectRegion(r) {
    region = r;
    localStorage.setItem("region", r);
    $("region").value = String(r);
    showPreviewUrl();
    $("sub").textContent = `${REGIONS[r]}・${everyText(groupOf(r).cron)}自動更新`;
    refreshOptions();
    loadRun();
    loadSeed().then(() => { if (r === region) load(); });
  }

  // 縣市選單：直接列出縣市（依 591 的代碼順序，大致由北到南）
  Object.keys(REGIONS).map(Number).sort((a, b) => a - b)
    .forEach((r) => $("region").append(new Option(REGIONS[r], r)));
  $("region").addEventListener("change", (e) => selectRegion(Number(e.target.value)));

  document.querySelectorAll("[role=tab]").forEach((t) => t.addEventListener("click", () => select(t.dataset.source)));
  document.querySelectorAll("[data-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 300); });
  form.addEventListener("reset", () => setTimeout(load));
  $("empty-reset").addEventListener("click", () => form.reset());
  $("more").addEventListener("click", () => load(false));

  // 通知設定、符合通知頁（docs/notify.js）共用
  window.APP = { api, rpc, el, link, tel, who, phones, money, unit, ping, fmtTime, fullTime, openDetail, REGIONS, SOURCES };

  function start() {
    $("login").hidden = true;
    $("app").hidden = false;
    $("account").hidden = false;
    $("nav").hidden = false;
    $("account-email").textContent = session.username;
    $("logout").title = `目前登入：${session.username}`;
    setView(view);
    checkSession();
    loadRun();
    setInterval(loadRun, 60000);
    setInterval(checkSession, 5 * 60000);
    setInterval(showNext, 15000);
    select("rent", false);
    selectRegion(region);
    window.dispatchEvent(new Event("app-start"));
  }

  $("logout").addEventListener("click", signOut);
  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button");
    btn.disabled = true;
    $("login-error").hidden = true;
    try {
      await signIn(f.username.value.trim(), f.password.value);
      f.password.value = "";
      start();
    } catch (err) {
      $("login-error").textContent = err instanceof AuthError ? err.message : `無法連線：${err.message}`;
      $("login-error").hidden = false;
    } finally {
      btn.disabled = false;
    }
  });

  if (session) start();
  else {
    $("login").hidden = false;
    $("run-text").textContent = "請先登入";
    $("login-form").username.focus();
  }
})();
