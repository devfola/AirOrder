"""AirOrder local radio, independent audio capture, and content verification.

Only the radio service opens the playout spool. The monitor reads HTTP bytes
and writes decoded, timestamped PCM. Matching happens after the window closes.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from contextlib import closing

RATE = 8000
BLOCK = RATE // 8
AD_SECONDS = 30
MAX_UPLOAD = 12 * 1024 * 1024
HERE = Path(__file__).resolve().parent


def ffmpeg():
    override = os.environ.get("AIRORDER_FFMPEG")
    if override:
        return override
    system = shutil.which("ffmpeg")
    if system:
        return system
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise RuntimeError("Install imageio-ffmpeg or set AIRORDER_FFMPEG to ffmpeg.") from exc


def _db(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _write_wave(path, pcm):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with wave.open(str(temp), "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_wave(path):
    with wave.open(str(path), "rb") as inp:
        if (inp.getnchannels(), inp.getsampwidth(), inp.getframerate(), inp.getcomptype()) != (1, 2, RATE, "NONE"):
            raise ValueError("Reference must be normalized to mono 8000 Hz PCM16 WAV.")
        return inp.readframes(inp.getnframes())


def ensure_creative(output_wav):
    """Render the original 30-second Northline Coffee spot into a mono WAV."""
    import numpy as np
    path = Path(output_wav)
    if path.is_file():
        if len(_read_wave(path)) != RATE * AD_SECONDS * 2:
            raise ValueError("Existing creative is not 30 seconds.")
        return float(AD_SECONDS)
    with wave.open(str(HERE / "media" / "northline-voice.wav"), "rb") as inp:
        voice_rate = inp.getframerate()
        channels = inp.getnchannels()
        raw = np.frombuffer(inp.readframes(inp.getnframes()), "<i2").reshape((-1, channels)).mean(axis=1) / 32768
    voice = np.interp(np.arange(0, len(raw), voice_rate / RATE), np.arange(len(raw)), raw)
    count = RATE * AD_SECONDS
    t = np.arange(count) / RATE
    music = np.zeros(count)
    notes = [60, 67, 64, 69, 67, 64, 62, 65, 69, 72, 71, 67, 65, 64, 62, 67]
    beat = 0.43
    for i in range(int(AD_SECONDS / beat) + 1):
        begin = int(i * beat * RATE)
        length = min(int(RATE * .84), count - begin)
        clock = np.arange(length) / RATE
        frequency = 440 * 2 ** ((notes[i % len(notes)] + (0, 0, -5, 2)[(i // 16) % 4] - 69) / 12)
        env = (1 - np.exp(-clock * 100)) * np.exp(-clock * 6.4)
        music[begin:begin+length] += .22 * env * (np.sin(2 * np.pi * frequency * clock) + .28 * np.sin(2 * np.pi * 2.01 * frequency * clock))
    music *= .7 + .3 * np.cos(t * .7)
    offset = int(RATE * 1.8)
    length = min(len(voice), count - offset - RATE)
    music[offset:offset+length] += voice[:length] * .68 / max(.2, np.max(np.abs(voice)))
    music[-int(.10*RATE):] *= np.linspace(1, 0, int(.10*RATE))
    _write_wave(path, (np.clip(music, -.94, .94) * 32767).astype("<i2").tobytes())
    return float(AD_SECONDS)


def normalize_upload(input_path, output_wav):
    """Inspect bounded bytes, decode a single audio stream, and require a 30s ad."""
    import numpy as np
    with open(input_path, "rb") as file:
        contents = file.read(MAX_UPLOAD + 1)
    if not contents or len(contents) > MAX_UPLOAD:
        raise ValueError("Choose an audio file sized 1 byte to 12 MiB.")
    accepted = (contents.startswith(b"RIFF") and contents[8:12] == b"WAVE"
                or contents.startswith((b"ID3", b"OggS", b"fLaC"))
                or len(contents) > 1 and contents[0] == 255 and contents[1] & 0xe0 == 0xe0
                or contents[4:8] == b"ftyp")
    if not accepted:
        raise ValueError("Choose WAV, MP3, AAC, M4A, FLAC, or Ogg audio.")
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-xerror", "-max_alloc", "67108864",
           "-protocol_whitelist", "pipe", "-format_whitelist", "wav,mp3,ogg,flac,aac,mov",
           "-i", "pipe:0", "-map", "0:a:0", "-vn", "-t", "30.2", "-threads", "1", "-ac", "1",
           "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    try:
        run = subprocess.run(cmd, input=contents, capture_output=True, timeout=15)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Audio decoding exceeded 15 seconds.") from exc
    if run.returncode:
        raise ValueError("The audio decoder could not read this file.")
    pcm = run.stdout
    duration = len(pcm) / (RATE * 2)
    if abs(duration - AD_SECONDS) > .065:
        raise ValueError(f"Book a 30-second recording. Decoded length was {duration:.2f} seconds.")
    if np.max(np.abs(np.frombuffer(pcm, "<i2").astype("int32"))) < 250:
        raise ValueError("The recording contains too little audible content to match.")
    size = AD_SECONDS * RATE * 2
    _write_wave(output_wav, pcm[:size].ljust(size, b"\0"))
    return float(AD_SECONDS)


def _open_spool(spool):
    conn = _db(spool)
    conn.execute("CREATE TABLE IF NOT EXISTS plays(start REAL PRIMARY KEY, length REAL NOT NULL, pcm BLOB NOT NULL)")
    return conn


def queue_play(spool, wav_path, start_epoch, seconds=None):
    queue_plays(spool,wav_path,[(start_epoch,seconds)])


def queue_plays(spool, wav_path, plays, *, allow_new=True):
    """Commit the station's entire schedule together and recognize a replay of the same plan."""
    pcm = _read_wave(wav_path)
    duration = len(pcm) / (RATE * 2)
    with closing(_open_spool(spool)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for start_epoch, seconds in plays:
            length = duration if seconds is None else float(seconds)
            if not math.isfinite(start_epoch) or not 0 < length <= duration:
                raise ValueError("Invalid playout time or length.")
            audio = pcm[:round(length*RATE)*2]
            current = conn.execute("SELECT length,pcm FROM plays WHERE start=?", (start_epoch,)).fetchone()
            if current == (length, audio):
                continue
            if current is not None:
                raise ValueError("This station playout time is already booked with different audio.")
            if not allow_new:
                raise ValueError("The first booked window has already started.")
            conn.execute("INSERT INTO plays VALUES(?,?,?)", (start_epoch, length, audio))


class _Radio(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"AirOrder radio")
            return
        if self.path != "/live.wav":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 0xffffffff, b"WAVE", b"fmt ", 16,
                                     1, 1, RATE, RATE*2, 2, 16, b"data", 0xffffffff))
        origin = time.time()
        clock = time.monotonic()
        index = 0
        try:
            with closing(_open_spool(self.server.spool)) as conn:
                while True:
                    begin = origin + index / RATE
                    end = begin + BLOCK / RATE
                    audio = bytearray(BLOCK * 2)
                    for start, pcm in conn.execute(
                        "SELECT start,pcm FROM plays WHERE start < ? AND start+length > ? ORDER BY start", (end, begin)):
                        offset = round((start - begin) * RATE)
                        dest, src = max(0, offset), max(0, -offset)
                        frames = min(BLOCK - dest, len(pcm) // 2 - src)
                        if frames > 0:
                            audio[dest*2:(dest+frames)*2] = pcm[src*2:(src+frames)*2]
                    index += BLOCK
                    time.sleep(max(0, clock + index / RATE - time.monotonic()))
                    self.wfile.write(audio)
                    self.wfile.flush()
        except (ConnectionError, OSError):
            pass

    def log_message(self, fmt, *args):
        pass


def run_station(spool, port):
    with closing(_open_spool(spool)):
        pass
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), _Radio) as server:
        server.spool = spool
        server.serve_forever()


