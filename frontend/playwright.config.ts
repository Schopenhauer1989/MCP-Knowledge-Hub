import { defineConfig } from "@playwright/test"

const port = Number(process.env.DASHBOARD_TEST_PORT ?? 4173)
const baseURL = `http://127.0.0.1:${port}`

export default defineConfig({
  testDir: "./tests",
  use: { baseURL },
  webServer: {
    command: `pnpm build && pnpm exec vite preview --host 127.0.0.1 --strictPort --port ${port}`,
    url: baseURL,
  },
})
