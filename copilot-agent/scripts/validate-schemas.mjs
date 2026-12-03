// Offline validation of the agent package against the official JSON schemas plus the
// documented limits that JSON Schema cannot express.
//
//   node scripts/validate-schemas.mjs            # use cached schemas in ./schemas
//   node scripts/validate-schemas.mjs --refresh  # re-download schemas first (needs network)
//
// Checks
//  1. declarativeAgent.json  vs DA v1.9 schema   (after $[file()] and ${{ENV}} resolution)
//  2. ai-plugin.json, ai-plugin.apikey.json vs plugin v2.4 schema
//  3. manifest.json          vs Teams/M365 app manifest v1.30 schema
//  4. The same three files inside appPackage/build/appPackage.dev.zip (what actually ships)
//  5. Adaptive Card templates vs Adaptive Card 1.5 schema, raw and after templating with
//     sample API responses; no Action.OpenUrl / Action.ToggleVisibility in templates
//  6. Doc-only limits: instructions <= 8000 chars, <= 12 starters, 1-10 actions,
//     WebSearch <= 4 sites with <= 2 path segments and no query, plugin field lengths,
//     function names == OpenAPI operationIds
//  7. OpenAPI plugin restrictions: no oneOf/anyOf/allOf, flat (primitive) parameters,
//     operationId + description + 200 response on each operation, A<->B contract shape
//  8. Sample API responses vs the OpenAPI response schemas
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import * as yaml from "js-yaml";
import Ajv04 from "ajv-draft-04";
import Ajv from "ajv";
import addFormats from "ajv-formats";

const require = createRequire(import.meta.url);
const ACData = require("adaptivecards-templating");
const draft06 = require("ajv/dist/refs/json-schema-draft-06.json");

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const pkg = path.join(root, "appPackage");
const schemaDir = path.join(root, "schemas");

const SCHEMAS = {
  da: {
    url: "https://developer.microsoft.com/json-schemas/copilot/declarative-agent/v1.9/schema.json",
    file: "declarativeAgent.v1.9.schema.json",
  },
  plugin: {
    url: "https://developer.microsoft.com/json-schemas/copilot/plugin/v2.4/schema.json",
    file: "plugin.v2.4.schema.json",
  },
  teams: {
    url: "https://developer.microsoft.com/json-schemas/teams/v1.30/MicrosoftTeams.schema.json",
    file: "MicrosoftTeams.v1.30.schema.json",
  },
  card: {
    // adaptivecards.io serves only the latest schema; the versioned 1.5.0 file lives in the
    // official repo (microsoft/AdaptiveCards, schemas/1.5.0/adaptive-card.json).
    url: "https://raw.githubusercontent.com/microsoft/AdaptiveCards/main/schemas/1.5.0/adaptive-card.json",
    file: "adaptive-card.1.5.0.json",
  },
};

let failures = 0;
let passes = 0;
const ok = (msg) => { passes++; console.log(`  PASS ${msg}`); };
const fail = (msg, details) => {
  failures++;
  console.log(`  FAIL ${msg}`);
  if (details) for (const d of [].concat(details)) console.log(`       - ${d}`);
};
const check = (cond, msg, details) => (cond ? ok(msg) : fail(msg, details));

async function refresh() {
  for (const s of Object.values(SCHEMAS)) {
    const res = await fetch(s.url);
    if (!res.ok) throw new Error(`${s.url} -> HTTP ${res.status}`);
    fs.writeFileSync(path.join(schemaDir, s.file), await res.text());
    console.log(`refreshed ${s.file} <- ${s.url}`);
  }
}

const loadSchema = (k) => {
  // Teams schema has a known "\a" escape that is invalid for JS regex (the toolkit applies
  // the same workaround: microsoft-teams-app-schema issue 190).
  const text = fs.readFileSync(path.join(schemaDir, SCHEMAS[k].file), "utf8").replace(/\\a/g, "\\x07");
  return JSON.parse(text);
};

function readEnv(name) {
  const env = {};
  for (const line of fs.readFileSync(path.join(root, "env", `.env.${name}`), "utf8").split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$/);
    if (m) env[m[1]] = m[2];
  }
  return env;
}

