"""Read chain identity or diagnostic channel state without exporting payment secrets."""
import json
import sys
from urllib.request import Request, urlopen
from devnet import rpc


def testnet():
    results = []
    for url in ("https://testnet.ckb.dev","https://testnet.ckbapp.dev"):
        data = json.dumps({"id":1,"jsonrpc":"2.0","method":"get_blockchain_info","params":[]}).encode()
        try:
            with urlopen(Request(url, data, {"Content-Type":"application/json"}), timeout=12) as response:
                info = json.load(response)["result"]
            results.append({"url":url,"chain":info["chain"]})
        except Exception as e:
            results.append({"url":url,"error":str(e)})
    return results


if __name__ == "__main__":
    if sys.argv[1:] == ["testnet"]:
        print(json.dumps(testnet(),indent=2))
    else:
        for port in (21714,21715):
            for c in rpc(port, "list_channels",[{}])["channels"]:
                print(json.dumps({"port":port, **{k:c[k] for k in (
                    "channel_id","local_balance","remote_balance","received_tlc_balance","offered_tlc_balance")},
                    "tlcs":[{k:t.get(k) for k in ("payment_hash","status")} for t in c["pending_tlcs"]]}))
