# AirOrder on Cloudflare Pages

Run the commands from the repository root. The website serves the booking preview and the recorded Northline campaign. Only the pilot form needs a server-side database.

## Build a portable copy

`python demo.py --build` creates the static site in `.runtime/judge.zip`. To include the bundled video and chapter player, run `python demo.py --build --video demo.mp4`. You can also preview it with `python demo.py --video demo.mp4`.

The narrated walkthrough includes the approved ad, the listener's recording and captions. The chapter markers are tied to the published video. A different MP4 plays without those markers.

For a different public host, add `--origin https://radio.example` to the build or set `AIRORDER_PUBLIC_ORIGIN`. This sets the public page and share image URLs. Assets stay relative. Map `/book` and `/my-ads` to `index.html`, and `/watch` to `watch.html` when the MP4 is included. Keep the host on HTTPS for browser storage, audio checks and clipboard access.

## Test the packaged interface

On Windows with Chrome installed, run `.\Check.ps1 package` once to install the browser dependencies. Rebuild with the published MP4, then run these checks.

```powershell
python demo.py --build --video demo.mp4
.\Check.ps1 package -JudgeZip .runtime/judge.zip
$env:PYTHONPATH = ".runtime/browser-deps"
python ops/verify_preview.py .runtime/judge.zip --screenshots .runtime/preview
```

## Deploy the pilot form on Cloudflare Pages

The portable ZIP works without a database. For the enquiry inbox, run [pilots.sql](pilots.sql) in a private D1 database, then bind it to the Pages production environment as `PILOTS`. Build the Pages archive and test it before uploading.

```powershell
python demo.py --build --cloudflare --video demo.mp4
node ops/test-pilots.mjs
$env:PYTHONPATH = ".runtime/browser-deps"
python ops/verify_preview.py .runtime/airorder-pages.zip
```

The worker tests use Node 24's built-in SQLite. The browser tests simulate the inbox, including a failed POST and a retry. Upload `.runtime/airorder-pages.zip` to the Pages project. Submit a test at `/pilot` and match its reference in the private D1 `enquiries` table. Check that table for new requests. There are no email alerts or public inbox endpoints.

The worker accepts up to eight new submissions per day per hashed network address. A retry with the same ID and details returns the existing reference. If storage fails, the form keeps the fields filled in and offers a retry. For a local preview that links to the published form, use `python demo.py --pilot-link`.

The [Pages worker](pages-worker.mjs) maps `/book`, `/pilot` and `/my-ads` to the app. It serves the remaining site through the built-in static asset binding. A portable ZIP has no worker and does not collect enquiries.

After publishing, open the site and `/watch` in a signed-out browser. Play a recording, compare the shortened ad with the original and open **Payments → Check Fiber evidence**. Use **Try a booking** to exercise both roles. The preview's exported CSV labels these rows as simulations.
