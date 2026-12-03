import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  use: { baseURL: "http://127.0.0.1:8000" },
  webServer: {
    command: "uv run python tests/serve_demo.py",
    cwd: "..",
    url: "http://127.0.0.1:8000/healthz",
    reuseExistingServer: false,
  },
});
