"""Run from the app folder: python -m unittest -v test_audio_engine."""
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import numpy as np

import audio_engine as ae


class AudioChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.original = cls.base / "demo.wav"
        ae.ensure_creative(cls.original)
        cls.full = ae._read_wave(cls.original)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def verify(self, data, *, start=100., elapsed=34., skip=()):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            with closing(ae._open_archive(folder)) as db, db:
                for index in range(0, len(data)//2, ae.BLOCK):
                    at = index / ae.RATE
                    if not any(lo <= at < hi for lo, hi in skip):
                        db.execute("INSERT INTO samples VALUES(?,?)", (100+at, data[index*2:(index+ae.BLOCK)*2]))
            evidence = folder / "replay.wav"
            result = ae.analyze_slot(folder, self.original, start, start+elapsed, evidence)
            self.assertEqual(bool(result["digest"]), evidence.exists())
            return result

    def test_full_with_volume_change_and_off_chunk_start(self):
        ad = (np.frombuffer(self.full, "<i2") * .46).astype("<i2").tobytes()
        result = self.verify(bytes(20222) + ad + bytes(ae.RATE*6))
        self.assertEqual(result["outcome"], "heard")
        self.assertTrue(result["full_in_window"])
        self.assertEqual(result["matched_seconds"], 30)

    def test_shortened(self):
        data = bytes(ae.RATE*2) + self.full[:ae.RATE*20] + bytes(ae.RATE*48)
        result = self.verify(data)
        self.assertEqual(result["outcome"], "shortened")
        self.assertAlmostEqual(result["matched_seconds"], 10, delta=.13)

    def test_healthy_silence_and_wrong_creative(self):
        self.assertEqual(self.verify(bytes(ae.RATE*70))["outcome"], "missed")
        noise = np.random.default_rng(32).integers(-1500, 1500, ae.RATE*35, dtype="<i2")
        self.assertEqual(self.verify(noise.tobytes())["outcome"], "missed")

    def test_outage(self):
        data = bytes(ae.RATE*2) + self.full + bytes(ae.RATE*8)
        self.assertEqual(self.verify(data, skip=[(3, 5)])["outcome"], "unverified")
        result = self.verify(b"")
        self.assertEqual((result["outcome"], result["digest"]), ("unverified", None))

    def test_out_of_window(self):
        result = self.verify(bytes(ae.RATE) + self.full + bytes(ae.RATE*10), start=101., elapsed=32.)
        self.assertEqual(result["outcome"], "review")
        self.assertFalse(result["full_in_window"])

    def test_missing_middle_with_both_edges_present(self):
        altered = bytearray(self.full)
        altered[ae.RATE*20:ae.RATE*24] = bytes(ae.RATE*4)
        result = self.verify(bytes(ae.RATE*2) + altered + bytes(ae.RATE*8))
        self.assertEqual(result["outcome"], "shortened")
        self.assertFalse(result["matched_in_window"])

    def test_station_retry_keeps_one_play(self):
        spool = self.base / "retry.sqlite"
        ae.queue_play(spool, self.original, 15000.125, 4)
        ae.queue_play(spool, self.original, 15000.125, 4)
        with self.assertRaises(ValueError):
            ae.queue_play(spool, self.original, 15000.125, 7)
        with closing(ae._open_spool(spool)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM plays").fetchone()[0], 1)

    def test_station_rolls_back_a_schedule_if_one_window_conflicts(self):
        spool = self.base / "batch.sqlite"
        ae.queue_play(spool,self.original,16042,12)
        with self.assertRaisesRegex(ValueError,"different audio"):
            ae.queue_plays(spool,self.original,[(16000,None),(16042,None)])
        with closing(ae._open_spool(spool)) as conn:
            self.assertEqual(list(conn.execute("SELECT start,length FROM plays")),[(16042,12)])

    def test_repeated_play_ambiguous(self):
        result = self.verify(bytes(ae.RATE*2) + self.full * 2 + bytes(ae.RATE*6), elapsed=63)
        self.assertEqual(result["outcome"], "review")

    def test_decoder_upload_limits(self):
        output = self.base / "normalized.wav"
        self.assertEqual(ae.normalize_upload(self.original, output), 30.)
        self.assertEqual(ae._read_wave(output), self.full)
        short = self.base / "short.wav"
        ae._write_wave(short, self.full[:ae.RATE*2])
        with self.assertRaises(ValueError):
            ae.normalize_upload(short, output)
        bad = self.base / "bad.bin"
        bad.write_bytes(b"not audio")
        with self.assertRaises(ValueError):
            ae.normalize_upload(bad, output)

    def test_allowlist(self):
        path = self.base / "allowlist.json"
        path.write_text(json.dumps(["http://127.0.0.1:8765/live.wav"]))
        ae.approved_source("http://127.0.0.1:8765/live.wav", path)
        with self.assertRaises(ValueError):
            ae.approved_source("http://127.0.0.1:8766/live.wav", path)

    def test_live_http_decoder_and_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            clip = p / "fixture.wav"
            ae._write_wave(clip, self.full[:5 * ae.RATE * 2])
            with socket.socket() as socket_:
                socket_.bind(("127.0.0.1", 0))
                port = socket_.getsockname()[1]
            url = f"http://127.0.0.1:{port}/live.wav"
            allowlist = p / "sources.json"
            allowlist.write_text(json.dumps([url]))
            spool = p / "station.sqlite"
            archive = p / "listener"
            station = subprocess.Popen([sys.executable, ae.__file__, "station", "--spool", str(spool), "--port", str(port)])
            listener = subprocess.Popen([sys.executable, ae.__file__, "listen", "--url", url, "--allowlist", str(allowlist), "--archive", str(archive)])
            try:
                deadline = time.monotonic()+18
                while not ae.monitor_status(archive)["online"]:
                    if time.monotonic() > deadline:
                        self.fail("No decoded live samples arrived.")
                    time.sleep(.15)
                start = time.time()+1
                ae.queue_play(spool, clip, start+1.4)
                ae.queue_play(spool, clip, start+10.2, 3.)
                time.sleep(max(0, start+22-time.time()))
                for begin, stop, expected in [(0, 8.7, "heard"), (8.7, 16.3, "shortened"), (16.3, 20., "missed")]:
                    result = ae.analyze_slot(archive, clip, start+begin, start+stop, p/f"{expected}.wav")
                    self.assertEqual(result["outcome"], expected, result)
                listener.terminate()
                listener.wait(5)
                time.sleep(1.8)
                self.assertFalse(ae.monitor_status(archive)["online"])
                lost = ae.analyze_slot(archive, clip, start+21., time.time(), p/"interrupted.wav")
                self.assertEqual(lost["outcome"], "unverified", lost)
            finally:
                for proc in (listener, station):
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(5)


if __name__ == "__main__":
    unittest.main()
