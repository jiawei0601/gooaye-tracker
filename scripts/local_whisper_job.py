"""本機（CPU）Whisper 轉錄工作：Colab 失敗時的備援，由本機轉錄目錄的 venv 以子行程執行。

用法：<dir>/venv/bin/python local_whisper_job.py <audio_path> <ep_key> [model]
環境：HF_HOME 指向模型快取、HF_HUB_OFFLINE=1；不連網，模型只從快取載入，音檔用 PyAV 內建解碼。
stdout／stderr／exit 約定與 colab_whisper_job.py 相同；轉錄參數與輸出格式共用該檔的定義。
"""
import sys

import colab_whisper_job as job


def main():
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        sys.exit(64)
    path, ep = sys.argv[1], sys.argv[2]
    model_name = sys.argv[3] if len(sys.argv) > 3 else "large-v3-turbo"
    from faster_whisper import WhisperModel
    job.log(f"load {model_name} cpu int8")
    model = WhisperModel(model_name, device="cpu", compute_type="int8",
                         cpu_threads=2, local_files_only=True)
    job.log("transcribe")
    segs, info = model.transcribe(path, **job.TRANSCRIBE_KWARGS)
    n = job.emit_transcript(ep, model_name, segs, info)
    job.log(f"done {n} segments, total {job.time.time() - job.T0:.0f}s, audio {info.duration:.0f}s")
    if n == 0:
        sys.exit(3)


if __name__ == "__main__":
    main()
