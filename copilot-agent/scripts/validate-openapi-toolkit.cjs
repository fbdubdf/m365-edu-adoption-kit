// Runs the Microsoft 365 Agents Toolkit's own OpenAPI checker for declarative-agent API
// plugins (the code path `atk new/add action` uses before generating a plugin). This is an
// internal module of @microsoft/teamsfx-core, so the require path may move between CLI
// releases; it was verified against @microsoft/m365agentstoolkit-cli 1.1.18.
const path = require("node:path");

const core = path.join(__dirname, "..", "node_modules", "@microsoft", "teamsfx-core", "build", "common", "daSpecParser.js");
const { validateOpenAPISpec, listAPIInfo } = require(core);
const { ValidationStatus } = require(path.join(__dirname, "..", "node_modules", "@microsoft", "m365-spec-parser"));
// Note: the first run downloads the Kiota binary from GitHub into
// node_modules/@microsoft/kiota/dist/cjs/.kiotabin; later runs work offline.

(async () => {
  let failed = 0;
  for (const f of ["openapi.yaml", "openapi.apikey.yaml"]) {
    const spec = path.join(__dirname, "..", "appPackage", "apiSpecificationFile", f);
    const res = await validateOpenAPISpec(spec);
    const info = await listAPIInfo(spec);
    console.log(`${f}: status=${ValidationStatus[res.status]} errors=${res.errors.length} warnings=${res.warnings.length} validAPIs=${info.validAPICount}/${info.allAPICount}`);
    for (const e of res.errors) console.log(`  error: ${e.type} ${e.content} ${JSON.stringify(e.data || "")}`);
    for (const w of res.warnings) console.log(`  warning: ${w.type} ${w.content}`);
    for (const a of info.APIs) console.log(`  ${a.isValid ? "ok " : "BAD"} ${a.api} ${a.reason?.length ? JSON.stringify(a.reason) : ""}`);
    if (res.status === ValidationStatus.Error || res.errors.length || info.validAPICount !== info.allAPICount) failed++;
  }
  process.exit(failed ? 1 : 0);
})().catch((e) => {
  console.error(e);
  process.exit(2);
});
