import assert from "node:assert/strict"
import process from "node:process"
import { chromium, expect } from "@playwright/test"

const url = process.argv[2]
const browser = await chromium.launch()
try {
  const page = await browser.newPage()
  const errors = []
  const loaded = new Set()
  await page.route("**/*", (route) =>
    route
      .request()
      .url()
      .startsWith(url + "/")
      ? route.continue()
      : route.abort(),
  )
  page.on("pageerror", (error) => errors.push(error.message))
  page.on("requestfailed", (request) => errors.push(request.url()))
  page.on("response", (response) => {
    if (!response.ok() || !response.url().startsWith(url + "/")) errors.push(response.url())
    else loaded.add(response.request().resourceType())
  })
  const request = page.request
  const denied = await request.post(url + "/mcp")
  assert.equal(denied.status(), 401)
  assert.equal((await denied.json()).code, "UNAUTHORIZED")
  const foreign = await request.post(url + "/mcp", { headers: { Origin: "https://example.invalid" } })
  assert.equal(foreign.status(), 403)
  assert.equal((await foreign.json()).code, "INVALID_ORIGIN")
  assert.equal((await page.goto(url)).status(), 200)
  const headings = ["Overview", "Knowledge Base", "Ingestion", "Playground", "Traces", "Components", "Evaluation"]
  for (const [index, name] of headings.entries()) {
    await page.locator("nav a").nth(index).click()
    await expect(page.locator("h1")).toHaveText(name)
    await page.waitForLoadState("networkidle")
  }
  await expect(page.locator("nav svg").first()).toBeVisible()
  assert.deepEqual(errors, [])
  for (const kind of ["script", "stylesheet", "font", "fetch"]) assert.ok(loaded.has(kind), kind)
  process.stdout.write("Dashboard: 7 pages, " + [...loaded].join(", ") + ", denied missing token and wrong Origin\n")
} finally {
  await browser.close()
}
