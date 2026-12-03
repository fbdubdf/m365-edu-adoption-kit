// Read-only drift check between this plugin's OpenAPI (appPackage/apiSpecificationFile/
// openapi.yaml) and the spec Track A serves (../adoption-kit/openapi/openapi.yaml).
// Compares operationIds, parameters (in, enum, min, max, default), and response property
// names/types/nullability. Prints differences; exits 1 if the plugin uses something Track A
// does not provide.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as yaml from "js-yaml";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const mineFile = path.join(root, "appPackage/apiSpecificationFile/openapi.yaml");
const theirsFile = process.argv[2] || path.resolve(root, "../adoption-kit/openapi/openapi.yaml");
if (!fs.existsSync(theirsFile)) {
  console.log(`Track A spec not found at ${theirsFile}; skipping.`);
  process.exit(0);
}
const mine = yaml.load(fs.readFileSync(mineFile, "utf8"));
const theirs = yaml.load(fs.readFileSync(theirsFile, "utf8"));

const deref = (spec, obj) => {
  let o = obj;
  while (o && o.$ref) o = o.$ref.split("/").slice(1).reduce((a, k) => a[k], spec);
  return o;
};
const ops = (spec) => {
  const out = {};
  for (const [route, item] of Object.entries(spec.paths)) for (const [m, op] of Object.entries(item)) out[op.operationId] = { route, m, op };
  return out;
};
const params = (spec, op) =>
  Object.fromEntries((op.parameters || []).map((p) => deref(spec, p)).map((p) => [p.name, p]));
const props = (spec, schema, prefix = "") => {
  const s = deref(spec, schema);
  const out = {};
  if (!s) return out;
  if (s.type === "array") return props(spec, s.items, prefix + "[]");
  for (const [k, v0] of Object.entries(s.properties || {})) {
    const v = deref(spec, v0);
    out[prefix + k] = `${v.type}${v.nullable ? "|null" : ""}${v.enum ? " enum(" + v.enum.join(",") + ")" : ""}`;
    if (v.type === "object" || v.type === "array") Object.assign(out, props(spec, v, prefix + k + "."));
  }
  return out;
};

const blocking = [];
const info = [];
const A = ops(mine), B = ops(theirs);
for (const id of Object.keys(A)) {
  if (!B[id]) { blocking.push(`operation ${id} missing in Track A`); continue; }
  const a = A[id], b = B[id];
  if (a.route !== b.route || a.m !== b.m) blocking.push(`${id}: route ${a.m} ${a.route} vs ${b.m} ${b.route}`);
  const pa = params(mine, a.op), pb = params(theirs, b.op);
  for (const [n, p] of Object.entries(pa)) {
    const q = pb[n];
    if (!q) { blocking.push(`${id}: parameter ${n} not accepted by Track A`); continue; }
    for (const f of ["in", "required"]) if (p[f] !== q[f]) blocking.push(`${id}.${n}: ${f} ${p[f]} vs ${q[f]}`);
    for (const f of ["enum", "minimum", "maximum", "default", "type", "pattern"]) {
      const x = JSON.stringify(p.schema?.[f]), y = JSON.stringify(q.schema?.[f]);
      if (x !== y) (f === "default" || f === "pattern" ? info : blocking).push(`${id}.${n}.${f}: plugin ${x} vs TrackA ${y}`);
    }
  }
  for (const n of Object.keys(pb)) if (!pa[n]) info.push(`${id}: Track A also accepts parameter '${n}' (not exposed to Copilot)`);
  const ra = props(mine, a.op.responses["200"].content["application/json"].schema);
  const rb = props(theirs, b.op.responses["200"].content["application/json"].schema);
  for (const [k, t] of Object.entries(ra)) {
    if (!(k in rb)) blocking.push(`${id} 200: field ${k} missing in Track A`);
    else if (rb[k] !== t) blocking.push(`${id} 200: ${k} plugin '${t}' vs TrackA '${rb[k]}'`);
  }
  for (const k of Object.keys(rb)) if (!(k in ra)) info.push(`${id} 200: Track A returns extra field ${k}`);
  const ca = Object.keys(a.op.responses).sort().join(","), cb = Object.keys(b.op.responses).sort().join(",");
  if (ca !== cb) info.push(`${id}: response codes plugin [${ca}] vs TrackA [${cb}]`);
}
for (const id of Object.keys(B)) if (!A[id]) info.push(`Track A operation ${id} (${B[id].m.toUpperCase()} ${B[id].route}) is not exposed to Copilot`);

console.log(`Compared ${path.relative(root, mineFile)} with ${theirsFile}`);
for (const l of info) console.log(`  info  ${l}`);
for (const l of blocking) console.log(`  DRIFT ${l}`);
console.log(`Result: ${blocking.length} drift(s), ${info.length} note(s)`);
process.exit(blocking.length ? 1 : 0);
