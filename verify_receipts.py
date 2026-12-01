"""Check the published December 1 spendability receipts without starting a wallet."""
import argparse
import hashlib
import io
import json
import struct
import sys
from decimal import Decimal
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def sha256d(data):
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def component(name, *fields):
    return hashlib.blake2b(b"".join(fields), digest_size=32, person=name).digest()


def compact(number):
    if number < 253:
        return bytes([number])
    for marker, length in ((253, 2), (254, 4), (255, 8)):
        if number < 1 << (length * 8):
            return bytes([marker]) + number.to_bytes(length, "little")
    raise ValueError(number)


def take(stream, n):
    result = stream.read(n)
    assert len(result) == n
    return result


def count(stream):
    marker = take(stream, 1)[0]
    return marker if marker < 253 else int.from_bytes(take(stream, {253: 2, 254: 4, 255: 8}[marker]), "little")


def vector(stream):
    return take(stream, count(stream))


def field(raw):
    return compact(len(raw)) + raw


def address_script(address):
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    value = 0
    for c in address:
        value = value * 58 + alphabet.index(c)
    raw = value.to_bytes(26, "big")
    assert raw[:2].hex() == "1d25" and sha256d(raw[:-4])[:4] == raw[-4:]
    return b"\x76\xa9\x14" + raw[2:-4] + b"\x88\xac"


class Payment:
    def __init__(self, raw):
        wire = io.BytesIO(raw)
        head = take(wire, 20)
        version, group, branch, _, _ = struct.unpack("<IIIII", head)
        self.version = version - 0x80000000
        assert group == {5: 0x26a7270a, 6: 0xd884b698}[self.version] and branch == 0x77190ad9
        self.branch = head[8:12]
        self.head = component(b"ZTxIdHeadersHash", head)
        assert count(wire) == 1
        self.outpoint = take(wire, 36)
        self.script_sig = vector(wire)
        self.sequence = take(wire, 4)
        out_count = count(wire)
        start = wire.tell()
        self.outs = [(int.from_bytes(take(wire, 8), "little"), vector(wire)) for _ in range(out_count)]
        self.outputs_digest = component(b"ZTxIdOutputsHash", raw[start:wire.tell()])
        # The archived parents and children all have transparent bundles only.
        assert wire.read() == bytes({5: 3, 6: 4}[self.version])
        self.prevout_digest = component(b"ZTxIdPrevoutHash", self.outpoint)
        self.sequence_digest = component(b"ZTxIdSequencHash", self.sequence)
        self.pool_digests = [component(b"ZTxIdSaplingHash")]
        if self.version == 5:
            self.pool_digests.append(component(b"ZTxIdOrchardHash"))
        else:
            self.pool_digests.extend((component(b"ZTxIdOrchardH_v6"), component(b"ZTxIdIronwd_H_v6")))
        transparent = component(b"ZTxIdTranspaHash", self.prevout_digest, self.sequence_digest, self.outputs_digest)
        self.txid = self.top_digest(transparent)[::-1].hex()

    def top_digest(self, transparent):
        return component(b"ZcashTxHash_" + self.branch, self.head, transparent, *self.pool_digests)

    def verify_signature(self, amount, script):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils

        sigs = io.BytesIO(self.script_sig)
        signed = vector(sigs)
        pubkey = vector(sigs)
        assert signed[-1:] == b"\x01" and len(pubkey) == 33 and sigs.read() == b""
        key_hash = hashlib.new("ripemd160", hashlib.sha256(pubkey).digest()).digest()
        assert script == b"\x76\xa9\x14" + key_hash + b"\x88\xac"
        value = struct.pack("<q", amount)
        single_input_digest = component(b"Zcash___TxInHash", self.outpoint, value, field(script), self.sequence)
        digest = self.top_digest(component(b"ZTxIdTranspaHash", signed[-1:], self.prevout_digest,
            component(b"ZTxTrAmountsHash", value), component(b"ZTxTrScriptsHash", field(script)),
            self.sequence_digest, self.outputs_digest, single_input_digest))
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), pubkey)
        # OpenSSL's prehashed ECDSA interface expects the 32-byte digest directly.
        key.verify(signed[:-1], digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))


