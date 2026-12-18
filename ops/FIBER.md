# Run AirOrder on two local Fiber nodes

Use this setup to book new airtime and settle a development payment. To inspect the saved campaign without installing the chain, run `python demo.py` from the [project root](../README.md).

## Start the services on Windows

Use Python 3.11, Node.js 22 or newer and npm. The automated browser checks also need Chrome. Run the commands below in PowerShell from the repository root.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start.ps1
```

On first start, the launcher installs the [Python dependencies](../requirements.txt) and [OffCKB 0.5.0](cli/package-lock.json). It needs network access to PyPI, npm and the CKB and Fiber releases. OffCKB starts CKB 0.208.0 and two FNN 0.9.0 processes. The launcher checks the chain, verifies the two node identities and opens a channel funded with 3,000 development CKB on the first run.

Leave this window open. The app runs at [127.0.0.1:8765](http://127.0.0.1:8765/) and Relay FM streams at `http://127.0.0.1:8787/live.wav`. The CKB RPC uses port 8114. The buyer and station RPCs use ports 21714 and 21715. If an unrelated devnet owns those ports, the launcher stops.

The default state directory is `.runtime/`. Keep it private. It contains the ledger, recordings, node data, access links and payment secrets. The launcher reads process environment variables. [See the configuration example](../.env.example). It does not load a dotenv file.

## Reproduce the three-slot run

In a second PowerShell window, run the following command while the services are running.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Check.ps1 demo
```

Chrome books the ad, the station accepts it and the advertiser authorizes 3 CKB. The station schedules the full ad, a shortened version and silence. Each recording window lasts 36 seconds. Allow about three minutes and avoid simultaneous bookings during the balance check.

The test stops the worker after settlement and checks that its replacement reconciles the original invoice. It repeats the first observation, cancels the shortened airing in the reviewer view and checks the silent slot. A passing run prints `ACCEPTANCE PASSED`, spends 1 development CKB and exports the new campaign to `.runtime/checks/demo-*/judge.zip`.

Each run produces new payment hashes. To query both nodes for **your own run**, pass its exported manifest to the live audit while those same nodes are running.

```powershell
$latest = Get-ChildItem .runtime/checks -Directory -Filter 'demo-*' | Sort-Object Name -Descending | Select-Object -First 1
python ops/verify_receipts.py (Join-Path $latest.FullName 'judge/evidence.json')
```

The saved [Northline node audit](../evidence/rechecked-payments.json) comes from the original node pair. A fresh pair has no record of those invoices.

## Book manually

1. Open [Book an ad](http://127.0.0.1:8765/book). Select Relay FM and book three future times in UTC. Leave a few minutes for both approvals. Keep this browser open for the advertiser.
2. Open the station and reviewer views with the commands below. These links grant access to the local operator roles. Keep them private.
3. Accept the order in the station view. In the advertiser’s browser, choose **Authorize budget**. Confirm the holds from the station view before airtime.
4. Choose **Schedule airings** and select **Run the three-slot playback test**. Leaving the box unchecked schedules the full ad for every slot.
5. In the reviewer view, open the shortened recording and listen. Choose **Cancel payment**, enter a reason and save. The advertiser can replay all three recordings and export the receipts.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Open-Desk.ps1 station
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Open-Desk.ps1 reviewer
```

## Other checks

Use `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Check.ps1` followed by one of these actions.

| Action | What it checks | Requirements |
| --- | --- | --- |
| `tests` | Matching, validation, reservations, retries and ledger totals | Python |
| `package` | Builds the static demo and checks six viewport widths, playback, booking, review, receipts and CSV export | Python and Chrome |
| `visitor` | Books from the public entry point, restarts the worker and queries both nodes. A pass spends 1 development CKB and preserves the featured campaign | Running stack and Chrome |
| `faults` | Forces a failed hold and disconnects a listener during airtime. The expected station credit is zero | Running stack and free port 8769 |

The Chrome checks install Playwright on first use. Set `CHROME_PATH` to the browser executable if it is outside the default Windows location.

## Stop or restart

Press Ctrl+C in the launcher window to stop the application processes, then stop OffCKB from the project root.

```powershell
python ops/devnet.py stop
```

Run the start command again to reuse the channel. Use `Start.ps1 -Restart` to replace a running application supervisor. Back up the application and node data together.

## Scope

The recorded run used a loopback devnet. One operator controls the station and the verifier. Public testnet has not been validated. The application accepts development networks only. [OffCKB source](https://github.com/ckb-devrel/offckb) · [Fiber v0.9.0](https://github.com/nervosnetwork/fiber/tree/v0.9.0) · [Local hold and cancellation test](rail-proof.json)
