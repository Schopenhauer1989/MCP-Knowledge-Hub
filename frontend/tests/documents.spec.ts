import { visibility } from "./visibility"
import { expect, test } from "@playwright/test"

const guide = {
  document_id: "guide",
  document_version_id: "version-1",
  generation: "gen-1",
  collection: "Docs & QA",
  title: "Guide",
  source_id: "uploads",
  source_key: "guide.md",
  chunks: 1,
}
const source = "🚀\r\nA\u030Aq\u0301🪴\r\n<img>&"
const text = "🚀\nÅq\u0301🪴\n<img>&"

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/session", (route) =>
    route.fulfill({
      json: { workspace_id: "local", interface_version: "1" },
    }),
  )
  await page.route("**/api/v1/collections", (route) =>
    route.fulfill({
      json: [
        { collection: "Guides", generation: "gen-0" },
        { collection: guide.collection, generation: guide.generation },
      ],
    }),
  )
})

test("collection filters indexed versions and Chunk ranges select only normalized source code points", async ({
  page,
}) => {
  await page.route("**/api/v1/documents*", (route) =>
    route.fulfill({
      json: new URL(route.request().url()).searchParams.get("collection") === guide.collection ? [guide] : [],
    }),
  )
  await page.route("**/api/v1/documents/guide?document_version_id=version-1", (route) =>
    route.fulfill({
      json: {
        document: guide,
        text,
        chunks: [
          {
            document_version_id: "version-1",
            id: "chunk-1",
            chunk_set_id: "set-1",
            metadata: { heading_path: ["Guidelines"], Chunk: "custom tag" },
            original_text: "Åq\u0301🪴<img>&",
            retrieval_text: "Guidelines Åq\u0301🪴<img>&",
            source_ranges: [
              { start: 2, end: 6, block_id: "b1" },
              { start: 7, end: 13, block_id: "b2" },
            ],
          },
        ],
      },
    }),
  )
  await page.goto("/#/documents")
  await page.getByLabel("Filter by collection").selectOption(guide.collection)
  await page.getByRole("button", { name: /Guide/ }).click()
  for (const value of ["version-1", "Indexed", "guide.md", "gen-1"]) {
    await expect(page.getByRole("main")).toContainText(value)
  }
  await page.getByRole("button", { name: /Chunk 1/ }).click()
  await expect(page.getByRole("main")).toContainText("Guidelines")
  await expect(page.getByLabel("Normalized source text")).toHaveText(text)
  await expect(page.locator("mark")).toHaveText(["Åq\u0301🪴", "<img>&"])
  await expect(page.locator("img")).toHaveCount(0)
  await page.getByRole("complementary").getByRole("combobox").selectOption("ja")
  await expect(page.getByText("チャンク ID")).toBeVisible()
  await expect(page.getByText("chunk-1", { exact: true })).toBeVisible()
  await expect(page.getByText("custom tag")).toBeVisible()
  await expect(page.getByLabel("正規化した原文")).toHaveText(text)
})

const batch = {
  collection_id: guide.collection,
  generation: "gen-2",
  parent: "gen-1",
  processing: ["model", "split", null],
  trace_id: "batch-trace",
  run_id: "batch-1",
}
const staged = {
  trace_id: "trace1",
  source_key: "guide.md",
  document_id: "guide",
  status: "staged",
  version_id: "version-2",
}
const failed = {
  trace_id: "trace2",
  source_key: "old.txt",
  document_id: "old",
  version_id: null,
  status: "failed",
  error: { stage: "parse", retryable: false, safe_message: "Unreadable", trace_id: "trace2", code: "LOAD_FAILED" },
}
const draft = {
  job_id: "job1",
  status: "failed",
  active_generation: "gen-1",
  ingestion: {
    ...batch,
    status: "failed",
    documents: [
      staged,
      failed,
      { ...failed, source_key: "new.txt", document_id: "new", trace_id: "trace3" },
      {
        ...staged,
        source_key: "same.txt",
        document_id: "same",
        trace_id: "trace4",
        status: "skipped",
        reason: "unchanged",
      },
    ],
  },
}

