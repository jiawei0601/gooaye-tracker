#!/bin/bash
# Hermes VM 排程進入點：cron 週三/六 17:05、20:05（台北時間，股癌約 16:00 上架）
# 上一輪（含本機轉錄備援）還在跑時略過本輪，避免兩輪同時 pull／分析／push
exec 9>/tmp/gooaye-tracker-run.lock
if ! flock -n 9; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) 上一輪仍在執行，略過本輪"
  exit 0
fi
cd "$(dirname "$0")"
git pull -q --rebase origin master
.venv/bin/python scripts/daily.py --limit 20
git add -A
git commit -q -m "daily: VM 排程自動入庫分析/儀表板" || true
git push -q origin master