def _archive_db(archive):
    return Path(archive) / "capture.sqlite3"


def _open_archive(archive):
    conn = _db(_archive_db(archive))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS samples(start REAL PRIMARY KEY, pcm BLOB NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS provenance(id INTEGER PRIMARY KEY CHECK(id=1), source_hash TEXT)")
    return conn


def monitor_status(archive):
    last = None
    if _archive_db(archive).is_file():
        with closing(_open_archive(archive)) as conn:
            row = conn.execute("SELECT start,length(pcm) FROM samples ORDER BY start DESC LIMIT 1").fetchone()
            if row:
                last = row[0] + row[1] / (RATE * 2)
    return {"online": last is not None and 0 <= time.time() - last < 1.6, "last_audio_epoch": last}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Redirected stream URLs require a separate operator allowlist entry.")


def approved_source(url, allowlist):
    with open(allowlist, encoding="utf-8-sig") as file:
        entries = json.load(file)
    parts = urllib.parse.urlsplit(url)
    if (not isinstance(entries, list) or url not in entries or parts.scheme not in {"http", "https"}
            or not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment):
        raise ValueError("The stream URL must exactly match an operator-approved HTTP(S) source.")
    return url


def _capture_connection(conn, url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": "AirOrder-Listener/1"})
    with opener.open(request, timeout=4) as response:
        connection_epoch = time.time()
        cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "pipe",
               "-format_whitelist", "wav,mp3,ogg,flac,aac,mov,mpegts", "-probesize", "4096", "-analyzeduration", "1",
               "-i", "pipe:0", "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(RATE),
               "-threads", "1", "-f", "s16le", "-flush_packets", "1", "pipe:1"]
        decoder = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)

        def feed():
            last_packet = time.monotonic()
            try:
                while payload := response.read1(8192):
                    arrived = time.monotonic()
                    if arrived - last_packet > 1.5:
                        # A stalled source may replay a backlog. Start a fresh
                        # connection before assigning further audio to UTC.
                        break
                    last_packet = arrived
                    view = memoryview(payload)
                    while view:
                        size = decoder.stdin.write(view)
                        if not size:
                            return
                        view = view[size:]
            except (OSError, ValueError):
                pass
            finally:
                try:
                    decoder.stdin.close()
                except OSError:
                    pass

        pump = threading.Thread(target=feed, daemon=True)
        pump.start()
        next_start = connection_epoch
        prune_after = connection_epoch + 900
        pending = bytearray()
        try:
            while payload := decoder.stdout.read(BLOCK * 2 - len(pending)):
                pending.extend(payload)
                if len(pending) < BLOCK * 2:
                    continue
                now = time.time()
                duration = BLOCK / RATE
                # FFmpeg and the OS issue bursts of several decoded packets.
                # Preserve the PCM sample clock across packets; overlapping them
                # at their read-completion times corrupts the recorded waveform.
                if now - next_start > 8:
                    break
                time.sleep(max(0, next_start + duration - now))
                with conn:
                    conn.execute("INSERT OR IGNORE INTO samples VALUES(?,?)", (next_start, bytes(pending)))
                    if now > prune_after:
                        conn.execute("DELETE FROM samples WHERE start < ?", (now-6*3600,))
                        prune_after = now + 900
                next_start += duration
                pending.clear()
        finally:
            decoder.kill()
            decoder.wait(timeout=5)
            decoder.stdout.close()
            response.close()
            pump.join(timeout=5)