test("an oversized upload explains how to resubmit from the same page", async ({ page }) => {
  await page.route("**/api/v1/documents", (route) => route.fulfill({ json: [] }))
  await page.route("**/api/v1/ingestions", (route) =>
    route.fulfill({ status: 413, json: { code: "UPLOAD_TOO_LARGE" } }),
  )
  await page.goto("/#/documents")
  const language = page.getByRole("complementary").getByRole("combobox")
  await page.getByLabel("Target collection").fill(guide.collection)
  await page.getByRole("button", { name: "Upload and import" }).click()
  await expect(page.getByRole("alert")).toHaveText("Choose a file.")
  await language.selectOption("ja")
  await expect(page.getByRole("alert")).toHaveText("ファイルを選択してください。")
  await expect(page.getByLabel("取り込み先のコレクション")).toHaveValue(guide.collection)
  await language.selectOption("zh-CN")
  await page
    .getByLabel("选择文件")
    .setInputFiles({ name: "guide.md", mimeType: "text/plain", buffer: Buffer.from(source) })
  await page.getByRole("button", { name: "上传并导入" }).click()
  await expect(page.getByRole("alert")).toContainText("分批上传")
  await language.selectOption("ja")
  await expect(page.getByRole("alert")).toContainText("分けてアップロード")
  await expect(page.getByText("guide.md")).toBeVisible()
  await expect(page.getByRole("button", { name: "アップロードして取り込む" })).toBeEnabled()
})

test("upload follows the same job across refresh, pausing while hidden and stopping on a failed draft", async ({
  page,
}) => {
  await page.clock.install()
  const submissions: unknown[] = []
  let reads = 0
  await page.route("**/api/v1/documents", (route) => route.fulfill({ json: [] }))
  await page.route("**/api/v1/ingestions", (route) => {
    submissions.push(route.request().postDataJSON())
    return route.fulfill({ status: 202, json: { job_id: "job1" } })
  })
  await page.route("**/api/v1/jobs/job1", (route) =>
    route.fulfill({
      json:
        ++reads < 3
          ? {
              job_id: "job1",
              status: "running",
              active_generation: "gen-1",
              progress: { document_id: "a".repeat(64), chunks: 4, cache_hits: 2, encoded: 2, written: 4 },
            }
          : draft,
    }),
  )
  await page.goto("/#/documents")
  await page.getByLabel("Target collection").fill(guide.collection)
  const files = ["guide.md", "old.txt", "new.txt", "same.txt"].map((name) => ({
    name,
    mimeType: "text/plain",
    buffer: Buffer.from(source),
  }))
  await page.getByLabel("Choose files").setInputFiles(files)
  await page.getByRole("button", { name: "Upload and import" }).click()
  await expect(page.getByText("Cache hits 2")).toBeVisible()
  await page.getByRole("complementary").getByRole("combobox").selectOption("zh-CN")
  await expect(page.getByText("缓存命中 2")).toBeVisible()
  expect(reads).toBe(1)
  await page.reload()
  await expect(page.getByText("导入中")).toBeVisible()
  expect(reads).toBe(2)
  await visibility(page, "hidden")
  await page.clock.fastForward(9000)
  expect(reads).toBe(2)
  await visibility(page, "visible")
  for (const label of ["跳过", "失败", "已暂存", "parse", "gen-1", "job1"]) {
    await expect(page.getByRole("main")).toContainText(label)
  }
  await expect(page.locator('a[href="#/traces/trace2"]')).toBeVisible()
  await page.clock.fastForward(9000)
  expect(reads).toBe(3)
  expect(submissions).toEqual([
    {
      collection: guide.collection,
      files: files.map(({ name, buffer }) => ({ name, content_base64: buffer.toString("base64") })),
    },
  ])
})

test("cancelling a job offline reports a network error in the selected language", async ({ page }) => {
  await page.route("**/api/v1/jobs/job1", (route) => route.fulfill({ json: { job_id: "job1", status: "running" } }))
  await page.route("**/api/v1/jobs/job1/cancel", (route) => route.abort("internetdisconnected"))
  await page.goto("/#/ingestion/job1")
  await page.getByRole("button", { name: "Cancel job" }).click()
  const alert = page.getByRole("alert")
  await expect(alert).toHaveText("Network error")
  const language = page.getByRole("complementary").getByRole("combobox")
  await language.selectOption("zh-CN")
  await expect(alert).toHaveText("网络错误")
  await language.selectOption("ja")
  await expect(alert).toHaveText("ネットワークエラー")
})

