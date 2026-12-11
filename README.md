# 591-tracker

每 10 分鐘自動抓取 591 台北市「租屋」與「商用店面」的最新物件，存進 Supabase，並以靜態網站瀏覽。執行時完全不使用 AI。

- 網站：<https://thinklover.github.io/591-tracker/>
- 爬蟲：`scraper/`（Python，GitHub Actions 每 10 分鐘執行）
- 資料庫：`supabase/schema.sql`
- 網站：`docs/`（GitHub Pages，免 build）

## 安裝步驟

### 1. 建立 Supabase 專案
到 <https://supabase.com/dashboard> 建立專案，記下 **Project URL**、**anon（publishable）key**（Settings → API Keys）與資料庫密碼。

### 2. 設定 GitHub repo secrets
repo → Settings → Secrets and variables → Actions：

| Secret | 用途 |
| --- | --- |
| `SCRAPLING_MCP_TOKEN` | Scrapling MCP 伺服器的 token（選填：在 Actions 直接抓被擋時才會用到） |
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
編輯 `docs/config.js`，填入 `SUPABASE_URL` 與 `SUPABASE_ANON_KEY`（anon key 是公開金鑰；RLS 只允許登入的使用者讀取），commit 並 push。

### 5. 建立登入帳號
網站需登入才能看資料。帳號存在資料庫的 `app_users`（密碼只存 bcrypt 雜湊），未登入時資料表什麼都讀不到。
在 Supabase Dashboard → SQL Editor 執行（之後也可用同一行改密碼，改完會登出所有裝置）：

```sql
select public.set_password('帳號', '密碼');
```

刪除帳號：`delete from public.app_users where username = '帳號';`。登入有效期 30 天。

### 6. 啟用 GitHub Pages
Settings → Pages → Deploy from a branch → `main` / `/docs`。

### 7. 測試
Actions → **scrape** → Run workflow（頁數預設 auto，也可填固定頁數）。

## 本機執行

```sh
pip install -r requirements.txt
python -m scraper --dry-run            # 不寫入，只看結果
python -m scraper --dry-run --pages 1 --source rent
python -m unittest discover tests
```

需 Python 3.11+。
抓取方式用環境變數 `FETCH_MODE` 設定（Actions 手動執行時也可選）：
- `auto`（預設）：直接在這台機器用 Scrapling 抓；被擋或失敗就改用 Scrapling MCP 伺服器（需 `SCRAPLING_MCP_TOKEN`），連續失敗 3 次後該次執行都改走 MCP。
- `local`：只在這台機器抓。`mcp`：只用 MCP 伺服器。

每次執行的 log 最後會印出「[抓取] 本機 N 次、MCP N 次」，也會記錄在 `scrape_runs.counts.fetch`。
頁數也可用環境變數 `PAGES` 設定，預設 `auto`：一頁一頁往下抓，直到該頁最後一筆的「N 分鐘內更新」早於上次成功執行（再多抓 10 分鐘緩衝），最多 15 頁。dry run 時往回抓 70 分鐘。

## 運作說明
- 排序使用 591「最新」的參數 `sort=posttime_desc`。
- 只取主列表，頁面上的置頂廣告（`topData`）與推薦區塊不會收錄；主列表內的付費「精選」物件仍是一般物件，會保留。
- 任何一頁解析出 0 筆或結構改變，該次執行會標為失敗（Actions 會寄信通知），其他頁的資料仍會寫入。
- 「24 小時內新上架」指**本系統**首次看到的時間。591 的「最新」含屋主重新整理的舊物件，因此舊物件第一次被抓到時也會標示；第一次成功執行的那批不標示。
- **詳情頁**：每次抓完列表後，會挑還沒有詳情的物件（最近出現的優先，租屋與商用輪流）抓詳情頁，預設每次最多 30 筆，可用 `--details N` 或環境變數 `DETAILS` 調整，`0` 表示不抓。dry run 不抓詳情。
  - 詳情存進 `listing_details`（押金、費用、屋況、設備、介紹、照片、座標、周邊…），**刊登者姓名、身份、公司、手機、電話、LINE** 存進 `listing_contacts`。網站卡片與列表直接顯示刊登者和電話，點標題可看完整詳情，Excel 也會匯出這些欄位。
  - 已下架（404/410）或無法解析的物件會記錄狀態，不再重抓；連線逾時等暫時錯誤下次再試。全部失敗時該次執行標為失敗。
  - 每筆詳情約 5–15 KB；Supabase 免費方案 500 MB，約可放數萬筆，需要時可定期刪除舊資料。
- 公開 repo 若 60 天沒有任何活動，GitHub 會停用排程，需到 Actions 頁面重新啟用。