def check_block(receipt, payment, blockhashes):
    record = receipt["decoded"]
    block = receipt["block"]
    assert record["hex"] == receipt["hex"] and record["version"] == payment.version
    assert record["txid"] == receipt["txid"] == payment.txid
    assert record["in_active_chain"] and record["confirmations"] > 0 and block["confirmations"] > 0
    height = receipt["height"]
    assert height == block["height"] == record["height"]
    assert blockhashes[height] == receipt["blockhash"] == block["hash"] == record["blockhash"]
    assert payment.txid in block["tx"] and len(block["tx"]) == block["nTx"]
    leaves = [bytes.fromhex(t)[::-1] for t in block["tx"]]
    while len(leaves) > 1:
        if len(leaves) % 2:
            leaves.append(leaves[-1])
        leaves = [sha256d(a + b) for a, b in zip(leaves[::2], leaves[1::2])]
    assert leaves[0][::-1].hex() == block["merkleroot"]
    header = (struct.pack("<I", block["version"]) + bytes.fromhex(block["previousblockhash"])[::-1] + leaves[0]
        + bytes.fromhex(block["blockcommitments"])[::-1] + struct.pack("<II", block["time"], int(block["bits"], 16))
        + bytes.fromhex(block["nonce"])[::-1] + field(bytes.fromhex(block["solution"])))
    computed = sha256d(header)[::-1].hex()
    assert computed == block["hash"], (computed, block["hash"])


def receipts(z, prefix):
    def record(name):
        return json.loads(z.read(prefix + "/" + name))
    node = record("network.json")
    branch = "77190ad9"
    assert node["getblockchaininfo"]["upgrades"][branch]["status"] == "active"
    assert node["getblockchaininfo"]["consensus"] == {"chaintip": branch, "nextblock": branch}
    log = [json.loads(line) for line in z.read(prefix + "/node-rpc.jsonl").splitlines()]
    calls = [(r["request"]["method"], r["request"]["params"], json.loads(r["response_text"]).get("result"))
             for r in log if r.get("http_status") == 200 and not json.loads(r["response_text"]).get("error")]
    blockhashes = {p[0]: v for m, p, v in calls if m == "getblockhash"}
    assert blockhashes[0] == node["genesis"]
    parents = {}
    blocks, children, deposits, recipients = set(), set(), set(), set()
    for version in (5, 6):
        receipt = record(f"parent-v{version}.json")
        parent = Payment(bytes.fromhex(receipt["hex"]))
        assert parent.version == version
        check_block(receipt, parent, blockhashes)
        parents[version] = parent
        blocks.add(receipt["blockhash"])
    rows = record("results.json")
    matrix = []
    software = record("software.json")
    revisions = {
        "old": "c89acc64748f6c5479bce2b8e394a6da3cf35eb3",
        "fixed": "4188cf33cfb4c6fec6fc9a1128380d0a6aadec02",
        "zecd": "3a8a2ef813206c159e289116ed25ae2c641a698d",
    }
    assert software["signers"] == revisions, "Unexpected wallet revision"
    expected_cases = [f"{signer}-v{v}" for signer in ("old", "fixed", "zecd") for v in (5, 6)]
    assert [r["case"] for r in rows] == expected_cases, "Case list does not match the archived pilot"
    for r in rows:
        name = r["case"]
        assert name == f"{r['signer']}-v{r['deposit_version']}"
        assert r["revision"] == revisions[r["signer"]], "Receipt identifies another wallet revision"
        deposits.add(r["deposit_address"])
        recipients.add(r["recipient"])
        d = record(f"{name}/intent.json")
        assert all(r[k] == v for k, v in d.items())
        version = r["deposit_version"]
        parent = parents[version]
        idx = r["deposit_vout"]
        amount, script = parent.outs[idx]
        assert r["deposit_txid"] == parent.txid and amount == r["deposit_zat"] == 1_010_000
        assert script == address_script(d["deposit_address"])
        utxos = record(f"{name}/node-address-utxos.json")
        assert len(utxos) == 1 and (utxos[0]["txid"], utxos[0]["outputIndex"], utxos[0]["satoshis"]) == (parent.txid, idx, amount)
        before = record(f"{name}/deposit-before.json")
        assert not before["coinbase"] and before["confirmations"] > 0
        utxo_responses = [v for m, p, v in calls if m == "gettxout" and p[:2] == [parent.txid, idx]]
        assert before in utxo_responses
        if name == "old-v6":
            err = record(name+"/signer.stdout.txt")
            assert r["result"] == "FAIL" and err["stage"] == "NativeHDWallet.btcSignTx"
            assert r["stage"] == err["stage"] and r["error"] == err["name"] + ": " + err["message"]
            assert "Cannot read slice out of bounds" in err["message"] and err["message"] in z.read(prefix+"/"+r["error_file"]).decode()
            after = record(name+"/deposit-after-failure.json")
            assert after in utxo_responses and utxo_responses[-1] == after and not after["coinbase"]
            assert after["scriptPubKey"]["hex"] == script.hex() and Decimal(str(after["value"]))*100_000_000 == amount
        else:
            assert r["result"] == "MINED" and utxo_responses[-1] is None
            receipt = record(f"{name}/confirmation.json")
            child = Payment(bytes.fromhex(receipt["child"]["hex"]))
            assert child.version == r["child_version"] and child.txid == r["spend_txid"]
            assert child.version == (6 if r["signer"] == "zecd" else 5), "Unexpected onward transaction version"
            assert child.outpoint == bytes.fromhex(parent.txid)[::-1]+struct.pack("<I",idx)
            assert child.outs == [(1_000_000, address_script(d["recipient"]))]
            assert child.outs[0][0] == r["paid_zat"] == d["intended_zat"] and child.outs[0][1].hex() == d["recipient_script"]
            assert amount - sum(v for v, _ in child.outs) == d["target_fee_zat"] == r["transparent_input_minus_outputs_zat"] == 10_000
            child.verify_signature(amount, script)
            check_block(receipt["child"], child, blockhashes)
            assert receipt["child"]["blockhash"] == r["blockhash"] and receipt["child"]["height"] == r["height"]
            rec_utxo = receipt["recipient_utxo"]
            assert rec_utxo["confirmations"] > 0 and rec_utxo["scriptPubKey"]["hex"] == d["recipient_script"]
            if name.startswith("zecd-"):
                wallet = record(f"{name}/wallet-result.json")
                assert wallet["sendtoaddress"] == child.txid == wallet["gettransaction"]["txid"]
                assert wallet["gettransaction"]["hex"] == receipt["child"]["hex"]
            children.add(child.txid)
            blocks.add(r["blockhash"])
        matrix.append((name, r["result"]))
    assert len(blocks) == 7 and len(children) == 5 and len(deposits) == len(recipients) == len(rows) == 6
    return matrix, {p.txid for p in parents.values()}, blocks, children, deposits, recipients


