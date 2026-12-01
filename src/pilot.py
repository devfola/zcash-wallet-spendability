"""Exercise six transparent-payment cases on a fresh Zebra regtest."""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from decimal import Decimal


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
GENESIS = "029f11d80ef9765602235e1bc9727e3eb6ba20839319f761fee920d63401e327"
BRANCH = "77190ad9"
DEPOSIT, PAYMENT = 1_010_000, 1_000_000
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
REVISIONS = {
    "old": "c89acc64748f6c5479bce2b8e394a6da3cf35eb3",
    "fixed": "4188cf33cfb4c6fec6fc9a1128380d0a6aadec02",
    "zecd": "3a8a2ef813206c159e289116ed25ae2c641a698d",
}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha256_file(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def check_runtime(directory, names):
    manifest = json.loads((ROOT / "build" / "runtime-sha256.json").read_bytes())
    missing = [name for name in names if not (directory / name).is_file()]
    if missing:
        raise ValueError("Missing runtime files: " + ", ".join(missing) + ". See WINDOWS.md.")
    for name in names:
        if sha256_file(directory / name) != manifest["bin/" + name]:
            raise ValueError(f"Runtime checksum mismatch for {name}. See WINDOWS.md.")


def set_runtime(directory, names, parser):
    global BIN
    directory = directory.resolve()
    try:
        check_runtime(directory, names)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    BIN = directory


DIRECT_RUNTIME = ("node.exe", "zebrad.exe", "zecd.exe", "funding.cjs", "old.cjs", "fixed.cjs")
GUI_RUNTIME = ("node.exe", "zebrad.exe", "lightwalletd.exe", "funding.cjs")


def clean_text(text, private_root):
    paths = [(private_root, "<temporary-run>"), (BIN, "<runtime>"), (ROOT, "<pilot>"), (Path.home(), "<user>")]
    for path, label in sorted(paths, key=lambda item: len(str(item[0])), reverse=True):
        # A Windows separator may be doubled several times inside nested JSON.
        components = re.split(r"[\\/]+", path.as_posix())
        prefix = r"[\\/]+".join(re.escape(part) for part in components)
        text = re.sub(prefix + r"(?=$|[\\/\s\"',)])", lambda _: label, text, flags=re.IGNORECASE)
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)


def sanitize(directory, private_root):
    for path in directory.rglob("*"):
        if path.is_file() and path.suffix in (".json", ".jsonl", ".toml", ".txt", ".log"):
            original = path.read_bytes()
            clean = clean_text(original.decode("utf-8-sig"), private_root).encode("utf-8")
            if clean != original:
                path.write_bytes(clean)


def base58check(payload):
    data = payload + hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    n = int.from_bytes(data, "big")
    chars = []
    while n:
        n, remainder = divmod(n, 58)
        chars.append(ALPHABET[remainder])
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + "".join(reversed(chars))


def address_forms(text):
    n = 0
    for c in text:
        n = 58 * n + ALPHABET.index(c)
    decoded = n.to_bytes((n.bit_length() + 7) // 8, "big")
    require(len(decoded) == 26 and base58check(decoded[:-4]) == text, "Invalid address checksum")
    require(decoded[:2].hex() in ("1cb8", "1d25"), "Expected a transparent P2PKH address")
    keyhash = decoded[2:-4]
    return {"regtest": base58check(bytes.fromhex("1d25") + keyhash),
            "native": base58check(bytes.fromhex("1cb8") + keyhash),
            "script": "76a914" + keyhash.hex() + "88ac"}


class RpcError(Exception):
    def __init__(self, method, error):
        self.method, self.error = method, error
        super().__init__(f"{method}: {error}")


class Rpc:
    def __init__(self, port, name, evidence, credentials=None):
        self.port, self.name, self.evidence = port, name, evidence
        self.headers = {"Content-Type": "application/json", "Connection": "close"}
        if credentials:
            token = base64.b64encode(credentials.encode()).decode()
            self.headers["Authorization"] = "Basic " + token
        self.counter = 0

    def call(self, method, args=None):
        self.counter += 1
        query = {"jsonrpc": "2.0", "id": self.counter, "method": method, "params": args or []}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=100)
        record = {"utc": utc(), "service": self.name, "request": query}
        try:
            conn.request("POST", "/", json.dumps(query), self.headers)
            response = conn.getresponse()
            raw = response.read().decode("utf-8")
            record.update(http_status=response.status, response_text=raw)
            envelope = json.loads(raw)
            if envelope.get("error") is not None:
                raise RpcError(method, envelope["error"])
            require(response.status == 200 and envelope.get("id") == self.counter, f"{method} returned an unexpected response")
            return envelope["result"]
        except (OSError, http.client.HTTPException) as exc:
            record["transport_error"] = str(exc)
            raise
        finally:
            conn.close()
            with self.evidence.open("a", encoding="utf-8") as log:
                log.write(json.dumps(record, separators=(",", ":")) + "\n")


