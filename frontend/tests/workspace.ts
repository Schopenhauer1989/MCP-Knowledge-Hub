import { spawn } from "node:child_process"
import { once } from "node:events"
import { createInterface } from "node:readline"
import { expect, test as base, type Page } from "@playwright/test"
import type { Schema } from "../src/resource"

type Workspace = { url: string; command: (action: string) => Promise<string> }
export const test = base.extend<{ model: boolean; api: string; workspace: Workspace }>({
  model: [false, { option: true }],
  api: async ({ workspace }, use) => use(workspace.url),
  workspace: async ({ page, model }, use) => {
    const hub = spawn("uv", ["run", "--locked", "python", "-m", "tests.dashboard", ...(model ? ["--model"] : [])], {
      cwd: "..",
      env: Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith("MKH__"))),
      stdio: ["pipe", "pipe", "inherit"],
    })
    const done = once(hub, "exit")
    const lines = createInterface({ input: hub.stdout })[Symbol.asyncIterator]()
    try {
      const api = (await lines.next()).value
      const origin = new URL(api).origin
      await page.route(
        (url) => url.pathname === "/",
        (route) => route.fulfill({ path: "dist/index.html" }),
      )
      await page.route("**/assets/*", (route) =>
        route.fulfill({ path: "dist" + new URL(route.request().url()).pathname }),
      )
      await page.goto(origin + "/#/evaluation")
      await page.getByRole("navigation").waitFor()
      await use({
        url: api,
        command: async (action) => {
          hub.stdin.write(action + "\n")
          const reply = await lines.next()
          if (reply.done) throw Error("workspace closed")
          return reply.value
        },
      })
    } finally {
      hub.stdin.end()
      expect((await done)[0]).toBe(0)
    }
  },
})

export async function upload(page: Page, api: string, documents: Record<string, string>) {
  const files = Object.entries(documents).map(([name, text]) => ({
    name,
    content_base64: Buffer.from(text).toString("base64"),
  }))
  const submitted = await page.request.post(api + "ingestions", {
    headers: { Origin: new URL(api).origin },
    data: { collection: "demo", files },
  })
  const { job_id } = await submitted.json()
  await expect
    .poll(async () => (await (await page.request.get(api + "jobs/" + job_id)).json()).status)
    .toBe("succeeded")
  const docs: Schema["DocumentSummary"][] = await (await page.request.get(api + "documents")).json()
  return docs
}
