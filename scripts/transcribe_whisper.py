#!/usr/bin/env python3
"""Whisper 備援通道：在 Google Colab T4 上用 faster-whisper 產生逐字稿。

流程：本機呼叫 `colab run --gpu T4 colab_whisper_job.py <audio_url> <key> <model>`，
Colab VM 自行下載音檔並轉錄，stdout 即逐字稿（# 標頭＋每行 [mm:ss] 文字），不需下載音檔到本機。
前置：`uv tool install google-colab-cli` 並完成 colab 登入（需使用者本人）。

用法：
  python scripts/transcribe_whisper.py --ep EP678
  python scripts/transcribe_whisper.py --ep EP678 --out C:/tmp/EP678.md --model large-v3
"""
import argparse
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from common import TRANSCRIPTS, load_env, load_episodes

JOB_SCRIPT = Path(__file__).resolve().parent / "colab_whisper_job.py"
LOCAL_JOB_SCRIPT = Path(__file__).resolve().parent / "local_whisper_job.py"
LOG_FILE = TRANSCRIPTS / ".whisper.log"
_TS_LINE = re.compile(r"^\[\d{1,3}:\d{2}(?::\d{2})?\]", re.M)
_local_used = 0  # 本次行程已走本機備援的集數（上限 GOOAYE_LOCAL_WHISPER_MAX）
_local_ready = {}  # (目錄, 模型) -> 離線預檢失敗原因或 None；同一行程只預檢一次
_local_reported = set()  # 已印過的停用原因，同一行程每種只印一次
_PRECHECK = ("import sys, opencc\n"
             "from faster_whisper.utils import download_model\n"
             "download_model(sys.argv[1], local_files_only=True)")


class ColabSessionUncertain(RuntimeError):
    """逾時後無法確認 Colab session 已關閉：不可再啟動本機轉錄。"""


def find_colab():
    """回傳 colab 執行檔路徑；找不到回傳 None。"""
    found = os.environ.get("COLAB_BIN") or shutil.which("colab")
    if found:
        return found
    # cron 的 PATH 不含 ~/.local/bin，uv tool 裝的 colab 在這裡
    fallback = Path.home() / ".local" / "bin" / "colab"
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)
    return None


def _colab_transcript(key: str, audio_url: str, model: str, timeout: int) -> str:
    colab = find_colab()
    if not colab:
        raise RuntimeError("找不到 colab CLI：請執行 `uv tool install google-colab-cli`，"
                           "或用環境變數 COLAB_BIN 指定路徑")
    env = dict(os.environ, PYTHONUTF8="1")
    # 固定 session 名稱：colab run 的本機程序若被殺（逾時、cron 中斷），VM 會留著計費，
    # 有名字才能在結束或中斷時可靠地 stop。colab run 正常結束時自己會 stop，重複 stop 無害。
    session = f"gooaye-{key}".lower()
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(
            [colab, "run", "--gpu", "T4", "-s", session, str(JOB_SCRIPT), audio_url, key, model],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            env=env, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        closed = _session_closed(colab, session, env)  # 先確認關閉，日誌寫入失敗不可繞過
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {key} TIMEOUT {timeout}s =====\n"
                        f"{(e.stderr or b'').decode('utf-8', 'replace') if isinstance(e.stderr, bytes) else (e.stderr or '')}\n")
        except OSError:
            pass
        if not closed:
            raise ColabSessionUncertain(
                f"Whisper 轉錄逾時（{timeout}s），session {session} 無法確認已關閉，"
                f"請手動執行 `colab stop -s {session}`；本集不啟動本機備援")
        raise RuntimeError(f"Whisper 轉錄逾時（{timeout}s），session {session} 已關閉")
    except BaseException:  # 含 KeyboardInterrupt／SystemExit：中斷也要 stop，避免 T4 殘留計費
        _stop_session(colab, session, env)
        raise
    _stop_session(colab, session, env)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {key} rc={r.returncode} =====\n"
                f"{r.stderr}\n")
    return _checked_output(r, "Whisper 轉錄失敗")


def _stop_session(colab, session, env) -> bool:
    """colab stop；回傳非零、逾時或 OSError 都算失敗。"""
    try:
        r = subprocess.run([colab, "stop", "-s", session], stdin=subprocess.DEVNULL,
                           capture_output=True, env=env, timeout=120)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0


