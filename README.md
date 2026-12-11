# 591-tracker

每 10 分鐘自動抓取 591 台北市「租屋」與「商用店面」的最新物件，存進 Supabase，並以靜態網站瀏覽。執行時完全不使用 AI。

- 網站：<https://thinklover.github.io/591-tracker/>
- 爬蟲：`scraper/`（Python，GitHub Actions 每 10 分鐘執行）
- 資料庫：`supabase/schema.sql`；Edge Function：`supabase/functions/trigger-scrape`
- 網站：`docs/`（GitHub Pages，免 build）

## 安裝步驟

### 1. 建立 Supabase 專案
到 <https://supabase.com/dashboard> 建立專案，記下 **Project URL**、**anon（publishable）key**（Settings → API Keys）與資料庫密碼。

### 2. 設定 GitHub repo secrets
repo → Settings → Secrets and variables → Actions：

| Secret | 用途 |
| --- | --- |
| `SCRAPLING_MCP_TOKEN` | scrapling MCP 的 token（必要） |
| `SUPABASE_URL` | Project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | 以 REST API 寫入（方式 A） |
| `SUPABASE_DB_URL` | Postgres 連線字串（方式 B，也供 `setup-db` 使用） |

寫入方式 A、B 擇一，兩者都有時用 A。都沒設定時爬蟲只做 dry run，不會失敗。
方式 B 會自動找出 pooler 主機；可把找到的主機設成 Actions **variable** `SUPABASE_POOLER_HOST` 以加快連線。

> service role key 與資料庫密碼擁有完整權限，只能放在 secrets，絕不可寫進 repo。

### 3. 執行 schema.sql
擇一：
- Supabase Dashboard → SQL Editor，貼上 `supabase/schema.sql` 執行。
- 已設定 `SUPABASE_DB_URL`：到 Actions → **setup-db** → Run workflow。

可重複執行，不會刪除既有資料。

### 4. 填寫網站設定
編輯 `docs/config.js`，填入 `SUPABASE_URL` 與 `SUPABASE_ANON_KEY`（anon key 是公開金鑰，RLS 限制只能讀取），commit 並 push。

### 5. 啟用 GitHub Pages
Settings → Pages → Deploy from a branch → `main` / `/docs`。

### 6. 部署 Edge Function（「立即更新」按鈕）
1. 到 GitHub 建立 fine-grained personal access token：只選這個 repo，權限 **Actions: Read and write**。
2. 安裝 [Supabase CLI](https://supabase.com/docs/guides/cli) 後執行：

```sh
supabase login
supabase link --project-ref <專案 ref>
supabase secrets set GITHUB_TOKEN=<剛才的 token>
supabase functions deploy trigger-scrape
```

3 分鐘內已執行過會拒絕。沒部署時網站其他功能仍正常。

### 7. 測試
Actions → **scrape** → Run workflow（頁數預設 auto，也可填固定頁數）。

## 本機執行

```sh
export SCRAPLING_MCP_TOKEN=…
python -m scraper --dry-run            # 不寫入，只看結果
python -m scraper --dry-run --pages 1 --source rent
python -m unittest discover tests
```

需 Python 3.11+；dry run 不需安裝套件，直連 Postgres 才需 `pip install -r requirements.txt`。
頁數也可用環境變數 `PAGES` 設定，預設 `auto`：一頁一頁往下抓，直到該頁最後一筆的「N 分鐘內更新」早於上次成功執行（再多抓 10 分鐘緩衝），最多 15 頁。dry run 時往回抓 70 分鐘。

## 運作說明
- 排序使用 591「最新」的參數 `sort=posttime_desc`。
- 只取主列表，頁面上的置頂廣告（`topData`）與推薦區塊不會收錄；主列表內的付費「精選」物件仍是一般物件，會保留。
- 任何一頁解析出 0 筆或結構改變，該次執行會標為失敗（Actions 會寄信通知），其他頁的資料仍會寫入。
- 「24 小時內新上架」指**本系統**首次看到的時間。591 的「最新」含屋主重新整理的舊物件，因此舊物件第一次被抓到時也會標示；第一次成功執行的那批不標示。
- 公開 repo 若 60 天沒有任何活動，GitHub 會停用排程，需到 Actions 頁面重新啟用。
