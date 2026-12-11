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

  // ---------- 登入（Supabase Auth，帳號由管理者在 Supabase Dashboard 建立） ----------
  const AUTH_KEY = "591-session";
  let session = null;
  try { session = JSON.parse(localStorage.getItem(AUTH_KEY)); } catch { /* 壞掉的資料當作未登入 */ }
  let refreshing = null;

  class AuthError extends Error {}

  const AUTH_MSG = {
    invalid_credentials: "帳號或密碼錯誤", invalid_grant: "帳號或密碼錯誤",
    email_not_confirmed: "此帳號尚未驗證 Email，請到 Supabase 將帳號設為已驗證",
    over_request_rate_limit: "嘗試次數過多，請稍後再試", user_banned: "此帳號已停用",
  };

  async function auth(grant, body) {
    const res = await fetch(`${base}/auth/v1/token?grant_type=${grant}`, {
      method: "POST",
      headers: { apikey: SUPABASE_ANON_KEY, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) {
      const code = d.error_code || d.error || "";
      const msg = AUTH_MSG[code] || (res.status === 429 ? AUTH_MSG.over_request_rate_limit : d.msg || d.error_description || `登入失敗（${res.status}）`);
      throw res.status < 500 ? new AuthError(msg) : new Error(msg);
    }
    session = {
      access_token: d.access_token, refresh_token: d.refresh_token,
      expires_at: d.expires_at || Math.floor(Date.now() / 1000) + (d.expires_in || 3600),
      email: (d.user && d.user.email) || (session && session.email) || "",
    };
    localStorage.setItem(AUTH_KEY, JSON.stringify(session));
  }

  function signOut() {
    const s = session;
    session = null;
    localStorage.removeItem(AUTH_KEY);
    if (s) {
      fetch(`${base}/auth/v1/logout`, { method: "POST", headers: { apikey: SUPABASE_ANON_KEY, Authorization: `Bearer ${s.access_token}` } })
        .catch(() => {}).finally(() => location.reload());
    } else location.reload();
  }

  async function accessToken(force = false) {
    if (!session || !session.refresh_token) throw new AuthError("請先登入");
    if (force || session.expires_at - Date.now() / 1000 < 60) {
      refreshing = refreshing || auth("refresh_token", { refresh_token: session.refresh_token }).finally(() => { refreshing = null; });
      try {
        await refreshing;
      } catch (e) {
        if (e instanceof AuthError) signOut(); // refresh token 失效，回到登入頁
        throw e;
      }
    }
    return session.access_token;
  }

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

  async function api(path, params, extra = {}, retry = true) {
    const token = await accessToken();
    const res = await fetch(`${base}/rest/v1/${path}?${params}`, {
      headers: { apikey: SUPABASE_ANON_KEY, Authorization: `Bearer ${token}`, ...extra },
    });
    if (res.status === 401 && retry) {
      await accessToken(true);
      return api(path, params, extra, false);
    }
    if (res.status === 401) { signOut(); throw new AuthError("登入已過期，請重新登入"); }
    if (!res.ok) throw new Error(`Supabase 回應 ${res.status}`);
    return { data: await res.json(), total: Number((res.headers.get("content-range") || "").split("/")[1]) };
  }

  const FIELDS = "listing_id,title,url,price,price_unit,kind,area_ping,floor,address,district,updated_text,first_seen_at," +
    "cover:raw->>cover,layout:raw->>layoutStr,near:raw->surrounding,fitment:raw->>fitment_name," +
    "contact:listing_contacts(name,role,company,mobile,phone,line)," +
    "info:listing_details(status,posted_at,deposit:detail->>deposit,publish_text:detail->>publish_text)";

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
    title.append(opener(r, "linkish", r.title));
    if (r.layout || r.fitment) title.append(el("div", "sub", [r.layout, r.fitment].filter(Boolean).join("・")));
    const price = el("td", "num price r", money(r));
    if (unit(r)) price.append(el("small", "", ` ${unit(r)}`));
    const time = el("td", "num muted", ago(r.first_seen_at));
    time.title = `首次看到：${fullTime(r.first_seen_at)}｜591：${r.updated_text || "—"}`;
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
      cbox.append(el("p", "muted", d ? "591 未提供刊登者資料" : "詳情尚未抓取，排程會在接下來幾次更新時補上。"));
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
      if (d.publish_text) facts.push({ label: "591 刊登", value: d.publish_text });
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
    links.append(link(r.url, "在 591 開啟 ↗", "btn"));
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
      const p = new URLSearchParams({ select: DETAIL_FIELDS, source: `eq.${source}`, listing_id: `eq.${r.listing_id}` });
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
        const { data } = await api("listings", query(Math.min(1000, total - all.length), all.length));
        if (!data.length) break;
        all.push(...data);
      }
      const columns = [
        { header: "物件編號", width: 11 }, { header: "標題", width: 46 }, { header: "租金", width: 11 },
        { header: "單位", width: 8 }, { header: "類型", width: 11 }, { header: "格局", width: 10 },
        { header: "坪數", width: 8 }, { header: "樓層", width: 10 }, { header: "行政區", width: 8 },
        { header: "地址", width: 28 }, { header: "附近", width: 20 }, { header: "裝潢", width: 10 },
        { header: "刊登者", width: 12 }, { header: "身份", width: 8 }, { header: "公司", width: 22 },
        { header: "手機", width: 14 }, { header: "電話", width: 14 }, { header: "LINE", width: 30 },
        { header: "押金", width: 14 }, { header: "591 刊登時間", width: 18 },
        { header: "591 更新", width: 14 }, { header: "首次看到", width: 18 }, { header: "連結", width: 34 },
      ];
      const rows = all.map((r) => [
        r.listing_id, r.title, r.price == null ? "面議" : Number(r.price), r.price_unit, r.kind, r.layout,
        r.area_ping == null ? null : Number(r.area_ping), r.floor, r.district, r.address, nearText(r), r.fitment,
        ...(c => [c.name, c.role, c.company, c.mobile, c.phone, c.line])(r.contact || {}),
        r.info && r.info.deposit, r.info && r.info.posted_at ? fullTime(r.info.posted_at) : null,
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

  function start() {
    $("login").hidden = true;
    $("app").hidden = false;
    $("account").hidden = false;
    $("account-email").textContent = session.email;
    setView(view);
    loadRun();
    setInterval(loadRun, 60000);
    setInterval(showNext, 15000);
    loadSeed().then(() => select("rent"));
  }

  $("logout").addEventListener("click", signOut);
  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button");
    btn.disabled = true;
    $("login-error").hidden = true;
    try {
      await auth("password", { email: f.email.value.trim(), password: f.password.value });
      f.password.value = "";
      start();
    } catch (err) {
      $("login-error").textContent = err instanceof AuthError ? err.message : `無法連線：${err.message}`;
      $("login-error").hidden = false;
    } finally {
      btn.disabled = false;
    }
  });

  if (session && session.refresh_token) start();
  else {
    $("login").hidden = false;
    $("run-text").textContent = "請先登入";
    $("login-form").email.focus();
  }
})();
