# AirOrder

[Open AirOrder](https://airorder.pages.dev/) · [Try a booking](https://airorder.pages.dev/book) · [Watch the narrated walkthrough](https://airorder.pages.dev/watch)

AirOrder lets a radio advertiser hear what aired before paying for it. A separate listener compares each broadcast with the approved ad. When the full ad plays in its booked window, the station earns the agreed price through Nervos Fiber.

## Three spots, one payment

Northline Coffee booked three 30-second spots on Relay FM at 1 CKB each. The first played in full, the second cut out after 12 seconds and the third was silent.

[![AirOrder with the Northline Coffee player, airing log and station earnings](media/airorder.png)](https://airorder.pages.dev/)

| Listen to the recording | What the listener heard | Payment decision | Station earned |
| --- | --- | --- | ---: |
| [Airing 1](evidence/airing-1.wav) | All 30 seconds | Both nodes confirmed payment | 1 CKB |
| [Airing 2](evidence/airing-2.wav) | Only 12 seconds | The reviewer released the hold | 0 CKB |
| [Airing 3](evidence/airing-3.wav) | Silence throughout the window | The hold cleared automatically | 0 CKB |

**The advertiser kept 2 CKB.** Routing fees and outstanding holds were zero.

To hear the difference, open [the campaign](https://airorder.pages.dev/), choose **Jump to cut** on Airing 2 and press play. Switch to **Approved ad** to hear the missing ending. The listener recorded two seconds before the ad started, so the cut falls at 0:14 in the recording and 0:12 in the original.

## Try both sides of a booking

1. [Book an ad](https://airorder.pages.dev/book) with the sample recording or a 30-second clip of your own. Choose **Review as station**.
2. Check the schedule, select **Accept booking**, then **Approve budget** as the advertiser.
3. Choose **Run audio check**. On the shortened spot, select **Review recording** and **Release hold**.
4. Open **View breakdown** to follow the budget or export a CSV. **View Fiber receipts** takes you to the recorded Northline campaign.

The browser preview simulates airtime and payments. You can try both roles without a wallet or sign-in. [Saved bookings](https://airorder.pages.dev/my-ads) and uploaded audio stay in that browser.

In [Stations](https://airorder.pages.dev/#stations), choose **Check live audio** on 181.FM Power 181. The browser compares 36 seconds of the [public broadcast](https://www.181fm.com/links) against your selected ad in memory. A stream interruption leaves the result inconclusive. This stream is for listening only. The [pilot form](https://airorder.pages.dev/pilot) sends enquiries to AirOrder.

## Verify the payment

The Northline receipts came from two Fiber nodes on a local CKB devnet. In **Payments**, choose **Check Fiber evidence** to compare the saved recordings, invoices and channel balances. You can also inspect the [approved ad](media/northline-coffee.wav), [receipts](evidence/receipts.csv), [event log](evidence/evidence.json) and [node audit](evidence/rechecked-payments.json).

- **One invoice per spot.** The [booking ledger](store.py) records the audio digest, times and agreed price. The [payment worker](payments.py) checks that the buyer and station both see the hold before the airing.
- **Silence and a dropped connection have different outcomes.** The [listener](audio_engine.py) compares audio in 125 ms frames. With continuous coverage, a silent slot releases the hold. A [gap in coverage](evidence/fault-results.json) requires review.
- **Recovery after settlement.** We stopped the worker just after the station settled the first invoice. On restart it checked the original payment hash with both nodes. Replaying the recording left the station balance unchanged.

The listener can verify what reached its stream. It cannot measure audience size. The verifier is trusted, mainnet is disabled and public testnet operation is unverified.

## Run it locally

The browser preview needs Python 3.11 and a browser. Extract the ZIP or clone this repository, then open a terminal in the folder containing `demo.py`. The recordings and narrated walkthrough are included.

```sh
python demo.py --check
python demo.py --video demo.mp4
```

Open [127.0.0.1:8790](http://127.0.0.1:8790/). Use `--port 8791` if needed. The check validates the saved files without contacting the original nodes.

For a new payment with fresh invoices and recordings, follow the [two-node setup](ops/FIBER.md). For the hosted interface, video, enquiry inbox and browser tests, see [deployment and verification](ops/PAGES.md).

Run the audio and ledger tests in a Python virtual environment.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -v
```
