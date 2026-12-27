// Copy MapLibre GL's self-hosted worker into /public.
//
// MapLibre GL JS 6 is ESM-only and resolves its worker relative to
// import.meta.url. Next.js rewrites import.meta.url to a bundled chunk, so the
// worker cannot be found unless we serve it ourselves and call
// maplibregl.setWorkerUrl() (see components/WeatherMap.tsx).
//
// Runs automatically via the predev/prebuild npm scripts.

import { copyFileSync, mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(here, "..");
const maplibreRoot = path.dirname(require.resolve("maplibre-gl/package.json"));
const source = path.join(maplibreRoot, "dist", "maplibre-gl-worker.mjs");
const targetDir = path.join(webRoot, "public");
const target = path.join(targetDir, "maplibre-gl-worker.mjs");

mkdirSync(targetDir, { recursive: true });
copyFileSync(source, target);
console.log(`[copy-maplibre-worker] copied worker to ${path.relative(webRoot, target)}`);
