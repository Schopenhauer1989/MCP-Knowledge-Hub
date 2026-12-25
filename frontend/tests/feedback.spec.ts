import { expect } from "@playwright/test"
import type { Schema } from "../src/resource"
import { sidebarLanguage } from "./language"
import { test, upload } from "./workspace"

test("M9-10 · a lost acknowledgement and a reload leave one local mark without the query", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await page.getByRole("link", { name: "Playground" }).click()
  await page.getByLabel("Query").fill("private hello")
  const result = page.waitForResponse(api + "search")
  await page.getByRole("button", { name: "Run search" }).click()
  const search: Schema["QueryResult"] = await (await result).json()
  const requests: unknown[] = []
  await page.route(api + "traces/*/feedback", async (route) => {
    requests.push(route.request().postDataJSON())
    const response = await route.fetch()
    if (requests.length === 1) return route.abort()
    await route.fulfill({ response })
  })
  await page.getByRole("button", { name: "Search feedback" }).click()
  await page.getByLabel("Feedback type").selectOption("correct")
  await page.getByRole("button", { name: "Save feedback" }).click()
  await expect(page.getByRole("alert")).toContainText("Network error")
  await page.getByRole("button", { name: "Save feedback" }).click()
  await expect(page.getByRole("status")).toContainText("Feedback saved")
  await page.getByRole("link", { name: /Trace ·/ }).click()
  await page.reload()
  await page.getByRole("button", { name: "Search feedback" }).click()
  await expect(page.getByRole("heading", { name: "Correct evidence" })).toHaveCount(1)
  const mark = { kind: "correct", evidence_id: search.context[0].evidence_id }
  expect(requests).toEqual([mark, mark])
  expect(await (await page.request.get(api + "feedback")).json()).toEqual([
    expect.objectContaining({
      ...mark,
      ranges: [{ document_id: doc.document_id, document_version_id: doc.document_version_id, start: 0, end: 5 }],
    }),
  ])
})

test("M9-10 · AC28 · compact MCP search to historical multi-document selection and CLI", async ({
  page,
  api,
  workspace,
}) => {
  test.setTimeout(60000)
  const docs = await upload(page, api, {
    "hit.txt": "hello",
    "other.txt": "😀a\u0301q\u0301😀b",
    "second.txt": "日本語",
  })
  const doc = (title: string) => docs.find((d) => d.title === title)!
  const search = JSON.parse(await workspace.command("compact " + doc("hit.txt").document_id))
  expect(search.results.map((hit: { text: string }) => hit.text)).toEqual(["hello"])
  const current = await upload(page, api, { "other.txt": "replacement" })
  await page.getByRole("link", { name: "Knowledge Base" }).click()
  await page.getByRole("button", { name: /other.txt/ }).click()
  await expect(page.getByRole("article")).toContainText("replacement")
  const chooseTrace = page.getByRole("link", { name: "Choose a search to mark missing evidence" })
  await expect(chooseTrace).toBeVisible()
  await chooseTrace.click()
  await page.getByRole("link", { name: new RegExp(search.trace_id) }).click()
  await page.getByRole("button", { name: "Search feedback" }).click()
  await expect(page.getByText(/MCP compact/)).toBeVisible()
  const updated = current.find((d) => d.title === "other.txt")!
  const latest = await page.request.get(api + "documents/" + updated.document_id, {
    params: { document_version_id: updated.document_version_id },
  })
  expect(latest.ok()).toBeTruthy()
  await page.route(
    api + "traces/*/documents/" + updated.document_id + "?*",
    (route) => route.fulfill({ response: latest }),
    { times: 1 },
  )
  await page.getByLabel("Feedback type").selectOption("missing")
  const choose = page.getByLabel("Snapshot document")
  await choose.selectOption(doc("other.txt").document_id)
  const original = page.getByLabel("Original text")
  await expect(page.getByRole("alert")).toContainText("Source unavailable")
  await expect(original).toHaveCount(0)
  await page.getByRole("button", { name: "Retry" }).click()
  await expect(original).toHaveValue("😀áq\u0301😀b")
  await original.evaluate((input: HTMLTextAreaElement) => input.setSelectionRange(3, 7))
  await page.getByRole("button", { name: "Add selection" }).click()
  await choose.selectOption(doc("second.txt").document_id)
  await expect(original).toHaveValue("日本語")
  await original.selectText()
  await sidebarLanguage(page).selectOption("zh-CN")
  await expect(page.getByRole("textbox", { name: "原文" })).toHaveValue("日本語")
  await page.getByRole("button", { name: "添加选段" }).click()
  await sidebarLanguage(page).selectOption("ja")
  await expect(page.getByText("q\u0301😀", { exact: true })).toBeVisible()
  await expect(page.getByRole("blockquote").filter({ hasText: "日本語" })).toBeVisible()
  const saved = page.waitForRequest(api + "traces/*/feedback")
  await page.getByRole("button", { name: "フィードバックを保存" }).click()
  const span = (title: string, start: number, end: number) => ({
    document_id: doc(title).document_id,
    document_version_id: doc(title).document_version_id,
    start,
    end,
  })
  const mark = { kind: "missing", ranges: [span("other.txt", 2, 5), span("second.txt", 0, 3)] }
  expect((await saved).postDataJSON()).toEqual(mark)
  await expect(page.getByRole("status")).toContainText("保存しました")
  await sidebarLanguage(page).selectOption("en")
  await expect(page.getByRole("button", { name: "Diagnose" })).toBeVisible()
  await page.getByRole("button", { name: "Diagnose" }).click()
  const diagnosis = page.getByRole("region", { name: /Search diagnosis|检索诊断/ })
  await expect(diagnosis.getByRole("table")).toHaveCount(2)
  const first = diagnosis.getByRole("table").first()
  await expect(first.getByRole("row").filter({ hasText: "dense" })).toContainText("Check filters")
  await expect(first.getByRole("row").filter({ hasText: "context" })).toContainText("0%")
  await expect(first.getByRole("row").filter({ hasText: "bm25" })).toContainText("Not executed")
  await page.getByRole("button", { name: "Read original" }).click()
  await expect(diagnosis.getByRole("blockquote")).toHaveText(["q\u0301😀", "日本語"])
  await sidebarLanguage(page).selectOption("zh-CN")
  await expect(first.getByRole("row").filter({ hasText: "dense" })).toContainText("检查过滤条件")
  await expect(diagnosis.getByRole("blockquote")).toHaveText(["q\u0301😀", "日本語"])
  await sidebarLanguage(page).selectOption("en")
  await workspace.command("revoke")
  await page.getByRole("button", { name: "Read original" }).click()
  await expect(diagnosis.getByRole("alert")).toContainText("Access denied")
  await expect(diagnosis.getByRole("blockquote")).toHaveCount(0)
  await workspace.command("restore")
  await diagnosis.getByRole("button", { name: "Retry" }).click()
  await expect(diagnosis.getByRole("blockquote")).toHaveCount(2)
  const { records, selection, report } = JSON.parse(await workspace.command("review"))
  expect(records).toEqual([
    expect.objectContaining({ ...mark, trace_id: search.trace_id, snapshot_id: search.snapshot_id }),
  ])
  expect(selection.ranges.map((r: Schema["SelectedRange"]) => r.text)).toEqual(["q\u0301😀", "日本語"])
  expect(report.segments.map((s: Schema["SegmentDiagnosis"]) => s.stages.context.coverage)).toEqual([0, 0])
})