def ports(count):
    with ExitStack() as stack:
        result = []
        for _ in range(count):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            result.append(sock.getsockname()[1])
        return result


def probe(rpc, method, predicate, *, args=None, process=None, timeout=100):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        if process and process.poll() is not None:
            raise RuntimeError(f"{rpc.name} exited with {process.returncode} during {method}")
        try:
            last = rpc.call(method, args)
            if predicate(last):
                return last
        except (RpcError, OSError, http.client.HTTPException) as exc:
            last = str(exc)
        time.sleep(0.35)
    raise RuntimeError(f"Timed out waiting for {rpc.name} {method}, last response {last}")


@contextmanager
def daemon(command, cwd, env, log):
    with log.open("wb") as stream:
        proc = subprocess.Popen([str(x) for x in command], cwd=cwd, env=env,
                                stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=15)


class SignerError(Exception):
    def __init__(self, process):
        self.process = process
        super().__init__(process.stderr.decode("utf-8", errors="replace").strip())


def javascript(variant, request):
    proc = subprocess.run([BIN / "node.exe", BIN / (variant + ".cjs")],
                          input=json.dumps(request).encode(), capture_output=True, timeout=120)
    if proc.returncode:
        raise SignerError(proc)
    return json.loads(proc.stdout)


def zebra_config(private, miner, rpc_port, p2p_port):
    return f'''[network]
network = "Regtest"
listen_addr = "127.0.0.1:{p2p_port}"
initial_mainnet_peers = []
initial_testnet_peers = []
cache_dir = false
[network.testnet_parameters]
disable_pow = true
should_allow_unshielded_coinbase_spends = true
[network.testnet_parameters.activation_heights]
NU5 = 1
NU6 = 1
"NU6.1" = 4
"NU6.2" = 4
"NU6.3" = 8
NU7 = 12
[[network.testnet_parameters.funding_streams]]
[network.testnet_parameters.funding_streams.height_range]
start = 1
end = 1000000
[[network.testnet_parameters.funding_streams.recipients]]
receiver = "Deferred"
numerator = 12
addresses = []
[[network.testnet_parameters.lockbox_disbursements]]
address = "t27eWDgjFYJGVXmzrXeVjnb5J3uXDM9xH9v"
amount = 1
[mining]
miner_address = "{miner}"
internal_miner = false
[state]
cache_dir = {json.dumps((private / "chain").as_posix())}
delete_old_database = false
[rpc]
listen_addr = "127.0.0.1:{rpc_port}"
enable_cookie_auth = false
'''


def mine(node, count):
    # Wait for each new tip so generate() cannot build repeatedly on an old template.
    height = node.call("getblockcount")
    for next_height in range(height + 1, height + count + 1):
        accepted = node.call("generate", [1])
        require(len(accepted) == 1, "generate(1) did not return one block")
        probe(node, "getblockhash", lambda h: h == accepted[0], args=[next_height], timeout=20)
    return height + count


def confirm(node, txid):
    for _ in range(12):
        height = mine(node, 1)
        blockhash = node.call("getblockhash", [height])
        block = node.call("getblock", [blockhash, 1])
        if txid in block["tx"]:
            return confirmed_transaction(node, txid, block)
        time.sleep(0.2)
    raise RuntimeError(f"Node did not mine pending transaction {txid}")


def confirmed_transaction(node, txid, block):
    blockhash = block["hash"]
    decoded = node.call("getrawtransaction", [txid, 1, blockhash])
    raw = node.call("getrawtransaction", [txid, 0, blockhash])
    require(decoded["txid"] == txid and decoded["confirmations"] >= 1 and decoded["blockhash"] == blockhash,
            "Decoded transaction does not match the confirmed block")
    return {"txid": txid, "height": block["height"], "blockhash": blockhash,
            "hex": raw, "decoded": decoded, "block": block}


