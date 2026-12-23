import assert from "node:assert/strict"
import process from "node:process"
import { chromium, expect } from "@playwright/test"
import dashboard from "./tests/dashboard.json" with { type: "json" }

const japanese = dashboard.find(({ locale }) => locale === "ja")
const url = process.argv[2]
const browser = await chromium.launch()
try {
  const page = await browser.newPage({ locale: "ja-JP" })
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
    if (response.url() === url + "/api/v1/traces/missing" && response.status() === 404) return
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
  const language = page.getByRole("complementary").getByRole("combobox")
  const nav = page.getByRole("navigation").getByRole("link")
  await expect(language).toHaveValue("en")
  await expect(page.locator("h1")).toHaveText("Overview")
  for (const index of dashboard[0].pages.keys()) {
    await nav.nth(index).click()
    for (const { locale, pages } of dashboard) {
      await language.selectOption(locale)
      await expect(nav).toHaveText(pages)
      await expect(page.locator("h1")).toHaveText(pages[index])
    }
    await expect(page.getByRole("status")).toHaveCount(0)
  }
  await expect(page.locator("nav svg").first()).toBeVisible()
  await page.reload()
  await expect(language).toHaveValue("ja")
  await expect(page.locator("h1")).toHaveText("評価")
  await page.waitForLoadState("networkidle")

  await language.selectOption("en")
  await page.getByRole("link", { name: "Knowledge Base" }).click()
  const guide = page.getByRole("button", { name: /guide\.md/ })
  await expect(guide).toBeVisible()
  await page.locator("main header select").selectOption("demo")
  await guide.click()
  const version = await page
    .locator("article dl div")
    .filter({ has: page.getByText("Version", { exact: true }) })
    .locator("dd")
    .innerText()
  assert.match(version, /^[a-f0-9]{64}$/)
  await expect(page.getByRole("status")).toHaveCount(0)

  await page.getByRole("link", { name: "Playground" }).click()
  await page.locator('select[name="collection"]').selectOption("demo")
  const query = "超时重试次数"
  await page.getByLabel("Query").fill(query)
  await language.selectOption("ja")
  await expect(page.getByLabel(japanese.query)).toHaveValue(query)
  let searches = 0
  const release = Promise.withResolvers()
  await page.route(url + "/api/v1/search", async (route) => {
    searches++
    await release.promise
    await route.continue()
  })
  await page.getByRole("button", { name: japanese.run }).click()
  for (const { locale, searching } of dashboard) {
    await language.selectOption(locale)
    await expect(page.getByRole("button", { name: searching })).toBeDisabled()
  }
  release.resolve()
  const link = page.getByRole("main").getByRole("link")
  const href = await link.getAttribute("href")
  assert.match(href, /^#\/traces\/.+/)
  const quote = page.getByRole("blockquote").first()
  await expect(quote).toContainText("演示服务发生超时时最多重试两次。")
  const passage = await quote.innerText()
  for (const { locale, query: label } of dashboard) {
    await language.selectOption(locale)
    await expect(page.getByLabel(label)).toHaveValue(query)
    await expect(link).toHaveAttribute("href", href)
    await expect(quote).toHaveText(passage)
  }
  assert.equal(searches, 1)
  await link.click()
  await page.getByRole("button", { name: japanese.citation, exact: true }).click()
  for (const { locale, citation, detail } of dashboard) {
    await language.selectOption(locale)
    await expect(page.locator("h1")).toHaveText(detail)
    await expect(page.locator("main header code")).toHaveText(href.split("/").at(-1))
    await expect(page.getByRole("button", { name: citation, exact: true })).toHaveAttribute("aria-expanded", "true")
    await expect(page.getByText(version, { exact: true })).toBeVisible()
    await expect(quote).toHaveText(passage)
    await expect(page.getByText("[12, 18)", { exact: true })).toBeVisible()
    await expect(page.getByText("[19, 49)", { exact: true })).toBeVisible()
  }
  await page.goto(url + "/#/traces/missing")
  for (const { locale, missing } of dashboard) {
    await language.selectOption(locale)
    await expect(page.getByRole("alert")).toContainText(missing)
    await expect(page.getByRole("alert")).toContainText("TRACE_NOT_FOUND")
  }
  process.stdout.write(`Chromium ${browser.version()} en/zh-CN/ja: ${href}, guide.md ${version}, TRACE_NOT_FOUND\n`)
  assert.deepEqual(errors, [])
  for (const kind of ["script", "stylesheet", "font", "fetch"]) assert.ok(loaded.has(kind), kind)
  process.stdout.write("Dashboard: 7 pages, " + [...loaded].join(", ") + ", denied missing token and wrong Origin\n")
} finally {
  await browser.close()
}