test("M9-10 · no-answer on zero hits, expired snapshot and local deletion", async ({ page, api, workspace }) => {
  test.setTimeout(60000)
  await upload(page, api, { "hit.txt": "hello" })
  await page.getByRole("link", { name: "Playground" }).click()
  await page.getByLabel("Query").fill("hello")
  await page.getByText("Strict filters").click()
  await page.getByLabel("Source key").fill("absent.txt")
  await page.getByRole("button", { name: "Run search" }).click()
  await expect(page.getByText("No matching candidates")).toBeVisible()
  const panel = page.getByRole("button", { name: "Search feedback" })
  await panel.click()
  await expect(page.getByRole("option", { name: "No answer in this collection" })).toBeAttached()
  await page.getByLabel("Feedback type").selectOption("no_answer")
  await page.getByRole("button", { name: "Save feedback" }).click()
  await expect(page.getByRole("heading", { name: "No answer in this collection" })).toBeVisible()
  await upload(page, api, { "hit.txt": "v2" })
  await upload(page, api, { "hit.txt": "v3" })
  await page.getByRole("link", { name: /Trace ·/ }).click()
  await panel.click()
  await expect(page.getByRole("alert")).toContainText("SEARCH_SNAPSHOT_UNAVAILABLE")
  await expect(page.getByLabel("Feedback type")).toHaveCount(0)
  await page.getByRole("link", { name: "Traces", exact: true }).click()
  await page.getByRole("button", { name: "Saved feedback" }).click()
  await page.getByRole("button", { name: "Diagnose" }).click()
  const report = page.getByRole("region", { name: "Search diagnosis" })
  await expect(report).toContainText("Original unavailable")
  await expect(report).toContainText("No target passage")
  await expect(report.getByRole("row").filter({ hasText: "dense" })).not.toContainText("0%")
  await page.getByRole("button", { name: "Delete feedback" }).click()
  await page.getByRole("dialog").getByRole("button", { name: "Delete feedback" }).click()
  await expect(page.getByText("No saved feedback")).toBeVisible()
  expect(JSON.parse(await workspace.command("review")).records).toEqual([])
})

