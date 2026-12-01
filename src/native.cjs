// Entry point compiled twice, with each upstream checkout and its own bitcoinjs fork.
const fs = require("node:fs");
const bip39 = require("bip39");
const native = require("pilot-native");
const core = require("@shapeshiftoss/hdwallet-core");
let stage = "wallet initialization";

async function main() {
  const request = JSON.parse(fs.readFileSync(0, "utf8"));
  const wallet = native.create({ deviceId: "disposable-regtest" });
  const mnemonic = bip39.entropyToMnemonic(request.entropy);
  await wallet.loadDevice({ mnemonic });
  await wallet.initialize();
  const addressNList = core.bip32ToAddressNList("m/44'/133'/0'/0/0");
  const scriptType = core.BTCInputScriptType.SpendAddress;
  const address = await wallet.btcGetAddress({ coin: "Zcash", addressNList, scriptType });
  if (!address) throw new Error("NativeHDWallet returned no deposit address");
  if (request.operation === "address") return { address };
  if (request.operation !== "spend") throw new Error("Unsupported pilot operation");
  stage = "NativeHDWallet.btcSignTx";
  const signed = await wallet.btcSignTx({
    coin: "Zcash",
    inputs: [{
      addressNList, scriptType, txid: request.parent.txid, vout: request.parent.vout,
      amount: String(request.parent.amount), hex: request.parent.hex,
    }],
    outputs: [{
      address: request.recipient, addressType: core.BTCOutputAddressType.Spend,
      amount: String(request.amount),
    }],
  });
  if (!signed?.serializedTx) throw new Error("NativeHDWallet returned no signed transaction");
  return { address, hex: signed.serializedTx };
}

main().then(value => process.stdout.write(JSON.stringify(value))).catch(error => {
  process.stdout.write(JSON.stringify({ stage, name: error.name, message: error.message }));
  process.stderr.write((error.stack || String(error)) + "\n");
  process.exitCode = 1;
});
