# Run the Windows pilot

Use Windows x64 and Python 3.11 or newer. The six automated cases run on loopback and create a new chain and new wallets in temporary directories. To inspect the December 1 runs from any supported desktop OS, use the receipt reader in the [README](README.md#verify-the-receipts).

## Runtime files

The direct-spend runner expects the following six files in one directory. It checks each SHA-256 digest before starting. [Runtime checksums](build/runtime-sha256.json) · [Tools used for the recorded runs](run-1/software.json)

| Files | Build used in the recorded runs |
| --- | --- |
| `node.exe` | Node.js 22.23.4, Windows x64 |
| `old.cjs`, `fixed.cjs` | ShapeShift native signer, built separately at `c89acc64` and `4188cf33` |
| `funding.cjs` | Transparent v5/v6 funding helper built alongside the two signers |
| `zebrad.exe` | Locally built Zebra 7.0.0-rc.0 with NU7 regtest support |
| `zecd.exe` | Locally built zecd 0.10.0 at `3a8a2ef8` |

If you have the December 1 runtime, its `bin` directory already contains these files. Run PowerShell from the directory containing `Run-Pilot.ps1`. Supply the location of that `bin` directory. For a sibling directory named `pilot-runtime`, use:

```powershell
.\Run-Pilot.ps1 -RuntimeDirectory '..\pilot-runtime\bin' -OutputDirectory '.\runs'
```

If the matching files are in `bin` beside the script, run `.\Run-Pilot.ps1 -OutputDirectory '.\runs'`. The Python entry point accepts the same paths:

```powershell
py -3 src\reproduce.py --runtime-directory '..\pilot-runtime\bin' --output-directory '.\runs'
```

The runner creates a dated directory and ZIP. Exit code 0 means both runs matched the six outcomes in the [pilot results](PILOT.md). A different outcome returns a nonzero status. The old v6 failure is part of the historical baseline.

## Build records

`py -3 src\rebuild-signers.py ..\signer-build` downloads the two upstream checkouts and their original lockfiles into a new directory. It verifies the source hashes, installs each frozen dependency tree, and emits the three JavaScript bundles under `..\signer-build\bin`. This step uses the network. The commit IDs, lockfile digests and input hashes are recorded in the repository. [Source hashes](build/source-verification.json) · [Old signer](build/old/frozen-build.json) · [Fixed signer](build/fixed/frozen-build.json)

The Windows zecd build used Rust 1.99.0, the published v0.10.0 source and `cargo build --locked --bin zecd`. The original Zebra executable came from an earlier local build using Rust 1.97.1 and the x64 MSVC target. Its version and checksum are recorded. A clean rebuild produces a separately identified runtime and needs its own live run. [zecd build record](build/release-checksums.json) · [Zebra release](https://github.com/ZcashFoundation/zebra/releases/tag/v7.0.0-rc.0)

ShapeShift's native signer uses the `t1` address prefix. The adapter checks the underlying P2PKH script and gives Zebra the regtest encoding for that same key hash. It submits the bytes returned by the signer.

## Optional Zingo PC trial

The desktop observation additionally used `lightwalletd.exe` v0.6.3 and the published Zingo PC 2.0.29 (206) Windows app. From the repository, run the following with a new control directory:

```powershell
py -3 src\zingo-server.py ..\zingo-control --runtime-directory '..\pilot-runtime\bin'
```

Create a disposable regtest wallet in Zingo and select the custom server `http://127.0.0.1:9067`. Save its transparent receive address as `fund-v5.txt` in the control directory, using ASCII or UTF-8. The server mines the deposit and writes the intended recipient to `session.json`. Create an empty file named `stop` in that directory to shut down the server. The original app steps and observations are in the [desktop trial record](zingo/zingo-attempt.json).

This Zebra build calls its private chain `test` in `getblockchaininfo`. The GUI adapter checks the genesis hash before presenting that label to lightwalletd as `regtest`. It forwards the transaction and block RPC replies unchanged.
