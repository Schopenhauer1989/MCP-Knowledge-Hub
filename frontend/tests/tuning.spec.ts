import { readFile } from "node:fs/promises"
import { expect, type Page } from "@playwright/test"
import type { Schema } from "../src/resource"
import { sidebarLanguage } from "./language"
import { test, upload } from "./workspace"

async function candidate(page: Page, api: string, query: string, ranges: Schema["Read"][] = []) {
  async function post(path: string, data: unknown) {
    const response = await page.request.post(api + path, { headers: { Origin: new URL(api).origin }, data })
    expect(response.ok(), await response.text()).toBeTruthy()
    return response.json()
  }
  const search = await post("search", { collection: "demo", query: "hello" })
  const feedback = await post(
    "traces/" + search.trace_id + "/feedback",
    ranges.length ? { kind: "missing", ranges } : { kind: "no_answer" },
  )
  const path = "feedback/" + feedback.feedback_id + "/candidate"
  const draft = { query, filters: {} }
  const preview = await post(path, draft)
  const saved = await post(path, { ...draft, confirm: preview.confirmation })
  return { id: saved.candidate_id as string, trace: search.trace_id as string }
}

async function approve(page: Page, id: string) {
  const queue = page.getByLabel("Review queue")
  await queue.selectOption(id)
  const review = page.getByRole("region", { name: "Review questions" })
  await expect(review.getByText(new RegExp(id + " · v"))).toBeVisible()
  await review.getByRole("checkbox").first().waitFor()
  for (const check of await review.getByRole("checkbox").all()) await check.check()
  await review.getByRole("button", { name: "Approve" }).click()
  await expect(review.getByRole("status")).toHaveText("Approved")
}

async function run(page: Page, api: string) {
  const result = page.waitForResponse(
    (response) => response.url().startsWith(api + "evaluations/") && !response.url().endsWith("/diagnosis"),
  )
  await page.getByRole("button", { name: "Evaluate tuning set" }).click()
  const report: Schema["Report"] = await (await result).json()
  await expect(page.getByText(report.dataset_hash, { exact: true })).toBeVisible()
  return report
}

test("M9-12 · full personal run excludes stale and pending questions and keeps unanswerable out of the positive denominator", async ({
  page,
  api,
}) => {
  test.setTimeout(60000)
  await upload(page, api, { "guide.txt": "hello" })
  const stale = await candidate(page, api, "Stale")
  const review = page.getByRole("button", { name: "Review questions" })
  await review.click()
  await approve(page, stale.id)
  await review.click()
  await upload(page, api, { "extra.txt": "other" })
  const current = await candidate(page, api, "Unanswerable")
  const pending = await candidate(page, api, "Pending")
  await page.getByRole("button", { name: "Personal tuning set" }).click()
  const panel = page.getByRole("region", { name: "Personal tuning set" })
  await expect(panel).toContainText("Usable questions · 0")
  await review.click()
  await approve(page, current.id)
  await review.click()
  await expect(panel).toContainText("Usable questions · 1")
  await expect(page.getByText(/Review scope changed/)).toContainText(stale.id)
  const report = await run(page, api)
  expect(report.total).toBe(3)
  expect(report.quality_exclusions).toEqual({ [current.id]: "unanswerable" })
  expect(report.issues.map((i) => [i.case_id, i.reason])).toEqual(
    expect.arrayContaining([
      [stale.id, "scope_changed"],
      [pending.id, "pending"],
    ]),
  )
  expect(report.metrics["custom.context.evidence.full_hit_rate"].n_valid).toBe(0)
  expect(report.metrics["custom.answer.abstention_rate"].n_valid).toBe(0)
  await sidebarLanguage(page).selectOption("zh-CN")
  await expect(page.getByText(report.snapshot_id, { exact: true })).toBeVisible()
  await expect(page.getByText(/scope_changed/).last()).toContainText("审核范围已变更")
})