def zats(output):
    if "valueZat" in output:
        return int(output["valueZat"])
    return int(Decimal(str(output["value"])) * 100_000_000)


def check_payment_amounts(tx, intent):
    outputs = tx["vout"]
    require(len(outputs) == 1, "Expected a single transparent recipient output")
    require(not any(tx.get(key) for key in ("vjoinsplit", "vShieldedSpend", "vShieldedOutput")),
            "Unexpected shielded component in a transparent payment")
    for pool in ("orchard", "ironwood"):
        require(not (tx.get(pool) or {}).get("actions"), f"Unexpected {pool} action in a transparent payment")
    amount = zats(outputs[0])
    require(amount == intent["intended_zat"], "Wrong recipient amount")
    require(intent["deposit_zat"] - amount == intent["target_fee_zat"], "Wrong transaction fee")


def txout_matches(output, forms, amount):
    script = output["scriptPubKey"]
    addresses = script.get("addresses") or [script.get("address")]
    return (script["hex"].lower() == forms["script"] and zats(output) == amount
            and forms["regtest"] in addresses)


def coin(node, height, miner):
    blockhash = node.call("getblockhash", [height])
    txid = node.call("getblock", [blockhash, 1])["tx"][0]
    decoded = node.call("getrawtransaction", [txid, 1, blockhash])
    for out in decoded["vout"]:
        if out["scriptPubKey"]["hex"] == miner["script"]:
            n = out["n"]
            unspent = node.call("gettxout", [txid, n, True])
            require(unspent and unspent["coinbase"] and unspent["confirmations"] >= 101, "Funding coin has not matured")
            return {"txid": txid, "vout": n, "script": miner["script"], "amount": zats(out)}
    raise RuntimeError("No mined output pays the pilot miner")


def funding(node, evidence, version, key, miner, receivers):
    source = coin(node, version - 4, miner)
    # Change first makes every tested deposit use a real, nonzero output index.
    fee = 5_000 * (1 + len(receivers))
    outputs = [{"amount": source["amount"] - fee - DEPOSIT * len(receivers), "script": miner["script"]}]
    outputs += [{"amount": DEPOSIT, "script": addr["script"]} for addr in receivers]
    built = javascript("funding", {"operation": "deposit", "key": key, "version": version,
                       "branch": BRANCH, "expiry": node.call("getblockcount") + 120,
                       "source": source, "outputs": outputs})
    txid = node.call("sendrawtransaction", [built["hex"]])
    require(txid == built["txid"], "Node returned a different funding transaction ID")
    parent = confirm(node, txid)
    require(parent["hex"] == built["hex"] and parent["decoded"]["version"] == version, "Funding format mismatch")
    require(parent["decoded"]["vin"][0]["txid"] == source["txid"], "Funding source mismatch")
    for index, addr in enumerate(receivers, start=1):
        require(txout_matches(parent["decoded"]["vout"][index], addr, DEPOSIT), "Funding output differs from intent")
        utxo = node.call("gettxout", [txid, index, True])
        require(utxo and not utxo["coinbase"] and zats(utxo) == DEPOSIT, "Deposit is not an ordinary confirmed UTXO")
    write_json(evidence / f"parent-v{version}.json", {"source": source, "fee_zat": fee, **parent})
    return parent


def wallet_config(location, node_port, rpc_port, password):
    return f'''network = "regtest"
datadir = {json.dumps(location.as_posix())}
default_wallet = "default"
[wallets.default]
[pools]
transparent = true
[backend]
server = "zebra://127.0.0.1:{node_port}"
[rpc]
bind = "127.0.0.1"
port = {rpc_port}
user = "pilot"
password = "{password}"
[keys]
auto_unlock = true
[sync]
interval_secs = 1
[spend]
privacy_policy = "AllowFullyTransparent"
cache_proving_key = false
[health]
enabled = false
'''