test("cancel preserves a resumable draft and publication failure leaves the previous generation active", async ({
  page,
}) => {
  const actions: string[] = []
  await page.route("**/api/v1/jobs/**", (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === "POST") {
      actions.push(path)
      return route.fulfill({ status: 202, json: { job_id: path.endsWith("cancel") ? "job1" : "job2" } })
    }
    const json = path.endsWith("/job2")
      ? {
          ...draft,
          job_id: "job2",
          error_code: "PUBLISH_FAILED",
          ingestion: { ...batch, status: "failed", documents: [staged] },
        }
      : actions.length
        ? {
            job_id: "job1",
            status: "cancelled",
            active_generation: "gen-1",
            ingestion: { ...batch, status: "cancelled", documents: [staged] },
          }
        : { job_id: "job1", status: "running" }
    return route.fulfill({ json })
  })
  await page.goto("/#/ingestion/job1")
  await page.getByRole("button", { name: "Cancel job" }).click()
  await expect(page.getByText("Cancelled")).toBeVisible()
  await expect(page.getByText(/Draft generation/)).toContainText("gen-2")
  await page.getByRole("button", { name: "Resume import" }).click()
  await expect(page.getByRole("alert")).toContainText("PUBLISH_FAILED")
  await expect(page.getByText(/Active generation/)).toContainText("gen-1")
  await expect(page.getByRole("article")).toContainText("Staged")
  await expect(page.getByText("Published")).toHaveCount(0)
  expect(actions).toEqual(["/api/v1/jobs/job1/cancel", "/api/v1/jobs/job1/retry"])
})

test("repair retries only the selected file and refreshing follows the newly published generation", async ({
  page,
}) => {
  const writes: unknown[] = []
  await page.route("**/api/v1/jobs/job1", (route) =>
    route.fulfill({
      json: { ...draft, ingestion: { ...draft.ingestion, documents: [staged, failed] } },
    }),
  )
  await page.route("**/api/v1/jobs/job1/retry", (route) => {
    writes.push(route.request().postDataJSON())
    return route.fulfill({ status: 202, json: { job_id: "job2" } })
  })
  await page.route("**/api/v1/jobs/job2", (route) =>
    route.fulfill({
      json: {
        job_id: "job2",
        status: "succeeded",
        active_generation: "gen-2",
        ingestion: {
          ...batch,
          status: "published",
          documents: [
            { ...staged, status: "published" },
            { ...failed, attempts: 2, version_id: "version-3", status: "published", error: null },
          ],
        },
      },
    }),
  )
  await page.goto("/#/ingestion/job1")
  const row = page.getByRole("article").filter({ hasText: "old.txt" })
  await row
    .getByLabel("Replacement file")
    .setInputFiles({ name: "old.txt", mimeType: "text/plain", buffer: Buffer.from("OK") })
  await row.getByRole("button", { name: "Retry this file" }).click()
  await expect(page).toHaveURL(/ingestion\/job2$/)
  await page.reload()
  await expect(page.getByText(/Active generation/)).toContainText("gen-2")
  await expect(row).toContainText("Attempts: 2")
  await expect(row).toContainText("Published")
  await expect(row.getByRole("button")).toHaveCount(0)
  expect(writes).toEqual([{ document_id: "old", file: { name: "old.txt", content_base64: "T0s=" } }])
})