// Mirrors what `atk package` does: substitute ${{VAR}} and inline $[file('x')].
function resolveToolkitPlaceholders(text, env, baseDir, { strictEnv = true } = {}) {
  let out = text.replace(/\$\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g, (m, v) => {
    if (env[v] === undefined || (strictEnv && env[v] === "")) {
      if (strictEnv) fail(`environment variable ${v} is set`, `missing in env/.env.dev`);
      return env[v] ?? "";
    }
    return env[v];
  });
  out = out.replace(/"\$\[file\('([^']+)'\)\]"/g, (m, f) =>
    JSON.stringify(fs.readFileSync(path.join(baseDir, f), "utf8")),
  );
  return out;
}

function compile(ajv, schema, label) {
  try {
    return ajv.compile(schema);
  } catch (e) {
    fail(`compile ${label} schema`, e.message);
    return null;
  }
}

function validateWith(validate, data, label) {
  if (!validate) return;
  const valid = validate(data);
  check(valid, label, (validate.errors || []).map((e) => `${e.instancePath || "/"} ${e.message} ${JSON.stringify(e.params)}`));
}

function walk(node, visit, p = "$") {
  visit(node, p);
  if (Array.isArray(node)) node.forEach((v, i) => walk(v, visit, `${p}[${i}]`));
  else if (node && typeof node === "object") for (const [k, v] of Object.entries(node)) walk(v, visit, `${p}.${k}`);
}

