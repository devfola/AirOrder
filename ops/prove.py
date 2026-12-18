"""One small, restartable, devnet-only channel diagnostic, outside campaign accounting."""
import hashlib
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from devnet import WORK, exclusive, rpc, wait_for


def stamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def write(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def snapshot(nodes, fiber=None):
    result = {}
    for name, port, other in (("buyer",21714,"station"),("station",21715,"buyer")):
        query = {"pubkey":nodes[other]["pubkey"]}
        response = (getattr(fiber, name)("list_channels", query) if fiber is not None
                    else rpc(port, "list_channels", [query]))
        entries = response["channels"]
        entry = next(c for c in entries if c["state"]["state_name"] == "ChannelReady")
        result[name] = {k:entry[k] for k in ("channel_id","local_balance","remote_balance",
                                            "offered_tlc_balance","received_tlc_balance")}
        # FNN 0.9 retains removal-acknowledged TLC rows until the next update.
        # Preserve their states and count only contracts with a live commitment.
        result[name]["tlc_states"] = [t["status"] for t in entry["pending_tlcs"]]
        result[name]["pending_tlcs"] = sum(
            "RemoveAckConfirmed" not in t["status"].values() for t in entry["pending_tlcs"])
    return result


def probe(output):
    info = rpc(8114, "get_blockchain_info")
    genesis = rpc(8114, "get_block_hash", ["0x0"])
    nodes = {name:{k:n[k] for k in ("pubkey","version","chain_hash","commit_hash")}
             for name, n in ((name, rpc(port, "node_info"))
                             for name, port in (("buyer",21714),("station",21715)))}
    if info["chain"] != "ckb_dev" or nodes["buyer"]["pubkey"] == nodes["station"]["pubkey"] or any(
            n["chain_hash"] != genesis or n["version"] != "0.9.0" for n in nodes.values()):
        raise RuntimeError("Refusing a probe outside this two-node v0.9.0 local devnet")
    path = WORK / "private-probe.json"
    if path.exists():
        journal = json.loads(path.read_text(encoding="utf-8"))
        if journal["nodes"] != nodes:
            raise RuntimeError("Previous proof belongs to another node pair")
    else:
        journal = {"start_utc":stamp(), "nodes":nodes, "before":snapshot(nodes),
                   "secrets":{k:secrets.token_hex(32) for k in ("settle","cancel")}, "runs":{}}
        write(path, journal)
    for action in ("settle", "cancel"):
        preimage = bytes.fromhex(journal["secrets"][action])
        h = "0x" + hashlib.sha256(preimage).hexdigest()
        key = {"payment_hash":h}
        record = journal["runs"].setdefault(action, {"hash":h,"amount_shannons":10000})
        def get_invoice():
            return rpc(21715, "get_invoice", [key])
        def get_payment():
            return rpc(21714, "get_payment", [key])
        try:
            invoice = get_invoice()
        except RuntimeError as e:
            if "invoice not found" not in str(e).lower():
                raise
            invoice = rpc(21715,"new_invoice",[{**key, "amount":hex(record["amount_shannons"]),
                         "currency":"Fibd", "hash_algorithm":"sha256", "expiry":"0xe10",
                         "description":"AirOrder two-node rail diagnostic"}])
        parsed = rpc(21714,"parse_invoice",[{"invoice":invoice["invoice_address"]}])["invoice"]
        attrs = {k:v for a in parsed["data"]["attrs"] for k,v in a.items()}
        if not (parsed["currency"] == "Fibd" and int(parsed["amount"],16) == record["amount_shannons"]
                and parsed["data"]["payment_hash"] == h and attrs.get("payee_public_key") == nodes["station"]["pubkey"]
                and attrs.get("hash_algorithm") == "sha256" and "udt_script" not in attrs
                and int(attrs["expiry_time"], 16) == 3600 and parsed["signature"]):
            raise RuntimeError("Probe invoice terms do not match the intended payment")
        if get_invoice()["status"] == "Open":
            try:
                get_payment()
            except RuntimeError as e:
                if "not found" not in str(e).lower(): raise
                rpc(21714, "send_payment", [{"invoice":invoice["invoice_address"],"max_fee_amount":"0x0"}])
        if "hold_observed_utc" not in record:
            wait_for(lambda:get_invoice()["status"] == "Received", 35, "station hold")
            record.update(hold_observed_utc=stamp(), held=snapshot(nodes),
                          hold_payer_status=get_payment()["status"], hold_station_status="Received")
            write(path, journal)
        if get_invoice()["status"] == "Received":
            if action == "settle":
                rpc(21715, "settle_invoice", [{**key, "payment_preimage":"0x" + preimage.hex()}])
            else:
                rpc(21715, "cancel_invoice", [key])
        states = ("Paid","Success") if action == "settle" else ("Cancelled","Failed")
        wait_for(lambda: (get_invoice()["status"], get_payment()["status"]) == states, 50, str(states))
        payment = get_payment()
        record.update(payer_status=payment["status"], station_status=get_invoice()["status"],
                      fee_shannons=int(payment["fee"], 16))
        if "reconciled_utc" not in record or any(c["pending_tlcs"] for c in record["after"].values()):
            def drained():
                state = snapshot(nodes)
                return state if all(not c["pending_tlcs"] and int(c["offered_tlc_balance"],16) == 0 and
                                    int(c["received_tlc_balance"],16) == 0 for c in state.values()) else None
            record.update(after=wait_for(drained, 40, "both channel commitments"), reconciled_utc=stamp())
        write(path, journal)
    evidence = {k:v for k,v in journal.items() if k != "secrets"}
    before = evidence["before"]
    after = evidence["runs"]["cancel"]["after"]
    delta = int(after["station"]["local_balance"],16) - int(before["station"]["local_balance"],16)
    if delta != 10000 or any(c["pending_tlcs"] for c in after.values()):
        raise RuntimeError("Post-probe balances did not reconcile")
    evidence.update(network="local_offckb_devnet", chain=info["chain"], genesis=genesis,
                    station_delta_shannons=delta, purpose="Isolated rail diagnostic before the campaign")
    write(output, evidence)
    print(f"Verified Received to Paid/Success and Received to Cancelled/Failed. Station delta {delta} shannons.")


if __name__ == "__main__":
    with exclusive("diagnostic"):
        probe(Path(sys.argv[1]) if len(sys.argv) > 1 else WORK / "rail-proof.json")
