"""本機 Whisper 備援與 daily 通知的單元測試：不連網、不呼叫 colab／Telegram、不需 faster-whisper。"""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import daily  # noqa: E402
import transcribe_whisper as tw  # noqa: E402

GOOD = "# EP1 | whisper x\n" + "".join(f"[00:{i:02d}] 文字\n" for i in range(25))


def done(stdout="", rc=0, stderr=""):
    return subprocess.CompletedProcess([], rc, stdout, stderr)


class FallbackTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.local = self.tmp / "whisper-local"
        (self.local / "venv" / "bin").mkdir(parents=True)
        py = self.local / "venv" / "bin" / "python"
        py.write_text("")
        py.chmod(0o755)
        (self.local / "hf").mkdir()
        tw._local_used = 0
        tw._local_ready.clear()
        tw._local_reported.clear()
        self.precheck = done()      # 離線預檢（python -c）的結果；Exception 則直接丟
        self.precheck_calls = 0
        self.stop_results = None    # colab stop 依序的結果（None＝一律成功）
        self.sessions = done("")    # colab sessions 的結果
        self.calls = []        # 所有 subprocess.run 的 argv
        self.local_env = None
        self.mp3_seen = None
        self.colab = done(rc=1, stderr="boom")   # colab run 的結果；Exception 則直接丟
        self.local_result = done(GOOD)
        self.has_nice = True
        self.has_colab = True
        self.env = {"GOOAYE_LOCAL_WHISPER_DIR": str(self.local)}

    def run_it(self, key="EP1", downloader=None, info=None, env=None):
        def fake_run(argv, **kw):
            self.calls.append(argv)
            if "run" in argv[:2] and argv[0].endswith("colab"):
                if isinstance(self.colab, BaseException):
                    raise self.colab
                return self.colab
            if argv[0].endswith("colab"):
                if argv[1] == "sessions":
                    if isinstance(self.sessions, Exception):
                        raise self.sessions
                    return self.sessions
                if self.stop_results:  # colab stop
                    res = self.stop_results.pop(0)
                    if isinstance(res, Exception):
                        raise res
                    return res
                return done()
            if "-c" in argv:  # 本機離線預檢
                self.precheck_calls += 1
                if isinstance(self.precheck, Exception):
                    raise self.precheck
                return self.precheck
            self.local_env = kw["env"]
            self.mp3_seen = Path(argv[argv.index(str(tw.LOCAL_JOB_SCRIPT)) + 1])
            self.assertTrue(self.mp3_seen.exists())  # 轉錄時音檔必須在
            if isinstance(self.local_result, Exception):
                raise self.local_result
            return self.local_result

        def fake_dl(url, dest):
            Path(dest).write_bytes(b"x")

        e = dict(self.env if env is None else env)
        patches = [
            mock.patch.dict(os.environ, e),
            mock.patch.object(tw, "TRANSCRIPTS", self.tmp / "tr"),
            mock.patch.object(tw, "LOG_FILE", self.tmp / "tr" / ".whisper.log"),
            mock.patch.object(tw, "find_colab", return_value="/x/colab" if self.has_colab else None),
            mock.patch.object(tw, "_local_lock", lambda p: contextlib.nullcontext()),
            mock.patch.object(tw.shutil, "which",
                              lambda n: "/usr/bin/nice" if (n == "nice" and self.has_nice) else None),
            mock.patch.object(tw.subprocess, "run", fake_run),
        ]
        with contextlib.ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            for k in [k for k in os.environ if k.startswith("GOOAYE_LOCAL_WHISPER") and k not in e]:
                del os.environ[k]
            return tw.whisper_transcript(key, "http://a/b.mp3", downloader=downloader or fake_dl, info=info)

    def local_calls(self):
        return [c for c in self.calls if str(tw.LOCAL_JOB_SCRIPT) in c]

    def test_a_disabled_reraises_original(self):
        for env in ({}, {"GOOAYE_LOCAL_WHISPER_DIR": str(self.tmp / "nope")}):
            with self.assertRaisesRegex(RuntimeError, "Whisper 轉錄失敗 returncode=1"):
                self.run_it(env=env)
        self.assertEqual(self.local_calls(), [])

    def test_a2_disabled_missing_colab_original_error(self):
        self.has_colab = False
        with self.assertRaisesRegex(RuntimeError, "找不到 colab CLI"):
            self.run_it(env={})

    def test_b_missing_colab_goes_local(self):
        self.has_colab = False
        info = {}
        self.assertEqual(self.run_it(info=info), GOOD)
        self.assertEqual(info["channel"], "local")
        self.assertEqual(info["model"], "large-v3-turbo")
        self.assertIn("找不到 colab CLI", info["colab_error"])
        (cmd,) = self.local_calls()
        py = str(self.local / "venv" / "bin" / "python")
        self.assertEqual(cmd[:4], ["nice", "-n", "19", py])
        self.assertEqual(cmd[-2:], ["EP1", "large-v3-turbo"])
        self.assertEqual(self.local_env["HF_HOME"], str(self.local / "hf"))
        self.assertEqual(self.local_env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(self.local_env["PYTHONUTF8"], "1")
        self.assertFalse(self.mp3_seen.exists())

    def test_b2_no_nice_and_custom_model(self):
        self.has_colab = False
        self.has_nice = False
        info = {}
        self.run_it(info=info, env={**self.env, "GOOAYE_LOCAL_WHISPER_MODEL": "large-v3"})
        (cmd,) = self.local_calls()
        self.assertEqual(cmd[0], str(self.local / "venv" / "bin" / "python"))
        self.assertEqual(info["model"], "large-v3")
        self.assertEqual(cmd[-1], "large-v3")

    def test_c_colab_nonzero_goes_local(self):
        info = {}
        self.assertEqual(self.run_it(info=info), GOOD)
        self.assertEqual(info["channel"], "local")
        self.assertIn("returncode=1", info["colab_error"])
        self.assertEqual(len(self.local_calls()), 1)

    def test_d_limit_per_run(self):
        env = {**self.env, "GOOAYE_LOCAL_WHISPER_MAX": "1"}
        self.run_it("EP1", env=env)
        with self.assertRaisesRegex(RuntimeError, "Whisper 轉錄失敗 returncode=1"):
            self.run_it("EP2", env=env)
        self.assertEqual(len(self.local_calls()), 1)

    def test_e_local_failure_message_and_cleanup(self):
        self.local_result = done("", rc=2, stderr="no model")
        with self.assertRaises(RuntimeError) as cm:
            self.run_it()
        msg = str(cm.exception)
        self.assertIn("returncode=1", msg)          # Colab 的原因
        self.assertIn("本機轉錄也失敗", msg)
        self.assertIn("no model", msg)               # 本機的原因
        self.assertFalse(self.mp3_seen.exists())
        self.assertFalse(self.mp3_seen.parent.exists())

    def test_e2_local_timeout_and_download_failure_cleanup(self):
        self.local_result = subprocess.TimeoutExpired("x", 1)
        with self.assertRaisesRegex(RuntimeError, "本機 Whisper 轉錄逾時"):
            self.run_it()
        self.assertFalse(self.mp3_seen.exists())

        def bad_dl(url, dest):
            raise OSError("403")
        tw._local_used = 0
        with self.assertRaisesRegex(RuntimeError, "403"):
            self.run_it(downloader=bad_dl)
        self.assertEqual(len(self.local_calls()), 1)  # 下載失敗沒有再呼叫子行程

    def test_g0_keyboard_interrupt_stops_session_no_local(self):
        self.colab = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_it()
        stops = [c for c in self.calls if c[0].endswith("colab") and c[1] == "stop"]
        self.assertEqual(len(stops), 1)
        self.assertEqual(self.local_calls(), [])
        self.assertEqual(tw._local_used, 0)

    def timeout_with_log_error(self):
        """colab run 逾時，且第一次寫日誌（逾時記錄）丟 PermissionError；回傳 run_it 的結果或例外。"""
        import builtins
        self.colab = subprocess.TimeoutExpired("colab", 1)
        first = []

        def flaky_open(*a, **k):
            if not first:
                first.append(1)
                raise PermissionError("read-only")
            return builtins.open(*a, **k)
        with mock.patch.object(tw, "open", flaky_open, create=True):
            return self.run_it()

    def test_g3_timeout_log_error_stop_ok_goes_local(self):
        self.assertEqual(self.timeout_with_log_error(), GOOD)
        stops = [c for c in self.calls if c[0].endswith("colab") and c[1] == "stop"]
        self.assertEqual(len(stops), 1)  # 關閉確認有執行
        self.assertEqual(len(self.local_calls()), 1)

    def test_g4_timeout_log_error_session_uncertain(self):
        self.stop_results = [done(rc=1), done(rc=1)]
        self.sessions = done("gooaye-ep1\n")
        with self.assertRaises(tw.ColabSessionUncertain):
            self.timeout_with_log_error()
        colab_cmds = [c[1] for c in self.calls if c[0].endswith("colab")]
        self.assertEqual(colab_cmds, ["run", "stop", "stop", "sessions"])  # 確認有執行
        self.assertEqual(self.local_calls(), [])
        self.assertEqual(tw._local_used, 0)

    def test_g_timeout_stop_ok_goes_local(self):
        self.colab = subprocess.TimeoutExpired("colab", 1)
        info = {}
        self.assertEqual(self.run_it(info=info), GOOD)
        self.assertEqual(info["channel"], "local")
        self.assertIn("逾時", info["colab_error"])
        self.assertEqual(len(self.local_calls()), 1)

    def test_g2_timeout_stop_retry_then_ok(self):
        self.colab = subprocess.TimeoutExpired("colab", 1)
        self.stop_results = [done(rc=1), done()]
        self.assertEqual(self.run_it(), GOOD)
        self.assertFalse(any(c[1] == "sessions" for c in self.calls if c[0].endswith("colab")))

    def uncertain(self, stops):
        self.colab = subprocess.TimeoutExpired("colab", 1)
        self.stop_results = list(stops)
        with self.assertRaisesRegex(tw.ColabSessionUncertain, "gooaye-ep1.*無法確認已關閉.*colab stop.*不啟動本機備援"):
            self.run_it()
        self.assertEqual(self.local_calls(), [])
        self.assertEqual(tw._local_used, 0)

    def test_h_timeout_stop_fails_session_listed(self):
        self.sessions = done("gooaye-ep1  T4  running\n")
        self.uncertain([done(rc=1), subprocess.TimeoutExpired("stop", 1)])

    def test_h2_timeout_stop_oserror_session_listed(self):
        self.sessions = done("gooaye-ep1\n")
        self.uncertain([OSError("x"), done(rc=2)])

    def test_i_timeout_stop_fails_session_gone_goes_local(self):
        self.colab = subprocess.TimeoutExpired("colab", 1)
        self.stop_results = [done(rc=1), done(rc=1)]
        self.sessions = done("gooaye-ep9\n")
        info = {}
        self.assertEqual(self.run_it(info=info), GOOD)
        self.assertEqual(info["channel"], "local")

    def test_j_timeout_stop_fails_sessions_fails(self):
        for bad in (done(rc=1, stderr="x"), subprocess.TimeoutExpired("sessions", 1), OSError("x")):
            self.sessions = bad
            self.uncertain([done(rc=1), done(rc=1)])

    def avail(self, env=None):
        def fake_run(argv, **kw):
            self.precheck_calls += 1
            self.pre_env = kw["env"]
            self.pre_argv = argv
            if isinstance(self.precheck, Exception):
                raise self.precheck
            return self.precheck
        with mock.patch.dict(os.environ, self.env if env is None else env),                 mock.patch.object(tw.subprocess, "run", fake_run):
            return tw.local_available()

    def test_k_local_available_ok_and_cached(self):
        self.assertTrue(self.avail())
        self.assertTrue(self.avail())
        self.assertEqual(self.precheck_calls, 1)
        self.assertEqual(self.pre_argv[-1], "large-v3-turbo")
        self.assertEqual(self.pre_env["HF_HOME"], str(self.local / "hf"))
        self.assertEqual(self.pre_env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(self.pre_env["PYTHONUTF8"], "1")

    def test_k2_local_unavailable_cases(self):
        self.precheck = done(rc=1, stderr="no module")
        self.assertFalse(self.avail())
        tw._local_ready.clear()
        self.precheck = subprocess.TimeoutExpired("x", 120)
        self.assertFalse(self.avail())
        tw._local_ready.clear()
        self.precheck = OSError("exec format")
        self.assertFalse(self.avail())
        self.precheck_calls = 0
        tw._local_ready.clear()
        self.precheck = done()
        (self.local / "hf").rmdir()
        self.assertFalse(self.avail())
        (self.local / "hf").mkdir()
        with mock.patch.object(tw.os, "access", return_value=False):  # python 不可執行
            self.assertFalse(self.avail())
        self.assertEqual(self.precheck_calls, 0)  # 缺 hf／不可執行不起子行程

    def test_k3_unset_dir_silent(self):
        import io
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertFalse(self.avail(env={}))
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(self.precheck_calls, 0)

    def test_f_colab_success_never_touches_local(self):
        self.colab = done(GOOD)
        info = {}
        self.assertEqual(self.run_it(info=info), GOOD)
        self.assertEqual(info, {"channel": "colab", "model": "large-v3"})
        self.assertEqual(self.local_calls(), [])
        self.assertEqual(tw._local_used, 0)


class DailyMarkerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.sent = []
        self.send_exc = None
        from datetime import date, timedelta
        self.recent = (date.today() - timedelta(days=2)).isoformat()
        self.old = (date.today() - timedelta(days=400)).isoformat()
        self.eps = {"EP720": {"pubdate": self.recent}, "EP100": {"pubdate": self.old}}

    def go(self, fn, name, data, unlink_exc=None):
        marker = self.dir / name
        marker.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        def send(text):
            if self.send_exc:
                raise self.send_exc
            self.sent.append(text)
        real_unlink = Path.unlink

        def unlink(self_, *a, **k):
            if unlink_exc and self_ == marker:
                raise unlink_exc
            return real_unlink(self_, *a, **k)
        with mock.patch.object(daily, "ANALYSES", self.dir), \
                mock.patch.object(daily, "load_episodes", lambda: self.eps), \
                mock.patch("notify.send_alert", send), \
                mock.patch.object(Path, "unlink", unlink):
            fn()
        return marker

    def test_fallback_notifies_in_window_and_deletes(self):
        m = self.go(daily.alert_fallbacks, ".last_fallback.json",
                    {"EP720": "colab 掛了", "EP100": "舊的", "EP999": "不存在"})
        self.assertEqual(self.sent, [
            f"ℹ️ 股癌 2 集改用本機轉錄（Colab 失敗）\nEP720（{self.recent}）：colab 掛了\n"
            f"EP100（{self.old}）：舊的\n詳見 data/daily.log"])
        self.assertFalse(m.exists())

    def test_fallback_out_of_window_still_notifies(self):
        m = self.go(daily.alert_fallbacks, ".last_fallback.json", {"EP100": "舊的", "EP999": "不存在"})
        self.assertEqual(self.sent, [
            f"ℹ️ 股癌 1 集改用本機轉錄（Colab 失敗）\nEP100（{self.old}）：舊的\n詳見 data/daily.log"])
        self.assertFalse(m.exists())

    def test_failure_out_of_window_silent_but_deleted(self):
        m = self.go(daily.alert_failures, ".last_failed.json", {"EP100": "舊的"})
        self.assertEqual(self.sent, [])
        self.assertFalse(m.exists())

    def test_fallback_send_error_does_not_break(self):
        self.send_exc = RuntimeError("tg down")
        m = self.go(daily.alert_fallbacks, ".last_fallback.json", {"EP720": "x"})
        self.assertFalse(m.exists())

    def test_fallback_unlink_oserror_does_not_break(self):
        self.go(daily.alert_fallbacks, ".last_fallback.json", {"EP720": "x"},
                unlink_exc=PermissionError("locked"))
        self.assertEqual(len(self.sent), 1)

    def test_failure_alert_unchanged(self):
        m = self.go(daily.alert_failures, ".last_failed.json", {"EP720": "壞了"})
        self.assertEqual(self.sent, [f"⚠️ 股癌分析失敗 1 集\nEP720（{self.recent}）：壞了\n詳見 data/daily.log"])
        self.assertFalse(m.exists())


if __name__ == "__main__":
    unittest.main()