def review(archive):
    entries = [item.filename for item in archive.infolist() if not item.is_dir()]
    with archive.open("SHA256SUMS.txt") as data:
        lines = data.read().decode("utf-8-sig").splitlines()
    manifest = {name: digest for digest, name in (line.split("  ", 1) for line in lines)}
    assert len(set(entries)) == len(entries), "Duplicate file in the archive"
    assert len(manifest) == len(lines) and set(manifest) == set(entries) - {"SHA256SUMS.txt"}, "Manifest coverage mismatch"
    for name, digest in manifest.items():
        assert hashlib.sha256(archive.read(name)).hexdigest() == digest, f"Manifest checksum mismatch for {name}"
    first, repeat = [receipts(archive, n) for n in ("run-1", "run-2")]
    assert first[0] == repeat[0] and all(a.isdisjoint(b) for a, b in zip(first[1:], repeat[1:]))
    top = json.loads(archive.read("results.json"))
    assert len(top["cases"]) == 6
    for a, b, r in zip(json.loads(archive.read("run-1/results.json")), json.loads(archive.read("run-2/results.json")), top["cases"]):
        assert all(r[k] == v for k, v in a.items()) and r["fresh_state_repeat"] == b and r["same_outcome"]
    print(f"Verified {len(manifest)} evidence files against the archive manifest.")
    print("Case        Run 1  Run 2")
    for case, outcome in first[0]:
        print(f"{case:10}  {outcome:5}  {outcome:5}")
    print("Verified 4 funding transaction IDs, 10 signed onward payments, 14 block headers and Merkle roots,")
    print("2 recorded failures with unspent deposits, and 12 distinct deposit addresses across both runs.")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run Python without -O so all receipt checks execute.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?", default=Path(__file__).with_name("evidence.zip"))
    args = parser.parse_args()
    try:
        from cryptography.exceptions import InvalidSignature
    except ModuleNotFoundError:
        sys.exit("Install the receipt reader's dependency with: python -m pip install -r requirements.txt")
    try:
        with ZipFile(args.archive) as evidence:
            review(evidence)
    except InvalidSignature:
        sys.exit("Receipt check failed: invalid transaction signature.")
    except (AssertionError, BadZipFile, KeyError, IndexError, OSError, ValueError) as exc:
        sys.exit(f"Receipt check failed: {exc or 'inconsistent transaction or block data'}")
