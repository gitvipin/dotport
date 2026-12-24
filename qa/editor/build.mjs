import {readFile, writeFile} from "node:fs/promises";
import {resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {gzipSync} from "node:zlib";
import {build} from "esbuild";

const cwd = fileURLToPath(new URL(".", import.meta.url));
const staticDir = resolve(cwd, "../../src/dotport/static");
const options = {
  absWorkingDir: cwd,
  entryPoints: ["codemirror.mjs"],
  outfile: resolve(staticDir, "codemirror.js"),
  bundle: true,
  write: false,
  format: "esm",
  target: ["es2022"],
  legalComments: "eof",
  banner: {js: "/* Bundled third-party editor; see THIRD_PARTY_NOTICES.md. */"},
};

const result = await build({...options, minify: true, metafile: true});
const paths = new Set();
for (const output of Object.values(result.metafile.outputs)) {
  for (const [input, {bytesInOutput}] of Object.entries(output.inputs)) {
    if (!input.startsWith("node_modules/") || !bytesInOutput) continue;
    const match = input.match(/^node_modules\/(?:@[^/]+\/)?[^/]+/);
    paths.add(match[0]);
  }
}

const inventory = [];
const licenses = [];
for (const path of [...paths].sort()) {
  const pkg = JSON.parse(await readFile(resolve(cwd, path, "package.json"), "utf8"));
  const license = await readFile(resolve(cwd, path, "LICENSE"), "utf8");
  if (pkg.license !== "MIT" || !license.includes("Permission is hereby granted")) {
    throw new Error(`Unreviewed license for ${pkg.name}`);
  }
  // Some published versions still reference the now-archived GitHub mirrors.
  const upstream = pkg.repository.url.replace(/^git\+/, "").replace(/\.git$/, "")
    .replace("https://github.com/codemirror/", "https://code.haverbeke.berlin/codemirror/")
    .replace("https://github.com/lezer-parser/", "https://code.haverbeke.berlin/lezer/");
  inventory.push(`| ${pkg.name} | ${pkg.version} | MIT | <${upstream}> |`);
  licenses.push([`## ${pkg.name} ${pkg.version}`, "", "```text", license.trimEnd(), "```", ""].join("\n"));
}

const notice = [
  "# Third-party editor notices",
  "",
  "DotPort's MIT license is separate from the following notices for the distributed CodeMirror browser bundle.",
  "Each bundled dependency uses the MIT license; its original copyright and full license text appear below.",
  "Build-only tools do not contribute code to the browser bundle.",
  "",
  "| Package | Version | License | Upstream |",
  "| --- | --- | --- | --- |",
  ...inventory,
  "",
  ...licenses,
].join("\n");
const minified = result.outputFiles[0].contents;
const unminified = (await build(options)).outputFiles[0].contents;
await writeFile(options.outfile, minified);
await writeFile(resolve(staticDir, "THIRD_PARTY_NOTICES.md"), notice);
console.log(`Editor bundle: ${unminified.length} bytes unminified, ${minified.length} bytes minified, ${gzipSync(minified, {level: 9}).length} bytes gzip`);
