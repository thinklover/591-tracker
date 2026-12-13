#!/bin/bash
TOKEN=$GITHUB_TOKEN
for g in taipei new-taipei taoyuan taichung tainan kaohsiung north south; do
  if curl -fsS -X POST \
      -H "Authorization: Bearer $TOKEN" \
      -H "Accept: application/vnd.github+json" \
      https://api.github.com/repos/thinklover/object-tracker/actions/workflows/scrape.yml/dispatches \
      -d "{\"ref\":\"main\",\"inputs\":{\"group\":\"$g\"}}"; then
    echo "$(date '+%F %T') $g 已啟動"
  else
    echo "$(date '+%F %T') $g 失敗"
  fi
done
