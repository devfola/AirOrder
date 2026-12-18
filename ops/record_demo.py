"""Record the featured, read-only AirOrder campaign from an isolated browser.

Requires Playwright, NumPy, Chrome, and FFmpeg (or imageio-ffmpeg). Use --help.
Browser screenshots share a clock with a WebAudio recording of the playing
evidence elements. The first clip is independently compared with the muxed track.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audio_engine


RECORDER = """async () => {
  const ctx = new AudioContext({sampleRate:48000});
  await ctx.resume();
  const stream = ctx.createMediaStreamDestination();
  const silence = ctx.createConstantSource();
  silence.offset.value=0;
  silence.connect(stream);
  silence.start();
  const rec=new MediaRecorder(stream.stream,{mimeType:'audio/webm;codecs=opus',audioBitsPerSecond:96000});
  const buffers=[], sources=new WeakMap();
  rec.ondataavailable=evt=>{if(evt.data.size)buffers.push(evt.data)};
  window.airorderCapture={
    attach(el){
      if(!sources.has(el)){
        const source=ctx.createMediaElementSource(el);
        source.connect(ctx.destination);
        source.connect(stream);
        sources.set(el, source);
      }
    },
    async finish(){
      return new Promise((resolve,reject)=>{
        rec.onstop=async()=>{
          try{
            const file=new FileReader();
            file.onload=()=>resolve(file.result.split(',')[1]);
            file.onerror=reject;
            file.readAsDataURL(new Blob(buffers,{type:'audio/webm'}));
          }catch(err){reject(err)}
        };
        rec.stop();
      });
    }
  };
  const epoch=performance.timeOrigin+performance.now();
  rec.start(250);
  return epoch/1000;
}"""


def executable():
    configured = os.environ.get("AIRORDER_BROWSER")
    candidates = [configured, shutil.which("google-chrome"), shutil.which("chromium"),
                  Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
                  Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe"]
    return next((str(path) for path in candidates if path and Path(path).is_file()), None)


async def epoch(page):
    return await page.evaluate("()=>(performance.timeOrigin+performance.now())/1000")


async def open_slot(page, number):
    await page.locator(".air-row .row-detail").nth(number - 1).click()
    await page.locator("dialog[open]").wait_for()
    return page.locator("dialog[open] audio")


async def play_clip(page, el, seconds, position=0):
    await el.wait_for(state="visible")
    await el.evaluate("""async (el,position)=>{
      window.airorderCapture.attach(el);
      if(el.readyState<1) await new Promise((resolve,reject)=>{
         el.addEventListener('loadedmetadata',resolve,{once:true});
         el.addEventListener('error',reject,{once:true});
      });
      el.currentTime=position;
    }""", position)
    await el.click(position={"x":22, "y":18})
    if await el.evaluate("el=>el.paused"):
        await el.evaluate("el=>el.play()")
    await page.wait_for_function("()=>{const el=document.querySelector('dialog[open] audio');return el&&!el.paused&&el.readyState>=2}")
    await asyncio.sleep(seconds)
    await el.evaluate("el=>el.pause()")


async def record(args, temp):
    frames = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=executable(), args=["--autoplay-policy=no-user-gesture-required"])
        page = await browser.new_page(viewport={"width": 1400, "height": 920}, device_scale_factor=1)
        await page.goto(args.url, wait_until="domcontentloaded")
        await page.locator(".air-row .row-detail").first.wait_for(timeout=30000)
        state = await page.evaluate("""async ()=>{
          const res=await fetch(document.body.dataset.mode==='replay'?'./evidence.json':'/api/state');
          if(!res.ok)throw new Error('Judge data unavailable');
          return res.json();
        }""")
        campaign = state["campaigns"][0]
        slots = campaign["slots"]
        if [s["outcome"] for s in slots] != ["heard", "shortened", "missed"]:
            raise ValueError("The featured campaign does not have the completed three-slot audio results.")
        if not args.allow_unsettled and [s["payment"] for s in slots] != ["paid", "released", "released"]:
            raise ValueError("Waiting for final Fiber reconciliation. Use --allow-unsettled only to document an actual blocker.")
        if any(not s["digest"] for s in slots):
            raise ValueError("Each observed slot must have a committed evidence digest.")
        await page.evaluate("()=>window.scrollTo(0,0)")
        await asyncio.sleep(.5)
        begin_audio = await page.evaluate(RECORDER)
        recording = True
        visible_page = page

        async def shoot():
            while recording:
                started = await epoch(page)
                dest = temp / f"frame{len(frames):05d}.jpg"
                await visible_page.screenshot(path=str(dest), type="jpeg", quality=84, animations="allow")
                finished = await epoch(page)
                frames.append((dest, (started + finished) / 2))
                await asyncio.sleep(max(.01, .125-(finished-started)))

        task = asyncio.create_task(shoot())
        try:
            await asyncio.sleep(2.6)
            await page.get_by_role('link', name='Stations', exact=True).click()
            await page.locator('.station-row.bookable').wait_for()
            await page.get_by_label('Station availability').select_option('available')
            await asyncio.sleep(2.5)
            book = page.get_by_role('link', name='Book station', exact=True)
            if await book.count():
                async with page.context.expect_page() as opened:
                    await book.click(modifiers=['Control'])
                booking = await opened.value
                await booking.get_by_role('dialog', name='Book an ad').wait_for()
                visible_page = booking
                await asyncio.sleep(3.)
                visible_page = page
            await page.get_by_role('link', name='Airings', exact=True).click()
            await page.locator("section").filter(has=page.get_by_role("heading", name="Airing log")).scroll_into_view_if_needed()
            await asyncio.sleep(2.8)
            source_url = await page.locator('#player-line').get_attribute('data-src')
            first_source = await (await page.request.get(source_url)).body()
            if hashlib.sha256(first_source).hexdigest() != slots[0]["digest"]:
                raise ValueError("The browser player source does not match the committed listener digest.")
            (temp / "observed.wav").write_bytes(first_source)
            await asyncio.sleep(.8)
            await page.evaluate("()=>window.airorderCapture.attach(player)")
            await page.get_by_role("button", name="Play airing 1", exact=True).click()
            await page.wait_for_function("()=>player&&!player.paused&&player.readyState>=2")
            await asyncio.sleep(14.)
            await page.get_by_role("button", name="Pause airing 1", exact=True).click()
            await open_slot(page, 1)
            receipt = page.locator("dialog[open] summary").filter(has_text="View Fiber receipt")
            if await receipt.count():
                await receipt.click()
                await page.locator("dialog[open] details[open] pre").first.scroll_into_view_if_needed()
                await asyncio.sleep(4)
            await page.get_by_role("button", name="Close dialog").click()
            player = await open_slot(page, 2)
            await asyncio.sleep(1.)
            await play_clip(page, player, 7., max(0, float(slots[1]["matchedSeconds"])-2))
            await page.get_by_role("button", name="Close dialog").click()
            player = await open_slot(page, 3)
            await asyncio.sleep(.8)
            await play_clip(page, player, 2.7)
            await page.get_by_role("button", name="Close dialog").click()
            await page.get_by_role("link", name="Payments", exact=True).click()
            await page.evaluate("()=>window.scrollTo({top:0,behavior:'instant'})")
            await asyncio.sleep(5.)
            ended = await epoch(page)
            encoded = await page.evaluate("()=>window.airorderCapture.finish()")
            (temp / "browser-audio.webm").write_bytes(base64.b64decode(encoded))
        finally:
            recording = False
            await task
            await browser.close()
    return frames, begin_audio, ended, campaign


def render(args, temp, frames, start, end):
    if not frames:
        raise RuntimeError("Chrome produced no screen frames.")
    playlist = []
    for index, photo in enumerate(args.opener):
        name = f"opener{index:02d}.jpg"
        # Actual acceptance screenshots share the browser canvas size.
        subprocess.run([audio_engine.ffmpeg(), "-loglevel", "error", "-y", "-i", str(photo),
                        "-vf", "scale=1400:920:force_original_aspect_ratio=decrease,pad=1400:920:(ow-iw)/2:(oh-ih)/2:color=white",
                        "-frames:v", "1", str(temp/name)], check=True)
        playlist.extend([f"file '{name}'", "duration 2.5"])
    timeline = [(frames[0][0], start)] + [f for f in frames if start < f[1] < end]
    for index, (name, at) in enumerate(timeline):
        following = timeline[index+1][1] if index+1 < len(timeline) else end
        playlist.extend([f"file '{name.name}'", f"duration {following-at:.6f}"])
    playlist.append(f"file '{timeline[-1][0].name}'")
    (temp / "frames.txt").write_text("\n".join(playlist), encoding="ascii")
    opener_duration = 2.5*len(args.opener)
    length = opener_duration+end-start
    args.out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([audio_engine.ffmpeg(), "-loglevel", "error", "-y", "-f", "concat", "-safe", "1",
                    "-i", str(temp/"frames.txt"), "-i", str(temp/"browser-audio.webm"),
                    "-map", "0:v:0", "-map", "1:a:0", "-vf", "fps=12,format=yuv420p", "-c:v", "libx264",
                    "-crf", "21", "-preset", "veryfast", "-threads", "3", "-af", f"adelay={round(opener_duration*1000)}:all=1,apad",
                    "-c:a", "aac", "-b:a", "112k", "-movflags", "+faststart", "-t", f"{length:.4f}", str(args.out)], check=True)
    return length


def verify(output, reference):
    raw = subprocess.check_output([audio_engine.ffmpeg(), "-v", "error", "-i", str(output), "-map", "0:a:0",
                                   "-ar", "8000", "-ac", "1", "-f", "s16le", "pipe:1"])
    track = np.frombuffer(raw, "<i2").astype(float)
    original = np.frombuffer(audio_engine._read_wave(reference), "<i2").astype(float)
    # The first clip starts at 0. Compare several seconds of its heard ad with
    # the finished MP4 audio, including the WebAudio/Opus/AAC codec round trip.
    needle = original[5*8000:9*8000]
    nfft = 1 << (len(track)+len(needle)-2).bit_length()
    cov = np.fft.irfft(np.fft.rfft(track, nfft)*np.fft.rfft(needle[::-1], nfft), nfft)[len(needle)-1:len(track)]
    energy = np.r_[0., np.cumsum(track*track)]
    norm = np.sqrt(np.maximum(1., energy[len(needle):]-energy[:-len(needle)])) * np.linalg.norm(needle)
    similarity = float(np.max(cov / norm))
    rms = float(np.sqrt(np.mean(track*track)))
    result = {"decoded_audio_seconds": round(len(track)/8000, 2), "peak_dbfs": round(20*math.log10(max(1,np.max(np.abs(track)))/32768), 2),
              "mean_dbfs": round(20*math.log10(max(1,rms)/32768), 2), "clip_waveform_correlation": round(similarity,5)}
    if similarity < .78 or result["peak_dbfs"] < -30 or rms < 70:
        raise ValueError(f"Recorded track did not reproduce the real player audio: {result}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765/judge")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path, help="Workspace directory for temporary frames and QA")
    parser.add_argument("--opener", type=Path, action="append", default=[], help="A screenshot from the actual booking run")
    parser.add_argument("--allow-unsettled", action="store_true")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="airorder-video-", dir=args.work) as tmp:
        temp = Path(tmp).resolve()
        frames, start, end, campaign = asyncio.run(record(args, temp))
        duration = render(args, temp, frames, start, end)
        check = verify(args.out, temp/"observed.wav")
        check.update(campaign=campaign["id"], duration_seconds=round(duration, 2), browser_frames=len(frames),
                     first_clip_sha256=campaign["slots"][0]["digest"], mp4_sha256=hashlib.sha256(args.out.read_bytes()).hexdigest(),
                     source="Isolated Chrome screen capture and simultaneous audio from its evidence players")
        (args.work/"video-verification.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
        print(json.dumps(check,indent=2))


if __name__ == "__main__":
    main()
