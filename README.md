# object-tracker

自動抓取 591 全台各縣市「租屋」與「商用店面」的最新物件，存進 Supabase，並以靜態網站瀏覽。執行時完全不使用 AI。

- 網站：<https://thinklover.github.io/object-tracker/>
- 爬蟲：`scraper/`（Python，GitHub Actions 依縣市分組定時執行）
- 資料庫：`supabase/schema.sql`
- 網站：`docs/`（GitHub Pages，免 build）

## 安裝步驟

### 1. 建立 Supabase 專案
到 <https://supabase.com/dashboard> 建立專案，記下 **Project URL**、**anon（publishable）key**（Settings → API Keys）與資料庫密碼。

### 2. 設定 GitHub repo secrets
repo → Settings → Secrets and variables → Actions：

| Secret | 用途 |
| --- | --- |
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
在 GitHub Actions 上直接用 [Scrapling](https://github.com/D4Vinci/Scrapling)（模擬 Chrome 的 HTTP 請求）抓 591，不需要另外架伺服器。
每次執行的 log 最後會印出「[抓取] 成功 N 次、失敗 N 次」，也會記錄在 `scrape_runs.counts.fetch`。
頁數也可用環境變數 `PAGES` 設定，預設 `auto`：一頁一頁往下抓，直到該頁最後一筆的「N 分鐘內更新」早於上次成功執行（再多抓 10 分鐘緩衝），最多 15 頁。dry run 時往回抓 70 分鐘。

## 縣市與排程分組
縣市代碼與分組定義在 `scraper/regions.py`，網站在 `docs/app.js`，兩者必須一致（`tests/test_regions.py` 會檢查）。

GitHub 內建的 schedule 一直沒有觸發，所以已從 scrape.yml 拿掉。改由一台 Linux 的 cron 執行 [`scripts/591-trigger.sh`](scripts/591-trigger.sh)，每小時 :05、:35 用 workflow_dispatch 啟動 8 個分組；每個分組各自在一台 GitHub 機器上跑。

- 腳本不含 token（repo 是公開的），從環境變數 `GITHUB_TOKEN` 讀取。
- token 用 fine-grained token：只選這個 repo，Actions 權限設 Read and write。
- crontab：`5,35 * * * * $HOME/591-trigger.sh >> $HOME/591-trigger.log 2>&1`
- 要停用：`crontab -e` 刪掉那一行。

時間為台灣時間：

| 分組 | 縣市 | 頻率 |
| --- | --- | --- |
| taipei | 台北市 | 每 30 分鐘（:05、:35） |
| new-taipei | 新北市 | 每 30 分鐘（:05、:35） |
| taoyuan | 桃園市 | 每 30 分鐘（:05、:35） |
| taichung | 台中市 | 每 30 分鐘（:05、:35） |
| tainan | 台南市 | 每 30 分鐘（:05、:35） |
| kaohsiung | 高雄市 | 每 30 分鐘（:05、:35） |
| north | 基隆市、新竹市、新竹縣、苗栗縣、宜蘭縣 | 每 30 分鐘（:05、:35） |
| south | 彰化縣、南投縣、嘉義縣、嘉義市、雲林縣、屏東縣、花蓮縣、台東縣、澎湖縣、金門縣、連江縣 | 每 30 分鐘（:05、:35） |

每個分組是獨立的執行，同一分組不會同時跑兩次。自動頁數以「該縣市上次成功的時間」計算。
手動執行可在 Actions → scrape 選分組（`all` 為全部依序抓），本機可用 `--group north` 或 `--region 8`。

## 清除資料
Actions → **setup-db** → Run workflow，在 reset 欄輸入 `DELETE`：會清除所有物件、詳情、聯絡資料、符合通知與執行紀錄，**登入帳號與通知設定保留**。輸入其他文字不會清除。

## Email 通知
網站登入後的「通知設定」頁可設定條件與收件人，「符合通知」頁可看到符合的物件與寄送狀態。
- 兩個開關分開：**比對條件**打開時，符合的新物件列在「符合通知」頁；**寄送 Email** 也打開時才寄信。寄送關閉時比對到的物件標「未寄送」，重新打開不會補寄。
- 收件人、寄件地址、金鑰只有要寄信才需要填。要打開「寄送 Email」，必須先寄測試信成功；之後改了收件人、寄件地址或金鑰，寄送會自動關閉，要重新測試。
- 條件共 10 項：縣市、租屋或商用、類型、行政區、租金、坪數、包含關鍵字、排除關鍵字、刊登者身分、不收服務費。不同條件之間要全部符合，同一條件選多個時符合其中一個就算；沒填的不限。
- 每個分組的詳情爬蟲跑完後執行 `python -m scraper.notify`：比對自己縣市的新物件，符合的記成「待寄送」。
- 跑完的爬蟲會查 GitHub 還有沒有其他「591 爬蟲」在跑；**最後一個跑完的**才把所有待寄送的合併成一封信，用 [Resend](https://resend.com) 寄給每個收件人（每人各一封）。
- 只比對條件儲存（或重新啟用）之後才第一次出現的物件；每個物件只寄一次。新物件的詳情最多等 1 小時，超過就不看刊登者身分與服務費。
- 寄送失敗下一輪重寄，連續 3 次失敗標成「寄送失敗」，可在網站上按「重新寄送」。
- Resend API 金鑰存在資料庫的 `notify_secrets`，網站只能寫入、讀不到；寄件地址的網域需先在 Resend 驗證，否則只能寄到註冊 Resend 的信箱。
- 「寄測試信」會在下一輪爬蟲跑完時寄出，結果顯示在設定頁。

## 運作說明
- 排序使用 591「最新」的參數 `sort=posttime_desc`。
- 只取主列表，頁面上的置頂廣告（`topData`）與推薦區塊不會收錄；主列表內的付費「精選」物件仍是一般物件，會保留。
- 任何一頁解析出 0 筆或結構改變，該次執行會標為失敗（Actions 會寄信通知），其他頁的資料仍會寫入。
- 「24 小時內新上架」指**本系統**首次看到的時間。591 的「最新」含屋主重新整理的舊物件，因此舊物件第一次被抓到時也會標示；第一次成功執行的那批不標示。
- **詳情頁**：由獨立的詳情爬蟲負責，也就是 workflow 裡的 `details` 工作。
  - 在列表抓完後於另一台機器執行，把這個分組所有還沒有詳情的物件抓完（各縣市輪流，最近出現的優先），預設最多跑 20 分鐘，抓不完的下次接著抓。
  - 本機可用 `python -m scraper --group taipei --details-only 20` 執行。
  - 列表爬蟲預設不抓詳情（workflow 設 `DETAILS=0`）；本機單獨執行時仍可用 `--details N` 順便抓。
  - 詳情存進 `listing_details`（押金、費用、屋況、設備、介紹、照片、座標、周邊…），**刊登者姓名、身份、公司、手機、電話、LINE** 存進 `listing_contacts`。網站卡片與列表直接顯示刊登者和電話，點標題可看完整詳情，Excel 也會匯出這些欄位。
  - 已下架（404/410）的物件記錄後不再重抓；無法解析的每小時重抓一次；連線逾時等暫時錯誤下次再試。全部失敗時該次執行標為失敗。
  - 每筆詳情約 5–15 KB；Supabase 免費方案 500 MB，約可放數萬筆，需要時可定期刪除舊資料。
