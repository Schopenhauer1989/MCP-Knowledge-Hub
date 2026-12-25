import dashboard from "./dashboard.json" with { type: "json" }
import { sidebarLanguage } from "./language"
import { visibility } from "./visibility"
import { spawn } from "node:child_process"
import { once } from "node:events"
import { createInterface } from "node:readline"
import { expect, test as base, type Page } from "@playwright/test"
import type { Schema } from "../src/resource"

type Workspace = { url: string; command: (action: string) => Promise<string> }
const test = base.extend<{ api: string; workspace: Workspace }>({
  api: async ({ workspace }, use) => use(workspace.url),
  workspace: async ({ page }, use) => {
    const hub = spawn("uv", ["run", "--locked", "python", "-m", "tests.dashboard"], {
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

async function upload(page: Page, api: string, documents: Record<string, string>) {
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

async function run(page: Page, api: string, dataset: string, k: number) {
  await page.getByLabel("Target collection").fill("demo")
  await page
    .getByLabel("Evaluation dataset (JSONL)")
    .setInputFiles({ name: "cases.jsonl", mimeType: "text/plain", buffer: Buffer.from(dataset) })
  await page.getByLabel("Context Top-K").fill(String(k))
  const result = page.waitForResponse(
    (response) => response.url().startsWith(api + "evaluations/") && !response.url().includes("/compare"),
  )
  await page.getByRole("button", { name: "Start evaluation" }).click()
  const report: Schema["Report"] = await (await result).json()
  await expect(page.getByText(report.run_id, { exact: true })).toBeVisible()
  return report
}

test("Agent 关闭时从任务恢复已完成的批跑及有效分母", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  const row = { id: "__proto__", query: "hello", answerable: true, relevant_documents: [doc.document_version_id] }
  const report = await run(page, api, JSON.stringify(row), 2)
  expect(report.total).toBe(1)
  await expect(page.getByText(/Cache no_query_cache/)).toBeVisible()
  const metric = page.getByRole("row").filter({ hasText: "custom.context.document.hit_rate" })
  await expect(metric).toContainText("Hit rate")
  await page.getByLabel("Filter metrics").fill("context.document")
  await expect(page.getByRole("row").filter({ hasText: "custom.dense.document.hit_rate" })).toHaveCount(0)
  await expect(page.getByText("Cases evaluated: 1")).toBeVisible()
  const language = sidebarLanguage(page)
  await language.selectOption("ja")
  await expect(metric).toContainText("ヒット率")
  await expect(page.getByLabel("指標を絞り込む")).toHaveValue("context.document")
  await expect(page.getByText(report.run_id, { exact: true })).toBeVisible()
  await language.selectOption("zh-CN")
  await expect(metric).toContainText("命中率")
  await expect(metric).toContainText("100%")
  await page.getByLabel("筛选指标").fill("证据")
  const evidence = page.getByRole("row").filter({ hasText: "custom.context.evidence.recall" })
  await expect(evidence).toContainText("缺少参考证据")
  await expect(page.getByText("已评估 1 题")).toBeVisible()
  await language.selectOption("en")
  await expect(page.getByLabel("Filter metrics")).toHaveValue("证据")
  await expect(evidence).toContainText("No reference evidence")
  await expect(metric).toHaveCount(0)
  await page.getByLabel("Filter metrics").fill("Hit rate")
  await expect(metric).toBeVisible()
  await page.reload()
  await expect(page.getByText(report.run_id, { exact: true })).toBeVisible()
  await expect(page.getByRole("row").filter({ hasText: "custom.context.document.hit_rate" })).toContainText("100%")
  await expect(page.getByRole("link", { name: "__proto__" })).toHaveAttribute(
    "href",
    "#/traces/" + report.cases.__proto__.trace_id,
  )
})

test("AC17 · Top-K 退化题进入根 Trace，按原始区间回读", async ({ page, api, workspace }) => {
  const files: Record<string, string> = { "day.txt": "Sunlight 🌞", "night.txt": "Moonlight 🌙" }
  const docs = await upload(page, api, files)
  const dataset = JSON.stringify({
    id: "both",
    query: "light",
    answerable: true,
    evidence: docs.map((doc) => ({ document_version_id: doc.document_version_id, start_char: 0, end_char: 5 })),
  })
  const baseline = await run(page, api, dataset, 2)
  const current = await run(page, api, dataset, 1)
  expect(current.snapshot_id).toBe(baseline.snapshot_id)
  await expect(page.getByLabel("Baseline report ID")).toBeVisible()
  await page.getByLabel("Baseline report ID").fill(baseline.run_id)
  await page.getByRole("button", { name: "Compare", exact: true }).click()
  const metric = page.getByRole("row").filter({ hasText: "custom.context.evidence.full_hit_rate" })
  await expect(metric).toContainText("-100 pp")
  await metric.getByRole("button").click()
  const change = page.getByRole("row").filter({ hasText: "Regression" }).filter({ hasText: "both" })
  const item = current.cases.both
  await change.getByRole("link", { name: "both" }).click()
  await expect(page.getByText(item.trace_id, { exact: true })).toBeVisible()
  for (const [index, hit] of item.stages.dense.hits.entries()) {
    const button = page.getByRole("button", { name: hit.chunks[0].chunk_id.slice(0, 10) })
    const row = page.getByRole("row").filter({ has: button })
    await expect(row).toContainText("#" + (index + 1))
    if (index === 1) await expect(row).toContainText("Context · Top-K 1")
    await button.click()
    const doc = docs.find((d) => d.document_version_id === hit.document_version_id)!
    await expect(page.getByText(doc.document_version_id, { exact: true })).toBeVisible()
    const expected = hit.source_ranges
      .map((r) => Array.from(files[doc.source_key]).slice(r.start, r.end).join(""))
      .join("")
    await expect(page.getByRole("blockquote")).toHaveText(expected)
  }
  const dropped = item.stages.dense.hits[1]
  const button = page.getByRole("button", { name: dropped.chunks[0].chunk_id.slice(0, 10) })
  const doc = docs.find((d) => d.document_version_id === dropped.document_version_id)!
  async function reopen(status: number) {
    const response = page.waitForResponse((r) => r.url().startsWith(api + "evidence/"))
    await button.click()
    expect((await response).status()).toBe(status)
    if (status !== 200) {
      await expect(page.getByRole("alert")).toContainText("Source unavailable")
      await expect(page.getByRole("blockquote")).toHaveCount(0)
      await expect(page.locator("main")).not.toContainText(files[doc.source_key])
      await expect(page.locator("main")).not.toContainText("updated")
    }
  }
  await workspace.command("revoke")
  await reopen(403)
  await workspace.command("restore")
  await upload(page, api, { [doc.source_key]: "updated one" })
  await reopen(200)
  await expect(page.getByRole("blockquote")).toHaveText(files[doc.source_key])
  await upload(page, api, { [doc.source_key]: "updated two" })
  await reopen(404)
})

test("对照排除请求改变及未知文档版本，快照冲突不显示零差值", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  const row = { id: "hello", query: "hello", answerable: true, relevant_documents: [doc.document_version_id] }
  const baseline = await run(page, api, JSON.stringify(row), 2)
  const data = [
    { ...row, query: "changed" },
    { ...row, id: "old", relevant_documents: ["missing"] },
    { id: "empty", answerable: false },
  ]
    .map((item) => JSON.stringify(item))
    .join("\n")
  await run(page, api, data, 1)
  await page.getByLabel("Baseline report ID").fill(baseline.run_id)
  await page.getByRole("button", { name: "Compare", exact: true }).click()
  await expect(page.getByText("hello · request")).toBeVisible()
  await expect(page.getByText(/old .*invalid.*unknown_version/)).toBeVisible()
  const language = sidebarLanguage(page)
  await language.selectOption("zh-CN")
  await expect(page.getByText(/old .*未知文档版本.*unknown_version/)).toBeVisible()
  await expect(page.getByText(/empty .*query: .*缺少必填字段.*missing/)).toBeVisible()
  await expect(page.getByText(/hello .*请求已变更/)).toBeVisible()
  await language.selectOption("en")
  const metric = page.getByRole("row").filter({ hasText: "custom.context.document.hit_rate" })
  await expect(metric.getByRole("cell").nth(2)).toHaveText("—")
  await metric.getByRole("button").click()
  await expect(page.getByText("No cases valid in both runs")).toBeVisible()
  await upload(page, api, { "other.txt": "world" })
  await run(page, api, JSON.stringify(row), 1)
  await page.getByLabel("Baseline report ID").fill(baseline.run_id)
  await page.getByRole("button", { name: "Compare", exact: true }).click()
  await expect(page.getByRole("alert")).toContainText("Incompatible · snapshot_id")
  await expect(metric.getByRole("cell").nth(2)).toHaveText("—")
})

test("放宽上下文显示改善，执行失败题保留根链接", async ({ page, api }) => {
  const docs = await upload(page, api, { "first.txt": "alpha", "second.txt": "beta" })
  const row = {
    id: "both",
    query: "alpha",
    answerable: true,
    relevant_documents: docs.map((doc) => doc.document_version_id),
  }
  const dataset = JSON.stringify(row) + "\n" + JSON.stringify({ ...row, id: "long", query: "x".repeat(32768) })
  const baseline = await run(page, api, dataset, 1)
  await expect(page.getByRole("button", { name: "Use as next baseline" })).toBeVisible()
  await page.getByRole("button", { name: "Use as next baseline" }).click()
  const result = await run(page, api, dataset, 2)
  expect(result.cases.long.status).toEqual("error")
  await expect(page.getByLabel("Baseline report ID")).toHaveValue(baseline.run_id)
  await expect(page.getByText("Context Top-K 1 → 2")).toBeVisible()
  await page.setViewportSize({ width: 360, height: 780 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
  const metric = page.getByRole("row").filter({ hasText: "custom.context.document.full_hit_rate" })
  await metric.getByRole("button").click()
  await expect(page.getByRole("row").filter({ hasText: "Improvement" })).toContainText("both")
  await expect(page.getByRole("link", { name: "long" })).toHaveAttribute(
    "href",
    "#/traces/" + result.cases.long.trace_id,
  )
  await expect(page.getByText(/Execution failed · long/)).toBeVisible()
})

test("AC16 · 同一工作区卸载插件后原指标可读，导入修复只发布一次", async ({ page, workspace }) => {
  test.setTimeout(60000)
  const writes: string[] = []
  const unsafe: string[] = []
  page.on("request", (request) => {
    if (request.method() === "POST") writes.push(request.url())
    if (request.url().endsWith("/unsafe")) unsafe.push(request.url())
  })
  const installed = await workspace.command("install")
  await page.goto(new URL(installed).origin + "/#/components")
  await expect(page.getByText("1 calls")).toBeVisible()
  await expect(page.getByRole("heading", { name: /append/ })).toBeVisible()
  const components: Schema["Component"][] = await (await page.request.get(installed + "components")).json()
  const trace = components.find((c) => c.name === "append")?.trace_id
  expect(trace).toBeTruthy()
  const api = await workspace.command("remove")
  await page.goto(new URL(api).origin + "/#/components")
  await expect(page.getByRole("article").first()).toBeVisible()
  await expect(page.getByRole("heading", { name: /append/ })).toHaveCount(0)
  await expect(page.getByText("No runtime metrics yet").first()).toBeVisible()
  await page.goto(new URL(api).origin + "/#/traces/" + trace)
  await expect(page.getByText("1 calls")).toBeVisible()
  expect(unsafe).toEqual([])
  await page.getByRole("link", { name: "Knowledge Base" }).click()
  await page.getByLabel("Target collection").fill("demo")
  const repaired = { name: "repair.txt", mimeType: "text/plain", buffer: Buffer.from("repaired") }
  await page.getByLabel("Choose files").setInputFiles([
    { name: "first.txt", mimeType: "text/plain", buffer: Buffer.from("keep") },
    { ...repaired, buffer: Buffer.from([255]) },
  ])
  await page.getByRole("button", { name: "Upload and import" }).click()
  await expect(page.getByRole("button", { name: "Retry this file" })).toBeVisible()
  const original = page.url().split("/").at(-1)
  const draft: Schema["Job"] = await (await page.request.get(api + "jobs/" + original)).json()
  expect(draft.status).toBe("failed")
  const encoding = page.getByRole("article").getByRole("alert")
  await expect(encoding).toContainText(/Use a UTF-8 file.*INVALID_ENCODING/)
  const language = sidebarLanguage(page)
  await language.selectOption("ja")
  await expect(encoding).toContainText(/UTF-8 のファイルを使用.*INVALID_ENCODING/)
  await language.selectOption("zh-CN")
  await expect(encoding).toContainText(/请使用 UTF-8 文件.*INVALID_ENCODING/)
  await language.selectOption("en")
  await page.reload()
  await page.getByLabel(/Replacement file/).setInputFiles(repaired)
  await page.getByRole("button", { name: "Retry this file" }).click()
  await expect(page.getByRole("article").getByText("Published", { exact: true })).toHaveCount(2)
  const retry = page.url().split("/").at(-1)
  await page.route(
    api + "jobs/" + retry,
    async (route) => {
      await expect(page.getByText("Loading…")).toBeVisible()
      await route.abort()
    },
    { times: 1 },
  )
  await page.reload()
  await expect(page.getByRole("alert")).toContainText("Network error")
  await page.getByRole("button", { name: "Retry", exact: true }).click()
  await expect(page.getByRole("article").getByText("Published", { exact: true })).toHaveCount(2)
  const job: Schema["Job"] = await (await page.request.get(api + "jobs/" + retry)).json()
  expect(job.status).toBe("succeeded")
  expect(job.ingestion?.run_id).toBe(draft.ingestion?.run_id)
  expect(job.active_generation).toBe(job.ingestion?.generation)
  await expect(page.getByText(job.active_generation!, { exact: true })).toBeVisible()
  const protocol = JSON.parse(await workspace.command("documents"))
  expect(protocol).toHaveLength(2)
  for (const doc of job.ingestion!.documents) {
    const failed = doc.source_key === "repair.txt"
    const previous = draft.ingestion!.documents.find((d) => d.document_id === doc.document_id)!
    expect(previous.status).toBe(failed ? "failed" : "staged")
    expect(previous.attempts).toBe(1)
    expect(doc.attempts).toBe(1)
    expect(doc.trace_id === previous.trace_id).toBe(!failed)
    await expect(page.getByRole("article").filter({ hasText: doc.source_key })).toContainText("Attempts: 1")
    expect(protocol).toContainEqual(
      expect.objectContaining({ document_version_id: doc.version_id, text: failed ? "repaired" : "keep" }),
    )
  }
  expect(writes).toEqual([api + "ingestions", api + "jobs/" + original + "/retry"])
})

test("七页空状态与请求中断重试，隐藏和历史页停止刷新", async ({ page, api }) => {
  test.setTimeout(60000)
  const origin = new URL(api).origin + "/#/"
  await expect(page.getByText(/No evaluation results yet/)).toBeVisible()
  async function retry(hash: string, path: string, expected: string) {
    const target = api + path
    const request = page.waitForRequest(target)
    let resume!: () => void
    const ready = new Promise<void>((resolve) => {
      resume = resolve
    })
    await page.route(
      target,
      async (route) => {
        await ready
        await route.abort("failed")
      },
      { times: 1 },
    )
    await page.goto(origin + hash)
    await request
    await expect(page.getByText("Loading…").first()).toBeVisible()
    resume()
    await expect(page.getByRole("alert")).toContainText("Network error")
    await page.getByRole("button", { name: "Retry", exact: true }).click()
    await expect(page.getByText(expected).first()).toBeVisible()
  }
  await retry("overview", "overview?minutes=60", "No requests in this window")
  await retry("traces", "traces?minutes=60", "No requests recorded")
  await retry("components", "components", "Configured")
  await retry("documents", "documents", "No documents yet")
  await retry("playground", "collections", "No collections yet")
  await page.goto(origin + "ingestion")
  await expect(page.getByRole("button", { name: "View job" })).toBeVisible()
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await page.goto(origin + "playground")
  await expect(page.getByRole("button", { name: "Ask" })).toBeDisabled()
  await page.getByLabel("Query").fill("hello")
  await page.getByRole("button", { name: "Run search" }).click()
  await expect(page.getByRole("link", { name: /Trace ·/ })).toBeVisible()
  await page.goto(origin + "evaluation")
  const report = await run(
    page,
    api,
    JSON.stringify({ id: "test", query: "hello", answerable: true, relevant_documents: [doc.document_version_id] }),
    2,
  )
  const id = page.url().split("/").at(-1)!
  await page.goto(origin + "documents")
  await retry("evaluation/" + id, "jobs/" + id, report.run_id)
  await page.clock.install()
  const reads: string[] = []
  page.on("request", (r) => {
    if (r.url().startsWith(api)) reads.push(r.url())
  })
  await page.clock.fastForward(10000)
  expect(reads).toEqual([])
  await page.getByRole("link", { name: "test" }).click()
  await expect(page.getByText("Candidate ranking")).toBeVisible()
  await page.clock.fastForward(12000)
  expect(reads).toEqual([api + "traces/" + report.cases.test.trace_id])
  await page.getByRole("link", { name: "Traces", exact: true }).click()
  await expect(page.getByRole("link").filter({ hasText: report.cases.test.trace_id })).toBeVisible()
  await visibility(page, "hidden")
  await page.clock.fastForward(12000)
  expect(reads.length).toEqual(2)
  await visibility(page, "visible")
  await expect.poll(() => reads.length).toBe(3)
})

test("each language supports navigation, import validation and search through to the original citation", async ({
  page,
  api,
}) => {
  test.setTimeout(60_000)
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  const nav = page.getByRole("navigation")
  for (const [locale, { pages, target, upload, query, run, citation }] of Object.entries(dashboard)) {
    await sidebarLanguage(page).selectOption(locale)
    const titles = Object.values(pages)
    await expect(nav.getByRole("link")).toHaveText(titles)
    for (const name of titles) {
      await nav.getByRole("link", { name, exact: true }).click()
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(name)
      if (name === pages.documents) {
        await page.getByRole("button", { name: upload }).click()
        await expect(page.getByLabel(target)).toBeFocused()
        await expect(page.getByRole("alert")).toBeVisible()
      }
    }
    await nav.getByRole("link", { name: pages.playground, exact: true }).click()
    await page.getByLabel(query).fill("hello")
    await page.getByRole("button", { name: run }).click()
    await page.getByRole("main").getByRole("link").click()
    await page.getByRole("button", { name: citation }).click()
    await expect(page.getByText(doc.document_version_id, { exact: true })).toBeVisible()
    await expect(page.getByRole("blockquote")).toHaveText("hello")
  }
})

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
  await upload(page, api, { "other.txt": "replacement" })
  await page.getByRole("link", { name: "Knowledge Base" }).click()
  await page.getByRole("button", { name: /other.txt/ }).click()
  await expect(page.getByRole("article")).toContainText("replacement")
  const chooseTrace = page.getByRole("link", { name: "Choose a search to mark missing evidence" })
  await expect(chooseTrace).toBeVisible()
  await chooseTrace.click()
  await page.getByRole("link", { name: new RegExp(search.trace_id) }).click()
  await page.getByRole("button", { name: "Search feedback" }).click()
  await expect(page.getByText(/MCP compact/)).toBeVisible()
  await page.getByLabel("Feedback type").selectOption("missing")
  const choose = page.getByLabel("Snapshot document")
  await choose.selectOption(doc("other.txt").document_id)
  const original = page.getByLabel("Original text")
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
  await upload(page, workspace.url, { "guide.txt": "hello world ".repeat(20) })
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
})

test("M9-10 · look up a retained trace by ID and discard a revoked draft on submission", async ({
  page,
  api,
  workspace,
}) => {
  const [doc] = await upload(page, api, { "guide.txt": "draft only" })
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
  await page.getByRole("button", { name: "Save feedback" }).click()
  await expect(page.getByRole("alert")).toContainText("ACCESS_DENIED")
  await expect(page.getByLabel("Original text")).toHaveCount(0)
  await expect(page.getByRole("blockquote")).toHaveCount(0)
  await workspace.command("restore")
  await page.getByRole("button", { name: "Retry" }).click()
  await expect(page.getByLabel("Feedback type")).toHaveValue("")
  await expect(page.getByText("No saved feedback")).toBeVisible()
})