def make_wallet(stack, location, env, node, port, evidence, name):
    location.mkdir()
    password = secrets.token_hex(24)
    cfg = wallet_config(location, node.port, port, password)
    (location / "zecd.toml").write_text(cfg, encoding="utf-8")
    (evidence / f"{name}-config.toml").write_text(cfg.replace(password, "<disposable RPC password omitted>"), encoding="utf-8")
    cmd = [BIN / "zecd.exe", "--datadir", location, "--regtest"]
    # The wallet init command prints a seed to stdout. Keep it out of all evidence.
    init = subprocess.run([*cmd, "init", "--wallet", "default"], cwd=location, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
    if init.returncode:
        raise RuntimeError("zecd init: " + init.stderr.decode(errors="replace"))
    proc = stack.enter_context(daemon([*cmd, "run"], location, env, location / "daemon.log"))
    rpc = Rpc(port, name, evidence / "wallet-rpc.jsonl", "pilot:" + password)
    probe(rpc, "getblockchaininfo", lambda v: isinstance(v, dict), process=proc, timeout=120)
    addr = address_forms(rpc.call("getnewaddress", ["", "transparent"]))
    return rpc, addr


def verify(node, record, signed_hex=None):
    child = confirm(node, record["spend_txid"])
    tx = child["decoded"]
    if signed_hex is not None:
        require(child["hex"] == signed_hex, "Mined bytes differ from the signed bytes")
    expected = (record["deposit_txid"], record["deposit_vout"])
    observed = [(entry["txid"], entry["vout"]) for entry in tx["vin"]]
    require(observed == [expected], "Child input is not exactly the specified outpoint")
    recipient = address_forms(record["recipient"])
    matches = [out for out in tx["vout"] if txout_matches(out, recipient, record["intended_zat"])]
    require(len(matches) == 1, "Expected recipient script, address and integer amount do not match")
    check_payment_amounts(tx, record)
    n = matches[0]["n"]
    require(node.call("gettxout", [*expected, True]) is None, "Original deposit remains unspent")
    recipient_coin = node.call("gettxout", [child["txid"], n, True])
    require(recipient_coin and recipient_coin["confirmations"] >= 1 and txout_matches(recipient_coin, recipient, record["intended_zat"]),
            "Confirmed recipient UTXO differs from the payment intent")
    return {"child": child, "input_match": True, "recipient_address_match": True, "recipient_script_match": True,
            "amount_match_zat": record["intended_zat"], "deposit_spent": True,
            "recipient_output": n, "recipient_utxo": recipient_coin}


def run_case(node, evidence, parent, index, variant, recv, recipient, entropy=None, wallet=None):
    version = parent["decoded"]["version"]
    name = f"{variant}-v{version}"
    case = evidence / name
    case.mkdir()
    txid = parent["txid"]
    rec = {"case": name, "signer": variant, "revision": REVISIONS[variant], "deposit_version": version,
           "wallet_build": "unmodified zecd 0.10.0 release source" if variant == "zecd" else "ShapeShift native source build",
           "deposit_txid": txid, "deposit_vout": index, "deposit_address": recv["regtest"], "deposit_zat": DEPOSIT,
           "deposit_height": parent["height"], "deposit_blockhash": parent["blockhash"],
           "recipient": recipient["regtest"], "recipient_script": recipient["script"], "intended_zat": PAYMENT,
           "target_fee_zat": DEPOSIT - PAYMENT}
    write_json(case / "intent.json", rec)
    coin_before = node.call("gettxout", [txid, index, True])
    require(coin_before and not coin_before["coinbase"] and coin_before["confirmations"] >= 1
            and txout_matches(coin_before, recv, DEPOSIT), "Missing ordinary confirmed deposit at start of case")
    write_json(case / "deposit-before.json", coin_before)
    inventory = node.call("getaddressutxos", [{"addresses": [recv["regtest"]]}])
    write_json(case / "node-address-utxos.json", inventory)
    require(len(inventory) == 1 and inventory[0]["txid"] == txid and inventory[0]["outputIndex"] == index
            and inventory[0]["satoshis"] == DEPOSIT, "Case account must have one assigned transparent output")
    signed_hex = None
    if variant in ("old", "fixed"):
        payload = {"operation": "spend", "recipient": recipient["native"], "amount": PAYMENT,
                   "parent": {"txid": txid, "vout": index, "amount": DEPOSIT, "hex": parent["hex"]}}
        write_json(case / "signer-input.json", payload)
        try:
            signed = javascript(variant, dict(payload, entropy=entropy))
            signed_hex = signed["hex"]
            require(address_forms(signed["address"]) == recv, "Signer reloaded a different wallet")
        except SignerError as exc:
            (case / "signer.stderr.txt").write_bytes(exc.process.stderr)
            (case / "signer.stdout.txt").write_bytes(exc.process.stdout)
            try:
                original = json.loads(exc.process.stdout)
            except (ValueError, UnicodeError):
                original = None
            if isinstance(original, dict) and all(isinstance(original.get(k), str) for k in ("stage", "name", "message")):
                stage = original["stage"]
                error = original["name"] + ": " + original["message"]
            else:
                stage = "signer startup"
                error = "Signer exited without a structured result. See signer.stderr.txt."
            rec.update(result="FAIL" if stage == "NativeHDWallet.btcSignTx" else "BLOCKED",
                       stage=stage, exit_code=exc.process.returncode, error=error, error_file=f"{name}/signer.stderr.txt")
        if signed_hex:
            (case / "signed.hex").write_text(signed_hex + "\n", encoding="ascii")
            try:
                rec["spend_txid"] = node.call("sendrawtransaction", [signed_hex])
            except RpcError as exc:
                write_json(case / "node-error.json", exc.error)
                rec.update(result="FAIL", stage=exc.method, error=exc.error.get("message"), error_file=f"{name}/node-error.json")
    else:
        listed = probe(wallet, "listunspent", lambda coins: any(c.get("txid")==txid and c.get("vout")==index for c in coins),
                       args=[1], timeout=150)
        write_json(case / "wallet-listunspent.json", listed)
        require(len(listed) == 1, "Independent wallet has a second candidate input")
        try:
            rec["spend_txid"] = wallet.call("sendtoaddress", [recipient["regtest"], PAYMENT / 100_000_000])
        except RpcError as exc:
            write_json(case / "wallet-error.json", exc.error)
            rec.update(result="FAIL", stage=exc.method, error=exc.error.get("message"), error_file=f"{name}/wallet-error.json")
    if "spend_txid" in rec:
        proof = verify(node, rec, signed_hex)
        decoded = proof["child"]["decoded"]
        transparent_delta = DEPOSIT - sum(zats(o) for o in decoded["vout"])
        if variant == "zecd":
            wallet_tx = probe(wallet, "gettransaction", lambda t: t.get("confirmations",0) >= 1,
                              args=[rec["spend_txid"]], timeout=100)
            write_json(case / "wallet-result.json", {"sendtoaddress":rec["spend_txid"],"gettransaction":wallet_tx})
        else:
            write_json(case / "wallet-result.json", {"serializedTx":signed_hex,"node_broadcast_result":rec["spend_txid"]})
        rec.update(result="MINED", stage="confirmed and verified", height=proof["child"]["height"],
                   blockhash=proof["child"]["blockhash"], child_version=proof["child"]["decoded"]["version"],
                   paid_zat=proof["amount_match_zat"], transparent_input_minus_outputs_zat=transparent_delta,
                   proof_file=f"{name}/confirmation.json")
        write_json(case / "confirmation.json", proof)
    else:
        after = node.call("gettxout", [txid, index, True])
        require(after and txout_matches(after, recv, DEPOSIT), "Failed case lost its assigned deposit")
        write_json(case / "deposit-after-failure.json", after)
    write_json(case / "result.json", rec)
    print(f"{name}: {rec['result']} at {rec['stage']}", flush=True)
    return rec


def execute(evidence, private):
    evidence.mkdir(parents=True, exist_ok=False)
    node_port, p2p_port, *wallet_ports = ports(4)
    env = dict(os.environ, ZECD_REGTEST_NU63_HEIGHT="8", ZECD_REGTEST_NU7_HEIGHT="12", SENTRY_DSN="",
               RAYON_NUM_THREADS="2", TOKIO_WORKER_THREADS="2", TEMP=str(private), TMP=str(private))
    miner_key = secrets.token_hex(32)
    miner = javascript("funding", {"operation": "address", "key": miner_key})
    cfg = zebra_config(private, miner["address"], node_port, p2p_port)
    conf_path = private / "zebrad.toml"
    conf_path.write_text(cfg, encoding="utf-8")
    (evidence / "zebrad.toml").write_text(cfg, encoding="utf-8")
    versions = {}
    for name in ("node", "zebrad", "zecd"):
        binary = BIN / (name + ".exe")
        versions[name] = {"version": subprocess.check_output([binary, "--version"], text=True).strip(),
                          "sha256": sha256_file(binary)}
    write_json(evidence / "software.json", {"started_utc": utc(), "tools": versions, "signers": REVISIONS,
               "signer_bundles": {v: sha256_file(BIN / (v + ".cjs")) for v in ("old","fixed","funding")}})
    node = Rpc(node_port, "Zebra", evidence / "node-rpc.jsonl")
    with ExitStack() as stack:
        proc = stack.enter_context(daemon([BIN / "zebrad.exe", "-c", conf_path, "start"], private, env, evidence / "zebra.log"))
        genesis = probe(node, "getblockhash", lambda h: h == GENESIS, args=[0], process=proc, timeout=100)
        require(node.call("getblockcount") == 0, "The pilot requires a fresh chain")
        print("Fresh Zebra regtest. Mining the two funding credits to maturity.", flush=True)
        mine(node, 112)
        info = node.call("getblockchaininfo")
        upgrade = info["upgrades"].get(BRANCH, {})
        require(upgrade.get("name") == "NU7" and upgrade.get("status") == "active"
                and info["consensus"]["chaintip"].lower() == BRANCH
                and info["consensus"]["nextblock"].lower() == BRANCH, "Node RPC does not report active NU7")
        write_json(evidence / "network.json", {"genesis": genesis, "getblockchaininfo": info, "node": node.call("getnetworkinfo")})
        seeds = {(variant, version): secrets.token_hex(32) for variant in ("old","fixed") for version in (5,6)}
        addresses = {(variant, version): address_forms(javascript(variant, {"operation":"address", "entropy":seed})["address"])
                     for (variant, version), seed in seeds.items()}
        independents = {}
        for version, port in zip((5,6), wallet_ports):
            name = f"zecd-v{version}"
            independents[version] = make_wallet(stack, private / name, env, node, port, evidence, name)
        parents = {}
        for version in (5,6):
            receivers = [addresses["old",version], addresses["fixed",version], independents[version][1]]
            parents[version] = funding(node, evidence, version, miner_key, miner, receivers)
        # Wait past the untrusted transparent-receipt policy under NU7's shorter blocks.
        mine(node, 36)
        rows = []
        for i, variant in enumerate(("old","fixed","zecd"), start=1):
            for version in (5,6):
                wallet, independent_addr = independents[version]
                recv = addresses.get((variant, version), independent_addr)
                recipient = address_forms(javascript("funding", {"operation":"address","key":secrets.token_hex(32)})["address"])
                row = run_case(node, evidence, parents[version], i, variant, recv, recipient,
                               entropy=seeds.get((variant, version)), wallet=wallet)
                rows.append(row)
                write_json(evidence / "results.json", rows)
        write_json(evidence / "finish.json", {"completed_utc": utc(), "genesis": genesis,
                   "final_height": node.call("getblockcount"), "cases": len(rows)})
        for wallet, _ in independents.values():
            try:
                wallet.call("stop")
            except (OSError, RpcError, http.client.HTTPException):
                pass
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--private-root", type=Path, required=True)
    parser.add_argument("--runtime-directory", type=Path, default=BIN)
    args = parser.parse_args()
    set_runtime(args.runtime_directory, DIRECT_RUNTIME, parser)
    args.private_root.mkdir(exist_ok=True, parents=True)
    evidence = args.evidence.resolve()
    with tempfile.TemporaryDirectory(prefix="wallets-", dir=args.private_root) as private:
        try:
            execute(evidence, Path(private).resolve())
        except Exception:
            # Public node errors and the harness traceback are retained separately from case results.
            import traceback
            if evidence.is_dir():
                (evidence / "run-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                for log in Path(private).glob("zecd-*/daemon.log"):
                    # init stdout is discarded; daemon diagnostics go to private review on infrastructure failure.
                    (args.private_root / (Path(private).name + "-" + log.parent.name + ".log")).write_bytes(log.read_bytes())
            raise
        finally:
            if evidence.is_dir():
                sanitize(evidence, Path(private).resolve())


if __name__ == "__main__":
    main()