def _session_closed(colab, session, env) -> bool:
    """stop 最多試兩次；都失敗再以 `colab sessions` 確認清單已不含該 session。"""
    if _stop_session(colab, session, env) or _stop_session(colab, session, env):
        return True
    try:
        r = subprocess.run([colab, "sessions"], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", env=env, timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0 and session not in r.stdout


def _strip_preamble(out: str) -> str:
    """丟掉第一個 "# " 標頭行之前的輸出（例如 colab CLI 的版本更新提示印在 stdout）。"""
    m = re.search(r"^# ", out, re.M)
    return out[m.start():] if m else out


def _checked_output(r, what: str) -> str:
    out = _strip_preamble(r.stdout)
    n_ts = len(_TS_LINE.findall(out))
    if r.returncode != 0 or not out.startswith("# ") or n_ts < 20:
        tail = "\n".join(r.stderr.strip().splitlines()[-5:])
        raise RuntimeError(f"{what} returncode={r.returncode} "
                           f"時間戳行數={n_ts}\n{tail}")
    return out


def _local_model() -> str:
    return os.environ.get("GOOAYE_LOCAL_WHISPER_MODEL", "").strip() or "large-v3-turbo"


def _local_unavailable(reason: str):
    if reason not in _local_reported:
        _local_reported.add(reason)
        print(f"本機 Whisper 備援未啟用：{reason}", flush=True)
    return None


def _local_dir():
    """本機備援的轉錄目錄；未設定、目錄不完整或離線預檢不過回傳 None（備援停用）。"""
    d = os.environ.get("GOOAYE_LOCAL_WHISPER_DIR", "").strip()
    if not d:
        return None
    d = Path(d)
    py = d / "venv" / "bin" / "python"
    if not (py.exists() and os.access(py, os.X_OK)):
        return _local_unavailable(f"{py} 不存在或不可執行")
    if not (d / "hf").is_dir():
        return _local_unavailable(f"缺少模型快取目錄 {d / 'hf'}")
    model = _local_model()
    key = (str(d), model)
    if key not in _local_ready:
        env = dict(os.environ, HF_HOME=str(d / "hf"), HF_HUB_OFFLINE="1", PYTHONUTF8="1")
        try:
            r = subprocess.run([str(py), "-c", _PRECHECK, model], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
            _local_ready[key] = None if r.returncode == 0 else (
                f"離線預檢失敗 rc={r.returncode}：{(r.stderr or '').strip()[-200:]}")
        except (subprocess.TimeoutExpired, OSError) as e:
            _local_ready[key] = f"離線預檢無法執行（{type(e).__name__}）"
    if _local_ready[key]:
        return _local_unavailable(_local_ready[key])
    return d


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def local_available() -> bool:
    return _local_dir() is not None


@contextlib.contextmanager
def _local_lock(path):
    """等待式排他鎖，同一目錄同時只跑一個轉錄（fcntl 僅 Linux，備援在 Windows 本來就不啟用）。"""
    import fcntl
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _local_transcript(key: str, audio_url: str, model: str, downloader, d: Path) -> str:
    """音檔先由主行程下載，再以本機目錄的 venv 子行程轉錄（子行程不連網）。逾時從取得鎖後起算。"""
    timeout = _env_int("GOOAYE_LOCAL_WHISPER_TIMEOUT", 10800)
    env = dict(os.environ, HF_HOME=str(d / "hf"), HF_HUB_OFFLINE="1", PYTHONUTF8="1")
    tmp = tempfile.mkdtemp(prefix="gooaye-local-")
    try:
        mp3 = Path(tmp) / f"{key}.mp3"
        downloader(audio_url, mp3)
        cmd = [str(d / "venv" / "bin" / "python"), str(LOCAL_JOB_SCRIPT), str(mp3), key, model]
        if shutil.which("nice"):
            cmd = ["nice", "-n", "19"] + cmd
        with _local_lock(d / "transcribe.lock"):
            try:
                r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                   encoding="utf-8", env=env, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"本機 Whisper 轉錄逾時（{timeout}s）")
        TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {key} local rc={r.returncode} =====\n"
                    f"{r.stderr}\n")
        return _checked_output(r, "本機 Whisper 轉錄失敗")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def whisper_transcript(key: str, audio_url: str, model: str = "large-v3",
                       timeout: int = 2400, downloader=None, info: dict = None) -> str:
    """先走 Colab；Colab 任何例外且本機備援可用（未達每輪上限）時改走本機。

    info（選用）會被填入實際通道：channel（colab／local）、model、colab_error（走本機時）。
    downloader(url, dest_path) 預設用 analyze.download。
    """
    global _local_used
    info = info if info is not None else {}
    try:
        out = _colab_transcript(key, audio_url, model, timeout)
        info.update(channel="colab", model=model)
        return out
    except ColabSessionUncertain:
        raise  # session 可能仍在跑：不啟動本機、不佔配額，該集記為失敗並告警
    except Exception as e:
        d = _local_dir()
        limit = _env_int("GOOAYE_LOCAL_WHISPER_MAX", 2)
        if d is None or _local_used >= limit:
            raise
        colab_err = " ".join(str(e).split())
        local_model = _local_model()
        print(f"{key}: Colab 轉錄失敗（{colab_err[:200]}），改用本機 Whisper（{local_model}）", flush=True)
        if downloader is None:
            from analyze import download as downloader
        _local_used += 1
        try:
            out = _local_transcript(key, audio_url, local_model, downloader, d)
        except Exception as e2:
            raise RuntimeError(f"Colab 失敗：{colab_err[:200]}；本機轉錄也失敗：{e2}") from e2
        info.update(channel="local", model=local_model, colab_error=colab_err)
        return out


def transcript_to_text(md: str) -> str:
    """去掉標頭與 [mm:ss] 時間戳，合併成純文字給分析用。"""
    parts = []
    for line in md.splitlines():
        if line.startswith("#") or line.startswith(">"):
            continue
        line = _TS_LINE.sub("", line).strip()
        if line:
            parts.append(line)
    return "\n".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ep", required=True, help="集數 key，如 EP678")
    ap.add_argument("--out", help="輸出路徑，預設 data/transcripts/{key}.md")
    ap.add_argument("--model", default="large-v3")
    args = ap.parse_args()
    load_env()

    eps = load_episodes()
    if args.ep not in eps:
        print(f"❌ episodes.json 無 {args.ep}")
        return 1
    out = Path(args.out) if args.out else TRANSCRIPTS / f"{args.ep}.md"
    t0 = time.time()
    md = whisper_transcript(args.ep, eps[args.ep]["audio_url"], args.model)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    print(f"✅ {args.ep}: {len(_TS_LINE.findall(md))} 行、{time.time() - t0:.0f} 秒 → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
