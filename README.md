# Zcash wallet spendability

Can a wallet spend a transparent Zcash deposit when the transaction that funded it uses v6?

We tested two revisions of ShapeShift's native signer and zecd 0.10.0 on private NU7 Zebra chains. Each wallet received a single transparent output of 1,010,000 zatoshi. We then asked it to pay 1,000,000 zatoshi to a new address. We repeated all six cases with fresh wallets and a new chain.

| Wallet | v5 deposit | v6 deposit |
| --- | --- | --- |
| ShapeShift native before the fix, built from source | Mined twice | Failed twice while adding the input |
| ShapeShift native after the fix, built from source | Mined twice | Mined twice |
| zecd 0.10.0, built on Windows from the published release source | Mined twice | Mined twice |

For all ten mined payments, the assigned deposit was the sole input. The recipient received the requested amount and the fee was 10,000 zatoshi. Both deposits that the old signer failed to spend remained in the wallet. [Pilot results](PILOT.md) · [Transaction and block IDs](results.json)

## Verify the receipts

From this directory, run these commands with Python 3.11 or newer.

```sh
python -m pip install -r requirements.txt
python verify_receipts.py
```

The second command runs offline. It reads the included archive, checks the transaction signatures and previous outputs, and recomputes the transaction IDs, Merkle roots and block hashes. The historical `old-v6` failure is the expected result for that signer revision. [Evidence archive](evidence.zip)

## Run the wallets

The live pilot uses Windows x64, a local Zebra node and the pinned wallet runtimes. Each run starts at genesis and creates disposable wallets. The Windows guide lists the files, checksums and command. [Windows setup](WINDOWS.md)

The pilot covers transactions with transparent inputs and outputs. The separate Zingo PC observation ended at the Send screen. [Zingo PC observation](PILOT.md#zingo-pc)

The pilot code uses the MIT license. Third-party components retain their own notices. [License](LICENSE) · [Third-party notices](build/licenses/)
