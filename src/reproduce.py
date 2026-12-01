"""Run the six Windows regtest cases twice and save their receipts."""
import argparse
import json
from pathlib import Path
import platform
import sys
import tempfile
from datetime import datetime, timezone
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

import pilot

ROOT = Path(__file__).resolve().parents[1]


def verify_run(directory):
    rows = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    expected = [(s,v) for s in ("old","fixed","zecd") for v in (5,6)]
    pilot.require([(r["signer"],r["deposit_version"]) for r in rows] == expected, "Six cases are required")
    pilot.require(len({r["deposit_address"] for r in rows}) == 6, "A case shared another case's wallet")
    for r in rows:
        case = directory / r["case"]
        parent = json.loads((directory / f"parent-v{r['deposit_version']}.json").read_text())
        intent = json.loads((case / "intent.json").read_text())
        pilot.require(parent["txid"] == r["deposit_txid"] and parent["decoded"]["version"] == r["deposit_version"], "Parent version or ID mismatch")
        out = parent["decoded"]["vout"][r["deposit_vout"]]
        pilot.require(pilot.txout_matches(out, pilot.address_forms(r["deposit_address"]), r["deposit_zat"]), "Wrong funding output")
        if r["result"] == "MINED":
            proof = json.loads((case / "confirmation.json").read_text())
            child = proof["child"]
            tx = child["decoded"]
            pilot.require(tx["version"] == r["child_version"], "Recorded onward transaction version mismatch")
            pilot.require(child["txid"] == r["spend_txid"] == tx["txid"] and child["txid"] in child["block"]["tx"], "Child txid missing from its block")
            pilot.require(child["blockhash"] == r["blockhash"] == child["block"]["hash"] and child["height"] == r["height"] == child["block"]["height"], "Wrong block identity")
            pilot.require(tx["confirmations"] > 0 and tx["blockhash"] == r["blockhash"], "Unconfirmed transaction")
            pilot.require([(i["txid"],i["vout"]) for i in tx["vin"]] == [(r["deposit_txid"],r["deposit_vout"])], "Wrong child input")
            pay = tx["vout"][proof["recipient_output"]]
            pilot.require(pilot.txout_matches(pay, pilot.address_forms(intent["recipient"]),intent["intended_zat"]), "Wrong child output")
            pilot.check_payment_amounts(tx, intent)
            pilot.require(r["transparent_input_minus_outputs_zat"] == intent["target_fee_zat"], "Recorded fee mismatch")
            if (case / "signed.hex").exists():
                pilot.require((case / "signed.hex").read_text().strip() == child["hex"], "Mined bytes differ from signer output")
        elif r["result"] == "FAIL":
            pilot.require((directory / r["error_file"]).is_file() and (case / "deposit-after-failure.json").is_file(), "Missing failure evidence")
        else:
            pilot.require(r["result"] in ("BLOCKED","NOT_RUN"), "Unknown result category")
    return rows


def collate(directory, first, repeat):
    pilot.require({r["deposit_address"] for r in first}.isdisjoint({r["deposit_address"] for r in repeat}),
                  "Fresh-state repeat reused a deposit address")
    results = []
    for a,b in zip(first, repeat):
        results.append({**a, "fresh_state_repeat": b,
                        "same_outcome": a["result"] == b["result"],
                        "receipts": [f"run-1/{a['case']}", f"run-2/{b['case']}"]})
    pilot.write_json(directory / "results.json", {"network":"Zebra private regtest", "consensus_branch":pilot.BRANCH,
                     "genesis":pilot.GENESIS, "unit":"zatoshi", "runs":2, "cases":results})
    labels = {"old":"ShapeShift before, source build","fixed":"ShapeShift after, source build","zecd":"zecd 0.10.0"}
    lines = ["# Zcash transparent spendability", "", "Each deposit held 1,010,000 zat. Each payment requested 1,000,000 zat. The second run used fresh node data and fresh accounts.", "",
             "| Wallet | Deposit | First run | Fresh repeat | First-run evidence |", "|---|---|---|---|---|"]
    for a,b in zip(first,repeat):
        detail = f"Block {a['height']}, child v{a['child_version']}" if a["result"] == "MINED" else a.get("error", a["stage"])
        path = a.get("proof_file") or a.get("error_file") or (a["case"]+"/result.json")
        lines.append(f"| {labels[a['signer']]} | v{a['deposit_version']} | {a['result']} | {b['result']} | [{detail}](run-1/{path}) |")
    (directory / "results.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    return results


def baseline_deviations(runs):
    problems = []
    for number, rows in enumerate(runs, start=1):
        for row in rows:
            if row["case"] == "old-v6":
                expected = (row["result"] == "FAIL"
                            and row.get("stage") == "NativeHDWallet.btcSignTx"
                            and row.get("error") == "Error: failed to add input: Error: Cannot read slice out of bounds")
            else:
                version = 6 if row["signer"] == "zecd" else 5
                expected = row["result"] == "MINED" and row.get("child_version") == version
            if not expected:
                detail = row.get("stage", "unknown stage")
                if row["result"] == "MINED":
                    detail = f"onward v{row.get('child_version')}"
                problems.append(f"run {number} {row['case']}: {row['result']} ({detail})")
    return problems


def archive(source, target):
    manifest = []
    files = sorted(p for p in source.rglob("*") if p.is_file() and p.name != "SHA256SUMS.txt")
    for path in files:
        manifest.append(pilot.sha256_file(path) + "  " + path.relative_to(source).as_posix())
    (source / "SHA256SUMS.txt").write_text("\n".join(manifest)+"\n", encoding="ascii")
    with ZipFile(target,"x",ZIP_DEFLATED,compresslevel=5) as z:
        for path in files + [source / "SHA256SUMS.txt"]:
            z.write(path,path.relative_to(source))
    with ZipFile(target) as z:
        pilot.require(z.testzip() is None,"Evidence ZIP integrity check failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", type=Path, required=True)
    parser.add_argument("--runtime-directory", type=Path, default=ROOT / "bin")
    args = parser.parse_args()
    if sys.version_info < (3, 11) or platform.system() != "Windows":
        parser.error("The live pilot requires Windows x64 and Python 3.11 or newer. Use verify_receipts.py for an offline review.")
    pilot.set_runtime(args.runtime_directory, pilot.DIRECT_RUNTIME, parser)
    base = args.output_directory.resolve()
    base.mkdir(parents=True,exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid4().hex[:6]
    dest = base / ("spendability-"+stamp)
    dest.mkdir()
    all_rows = []
    for n in (1,2):
        print(f"Starting fresh run {n} of 2", flush=True)
        output = dest / f"run-{n}"
        with tempfile.TemporaryDirectory(prefix="zcash-spendability-private-", dir=base) as work:
            private = Path(work).resolve()
            try:
                pilot.execute(output, private)
            finally:
                if output.is_dir():
                    pilot.sanitize(output, private)
            all_rows.append(verify_run(output))
    rows = collate(dest,*all_rows)
    archive(dest, dest.with_suffix(".zip"))
    for row in rows:
        print(f"{row['case']:12} {row['result']:8} repeat {row['fresh_state_repeat']['result']}")
    print(dest.with_suffix(".zip"))
    problems = baseline_deviations(all_rows)
    if problems:
        print("Unexpected pilot results:\n" + "\n".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