test("partial publication requires explicit consent to the latest impact after a conflict", async ({ page }) => {
  const writes: unknown[] = []
  await page.route("**/api/v1/jobs/job1", (route) => route.fulfill({ json: draft }))
  await page.route("**/api/v1/ingestions/job1/preview", (route) =>
    route.fulfill({
      json: {
        publish: ["guide.md"],
        retain: ["old.txt"],
        exclude: ["new.txt"],
        confirmation: writes.length ? "current" : "expired",
      },
    }),
  )
  await page.route("**/api/v1/ingestions/job1/publish", (route) => {
    writes.push(route.request().postDataJSON())
    return writes.length === 1
      ? route.fulfill({ status: 409, json: { code: "VERSION_CONFLICT" } })
      : route.fulfill({ status: 202, json: { job_id: "job2" } })
  })
  await page.route("**/api/v1/jobs/job2", (route) =>
    route.fulfill({
      json: {
        job_id: "job2",
        status: "succeeded",
        active_generation: "gen-2",
        ingestion: {
          ...draft.ingestion,
          status: "partial",
          documents: [{ ...staged, status: "published" }, ...draft.ingestion.documents.slice(1)],
        },
      },
    }),
  )
  await page.goto("/#/ingestion/job1")
  const open = page.getByRole("button", { name: "Preview partial publication" })
  const dialog = page.getByRole("dialog")
  await open.click()
  for (const label of [
    "Publish",
    "guide.md",
    "Keep previous version",
    "old.txt",
    "Exclude failed first imports",
    "new.txt",
  ]) {
    await expect(dialog).toContainText(label)
  }
  await dialog.getByRole("combobox").selectOption("ja")
  await expect(dialog).toHaveAccessibleName("一部公開の影響範囲")
  await expect(dialog).toContainText("old.txt")
  await expect(dialog.getByRole("button", { name: "一部公開を確定" })).toBeEnabled()
  await dialog.getByRole("button", { name: "キャンセル" }).click()
  await page.getByRole("complementary").getByRole("combobox").selectOption("en")
  await expect(dialog).toBeHidden()
  expect(writes).toEqual([])
  await open.click()
  const confirm = dialog.getByRole("button", { name: "Confirm partial publication" })
  await confirm.click()
  await expect(dialog).toContainText("conflict")
  await confirm.click()
  await expect(page.getByText("Partially published", { exact: true })).toBeVisible()
  await expect(page.getByRole("article").filter({ hasText: "old.txt" })).toContainText("Failed")
  expect(writes).toEqual([{ confirmation: "expired" }, { confirmation: "current" }])
})

test("deletion uses the previewed version and generation and never auto-retries against a newer version", async ({
  page,
}) => {
  let active = guide
  const writes: unknown[] = []
  await page.route("**/api/v1/documents", (route) => route.fulfill({ json: writes.length < 2 ? [active] : [] }))
  await page.route("**/api/v1/documents/guide*", (route) => {
    const request = route.request()
    if (request.method() === "GET") return route.fulfill({ json: { document: active, text, chunks: [] } })
    writes.push({ method: request.method(), ...request.postDataJSON() })
    active = { ...guide, generation: "gen-2", document_version_id: "version-2" }
    return writes.length === 1
      ? route.fulfill({ status: 409, json: { code: "VERSION_CONFLICT" } })
      : route.fulfill({ json: { generation: "gen-3" } })
  })
  await page.goto("/#/documents")
  const guideButton = page.getByRole("button", { name: /Guide/ })
  await guideButton.click()
  const remove = page.getByRole("button", { name: "Delete document" })
  await remove.click()
  const dialog = page.getByRole("dialog")
  for (const value of ["guide.md", "version-1", "gen-1", guide.collection, "Chunks: 1", "past citations"]) {
    await expect(dialog).toContainText(value)
  }
  const language = dialog.getByRole("combobox")
  await language.selectOption("ja")
  await expect(dialog).toHaveAccessibleName("ドキュメントを削除")
  await expect(dialog).toContainText("version-1")
  await expect(dialog.getByRole("button", { name: "削除を確定" })).toBeEnabled()
  await dialog.getByRole("button", { name: "キャンセル" }).click()
  await page.getByRole("complementary").getByRole("combobox").selectOption("en")
  await expect(dialog).toBeHidden()
  expect(writes).toEqual([])
  await remove.click()
  const confirm = dialog.getByRole("button", { name: "Confirm deletion" })
  await confirm.click()
  const sidebar = page.getByRole("complementary").getByRole("combobox")
  await expect(page.getByRole("alert")).toContainText("conflict")
  await sidebar.selectOption("zh-CN")
  await expect(page.getByRole("alert")).toContainText("冲突")
  await sidebar.selectOption("en")
  await expect(dialog).toBeHidden()
  await expect(page.getByRole("main")).toContainText("version-2")
  expect(writes).toEqual([{ method: "DELETE", confirm: true, document_version_id: "version-1", generation: "gen-1" }])
  await remove.click()
  await language.selectOption("zh-CN")
  await expect(dialog).toContainText("version-2")
  await dialog.getByRole("button", { name: "确认删除" }).click()
  await expect(guideButton).toBeHidden()
  await expect(page.getByRole("status")).toContainText("guide.md 已删除")
  await sidebar.selectOption("ja")
  await expect(page.getByRole("status")).toContainText("guide.md を削除しました")
  await expect(page.getByRole("status")).toContainText("gen-3")
})

