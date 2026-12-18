"""Manage the AirOrder-only OffCKB 0.5.0, CKB 0.208.0, FNN 0.9.0 devnet."""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from contextlib import contextmanager
from urllib.request import Request, build_opener, ProxyHandler

OPS = Path(__file__).resolve().parent
DEFAULT_WORK = OPS.parent / ".runtime" / "devnet"
WORK = Path(os.environ.get("AIRORDER_FIBER_DIR", DEFAULT_WORK)).resolve()
CLI = WORK / "cli/node_modules/@offckb/cli/build/index.js"
NODE = shutil.which("node") or "node"
WORK.mkdir(parents=True, exist_ok=True)
LOCAL = build_opener(ProxyHandler({}))


@contextmanager
def exclusive(name):
    """OS-released lock, including after an interrupted process."""
    handle = (WORK / (name + ".lock")).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            if handle.seek(0, 2) == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        handle.close()


def run_cli(*args):
    pkg = CLI.parent.parent / "package.json"
    if not pkg.is_file() or json.loads(pkg.read_text(encoding="utf-8"))["version"] != "0.5.0":
        raise SystemExit("Install @offckb/cli@0.5.0 with devnet.py install first.")
    env = os.environ.copy()
    for name, folder in {"LOCALAPPDATA":"local", "APPDATA":"roaming", "XDG_DATA_HOME":"data",
                         "XDG_CONFIG_HOME":"config", "XDG_CACHE_HOME":"cache",
                         "XDG_STATE_HOME":"state"}.items():
        env[name] = str(WORK / folder)
    # Inherited by the daemon's Node.js child when --daemon is selected.
    env["NODE_OPTIONS"] = f'--require "{(OPS / "loopback.cjs").as_posix()}"'
    return subprocess.run([NODE, str(CLI), *args], env=env, cwd=WORK).returncode