def run_listener(url, allowlist, archive):
    approved_source(url, allowlist)
    ffmpeg()
    with closing(_open_archive(archive)) as conn:
        source_hash = hashlib.sha256(url.encode()).hexdigest()
        with conn:
            conn.execute("INSERT OR IGNORE INTO provenance VALUES(1,?)", (source_hash,))
            if conn.execute("SELECT source_hash FROM provenance WHERE id=1").fetchone()[0] != source_hash:
                raise ValueError("Choose a fresh monitor archive when changing the approved stream URL.")
            conn.execute("DELETE FROM samples WHERE start < ?", (time.time()-6*3600,))
        while True:
            try:
                _capture_connection(conn, url)
            except (OSError, ValueError, urllib.error.URLError, TimeoutError) as exc:
                print(f"Stream interrupted ({exc}); reconnecting.", file=sys.stderr, flush=True)
            time.sleep(.4)


def _window(archive, begin, end):
    import numpy as np
    frames = round((end - begin) * RATE)
    samples = np.zeros(frames, dtype="<i2")
    covered = np.zeros(frames, dtype=bool)
    if not _archive_db(archive).is_file():
        return samples, covered
    with closing(_open_archive(archive)) as conn:
        for start, raw in conn.execute("SELECT start,pcm FROM samples WHERE start BETWEEN ? AND ? ORDER BY start",
                                       (begin - BLOCK / RATE, end)):
            pcm = np.frombuffer(raw, "<i2")
            offset = round((start - begin) * RATE)
            dest, src = max(0, offset), max(0, -offset)
            count = min(len(pcm)-src, frames-dest)
            if count > 0:
                samples[dest:dest+count] = pcm[src:src+count]
                covered[dest:dest+count] = True
    return samples, covered


