import { expect, test } from "@playwright/test"

const guide = {
  document_id: "guide", document_version_id: "version-1", generation: "gen-1", collection: "Docs & QA",
  title: "Guide", source_id: "uploads", source_key: "guide.md", chunks: 1,
}
const source = "🚀\r\nA\u030Aq\u0301🪴\r\n<img>&"
const text = "🚀\nÅq\u0301🪴\n<img>&"

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/session", route => route.fulfill({
    json: { workspace_id: "local", interface_version: "v1" },
  }))
  await page.route("**/api/v1/collections", route => route.fulfill({ json: [
    { collection: "Guides", generation: "gen-0" },
    { collection: guide.collection, generation: guide.generation },
  ] }))
})

test("collection filters indexed versions and Chunk ranges select only normalized source code points", async ({ page }) => {
  await page.route("**/api/v1/documents*", route => route.fulfill({
    json: new URL(route.request().url()).searchParams.get("collection") === guide.collection ? [guide] : [],
  }))
  await page.route("**/api/v1/documents/guide?document_version_id=version-1", route => route.fulfill({
    json: { document: guide, text, chunks: [{
      document_version_id: "version-1", id: "chunk-1", chunk_set_id: "set-1",
      metadata: { heading_path: ["Guidelines"] }, original_text: "Åq\u0301🪴<img>&",
      retrieval_text: "Guidelines Åq\u0301🪴<img>&",
      source_ranges: [{ start: 2, end: 6, block_id: "b1" }, { start: 7, end: 13, block_id: "b2" }],
    }] },
  }))
  await page.goto("/#/documents")
  await page.getByLabel("筛选集合").selectOption(guide.collection)
  await page.getByRole("button", { name: /Guide/ }).click()
  for (const value of ["version-1", "已索引", "guide.md", "gen-1"]) {
    await expect(page.getByRole("main")).toContainText(value)
  }
  await page.getByRole("button", { name: /Chunk 1/ }).click()
  await expect(page.getByRole("main")).toContainText("Guidelines")
  await expect(page.getByLabel("规范化原文")).toHaveText(text)
  await expect(page.locator("mark")).toHaveText(["Åq\u0301🪴", "<img>&"])
  await expect(page.locator("img")).toHaveCount(0)
})

const batch = {
  collection_id: guide.collection, generation: "gen-2", parent: "gen-1", processing: ["model", "split", null],
  trace_id: "batch-trace", run_id: "batch-1",
}
const staged = { trace_id: "trace1", source_key: "guide.md", document_id: "guide", status: "staged", version_id: "version-2" }
const failed = {
  trace_id: "trace2", source_key: "old.txt", document_id: "old", version_id: null, status: "failed",
  error: { stage: "parse", retryable: false, safe_message: "Unreadable", trace_id: "trace2", code: "LOAD_FAILED" },
}
const draft = {
  job_id: "job1", status: "failed", active_generation: "gen-1",
  ingestion: { ...batch, status: "failed", documents: [staged, failed,
    { ...failed, source_key: "new.txt", document_id: "new", trace_id: "trace3" },
    { ...staged, source_key: "same.txt", document_id: "same", trace_id: "trace4", status: "skipped", reason: "unchanged" },
  ] },
}

test("upload follows the same job across refresh, pausing while hidden and stopping on a failed draft", async ({ page }) => {
  await page.clock.install()
  const submissions: unknown[] = []
  let reads = 0
  await page.route("**/api/v1/documents", route => route.fulfill({ json: [] }))
  await page.route("**/api/v1/ingestions", route => {
    submissions.push(route.request().postDataJSON())
    return route.fulfill({ status: 202, json: { job_id: "job1" } })
  })
  await page.route("**/api/v1/jobs/job1", route => route.fulfill({ json: ++reads < 3 ? {
    job_id: "job1", status: "running", active_generation: "gen-1",
    progress: { document_id: "a".repeat(64), chunks: 4, cache_hits: 2, encoded: 2, written: 4 },
  } : draft }))
  await page.goto("/#/documents")
  await page.getByLabel("目标集合").fill(guide.collection)
  const files = ["guide.md", "old.txt", "new.txt", "same.txt"].map(name => ({
    name, mimeType: "text/plain", buffer: Buffer.from(source),
  }))
  await page.getByLabel("选择文件").setInputFiles(files)
  await page.getByRole("button", { name: "上传并导入" }).click()
  await expect(page.getByText("缓存命中 2")).toBeVisible()
  await page.reload()
  await expect(page.getByText("导入中")).toBeVisible()
  expect(reads).toBe(2)
  const visibility = (state: string) => page.evaluate(value => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value })
    document.dispatchEvent(new Event("visibilitychange"))
  }, state)
  await visibility("hidden")
  await page.clock.fastForward(9000)
  expect(reads).toBe(2)
  await visibility("visible")
  for (const label of ["跳过", "失败", "已暂存", "parse", "gen-1", "job1"]) {
    await expect(page.getByRole("main")).toContainText(label)
  }
  await expect(page.locator('a[href="#/traces/trace2"]')).toBeVisible()
  await page.clock.fastForward(9000)
  expect(reads).toBe(3)
  expect(submissions).toEqual([{ collection: guide.collection,
    files: files.map(({ name, buffer }) => ({ name, content_base64: buffer.toString("base64") })),
  }])
})
