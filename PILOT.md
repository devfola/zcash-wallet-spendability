# Pilot results

December 1, 2026. The two Windows runs used separate NU7 regtest chains. Both chains reported consensus branch `77190ad9`. Each contained a v5 deposit transaction at height 113 and a v6 deposit transaction at height 114. Each deposit transaction paid three different wallet accounts. [First chain](run-1/network.json) · [Second chain](run-2/network.json)

| Signer | Deposit | Onward payment in each run | First run | Second run |
| --- | --- | --- | --- | --- |
| ShapeShift before | v5 | v5, block 151 | [Receipt](run-1/old-v5/confirmation.json) | [Receipt](run-2/old-v5/confirmation.json) |
| ShapeShift before | v6 | Stopped while adding the input | [Error](run-1/old-v6/signer.stderr.txt) | [Error](run-2/old-v6/signer.stderr.txt) |
| ShapeShift after | v5 | v5, block 152 | [Receipt](run-1/fixed-v5/confirmation.json) | [Receipt](run-2/fixed-v5/confirmation.json) |
| ShapeShift after | v6 | v5, block 153 | [Receipt](run-1/fixed-v6/confirmation.json) | [Receipt](run-2/fixed-v6/confirmation.json) |
| zecd 0.10.0 | v5 | v6, block 154 | [Receipt](run-1/zecd-v5/confirmation.json) | [Receipt](run-2/zecd-v5/confirmation.json) |
| zecd 0.10.0 | v6 | v6, block 155 | [Receipt](run-1/zecd-v6/confirmation.json) | [Receipt](run-2/zecd-v6/confirmation.json) |

The old signer returned `Cannot read slice out of bounds` in `NativeHDWallet.btcSignTx`. It produced no signed transaction in either v6 case. The same signer spent both v5 deposits. The corrected signer spent deposits of both versions. The two revisions came from ShapeShift's web repository. [Parent transaction reads](build/confirmed-parent-reads.json) · [Upstream change](https://github.com/shapeshift/web/pull/12831)

zecd used its wallet RPC with transparent spending enabled. We built the Windows executable from the published 0.10.0 source. The wallet returned a transaction ID for every send and reported each payment as confirmed. [Build checksums](build/release-checksums.json) · [Wallet release](https://github.com/zecrocks/zecd/releases/tag/v0.10.0)

## Zingo PC

In a separate trial, Zingo PC 2.0.29 (206) showed the v5 deposit as **0.0101 TAZ received** and **0 TAZ spendable**. The app offered shielding for 0.00015 TAZ. That would leave 0.00995 TAZ before the onward fee, below the requested 0.01 TAZ. Its Send form also marked the recipient invalid. Zebra accepted the address. The screenshot records both messages. [Wallet screen](zingo/payment-screen.png) · [Form state](zingo/ui-payment-settled.json) · [Node checks](zingo/node-final.json)

The desktop trial ended at form validation. Shielding, a subsequent Zingo payment, and the v6 desktop deposit were untested. The six direct-spend cases used transparent-only funding transactions. [Desktop trial record and clicks](zingo/zingo-attempt.json)
