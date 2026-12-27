// Start the Next.js standalone production server for local E2E tests.
//
// Next.js `output: "standalone"` does not include `.next/static` or `public`
// in `.next/standalone`; the Docker image copies them alongside `server.js`,
// and this script does the same before spawning the server locally.

import { cpSync, existsSync } from "node:fs";
import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(here, "..");
const standalone = path.join(webRoot, ".next", "standalone");

if (!existsSync(path.join(standalone, "server.js"))) {
  console.error(
    "[start-standalone] .next/standalone/server.js not found. Run `npm run build` first.",
  );
  process.exit(1);
}

for (const [from, to] of [
  [path.join(webRoot, ".next", "static"), path.join(standalone, ".next", "static")],
  [path.join(webRoot, "public"), path.join(standalone, "public")],
]) {
  if (existsSync(from)) {
    cpSync(from, to, { recursive: true, force: true });
  }
}

const child = spawn(process.execPath, [path.join(standalone, "server.js")], {
  cwd: standalone,
  stdio: "inherit",
  env: {
    ...process.env,
    NODE_ENV: "production",
    HOSTNAME: process.env.HOSTNAME || "127.0.0.1",
    PORT: process.env.PORT || "3000",
  },
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    if (!child.killed) child.kill(signal);
  });
}

child.on("exit", (code, signal) => {
  if (signal) process.kill(process.pid, signal);
  process.exit(code ?? 0);
});
