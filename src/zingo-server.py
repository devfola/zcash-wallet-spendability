"""Start the loopback node and lightwalletd for the Zingo PC desktop trial."""
import argparse
import http.client
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pilot


def start_label_adapter(node, stack, folder):
    # This Zebra's BIP70 label is "test" for regtest too. lightwalletd forwards that
    # label to its gRPC clients. Translate this one display field only after checking genesis.
    pilot.require(node.call("getblockhash", [0]) == pilot.GENESIS, "Unknown genesis")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            request = json.loads(body)
            peer = http.client.HTTPConnection("127.0.0.1", node.port, timeout=60)
            try:
                peer.request("POST", "/", body, {"Content-Type":"application/json"})
                response = peer.getresponse()
                received = response.read()
                data = received
                if isinstance(request, dict) and request.get("method") == "getblockchaininfo":
                    envelope = json.loads(received)
                    info = envelope.get("result")
                    if info and info["chain"] == "test":
                        info["chain"] = "regtest"
                        data = json.dumps(envelope).encode()
                self.send_response(response.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            finally:
                peer.close()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stack.callback(server.server_close)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stack.callback(server.shutdown)
    pilot.write_json(folder / "chain-label.json", {"wallet_server_label":"regtest",
                     "node_blockchaininfo":node.call("getblockchaininfo"), "genesis":pilot.GENESIS,
                     "scope":"Only the BIP70 chain label in getblockchaininfo is translated. Transaction and block RPCs pass through unchanged."})
    return server.server_port


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("--grpc-port", type=int, default=9067)
    parser.add_argument("--runtime-directory", type=Path, default=pilot.BIN)
    args = parser.parse_args()
    pilot.set_runtime(args.runtime_directory, pilot.GUI_RUNTIME, parser)
    ctl = args.control.resolve()
    ctl.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="zingo-trial-",dir=ctl.parent) as scratch, ExitStack() as stack:
        work = Path(scratch)
        stack.callback(pilot.sanitize, ctl, work)
        env = dict(os.environ, TEMP=str(work), TMP=str(work), SENTRY_DSN="", RAYON_NUM_THREADS="2", TOKIO_WORKER_THREADS="2")
        rp, pp, hp = pilot.ports(3)
        key = secrets.token_hex(32)
        miner = pilot.javascript("funding", {"operation":"address","key":key})
        config = work / "node.toml"
        config.write_text(pilot.zebra_config(work,miner["address"],rp,pp),encoding="utf-8")
        proc = stack.enter_context(pilot.daemon([pilot.BIN/"zebrad.exe","-c",config,"start"],work,env,ctl/"zebra.log"))
        node = pilot.Rpc(rp,"Zebra",ctl/"node-rpc.jsonl")
        pilot.probe(node,"getblockhash",lambda h:h==pilot.GENESIS,args=[0],process=proc)
        pilot.mine(node,112)
        pilot.require(node.call("getblockchaininfo")["consensus"]["nextblock"]==pilot.BRANCH,"NU7 required")
        backend = start_label_adapter(node,stack,ctl)
        (work/"zcash.conf").write_text(f"regtest=1\nrpcbind=127.0.0.1\nrpcport={backend}\nrpcuser=regtest\nrpcpassword={secrets.token_hex(20)}\n")
        database = work/"lwd"
        database.mkdir()
        lwd = stack.enter_context(pilot.daemon([pilot.BIN/"lightwalletd.exe","--no-tls-very-insecure",
              "--grpc-bind-addr",f"127.0.0.1:{args.grpc_port}","--http-bind-addr",f"127.0.0.1:{hp}",
              "--zcash-conf-path",work/"zcash.conf","--data-dir",database,"--log-file",ctl/"lightwalletd.log"],
              work,env,ctl/"lightwalletd-console.log"))
        url = f"http://127.0.0.1:{args.grpc_port}"
        recipient = pilot.address_forms(pilot.javascript("funding",{"operation":"address","key":secrets.token_hex(32)})["address"])
        pilot.write_json(ctl/"session.json",{"grpc":url,"genesis":pilot.GENESIS,"intended_recipient":recipient["regtest"],
                         "intended_zat":pilot.PAYMENT,"zebra_version":"7.0.0-rc.0","lightwalletd_tag":"v0.6.3"})
        print(f"Zingo PC trial server at {url}",flush=True)
        funded = {}
        while not (ctl/"stop").exists():
            pilot.require(lwd.poll() is None,"lightwalletd exited. See its log.")
            for v in (5,6):
                addr_file = ctl / f"fund-v{v}.txt"
                if v not in funded and addr_file.exists():
                    recv = pilot.address_forms(addr_file.read_text(encoding="utf-8-sig").strip())
                    parent = pilot.funding(node,ctl,v,key,miner,[recv])
                    funded[v] = parent
                    pilot.mine(node,36)
                    print(f"Mined GUI deposit v{v} {parent['txid']}:1",flush=True)
            if node.call("getrawmempool"):
                height = pilot.mine(node, 1)
                blockhash = node.call("getblockhash", [height])
                block = node.call("getblock", [blockhash, 1])
                for txid in block["tx"][1:]:
                    tx = pilot.confirmed_transaction(node, txid, block)
                    pilot.write_json(ctl/(txid+".json"),tx)
            time.sleep(2)


if __name__ == "__main__":
    main()
