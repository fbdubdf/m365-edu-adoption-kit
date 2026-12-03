// Generates appPackage/color.png (192x192) and appPackage/outline.png (32x32).
// Uses sharp from the sibling pixel-plaza project so this repo does not need a native dependency.
// Override with SHARP_PATH=/path/to/node_modules/sharp if needed.
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const appPackage = path.resolve(here, "..", "appPackage");
const sharpPath =
  process.env.SHARP_PATH ||
  "node_modules/sharp";
const require = createRequire(import.meta.url);
const sharp = require(sharpPath);

// Color icon: full-bleed brand background, white glyph kept inside the
// central 120x120 "safe" area (Teams app icon guidance).
// Glyph = three rising bars + an upward trend arrow (adoption growing).
const color = `
<svg xmlns="http://www.w3.org/2000/svg" width="192" height="192" viewBox="0 0 192 192">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#2563EB"/>
      <stop offset="1" stop-color="#0E7490"/>
    </linearGradient>
  </defs>
  <rect width="192" height="192" fill="url(#bg)"/>
  <g fill="#FFFFFF">
    <rect x="44"  y="112" width="24" height="36" rx="5"/>
    <rect x="84"  y="92"  width="24" height="56" rx="5"/>
    <rect x="124" y="70"  width="24" height="78" rx="5"/>
  </g>
  <g fill="none" stroke="#FDE68A" stroke-width="9" stroke-linecap="round" stroke-linejoin="round">
    <polyline points="46,92 80,66 104,78 140,46"/>
    <polyline points="118,44 142,44 142,68"/>
  </g>
</svg>`;

// Outline icon: 32x32, white on transparent only (Teams requirement).
const outline = `
<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">
  <g fill="#FFFFFF">
    <rect x="5"  y="19" width="5" height="9" rx="1"/>
    <rect x="13" y="15" width="5" height="13" rx="1"/>
    <rect x="21" y="11" width="5" height="17" rx="1"/>
  </g>
  <g fill="none" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
    <polyline points="5,14 12,9 17,11 25,4"/>
    <polyline points="20,4 25,4 25,9"/>
  </g>
</svg>`;

await sharp(Buffer.from(color)).png().toFile(path.join(appPackage, "color.png"));
await sharp(Buffer.from(outline)).png().toFile(path.join(appPackage, "outline.png"));

for (const f of ["color.png", "outline.png"]) {
  const m = await sharp(path.join(appPackage, f)).metadata();
  console.log(`${f}: ${m.width}x${m.height} ${m.channels}ch hasAlpha=${m.hasAlpha}`);
}
