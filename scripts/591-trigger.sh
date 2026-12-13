#!/bin/bash
# 由 Linux cron 每 30 分鐘執行：叫 GitHub 啟動 8 個爬蟲分組（實際抓取在 GitHub Actions 上跑）。
#
# token 不寫在這個檔案裡（repo 是公開的）。從環境變數 GITHUB_TOKEN 讀，沒有就讀
# ~/.config/591-tracker/token（權限 600）。token 是只選這個 repo、Actions: Read and write 的 fine-grained token。
#
# crontab：
#   5,35 * * * * $HOME/591-trigger.sh >> $HOME/591-trigger.log 2>&1
TOKEN_FILE="${TOKEN_FILE:-$HOME/.config/591-tracker/token}"
TOKEN="${GITHUB_TOKEN:-$(tr -d '\r\n' < "$TOKEN_FILE" 2>/dev/null)}"
if [ -z "$TOKEN" ]; then
  echo "$(date '+%F %T') 找不到 token：請設定 GITHUB_TOKEN 或建立 $TOKEN_FILE"
  exit 1
fi
for g in taipei new-taipei taoyuan taichung tainan kaohsiung north south; do
  if curl -fsS -X POST \
      -H "Authorization: Bearer $TOKEN" \
      -H "Accept: application/vnd.github+json" \
      https://api.github.com/repos/thinklover/591-tracker/actions/workflows/scrape.yml/dispatches \
      -d "{\"ref\":\"main\",\"inputs\":{\"group\":\"$g\"}}"; then
    echo "$(date '+%F %T') $g 已啟動"
  else
    echo "$(date '+%F %T') $g 失敗"
  fi
done