async function main() {
  if (process.argv.includes("--refresh")) await refresh();
  const env = readEnv("dev");

  const ajv04 = new Ajv04({ allErrors: true, strict: false });
  addFormats(ajv04);
  const vDA = compile(ajv04, loadSchema("da"), "declarative agent v1.9");
  const vPlugin = compile(ajv04, loadSchema("plugin"), "plugin v2.4");
  const vTeams = compile(ajv04, loadSchema("teams"), "Teams manifest v1.30");

  const ajvCard = new Ajv({ allErrors: true, strict: false, validateSchema: false });
  addFormats(ajvCard);
  ajvCard.addMetaSchema(draft06);
  const cardSchema = loadSchema("card");
  delete cardSchema.id; // draft-06 "id" is informational here; avoid ajv id handling
  const vCard = compile(ajvCard, cardSchema, "Adaptive Card 1.5");

  // ---- 1-3: source files -------------------------------------------------------------
  console.log("\n[1-3] Source manifests vs official schemas (placeholders resolved like atk package)");
  const readResolved = (f) => JSON.parse(resolveToolkitPlaceholders(fs.readFileSync(path.join(pkg, f), "utf8"), env, pkg));
  const manifest = readResolved("manifest.json");
  const da = readResolved("declarativeAgent.json");
  const plugin = readResolved("ai-plugin.json");
  const pluginKey = JSON.parse(
    resolveToolkitPlaceholders(fs.readFileSync(path.join(pkg, "ai-plugin.apikey.json"), "utf8"),
      { ...env, ADOPTIONAPI_KEY_REGISTRATION_ID: env.ADOPTIONAPI_KEY_REGISTRATION_ID || "PLACEHOLDER_REGISTRATION_ID" }, pkg),
  );
  validateWith(vTeams, manifest, "manifest.json matches Teams app manifest v1.30 schema");
  validateWith(vDA, da, "declarativeAgent.json matches declarative agent v1.9 schema");
  validateWith(vPlugin, plugin, "ai-plugin.json matches plugin manifest v2.4 schema");
  validateWith(vPlugin, pluginKey, "ai-plugin.apikey.json matches plugin manifest v2.4 schema");

  // ---- 4: built zip ---------------------------------------------------------------------
  console.log("\n[4] Files inside appPackage/build/appPackage.dev.zip");
  const zip = path.join(pkg, "build", "appPackage.dev.zip");
  if (!fs.existsSync(zip)) {
    fail("appPackage/build/appPackage.dev.zip exists (run `npx atk package --env dev` first)");
  } else {
    const unz = (name) => JSON.parse(execFileSync("unzip", ["-p", zip, name], { encoding: "utf8" }));
    const listing = execFileSync("unzip", ["-Z1", zip], { encoding: "utf8" }).trim().split("\n");
    const expected = ["manifest.json", "declarativeAgent.json", "ai-plugin.json", "apiSpecificationFile/openapi.yaml", "color.png", "outline.png"];
    check(expected.every((f) => listing.includes(f)), `zip contains ${expected.join(", ")}`, `zip has: ${listing.join(", ")}`);
    const zm = unz("manifest.json"), zd = unz("declarativeAgent.json"), zp = unz("ai-plugin.json");
    validateWith(vTeams, zm, "zip manifest.json matches v1.30 schema");
    validateWith(vDA, zd, "zip declarativeAgent.json matches v1.9 schema");
    validateWith(vPlugin, zp, "zip ai-plugin.json matches v2.4 schema");
    check(!/\$\{\{|\$\[file\(/.test(JSON.stringify([zm, zd, zp])), "no unresolved ${{ }} or $[file()] placeholders in the zip");
    check(zd.instructions === fs.readFileSync(path.join(pkg, "instruction.txt"), "utf8"), "zip instructions equal appPackage/instruction.txt");
  }

  // ---- 5: Adaptive Card templates ----------------------------------------------------
  console.log("\n[5] Adaptive Card response templates (Adaptive Card 1.5)");
  const samples = {
    listSchools: JSON.parse(fs.readFileSync(path.join(root, "tests/fixtures/schools.sample.json"), "utf8")),
    listInsights: JSON.parse(fs.readFileSync(path.join(root, "tests/fixtures/insights.sample.json"), "utf8")),
  };
  for (const fn of plugin.functions) {
    const rs = fn.capabilities?.response_semantics;
    if (!rs?.static_template) continue;
    const tplPath = rs.static_template.file;
    const tpl = tplPath ? JSON.parse(fs.readFileSync(path.join(pkg, tplPath), "utf8")) : rs.static_template;
    check(tpl.version === "1.5", `${fn.name} template declares version 1.5`);
    // The official schema sets additionalProperties:false, so templating-language keys
    // ($data, $when) are rejected on the raw template. Strip only those keys for the
    // structural check; the expanded cards below are validated untouched.
    const stripped = JSON.parse(JSON.stringify(tpl), (k, v) => (k === "$data" || k === "$when" ? undefined : v));
    validateWith(vCard, stripped, `${fn.name} template (templating keys $data/$when removed) matches Adaptive Card 1.5 schema`);
    const banned = [];
    walk(tpl, (n, p) => {
      if (n && typeof n === "object" && ["Action.OpenUrl", "Action.ToggleVisibility"].includes(n.type)) banned.push(`${p}: ${n.type}`);
    });
    check(banned.length === 0, `${fn.name} template has no Action.OpenUrl/ToggleVisibility (unsupported in response semantics)`, banned);
    check(rs.data_path === "$.items", `${fn.name} data_path is $.items`);
    const items = samples[fn.name]?.items || [];
    items.forEach((item, i) => {
      const card = new ACData.Template(tpl).expand({ $root: item });
      validateWith(vCard, card, `${fn.name} template expanded with sample item ${i} (${item.schoolId || item.type}) matches schema`);
      const leftovers = JSON.stringify(card).match(/\$\{[^}]*\}/g);
      check(!leftovers, `${fn.name} sample item ${i}: every template expression resolved`, leftovers || []);
      fs.mkdirSync(path.join(root, "tests/out"), { recursive: true });
      fs.writeFileSync(path.join(root, `tests/out/${fn.name}.${i}.card.json`), JSON.stringify(card, null, 2));
    });
  }

  // ---- 6: limits that are documented but not in the JSON schemas ---------------------
  console.log("\n[6] Documented limits not expressed in the JSON schemas");
  check(da.instructions.length <= 8000, `instructions length ${da.instructions.length} <= 8000`);
  check(da.name.length <= 100, `agent name length ${da.name.length} <= 100`);
  check(da.description.length <= 1000, `agent description length ${da.description.length} <= 1000`);
  const cs = da.conversation_starters || [];
  check(cs.length >= 6 && cs.length <= 8, `conversation starters: ${cs.length} (task: 6-8, schema max 12)`);
  const titles = cs.map((c) => c.title);
  check(new Set(titles).size === titles.length, "conversation starter titles are unique");
  check(da.actions.length >= 1 && da.actions.length <= 10, `actions: ${da.actions.length} (1-10)`);
  check(da.disclaimer.text.length <= 500, `disclaimer length ${da.disclaimer.text.length} <= 500`);
  const ws = da.capabilities.find((c) => c.name === "WebSearch");
  check(ws && ws.sites.length <= 4, `WebSearch sites: ${ws?.sites.length} (max 4)`);
  for (const s of ws?.sites || []) {
    const u = new URL(s.url);
    const segs = u.pathname.split("/").filter(Boolean);
    check(u.protocol === "https:" && segs.length <= 2 && !u.search,
      `site ${s.url}: https, ${segs.length} path segment(s) <= 2, no query`);
    check(["adoption.microsoft.com", "learn.microsoft.com"].includes(u.hostname), `site ${s.url} is on adoption/learn.microsoft.com`);
  }
  const capNames = da.capabilities.map((c) => c.name);
  check(new Set(capNames).size === capNames.length, "at most one capability of each type");
  for (const p of [plugin, pluginKey]) {
    const tag = p === plugin ? "ai-plugin.json" : "ai-plugin.apikey.json";
    check(p.name_for_human.length <= 20, `${tag} name_for_human length ${p.name_for_human.length} <= 20`);
    check(p.description_for_human.length <= 100, `${tag} description_for_human length ${p.description_for_human.length} <= 100`);
    check(p.description_for_model.length <= 2048, `${tag} description_for_model length ${p.description_for_model.length} <= 2048`);
    check(/^[A-Za-z0-9]+$/.test(p.namespace), `${tag} namespace "${p.namespace}" is alphanumeric (doc regex)`);
  }
  check(pluginKey.runtimes[0].auth.type === "ApiKeyPluginVault" && !!pluginKey.runtimes[0].auth.reference_id,
    "ai-plugin.apikey.json uses ApiKeyPluginVault with a reference_id (no secret in manifest)");
  check(plugin.runtimes[0].auth.type === "None", "ai-plugin.json uses auth None (public synthetic demo)");
  check(manifest.name.short.length <= 30, `manifest name.short length ${manifest.name.short.length} <= 30`);
  check(manifest.description.short.length <= 80, `manifest description.short length ${manifest.description.short.length} <= 80`);
  check(manifest.description.full.length <= 4000, `manifest description.full length ${manifest.description.full.length} <= 4000`);

  // ---- 7: OpenAPI restrictions and contract ------------------------------------------
  console.log("\n[7] OpenAPI document vs Copilot plugin restrictions and the PLAN.md A<->B contract");
  for (const specFile of ["openapi.yaml", "openapi.apikey.yaml"]) {
    const spec = yaml.load(fs.readFileSync(path.join(pkg, "apiSpecificationFile", specFile), "utf8"));
    check(spec.openapi === "3.0.3", `${specFile}: openapi 3.0.3`);
    check(spec.servers?.[0]?.url === "https://adoption.example.com", `${specFile}: server https://adoption.example.com`);
    const poly = [];
    walk(spec, (n, p) => {
      if (n && typeof n === "object" && !Array.isArray(n)) for (const k of ["oneOf", "anyOf", "allOf", "not"]) if (k in n) poly.push(`${p}.${k}`);
    });
    check(poly.length === 0, `${specFile}: no oneOf/anyOf/allOf/not`, poly);
    const ops = [];
    for (const [route, item] of Object.entries(spec.paths)) {
      for (const [method, op] of Object.entries(item)) {
        ops.push(op.operationId);
        const resolveParam = (prm) => (prm.$ref ? prm.$ref.split("/").reduce((o, k) => (k === "#" ? spec : o[k]), null) : prm);
        const params = (op.parameters || []).map(resolveParam);
        const nested = params.filter((prm) => !["string", "integer", "number", "boolean"].includes(prm.schema?.type));
        check(method === "get" && !op.requestBody, `${specFile} ${op.operationId}: GET without request body`);
        check(!!op.operationId && !!op.description && !!op.responses?.["200"], `${specFile} ${op.operationId}: operationId, description, 200 response`);
        check(nested.length === 0 && params.every((prm) => prm.description), `${specFile} ${op.operationId}: flat primitive parameters, each described`, nested.map((n) => n.name));
        check(op["x-openai-isConsequential"] === false, `${specFile} ${op.operationId}: x-openai-isConsequential false (no confirmation for GET)`);
      }
    }
    check(JSON.stringify(ops.sort()) === JSON.stringify(["getSchool", "getSummary", "listInsights", "listSchools"]),
      `${specFile}: operationIds are exactly getSummary, listSchools, getSchool, listInsights`, ops);
    if (specFile === "openapi.yaml") {
      // Contract from docs/PLAN.md
      const paramsOf = (route) => Object.fromEntries((spec.paths[route].get.parameters || []).map((prm) => {
        const r = prm.$ref ? spec.components.parameters[prm.$ref.split("/").pop()] : prm;
        return [r.name, r];
      }));
      const s = paramsOf("/api/v1/schools");
      const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
      check(eq(paramsOf("/api/v1/summary").period.schema.enum, ["D7", "D28", "D90", "D180"]), "contract: period enum D7, D28, D90, D180");
      check(eq(s.level.schema.enum, ["all", "elementary", "middle", "high"]), "contract: level enum");
      check(eq(s.status.schema.enum, ["all", "leading", "growing", "stalled", "not_started"]), "contract: status enum");
      check(eq(s.sort.schema.enum, ["activeRate", "habitualRate", "trendDelta", "name"]), "contract: sort enum");
      check(eq(s.order.schema.enum, ["asc", "desc"]), "contract: order enum");
      check(s.limit.schema.minimum === 1 && s.limit.schema.maximum === 50, "contract: schools limit 1..50");
      const il = paramsOf("/api/v1/insights").limit.schema;
      check(il.minimum === 1 && il.maximum === 20, "contract: insights limit 1..20");
      const sc = spec.components.schemas;
      check(eq(Object.keys(sc.Summary.properties), ["district", "period", "generatedAt", "dataMode", "schoolCount", "licensedUsers", "activeUsers", "activeRate", "habitualRate", "promptsPerActiveUser", "weekOverWeekDelta", "kAnonymity"]), "contract: summary fields");
      check(eq(Object.keys(sc.School.properties), ["schoolId", "name", "level", "licensedUsers", "activeRate", "habitualRate", "promptsPerActiveUser", "trendDelta", "status", "suppressed"]), "contract: school item fields");
      check(eq(Object.keys(sc.AppBreadth.properties), ["word", "excel", "powerpoint", "outlook", "teams", "onenote"]), "contract: appBreadth keys");
      check(eq(Object.keys(sc.Insight.properties), ["type", "schoolIds", "title_ko", "detail_ko", "action_ko"]), "contract: insight fields");
      check(eq(sc.Insight.properties.type.enum, ["stalled", "champion", "training_gap", "not_started"]), "contract: insight type enum");
      check(eq(Object.keys(sc.Error.properties), ["error", "code"]), "contract: error {error, code}");
      const detailKeys = Object.keys(sc.SchoolDetail.properties);
      check(Object.keys(sc.School.properties).every((k) => detailKeys.includes(k)) && ["appBreadth", "weekly", "recommendations_ko"].every((k) => detailKeys.includes(k)), "contract: school detail = item fields + appBreadth, weekly, recommendations_ko");

      // ---- 8: sample responses vs OpenAPI response schemas ---------------------------
      console.log("\n[8] Sample API responses vs OpenAPI response schemas");
      const ajvOas = new Ajv({ allErrors: true, strict: false });
      addFormats(ajvOas);
      ajvOas.addSchema({ $id: "oas", components: spec.components });
      const v = (name) => ajvOas.compile({ $ref: `oas#/components/schemas/${name}` });
      validateWith(v("SchoolList"), samples.listSchools, "tests/fixtures/schools.sample.json matches SchoolList");
      validateWith(v("InsightList"), samples.listInsights, "tests/fixtures/insights.sample.json matches InsightList");
    }
  }
  check(eq2(plugin.functions.map((f) => f.name).sort(), ["getSchool", "getSummary", "listInsights", "listSchools"]),
    "plugin function names match OpenAPI operationIds");

  console.log(`\nResult: ${passes} passed, ${failures} failed`);
  process.exit(failures ? 1 : 0);
}
const eq2 = (a, b) => JSON.stringify(a) === JSON.stringify(b);

main().catch((e) => {
  console.error(e);
  process.exit(2);
});