test("M9-10 · degraded retrieval distinguishes a correct passage, a truncated target and an irrelevant result", async ({
  page,
  workspace,
}) => {
  test.setTimeout(60000)
  const docs = await upload(page, workspace.url, {
    "guide.txt": "hello world ".repeat(20),
    "extra.txt": "hello world ".repeat(25),
  })
  const api = await workspace.command("limited")
  await page.goto(new URL(api).origin + "/#/evaluation")
  await page.getByRole("navigation").waitFor()
  await page.getByRole("link", { name: "Playground" }).click()
  await page.getByLabel("Query").fill("hello")
  const run = page.getByRole("button", { name: "Run search" })
  const feedback = page.getByRole("button", { name: "Search feedback" })
  const type = page.getByLabel("Feedback type")
  const save = page.getByRole("button", { name: "Save feedback" })
  const response = page.waitForResponse(api + "search")
  await run.click()
  const { context } = await (await response).json()
  await expect(page.getByText(/Degraded search/)).toBeVisible()
  await feedback.click()
  await type.selectOption("correct")
  const text = page.getByLabel("Original text")
  await expect(text).toHaveValue(context[0].text)
  await text.evaluate((input: HTMLTextAreaElement) => input.setSelectionRange(1, 4))
  await page.getByRole("button", { name: "Add selection" }).click()
  const request = page.waitForRequest(api + "traces/*/feedback")
  await save.click()
  expect((await request).postDataJSON()).toEqual({
    kind: "correct",
    evidence_id: context[0].evidence_id,
    span: { start: 1, end: 4 },
  })
  await type.selectOption("missing")
  await page
    .getByLabel("Snapshot document")
    .selectOption(docs.find((d) => d.document_version_id === context[0].document_version_id)!.document_id)
  await text.selectText()
  await page.getByRole("button", { name: "Add selection" }).click()
  await save.click()
  const missing = page.getByRole("article").filter({ has: page.getByRole("heading", { name: "Missing evidence" }) })
  await missing.getByRole("button", { name: "Diagnose" }).click()
  const row = missing.getByRole("row").filter({ hasText: "context" })
  await expect(row).toContainText("Truncated")
  await expect(row).toContainText("Check the context budget")
  await expect(missing.getByRole("row").filter({ hasText: "bm25" })).toContainText("Failed")
  await expect(missing.getByRole("row", { name: /^Vector search/ })).toContainText("100%")
  await type.selectOption("irrelevant")
  await save.click()
  await expect(page.getByRole("alert")).toContainText("RESULT_FEEDBACK_CONFLICT")
  await run.click()
  await feedback.click()
  await type.selectOption("irrelevant")
  const negative = page.waitForRequest(api + "traces/*/feedback")
  await save.click()
  expect((await negative).postDataJSON()).toEqual({ kind: "irrelevant", evidence_id: context[0].evidence_id })
  await expect(page.getByRole("heading", { name: "Irrelevant result" })).toBeVisible()
  await page.getByRole("button", { name: "Diagnose" }).click()
  await expect(page.getByRole("row", { name: /^Context/ })).toContainText("Excluded")
})

test("M9-10 · look up a retained trace by ID and discard a revoked draft on submission", async ({
  page,
  api,
  workspace,
}) => {
  const [doc, other] = await upload(page, api, { "guide.txt": "draft only", "more.txt": "draft only" })
  const { trace_id } = JSON.parse(await workspace.command("compact " + doc.document_id))
  await page.getByRole("link", { name: "Traces" }).click()
  const trace = page.getByRole("textbox", { name: "Trace ID" })
  await expect(trace).toBeVisible()
  await trace.fill(trace_id)
  await trace.press("Enter")
  await expect(page).toHaveURL(new RegExp("#/traces/" + trace_id + "$"))
  await page.getByRole("button", { name: "Search feedback" }).click()
  await page.getByLabel("Feedback type").selectOption("missing")
  await page.getByLabel("Original text").selectText()
  await page.getByRole("button", { name: "Add selection" }).click()
  await expect(page.getByRole("blockquote")).toHaveText("draft only")
  await workspace.command("revoke")
  await page.getByLabel("Snapshot document").selectOption(other.document_id)
  await expect(page.getByRole("alert")).toContainText("ACCESS_DENIED")
  await expect(page.getByRole("blockquote")).toHaveCount(0)
  await workspace.command("restore")
  await page.getByRole("button", { name: "Retry" }).click()
  await page.getByLabel("Feedback type").selectOption("missing")
  await page.getByLabel("Original text").selectText()
  await page.getByRole("button", { name: "Add selection" }).click()
  await workspace.command("revoke")
  await page.getByRole("button", { name: "Save feedback" }).click()
  await expect(page.getByRole("alert")).toContainText("ACCESS_DENIED")
  await expect(page.getByLabel("Original text")).toHaveCount(0)
  await expect(page.getByRole("blockquote")).toHaveCount(0)
  await workspace.command("restore")
  await page.getByRole("button", { name: "Retry" }).click()
  await expect(page.getByLabel("Feedback type")).toHaveValue("")
  await expect(page.getByText("No saved feedback")).toBeVisible()
})