test("incomplete scans report the failure and never propose or submit inferred deletion", async ({ page }) => {
  const writes: string[] = []
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request()
    if (request.method() !== "GET") writes.push(request.method())
    const path = new URL(request.url()).pathname
    if (!path.includes("/jobs/")) return route.fallback()
    const id = path.split("/").pop()
    return route.fulfill({ json: { job_id: id, status: "failed", error_code: id, active_generation: "gen-1" } })
  })
  for (const error of ["ACCESS_DENIED", "EXECUTION_FAILED", "SOURCE_UNREADABLE"]) {
    await page.goto("/#/ingestion/" + error)
    await expect(page.getByRole("alert")).toContainText(error)
    await expect(page.getByRole("main")).not.toContainText("Delete")
    await expect(page.getByRole("main")).toContainText("gen-1")
    await expect(page.getByRole("main").getByRole("link", { name: "Back to knowledge base" })).toBeVisible()
  }
  expect(writes).toEqual([])
})

test("an obsolete draft keeps its history but cannot submit retries or publication", async ({ page }) => {
  await page.route("**/api/v1/jobs/job1", (route) =>
    route.fulfill({
      json: { ...draft, active_generation: "gen-3" },
    }),
  )
  await page.goto("/#/ingestion/job1")
  await expect(page.getByText(/Active generation/)).toContainText("gen-3")
  await expect(page.getByText(/Draft generation/)).toContainText("gen-2")
  await expect(page.getByRole("main")).toContainText("conflict")
  await expect(
    page.getByRole("button", { name: /Resume import|Preview partial publication|Retry this file/ }),
  ).toHaveCount(0)
})

test("long version identifiers and file names remain usable on a narrow screen", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  const long = "a".repeat(64)
  const item = { ...guide, document_version_id: long, generation: long, source_key: long + ".md" }
  await page.route("**/api/v1/documents", (route) => route.fulfill({ json: [item] }))
  await page.route("**/api/v1/documents/guide*", (route) =>
    route.fulfill({
      json: { document: item, text: long, chunks: [] },
    }),
  )
  await page.route("**/api/v1/jobs/job1", (route) =>
    route.fulfill({
      json: {
        ...draft,
        active_generation: long,
        ingestion: { ...draft.ingestion, parent: long, documents: [{ ...failed, source_key: long + ".txt" }] },
      },
    }),
  )
  await page.goto("/#/documents")
  await page.getByRole("button", { name: /Guide/ }).click()
  await expect(page.getByLabel("Normalized source text")).toBeVisible()
  const width = () => page.evaluate(() => document.documentElement.scrollWidth)
  expect(await width()).toBe(360)
  await page.goto("/#/ingestion/job1")
  await expect(page.getByLabel("Replacement file")).toBeVisible()
  expect(await width()).toBe(360)
})

test("a newer detail never substitutes text for the selected version", async ({ page }) => {
  await page.route("**/api/v1/documents", (route) => route.fulfill({ json: [guide] }))
  await page.route("**/api/v1/documents/guide*", (route) =>
    route.fulfill({
      json: {
        document: { ...guide, document_version_id: "version-2" },
        text: "unrelated replacement",
        chunks: [],
      },
    }),
  )
  await page.goto("/#/documents")
  await page.getByRole("button", { name: /Guide/ }).click()
  await expect(page.getByRole("alert")).toContainText("version")
  await expect(page.getByRole("main")).not.toContainText("unrelated replacement")
  await expect(page.getByRole("button", { name: "Delete document" })).toHaveCount(0)
})

