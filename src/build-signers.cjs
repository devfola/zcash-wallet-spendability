const path = require("node:path");
const fs = require("node:fs");
const root = path.resolve(__dirname, "..");
const js = path.join(root, "tools", "js", "node_modules");
const esbuild = require(path.join(js, "esbuild"));
const bin = path.join(root, "bin");
fs.mkdirSync(bin, { recursive: true });

async function build(name, source, alias, nodePaths) {
  const result = await esbuild.build({
    entryPoints: [path.join(root, "src", source)], outfile: path.join(bin, name + ".cjs"),
    absWorkingDir: root, bundle: true, minify: false, platform: "node", format: "cjs",
    target: "node22", nodePaths, alias, metafile: true, legalComments: "eof",
    // These optional native accelerators have JS fallbacks. None signs a Zcash input.
    external: ["bufferutil", "utf-8-validate", "secp256k1/bindings", "*.node"],
  });
  fs.writeFileSync(path.join(root, "tools",name + "-build.json"), JSON.stringify(result.metafile, null, 2));
}
async function main() {
  await build("funding", "funding.cjs", {}, [js]);
  const requested = process.argv.slice(2);
  for (const variant of requested.length ? requested : ["old", "fixed"]) {
    if (!["old", "fixed"].includes(variant)) throw new Error("Unknown signer revision");
    const upstream = path.join(root, "upstream", variant, "packages");
    const modules = path.join(upstream, "hdwallet-native", "node_modules");
    const forkPath = require.resolve("@shapeshiftoss/bitcoinjs-lib", {paths: [path.dirname(modules)]});
    let directory = path.dirname(forkPath);
    let forkManifest;
    while (directory !== path.dirname(directory)) {
      const manifest = path.join(directory, "package.json");
      if (fs.existsSync(manifest)) {
        const candidate = JSON.parse(fs.readFileSync(manifest, "utf8"));
        if (candidate.name === "@shapeshiftoss/bitcoinjs-lib") { forkManifest = candidate; break; }
      }
      directory = path.dirname(directory);
    }
    if (forkManifest?.version !== "7.0.0-shapeshift." + (variant === "old" ? "2" : "3")) {
      throw new Error("Unexpected frozen fork version: " + forkPath);
    }
    await build(variant, "native.cjs", {
      "pilot-native": path.join(upstream, "hdwallet-native/src/native.ts"),
      "@shapeshiftoss/hdwallet-core": path.join(upstream, "hdwallet-core/src/index.ts"),
    }, [modules, path.join(upstream, "hdwallet-core", "node_modules"), path.join(upstream, "..", "node_modules")]);
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
