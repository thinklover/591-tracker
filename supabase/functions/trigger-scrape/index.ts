// 「立即更新」：觸發 GitHub Actions 的 scrape.yml。
// Secret：GITHUB_TOKEN（fine-grained PAT，僅需此 repo 的 Actions: Read and write）
const ALLOWED_ORIGIN = "https://thinklover.github.io";
const REPO = Deno.env.get("GITHUB_REPO") ?? "thinklover/591-tracker";
const WORKFLOW = "scrape.yml";
const COOLDOWN_MIN = 3; // 排程每 10 分鐘就會跑一次，冷卻不必太長
const COOLDOWN_MS = COOLDOWN_MIN * 60 * 1000;

const cors = {
  "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers": "authorization, apikey, content-type, x-client-info",
  "Vary": "Origin",
};

const reply = (status: number, message: string) =>
  new Response(JSON.stringify({ ok: status < 300, message }), {
    status,
    headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
  });

const github = (path: string, init: RequestInit = {}) =>
  fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/${path}`, {
    ...init,
    headers: {
      "Authorization": `Bearer ${Deno.env.get("GITHUB_TOKEN")}`,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "591-tracker",
    },
  });

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
  if (req.method !== "POST") return reply(405, "只接受 POST");
  if (req.headers.get("Origin") !== ALLOWED_ORIGIN) return reply(403, "不允許的來源");
  if (!Deno.env.get("GITHUB_TOKEN")) return reply(500, "尚未設定 GITHUB_TOKEN");

  try {
    const since = new Date(Date.now() - COOLDOWN_MS).toISOString();

    const key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
    const runs = await fetch(
      `${Deno.env.get("SUPABASE_URL")}/rest/v1/scrape_runs?select=id&limit=1&started_at=gte.${since}`,
      { headers: { apikey: key, Authorization: `Bearer ${key}` } },
    );
    if (!runs.ok) throw new Error(`scrape_runs ${runs.status}`);
    const recent = await runs.json();

    // workflow 排隊到寫入 scrape_runs 之間有空窗，所以也看 GitHub 的紀錄
    const gh = await github(`runs?per_page=1&created=${encodeURIComponent(">=" + since)}`);
    if (!gh.ok) throw new Error(`GitHub runs ${gh.status}`);

    if (recent.length > 0 || (await gh.json()).total_count > 0) {
      return reply(429, `最近 ${COOLDOWN_MIN} 分鐘內已經更新過，請稍後再試`);
    }

    const res = await github("dispatches", { method: "POST", body: JSON.stringify({ ref: "main" }) });
    if (!res.ok) throw new Error(`GitHub dispatch ${res.status}`);
    return reply(202, "已開始更新，約 1–2 分鐘後完成");
  } catch (e) {
    console.error(e);
    return reply(502, "觸發失敗，請稍後再試");
  }
});