def install():
    if CLI.is_file() and json.loads((CLI.parent.parent / "package.json").read_text(encoding="utf-8"))["version"] == "0.5.0":
        print("OffCKB 0.5.0 is already installed.")
        return 0
    bundled = WORK / "package/bin/npm-cli.js"
    if bundled.exists():
        npm = [NODE, str(bundled)]
    else:
        npm = [shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm"]
    (WORK / "cli").mkdir(parents=True, exist_ok=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(OPS / "cli" / name, WORK / "cli" / name)
    return subprocess.run([*npm, "ci", "--prefix", str(WORK / "cli"), "--cache",
                           str(WORK / "npm-cache"), "--ignore-scripts", "--no-audit",
                           "--no-fund"], cwd=WORK).returncode


def rpc(port, method, params=None):
    body = json.dumps({"jsonrpc":"2.0","id":1,"method":method,
                       "params":[] if params is None else params}).encode()
    req = Request(f"http://127.0.0.1:{port}", body, {"Content-Type":"application/json"})
    with LOCAL.open(req, timeout=5) as response:
        reply = json.load(response)
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']}")
    return reply["result"]


def wait_for(call, seconds, description):
    deadline = time.monotonic() + seconds
    last = "still pending"
    while time.monotonic() < deadline:
        try:
            value = call()
            if value:
                return value
        except Exception as exc:
            last = str(exc)
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {description}: {last}")


def channel():
    with exclusive("channel"):
        return ensure_channel()


def ensure_channel():
    chain = rpc(8114, "get_blockchain_info")
    if chain["chain"].lower() != "ckb_dev":
        raise RuntimeError(f"Unexpected CKB chain {chain['chain']!r}")
    genesis = rpc(8114, "get_block_hash", ["0x0"])
    buyer, station = [rpc(port, "node_info") for port in (21714, 21715)]
    if buyer["pubkey"] == station["pubkey"] or any(
            n["chain_hash"] != genesis or not n["version"].startswith("0.9.0")
            for n in (buyer, station)):
        raise RuntimeError("Distinct matching local FNN 0.9.0 nodes are required")
    def channels(port, counterparty):
        return rpc(port, "list_channels", [{"pubkey":counterparty}])["channels"]
    def ready(port, counterparty):
        return next((c for c in channels(port, counterparty)
                     if c["state"]["state_name"] == "ChannelReady" and
                     c.get("funding_udt_type_script") is None), None)
    if not channels(21714, station["pubkey"]):
        # One local two-party channel. Both sides' built-in OffCKB accounts are pre-funded.
        print("Funding a channel with 3,000 development CKB.", flush=True)
        rpc(21714, "open_channel", [{"pubkey":station["pubkey"],
                                     "funding_amount":hex(3000 * 10**8), "public":True}])
    result = {"genesis":genesis, "nodes":{}}
    for label, port, node, other in (("buyer",21714,buyer,station),("station",21715,station,buyer)):
        c = wait_for(lambda: ready(port, other["pubkey"]), 150, f"{label} channel")
        result["nodes"][label] = {k:node[k] for k in ("pubkey","version","commit_hash")}
        result["nodes"][label].update({k:c[k] for k in
                                       ("channel_id","local_balance","remote_balance","state")})
    if int(result["nodes"]["buyer"]["local_balance"], 16) <= 0:
        raise RuntimeError("Buyer has no outbound capacity")
    print(json.dumps(result, indent=2))
    return 0


def listening(port):
    with socket.socket() as client:
        client.settimeout(.25)
        return client.connect_ex(("127.0.0.1", port)) == 0


def start():
    if sys.platform not in ("win32", "linux"):
        raise RuntimeError("This isolated launcher supports Windows and Linux.")
    data = WORK / ("local/offckb-nodejs/Data" if os.name == "nt" else "data/offckb-nodejs")
    # OffCKB's node startup refuses to adopt a running devnet. Only reuse the
    # exact devnet this launcher created when the local manager is already live.
    if any(listening(p) for p in (8114, 21714, 21715)):
        if not (data / "devnet/fiber/runtime.json").is_file():
            raise RuntimeError("A required port is in use by an unrecognized devnet")
        daemon = json.loads((data / "devnet/data/logs/daemon.pid").read_text(encoding="utf-8"))
        runtime = json.loads((data / "devnet/fiber/runtime.json").read_text(encoding="utf-8"))
        if (Path(daemon["scriptPath"]).resolve() != CLI or runtime["managerPid"] != daemon["pid"]
                or not all(listening(p) for p in (8114,21714,21715))):
            raise RuntimeError("The saved AirOrder manager does not have both RPCs available")
        return run_cli("fiber", "status")
    # Set network isolation in our own CKB configuration before first boot.
    # OffCKB will copy its remaining genesis files without replacing this file.
    config = data / "devnet/ckb.toml"
    template = CLI.parent.parent / "ckb/devnet/ckb.toml"
    source = (config if config.exists() else template).read_text(encoding="utf-8")
    source = source.replace('"/ip4/0.0.0.0/tcp/8115"', '"/ip4/127.0.0.1/tcp/8115"')
    source = source.replace("max_outbound_peers = 8", "max_outbound_peers = 0")
    settings = tomllib.loads(source)
    if (settings["network"]["listen_addresses"] != ["/ip4/127.0.0.1/tcp/8115"]
            or settings["network"]["bootnodes"] or settings["network"]["max_outbound_peers"]
            or settings["rpc"]["listen_address"] != "127.0.0.1:8114"):
        raise RuntimeError("Workspace CKB config must use the isolated loopback network")
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(source, encoding="utf-8")
    return run_cli("node", "0.208.0", "--fiber", "--fnn-version", "0.9.0", "--daemon")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install","start","channel","status","stop"])
    action = parser.parse_args().action
    commands = {"install":install, "start":start, "channel":channel,
                "status":lambda:run_cli("fiber","status"), "stop":lambda:run_cli("node","stop")}
    sys.exit(commands[action]())