def _alignments(audio, reference):
    """Vote on a common sample offset with normalized waveform correlation.

    Look for multiple independent 0.5 s anchor excerpts. Score the entire
    aligned reference in 125 ms frames separately before allowing settlement.
    """
    import numpy as np
    anchor = RATE // 2
    if len(audio) < anchor or len(reference) < anchor:
        return []
    nfft = 1 << (len(audio) + anchor - 2).bit_length()
    transformed = np.fft.rfft(audio, nfft)
    sums = np.r_[0., audio.cumsum()]
    squares = np.r_[0., (audio * audio).cumsum()]
    energy = squares[anchor:] - squares[:-anchor] - (sums[anchor:] - sums[:-anchor]) ** 2 / anchor
    levels = np.sqrt(energy.clip(min=1))
    candidates = {}
    positions = list(range(0, len(reference)-anchor+1, RATE))
    positions.append(len(reference)-anchor)
    for position in set(positions):
        needle = reference[position:position+anchor]
        needle = needle - needle.mean()
        strength = np.linalg.norm(needle)
        if strength < 90 * anchor ** .5:
            continue
        conv = np.fft.irfft(transformed * np.fft.rfft(needle[::-1], nfft), nfft)
        scores = conv[anchor-1:len(audio)] / (levels * strength)
        for _ in range(3):
            index = int(np.argmax(scores))
            score = float(scores[index])
            if score < .56:
                break
            offset = index - position
            bucket = round(offset / 8)
            votes, best_score, best_offset = candidates.get(bucket, (0., 0., 0))
            candidates[bucket] = (votes + score, max(score, best_score), offset if score > best_score else best_offset)
            scores[max(0, index-anchor//2):index+anchor//2] = -1
    return [item[2] for item in sorted(candidates.values(), reverse=True)[:16]]


def _score(audio, ref, offset):
    import numpy as np
    frame = BLOCK
    rows = len(ref) // frame
    estimate = np.zeros(len(ref))
    a, b = max(offset, 0), max(-offset, 0)
    count = min(len(audio)-a, len(ref)-b)
    if count <= 0:
        return None
    estimate[b:b+count] = audio[a:a+count]
    observed = estimate[:rows*frame].reshape(rows, frame)
    target = ref[:rows*frame].reshape(rows, frame)
    observed = observed - observed.mean(axis=1)[:, None]
    target = target - target.mean(axis=1)[:, None]
    re = np.sqrt((target*target).sum(axis=1))
    oe = np.sqrt((observed*observed).sum(axis=1))
    correlations = (target*observed).sum(axis=1) / np.maximum(re*oe, 1)
    active = re >= 60 * frame**.5
    good = active & (correlations >= .75)
    quiet = (~active) & (oe < 120 * frame**.5)
    inside = (np.arange(rows)*frame >= b) & ((np.arange(rows)+1)*frame <= b+count)
    matched = (good | quiet) & inside
    marks = np.flatnonzero(good & inside)
    if not len(marks):
        return None
    # A short quiet lead-in/tail is eligible when the captured window also
    # contains those quiet frames. Longer quiet edges cannot prove a boundary.
    unclear_edges = marks[0] > 2 or marks[-1] < rows-3
    complete_with_quiet_edges = bool(matched.all() and active.mean() >= .5)
    if unclear_edges or not complete_with_quiet_edges:
        matched[:marks[0]] = False
        matched[marks[-1]+1:] = False
    positives = np.flatnonzero(matched)
    run = max((len(part) for part in np.split(positives, np.flatnonzero(np.diff(positives)>1)+1)), default=0) if len(positives) else 0
    full = bool(matched.all() and active.mean() >= .5 and np.min(correlations[active]) >= .75)
    return dict(offset=int(offset), matched_seconds=float(matched.sum()*frame/RATE),
                confidence=round(float(np.median(correlations[good & inside])), 4),
                starts_with_match=bool(matched[0]), ends_with_match=bool(matched[-1]),
                longest_run=float(run*frame/RATE), full=full,
                unclear_edges=bool(unclear_edges and complete_with_quiet_edges))


def _distinctive(reference):
    """Require some time-varying frequency content before automatic settlement."""
    import numpy as np
    length = RATE//4
    parts = reference[:len(reference)//length*length].reshape(-1, length)
    powers = np.abs(np.fft.rfft(parts * np.hanning(length), axis=1))**2
    bands = np.column_stack([p.sum(axis=1) for p in np.array_split(powers[:, 1:], 40, axis=1)])
    levels = np.linalg.norm(bands, axis=1)
    meaningful = levels > max(levels.max()*.0005, 1)
    profiles = bands[meaningful] / levels[meaningful, None]
    if len(profiles) < 5:
        return False
    # Monotone beeps and static silence cannot identify a creative.
    return np.linalg.norm(profiles.mean(axis=0)) < .985


def analyze_slot(archive, reference_wav, start_epoch, end_epoch, output_wav):
    import numpy as np
    start, end = float(start_epoch), float(end_epoch)
    if not math.isfinite(start + end) or not 0 < end-start <= 600:
        raise ValueError("Windows must be positive and at most 10 minutes.")
    ref = np.frombuffer(_read_wave(reference_wav), "<i2").astype(float)
    if not RATE*.5 <= len(ref) <= RATE*60:
        raise ValueError("Unsupported reference duration.")
    # Two seconds either side preserve evidence of boundary-crossing plays.
    pad = 2
    audio, covered = _window(archive, start-pad, end+pad)
    count = round((end - start)*RATE)
    interior = slice(pad*RATE, pad*RATE+count)
    window_coverage = covered[interior]
    coverage = float(window_coverage.mean())
    gaps = np.flatnonzero(~window_coverage)
    longest_gap = max((len(g) for g in np.split(gaps, np.flatnonzero(np.diff(gaps)>1)+1)), default=0) / RATE if len(gaps) else 0
    digest = None
    output = Path(output_wav)
    if coverage > 0:
        _write_wave(output, audio[interior].astype("<i2").tobytes())
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
    else:
        output.unlink(missing_ok=True)
    observed = audio.astype(float)
    candidates = [_score(observed, ref, pos) for pos in _alignments(observed, ref)]
    choices = sorted((s for s in candidates if s), key=lambda s: (s["matched_seconds"], s["confidence"]), reverse=True)
    best = choices[0] if choices else {}
    match_start = start-pad+best["offset"]/RATE if best else None
    duration = len(ref)/RATE
    healthy = longest_gap <= 1.5/RATE and coverage >= .999
    bounded = match_start is not None and match_start >= start and match_start + duration <= end
    ambiguous = bool(best and any(c["full"] and abs(c["offset"] - best["offset"]) > BLOCK for c in choices[1:]))
    recognizable = bool(best.get("full") and _distinctive(ref))
    if not healthy:
        outcome, reason = "unverified", "The listener did not cover the complete booked window."
    elif best.get("unclear_edges"):
        outcome, reason = "review", "Quiet lead-in or tail audio makes the play boundaries uncertain."
    elif best.get("full") and not recognizable:
        outcome, reason = "review", "The recording has too little distinctive content for automatic settlement."
    elif best.get("full") and bounded and not ambiguous:
        outcome, reason = "heard", "The approved recording matched from beginning to end inside the UTC window."
    elif best.get("full"):
        outcome, reason = "review", "Multiple candidate plays or a match crossing the booked window requires review."
    elif best.get("longest_run", 0) >= min(2, duration/3):
        outcome, reason = "shortened", "Only part of the approved recording matched. Automatic settlement is disabled."
    elif best:
        outcome, reason = "review", "A short or uncertain resemblance requires a reviewer."
    else:
        outcome, reason = "missed", "The listener covered the window and found no matching approved recording."
    return dict(outcome=outcome, reason=reason, confidence=best.get("confidence", 0.0),
                matched_seconds=best.get("matched_seconds", 0.0), reference_seconds=duration,
                coverage=round(coverage, 6), longest_gap_seconds=round(longest_gap, 5),
                start_epoch=start, end_epoch=end, match_start_epoch=match_start,
                reference_sha256=hashlib.sha256(Path(reference_wav).read_bytes()).hexdigest(),
                begins_with_match=best.get("starts_with_match", False), ends_with_match=best.get("ends_with_match", False),
                longest_match_seconds=best.get("longest_run", 0.),
                digest=digest, evidence_seconds=count/RATE if digest else 0,
                algorithm="aligned-waveform-v1", matched_in_window=bool(recognizable and bounded and healthy),
                full_in_window=outcome=="heard")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    station = subs.add_parser("station")
    station.add_argument("--spool", required=True)
    station.add_argument("--port", type=int, default=8787)
    listen = subs.add_parser("listen")
    listen.add_argument("--url", required=True)
    listen.add_argument("--allowlist", required=True)
    listen.add_argument("--archive", required=True)
    demo = subs.add_parser("creative")
    demo.add_argument("output_wav")
    args = parser.parse_args()
    if args.command == "station":
        run_station(args.spool, args.port)
    elif args.command == "listen":
        run_listener(args.url, args.allowlist, args.archive)
    else:
        ensure_creative(args.output_wav)


if __name__ == "__main__":
    main()