test("M9-12 · AC33 · reviewed subset keeps one run and the same evidence across languages and CLI", async ({
  page,
  api,
  workspace,
}) => {
  test.setTimeout(60000)
  await page.setViewportSize({ width: 390, height: 844 })
  const docs = await upload(page, api, { "day.txt": "Light 🌞", "night.txt": "Light 🌙" })
  const ranges = docs.map(({ document_id, document_version_id }) => ({
    document_id,
    document_version_id,
    start: 6,
    end: 7,
  }))
  const both = await candidate(page, api, "Both lights?", ranges)
  const one = await candidate(page, api, "One light?", ranges.slice(0, 1))
  const negative = await candidate(page, api, "Unanswerable?")
  const review = page.getByRole("button", { name: "Review questions" })
  await review.click()
  await approve(page, both.id)
  await approve(page, one.id)
  await approve(page, negative.id)
  await review.click()
  await page.getByRole("button", { name: "Personal tuning set" }).click()
  const panel = page.getByRole("region", { name: "Personal tuning set" })
  await panel.getByRole("checkbox", { name: /One light/ }).uncheck()
  await panel.getByLabel("Context Top-K").fill("1")
  let resume!: () => void
  const release = new Promise<void>((resolve) => (resume = resolve))
  let submissions = 0
  await page.route(api + "tuning-set/evaluate", async (route) => {
    submissions++
    await release
    await route.continue()
  })
  const submitted = run(page, api)
  const language = sidebarLanguage(page)
  try {
    await expect(panel.getByRole("button", { name: "Submitting…" })).toBeDisabled()
    await language.selectOption("ja")
    await expect(page.getByRole("button", { name: "送信中…" })).toBeDisabled()
    await language.selectOption("zh-CN")
    await expect(page.getByRole("button", { name: "提交中…" })).toBeDisabled()
    await language.selectOption("en")
    await expect(panel.getByRole("checkbox", { name: /One light/ })).not.toBeChecked()
  } finally {
    resume()
  }
  const report = await submitted
  expect(submissions).toBe(1)
  expect(Object.keys(report.cases)).toEqual([both.id, negative.id])
  expect(report.cutoffs.context).toBe(1)
  expect(report.cases[both.id].trace_id).not.toBe(both.trace)
  expect(report.cases[both.id].targets?.ranges).toEqual(ranges)
  expect(report.metrics["custom.context.evidence.full_hit_rate"].value).toBe(0)
  await expect(panel.getByRole("link", { name: new RegExp(both.trace) })).toHaveAttribute(
    "href",
    "#/traces/" + both.trace,
  )
  const diagnostic = page.getByRole("region", { name: /Run diagnosis|运行诊断|実行診断/ })
  await expect(diagnostic).toContainText("Incomplete · 1 / 1")
  const excluded = diagnostic.getByRole("button", { name: new RegExp(negative.id) })
  await expect(excluded).toBeVisible()
  await diagnostic.getByRole("button", { name: "Context · 1" }).click()
  await expect(excluded).toHaveCount(0)
  await diagnostic.getByRole("button", { name: new RegExp(both.id) }).click()
  const trace = report.cases[both.id].trace_id
  await expect(diagnostic.getByRole("link", { name: new RegExp(trace) })).toHaveAttribute("href", "#/traces/" + trace)
  await expect(diagnostic).not.toContainText(both.trace)
  await expect(diagnostic.getByRole("table")).toHaveCount(2)
  await expect(diagnostic).toContainText("Check the context budget")
  await expect(
    diagnostic
      .getByRole("row")
      .filter({ hasText: "Context" })
      .filter({ hasText: "0%" })
      .filter({ hasText: "Excluded" }),
  ).toHaveCount(1)
  for (const range of ranges) await expect(diagnostic).toContainText(range.document_version_id + " [6, 7)")
  await diagnostic.getByRole("button", { name: "Read original" }).click()
  for (const [locale, title] of [
    ["zh-CN", "未完整命中"],
    ["ja", "完全にヒットしなかった設問"],
    ["en", "Incomplete"],
  ]) {
    await language.selectOption(locale)
    await expect(diagnostic).toContainText(title + " · 1 / 1")
    await expect(diagnostic.getByRole("blockquote")).toHaveText(
      docs.map((doc) => (doc.source_key === "day.txt" ? "🌞" : "🌙")),
    )
    await expect(diagnostic).toContainText(trace)
    await expect(page.getByText(report.dataset_hash, { exact: true })).toBeVisible()
    await expect(page.getByText(report.run_id, { exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  }
  const preview = panel.getByRole("button", { name: "Preview export" })
  const dialog = page.getByRole("dialog")
  const files: string[] = []
  page.on("download", (download) => files.push(download.suggestedFilename()))
  await preview.click()
  await expect(dialog).toContainText(report.dataset_hash)
  await expect(dialog).toContainText("Both lights?")
  await expect(dialog).not.toContainText("One light?")
  for (const range of ranges) await expect(dialog).toContainText(range.document_version_id)
  await dialog.getByRole("button", { name: "Cancel" }).click()
  await expect(dialog).not.toBeVisible()
  expect(files).toEqual([])
  await preview.click()
  await dialog.getByRole("combobox").selectOption("ja")
  await expect(dialog).toContainText(report.dataset_hash)
  const file = page.waitForEvent("download")
  await dialog.getByRole("button", { name: "JSONL をダウンロード" }).click()
  const download = await file
  const data = await readFile(await download.path(), "utf8")
  expect(files).toHaveLength(1)
  expect(download.suggestedFilename()).toMatch(/\.jsonl$/)
  const [row, absent] = data
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line))
  expect(absent.id).toBe(negative.id)
  expect(absent.ranges).toEqual([])
  expect(Object.keys(absent.scope.versions).sort()).toEqual(docs.map((d) => d.document_id).sort())
  expect(row.id).toBe(both.id)
  expect(row.ranges).toEqual(ranges)
  expect(row.scope.collection).toBe("demo")
  const result = JSON.parse(await workspace.command("evaluate " + report.run_id + " " + JSON.stringify(data)))
  expect(result.diagnosis.run_id).toBe(report.run_id)
  expect(result.diagnosis.counts).toEqual({ context: 1 })
  expect(result.diagnosis.cases[both.id].trace_id).toBe(trace)
  expect(result.diagnosis.cases[both.id].diagnosis.segments.map((s: Schema["SegmentDiagnosis"]) => s.target)).toEqual(
    ranges,
  )
  expect(result.report.dataset_hash).toEqual(report.dataset_hash)
  expect(result.report.snapshot_id).toEqual(report.snapshot_id)
  expect(Object.keys(result.report.cases)).toEqual([both.id, negative.id])
  expect(result.report.cases[both.id].stages).toEqual(report.cases[both.id].stages)
  for (const [key, metric] of Object.entries(report.metrics)) {
    if (metric.unit === "ratio") expect(result.report.metrics[key]).toEqual(metric)
  }
})

test("M9-12 · after replacement the report retains its snapshot, export requires another preview and revoked access clears private data", async ({
  page,
  api,
  workspace,
}) => {
  test.setTimeout(60000)
  const [doc] = await upload(page, api, { "guide.txt": "hello original" })
  const item = await candidate(page, api, "Original question?", [
    { document_id: doc.document_id, document_version_id: doc.document_version_id, start: 6, end: 14 },
  ])
  const review = page.getByRole("button", { name: "Review questions" })
  await review.click()
  await approve(page, item.id)
  await review.click()
  await page.getByRole("button", { name: "Personal tuning set" }).click()
  const report = await run(page, api)
  const dialog = page.getByRole("dialog")
  await page.getByRole("button", { name: "Preview export" }).click()
  await expect(dialog).toContainText(report.dataset_hash)
  await upload(page, api, { "guide.txt": "hello replaced" })
  const download = dialog.getByRole("button", { name: "Download JSONL" })
  await download.click()
  await expect(dialog.getByRole("alert")).toContainText("PREVIEW_CHANGED")
  await expect(download).toBeDisabled()
  await dialog.getByRole("button", { name: "Cancel" }).click()
  const diagnostic = page.getByRole("region", { name: "Run diagnosis" })
  await diagnostic.getByRole("button", { name: new RegExp(item.id) }).click()
  const read = diagnostic.getByRole("button", { name: "Read original" })
  await read.click()
  await expect(diagnostic.getByRole("blockquote")).toHaveText("original")
  await workspace.command("revoke")
  await read.click()
  await expect(page.getByRole("alert")).toContainText("ACCESS_DENIED")
  await expect(page.getByRole("blockquote")).toHaveCount(0)
  await expect(page.getByText("Original question?")).toHaveCount(0)
})

test("M9-12 · a withdrawal invalidates the open preview and refreshes the tuning set", async ({ page, api }) => {
  await upload(page, api, { "guide.txt": "hello" })
  const item = await candidate(page, api, "Private question?")
  const review = page.getByRole("button", { name: "Review questions" })
  await review.click()
  await approve(page, item.id)
  await page.getByRole("button", { name: "Personal tuning set" }).click()
  await page.getByRole("button", { name: "Preview export" }).click()
  await expect(page.getByRole("dialog")).toContainText("Private question?")
  await withdraw(page, api, item.id)
  await page.getByRole("button", { name: "Download JSONL" }).click()
  await expect(page.getByRole("alert")).toContainText("PREVIEW_CHANGED")
  await expect(page.getByText("Private question?")).toHaveCount(0)
  await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click()
  await expect(page.getByText("Usable questions · 0")).toBeVisible()
})

async function withdraw(page: Page, api: string, id: string) {
  const path = api + "candidates/" + id + "/withdraw"
  const headers = { Origin: new URL(api).origin }
  const data = { contribution_id: id }
  const { confirmation } = await (await page.request.post(path, { headers, data })).json()
  expect((await page.request.post(path, { headers, data: { ...data, confirm: confirmation } })).ok()).toBeTruthy()
}

test("M9-11 · a review conflict clears the withdrawn question from the open tuning set", async ({ page, api }) => {
  await upload(page, api, { "guide.txt": "hello" })
  const item = await candidate(page, api, "Private question?")
  await page.getByRole("button", { name: "Review questions" }).click()
  await approve(page, item.id)
  await page.getByRole("button", { name: "Personal tuning set" }).click()
  await expect(page.getByText("Usable questions · 1")).toBeVisible()
  await withdraw(page, api, item.id)
  await page.getByRole("button", { name: "Withdraw source" }).click()
  await expect(page.getByRole("alert")).toContainText("CANDIDATE_NOT_FOUND")
  await expect(page.getByText("Private question?")).toHaveCount(0)
  await expect(page.getByText("Usable questions · 0")).toBeVisible()
})
