"""Check the Northline recording and serve the practice app without starting Fiber."""
import argparse
import csv
import os
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED

from public_assets import copy_interface, public_page, PUBLIC_ORIGIN, WEB

ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / "evidence"
AD = ROOT / "media/northline-coffee.wav"
CKB = 100_000_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(folder=EVIDENCE, ad=AD):
    """Validate the saved run against its audio, CSV and separate node audit."""
    data = json.loads((folder / "evidence.json").read_text(encoding="utf-8"))
    audit = json.loads((folder / "rechecked-payments.json").read_text(encoding="utf-8"))
    with (folder / "receipts.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    order, = data["campaigns"]
    require(order["id"] == audit["campaign"] and order["network"] == audit["network"] == "devnet",
            "The node audit belongs to a different campaign or network.")
    require(data["nodes"]["buyer"]["pubkey"] != data["nodes"]["station"]["pubkey"],
            "Expected two different Fiber nodes.")
    require(checksum(ad) == order["creative"]["digest"], "The reference ad has changed.")
    require(order["price"] == CKB and order["cap"] == 3 * CKB, "Unexpected prices.")
    seen = set()
    earned = 0
    expected = [("heard", 30), ("shortened", 12), ("missed", 0)]
    records = zip(order["slots"], audit["slots"], rows, expected, strict=True)
    for n, (slot, result, row, outcome) in enumerate(records, 1):
        receipt = slot["receipt"]
        clip = f"airing-{n}.wav"
        key = slot["paymentHash"]
        require(slot["number"] == result["slot"] == int(row["Slot"]) == n, f"Slot {n} is out of order.")
        require((slot["outcome"], slot["matchedSeconds"]) == outcome and slot["clip"] == clip,
                f"Unexpected recording result for slot {n}.")
        require(checksum(folder / clip) == slot["digest"] == row["Evidence SHA-256"], f"{clip} has changed.")
        require(key and key not in seen and key == receipt["paymentHash"] == result["paymentHash"]
                == row["Payment hash"], f"Missing, duplicate or inconsistent payment hash for slot {n}.")
        seen.add(key)
        paid = n == 1
        pair = ("Paid", "Success") if paid else ("Cancelled", "Failed")
        require((result["station"], result["buyer"]) == pair ==
                (receipt["stationStatus"], receipt["buyerStatus"]), f"Conflicting node results for slot {n}.")
        require(all(receipt[role] == data["nodes"][role] for role in ("buyer", "station")),
                f"Wrong node identity for slot {n}.")
        require(slot["payment"] == row["Payment"] == ("paid" if paid else "released")
                and slot["amount"] == receipt["amountShannons"] == int(row["Price shannons"]) == CKB
                and slot["fee"] == receipt["feeShannons"] == int(row["Fee shannons"]) == 0
                and int(row["Station earnings shannons"]) == (CKB if paid else 0), f"Slot {n} does not balance.")
        if paid:
            earned += slot["amount"]

    rec = data["reconciliation"]
    require(rec["repeatedEvidenceSHA256"] == order["slots"][0]["digest"], "The replay digest differs.")
    require(order["totals"] == dict(earned=earned, fees=0, held=0, reserved=0, available=2 * CKB)
            and earned == audit["settledShannons"] == rec["stationDeltaShannons"] == CKB
            and audit["availableShannons"] == 2 * CKB and audit["routingFeeShannons"] == rec["outstandingHolds"] == 0,
            "Budget differs from the node audit.")
    for side, delta in (("buyer", -earned), ("station", earned)):
        before, after = rec["before"][side], rec["after"][side]
        require(before["channel_id"] == after["channel_id"] == rec["before"]["buyer"]["channel_id"]
                and int(after["local_balance"], 16) - int(before["local_balance"], 16) == delta
                and after["pending_tlcs"] == 0 and int(after["offered_tlc_balance"], 16) == 0
                and int(after["received_tlc_balance"], 16) == 0, f"Unreconciled {side} channel.")


def build(directory, video=None, origin=PUBLIC_ORIGIN, *, cloudflare=False, pilot_link=False):
    copy_interface(directory, origin)
    if cloudflare or pilot_link:
        page = directory / "index.html"
        mode = b"inbox" if cloudflare else b"link"
        page.write_bytes(page.read_bytes().replace(b'<body ', b'<body data-pilot="' + mode + b'" ', 1))
    if cloudflare:
        shutil.copyfile(ROOT / 'ops/pages-worker.mjs', directory / '_worker.js')
    shutil.copyfile(AD, directory / "creative.wav")
    for name in ("evidence.json", "receipts.csv", "airing-1.wav", "airing-2.wav", "airing-3.wav"):
        shutil.copyfile(EVIDENCE / name, directory / name)
    if video:
        shutil.copyfile(video, directory / "demo.mp4")
        watch = public_page((WEB / "watch.html").read_bytes(), origin)
        page = directory / "index.html"
        attrs = b'data-mode="replay" data-video="watch.html"'
        if checksum(video) == '952e8651774423dcaa045f2800939babeae59dadee154c84d1ce282966e2c9e8':
            attrs += b' data-duration="1:47"'
        else:
            # Chapter positions belong to the released walkthrough only.
            watch = watch.split(b'<nav class="chapters"', 1)[0] + watch.split(b'</nav>', 1)[1]
        (directory / "watch.html").write_bytes(watch)
        page.write_bytes(page.read_bytes().replace(b'data-mode="replay"', attrs))


class Preview(SimpleHTTPRequestHandler):
    def do_GET(self):
        route = urlsplit(self.path).path
        if route in ("/book", "/my-ads", "/pilot"):
            self.path = "/index.html"
        elif route == "/watch":
            self.path = "/watch.html"
        super().do_GET()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check the saved campaign and exit")
    mode.add_argument("--build", action="store_true", help="Create .runtime/judge.zip and exit")
    parser.add_argument("--cloudflare", action="store_true", help="Include Pages worker and D1 pilot form in the deployment ZIP")
    parser.add_argument("--pilot-link", action="store_true", help="Link to the public enquiry form from the local preview")
    parser.add_argument("--origin", default=os.getenv("AIRORDER_PUBLIC_ORIGIN", PUBLIC_ORIGIN),
                        help="Public origin for canonical URLs and share previews")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--video", type=Path, help="Include the narrated MP4 and chapter player")
    args = parser.parse_args()
    check()
    print("Northline Coffee | 4 audio hashes match | 3 invoices | 1 CKB paid | 2 CKB available | 0 held")
    if args.check:
        return
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        if args.cloudflare and not args.build:
            parser.error("--cloudflare is for the Pages upload package only. Use --pilot-link for local previews.")
        build(folder, args.video, args.origin, cloudflare=args.cloudflare, pilot_link=args.pilot_link)
        if args.build:
            archive = ROOT / ".runtime" / ("airorder-pages.zip" if args.cloudflare else "judge.zip")
            archive.parent.mkdir(exist_ok=True)
            with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
                for path in sorted(folder.rglob("*")):
                    if path.is_file():
                        bundle.write(path, path.relative_to(folder).as_posix())
            print(archive)
            return
        with ThreadingHTTPServer(("127.0.0.1", args.port), partial(Preview, directory=tmp)) as server:
            print(f"Open http://127.0.0.1:{server.server_port}/  (Ctrl+C to stop)", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