for (const method of ["GET", "POST"]) {
  test(`a replacement workspace rejects a stale tab's ${method} and requires reconnect`, async ({ page }) => {
    const target = method === "GET" ? "documents" : "ingestions"
    await page.route("**/api/v1/documents", (route) => route.fulfill({ json: [] }))
    await page.route("**/api/v1/" + target, (route) => {
      const headers = route.request().headers()
      return headers["x-workspace-id"] === "local" && headers["x-interface-version"] === "1"
        ? route.fulfill({ status: 409, json: { code: "WORKSPACE_MISMATCH" } })
        : route.fulfill({ json: method === "GET" ? [] : { job_id: "wrong-workspace" } })
    })
    await page.goto("/#/documents")
    if (method === "POST") {
      await page.getByLabel("Target collection").fill("demo")
      await page
        .getByLabel("Choose files")
        .setInputFiles({ name: "guide.md", mimeType: "text/plain", buffer: Buffer.from(source) })
      await page.getByRole("button", { name: "Upload and import" }).click()
    }
    await expect(page.getByRole("alert")).toContainText("reconnect")
    await expect(page.getByRole("navigation")).toHaveCount(0)
  })
}

for (const conflict of ["preview", "queued publication"]) {
  test(`${conflict} conflict follows the latest repair and requires fresh confirmation`, async ({ page }) => {
    let repaired = false
    const writes: unknown[] = []
    await page.route("**/api/v1/jobs/job1", (route) =>
      route.fulfill({ json: { ...draft, superseded_by: repaired ? "job2" : null } }),
    )
    await page.route("**/api/v1/ingestions/job1/preview", (route) =>
      conflict === "preview"
        ? route.fulfill({ status: 409, json: { code: "VERSION_CONFLICT" } })
        : route.fulfill({
            json: { publish: ["guide.md"], retain: ["old.txt"], exclude: ["new.txt"], confirmation: "expired" },
          }),
    )
    await page.route("**/api/v1/ingestions/job1/publish", (route) =>
      route.fulfill({ status: 202, json: { job_id: "stale" } }),
    )
    await page.route("**/api/v1/jobs/stale", (route) =>
      route.fulfill({ json: { ...draft, job_id: "stale", error_code: "VERSION_CONFLICT", superseded_by: "job2" } }),
    )
    await page.route("**/api/v1/ingestions/job2/preview", (route) =>
      route.fulfill({
        json: { publish: ["guide.md", "old.txt"], retain: [], exclude: ["new.txt"], confirmation: "latest" },
      }),
    )
    await page.route("**/api/v1/ingestions/job2/publish", (route) => {
      writes.push(route.request().postDataJSON())
      return route.fulfill({ status: 202, json: { job_id: "job3" } })
    })
    await page.goto("/#/ingestion/job1")
    const preview = page.getByRole("button", { name: "Preview partial publication" })
    await expect(preview).toBeVisible()
    repaired = true
    await preview.click()
    const dialog = page.getByRole("dialog")
    if (conflict === "queued publication") {
      await dialog.getByRole("button", { name: "Confirm partial publication" }).click()
      await expect(page).toHaveURL(/ingestion\/stale$/)
      await expect(dialog).toContainText("conflict")
    }
    await expect(dialog).toContainText("guide.md, old.txt")
    await expect(dialog).toContainText("job2")
    expect(writes).toEqual([])
    await dialog.getByRole("button", { name: "Confirm partial publication" }).click()
    await expect(page).toHaveURL(/ingestion\/job3$/)
    expect(writes).toEqual([{ confirmation: "latest" }])
  })
}

test("import errors explain encoding and keep safe plugin diagnostics across languages", async ({ page }) => {
  const invalid = { ...failed, error: { ...failed.error, stage: "load", code: "INVALID_ENCODING" } }
  const unknown = {
    ...failed,
    document_id: "other",
    error: { ...failed.error, code: "common.retry", safe_message: "<em>試験</em>" },
  }
  await page.route("**/api/v1/jobs/job1", (route) =>
    route.fulfill({ json: { ...draft, ingestion: { ...draft.ingestion, documents: [invalid, unknown] } } }),
  )
  await page.goto("/#/ingestion/job1")
  const language = page.getByRole("complementary").getByRole("combobox")
  for (const [locale, stage, guidance] of [
    ["en", "Load", "Use a UTF-8 file"],
    ["zh-CN", "加载", "请使用 UTF-8 文件"],
    ["ja", "読み込み", "UTF-8 のファイルを使用"],
  ]) {
    await language.selectOption(locale)
    const failure = page.getByRole("alert").filter({ hasText: "INVALID_ENCODING" })
    await expect(failure).toContainText(stage)
    await expect(failure).toContainText(guidance)
    await expect(page.getByRole("alert").filter({ hasText: "common.retry" })).toContainText("<em>試験</em>")
  }
})
