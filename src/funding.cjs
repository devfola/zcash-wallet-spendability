// A one-input P2PKH funder used only to put ordinary v5 or v6 deposits on regtest.
// Each wallet under test signs its own child. The node validates every parent and child.
const fs = require("node:fs");
const { createHash } = require("node:crypto");
const { secp256k1 } = require("@noble/curves/secp256k1");
const { blake2b } = require("@noble/hashes/blake2b");
const { default: base58 } = require("bs58check");

const concat = (...buffers) => Buffer.concat(buffers);
const u32 = n => { const b = Buffer.alloc(4); b.writeUInt32LE(n); return b; };
const i64 = n => { const b = Buffer.alloc(8); b.writeBigInt64LE(BigInt(n)); return b; };
function field(bytes) {
  if (bytes.length >= 253) throw new Error("Unsupported fixture field length");
  return concat(Buffer.from([bytes.length]), bytes);
}
function hash(label, ...data) {
  return Buffer.from(blake2b(concat(...data), { dkLen: 32, personalization: Buffer.from(label) }));
}
function sha(name, bytes) { return createHash(name).update(bytes).digest(); }
function script(keyHash) {
  if (keyHash.length !== 20) throw new Error("Expected a P2PKH hash");
  return concat(Buffer.from("76a914", "hex"), keyHash, Buffer.from("88ac", "hex"));
}
const request = JSON.parse(fs.readFileSync(0, "utf8"));
const key = Buffer.from(request.key, "hex");
const pub = Buffer.from(secp256k1.getPublicKey(key, true));
const keyHash = sha("ripemd160", sha("sha256", pub));
const minerScript = script(keyHash);
let result;
if (request.operation === "address") {
  result = { address: base58.encode(concat(Buffer.from("1d25", "hex"), keyHash)), script: minerScript.toString("hex") };
} else if (request.operation === "deposit") {
  const { version, source, outputs } = request;
  if (![5,6].includes(version) || request.branch !== "77190ad9") throw new Error("Expected a v5/v6 NU7 regtest deposit");
  if (source.script !== minerScript.toString("hex")) throw new Error("Mined credit does not belong to this run");
  if (source.amount - outputs.reduce((total, out) => total + out.amount, 0) !== 5000 * Math.max(2, outputs.length)) throw new Error("Incorrect funding fee");
  const branch = u32(parseInt(request.branch, 16));
  const header = concat(u32(0x80000000 + version), u32(version === 5 ? 0x26a7270a : 0xd884b698),
                        branch, u32(0), u32(request.expiry));
  const prevout = concat(Buffer.from(source.txid, "hex").reverse(), u32(source.vout));
  const sequence = u32(0xffffffff);
  const previousScript = field(minerScript);
  const outputBytes = concat(...outputs.map(output => concat(i64(output.amount), field(Buffer.from(output.script, "hex")))));
  const prev = hash("ZTxIdPrevoutHash", prevout);
  const seq = hash("ZTxIdSequencHash", sequence);
  const outs = hash("ZTxIdOutputsHash", outputBytes);
  const hashType = Buffer.from([1]); // SIGHASH_ALL
  const spend = hash("ZTxIdTranspaHash", hashType, prev, hash("ZTxTrAmountsHash", i64(source.amount)),
    hash("ZTxTrScriptsHash", previousScript), seq, outs,
    hash("Zcash___TxInHash", prevout, i64(source.amount), previousScript, sequence));
  const emptyPools = [hash("ZTxIdSaplingHash"), hash(version === 5 ? "ZTxIdOrchardHash" : "ZTxIdOrchardH_v6")];
  if (version === 6) emptyPools.push(hash("ZTxIdIronwd_H_v6"));
  const txDigest = part => hash(concat(Buffer.from("ZcashTxHash_"), branch), hash("ZTxIdHeadersHash", header), part, ...emptyPools);
  const signature = Buffer.from(secp256k1.sign(txDigest(spend), key, { lowS: true, prehash: false }).toDERRawBytes());
  const scriptSig = concat(field(concat(signature, hashType)), field(pub));
  const raw = concat(header, Buffer.from([1]), prevout, field(scriptSig), sequence, Buffer.from([outputs.length]),
                     outputBytes, Buffer.alloc(version === 5 ? 3 : 4));
  result = { hex: raw.toString("hex"), txid: txDigest(hash("ZTxIdTranspaHash", prev, seq, outs)).reverse().toString("hex") };
} else throw new Error("Unsupported pilot operation");
process.stdout.write(JSON.stringify(result));
