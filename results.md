# Zcash transparent spendability

Each deposit held 1,010,000 zat. Each payment requested 1,000,000 zat. The second run used fresh node data and fresh accounts.

| Wallet | Deposit | First run | Fresh repeat | First-run evidence |
|---|---|---|---|---|
| ShapeShift before, source build | v5 | MINED | MINED | [Block 151, child v5](run-1/old-v5/confirmation.json) |
| ShapeShift before, source build | v6 | FAIL | FAIL | [Error: failed to add input: Error: Cannot read slice out of bounds](run-1/old-v6/signer.stderr.txt) |
| ShapeShift after, source build | v5 | MINED | MINED | [Block 152, child v5](run-1/fixed-v5/confirmation.json) |
| ShapeShift after, source build | v6 | MINED | MINED | [Block 153, child v5](run-1/fixed-v6/confirmation.json) |
| zecd 0.10.0 | v5 | MINED | MINED | [Block 154, child v6](run-1/zecd-v5/confirmation.json) |
| zecd 0.10.0 | v6 | MINED | MINED | [Block 155, child v6](run-1/zecd-v6/confirmation.json) |
