import { startVitest } from "vitest/node";

// config:false avoids Vite's bundled config loader, which cannot enumerate the
// protected user-profile ancestor in this Windows workspace.
await startVitest(
  "test",
  [],
  {
    config: false,
    root: process.cwd(),
    run: true,
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
  { root: process.cwd() },
);
