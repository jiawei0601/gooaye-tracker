#!/usr/bin/env python3
"""每日排程主流程：抓 feed → 分析 pending（新集數＋回填配額）→ 彙整 → 儀表板 → 推播。

推播視窗：只推播發布日在 NOTIFY_WINDOW_DAYS 天內的集數。用意是歷史回填不轟炸 Telegram，
但管線故障後幾天才補上的近期集數仍要推播；分析失敗告警沿用同一視窗。
用法：python scripts/daily.py [--limit 4]
"""
import argparse
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from common import ANALYSES, load_episodes

HERE = Path(__file__).parent
PY = sys.executable
NOTIFY_WINDOW_DAYS = 30


def run(script, *args):
    r = subprocess.run([PY, str(HERE / script), *args], cwd=HERE.parent)
    return r.returncode


def alert_failures():
    """讀 analyze.py 寫的 .last_failed.json，視窗內的失敗集數發 Telegram 告警；讀完必刪。"""
    marker = ANALYSES / ".last_failed.json"
    if not marker.exists():
        return
    try:
        failed = json.loads(marker.read_text(encoding="utf-8"))
        eps = load_episodes()
        cutoff = (date.today() - timedelta(days=NOTIFY_WINDOW_DAYS)).isoformat()
        rows = [(k, eps[k]["pubdate"], msg) for k, msg in failed.items()
                if k in eps and eps[k]["pubdate"] >= cutoff]
        if rows:
            rows.sort(key=lambda r: r[1], reverse=True)
            from notify import send_alert
            send_alert("\n".join(
                [f"⚠️ 股癌分析失敗 {len(rows)} 集"]
                + [f"{k}（{pd}）：{msg}" for k, pd, msg in rows]
                + ["詳見 data/daily.log"]))
    except Exception as e:  # 告警失敗不可中斷後續流程
        print(f"告警處理失敗：{e}")
    finally:
        try:
            marker.unlink(missing_ok=True)
        except OSError as e:  # 刪不掉也不可中斷主流程（此檔已 gitignore）
            print(f"告警標記刪除失敗：{e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", default="4")
    args = ap.parse_args()

    if run("fetch_feed.py"):
        return 1
    run("analyze.py", "--limit", args.limit)  # 個別集失敗不中斷全流程
    alert_failures()
    run("aggregate.py")
    run("build_dashboard.py")

    marker = ANALYSES / ".last_processed.json"
    if marker.exists():
        processed = json.loads(marker.read_text(encoding="utf-8"))
        cutoff = (date.today() - timedelta(days=NOTIFY_WINDOW_DAYS)).isoformat()
        fresh = [k for k in processed
                 if (ANALYSES / f"{k}.json").exists()
                 and json.loads((ANALYSES / f"{k}.json").read_text(encoding="utf-8"))["pubdate"] >= cutoff]
        if fresh:
            run("notify.py", *fresh)
        marker.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
