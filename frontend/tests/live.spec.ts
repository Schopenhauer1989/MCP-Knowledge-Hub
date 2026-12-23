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
  const language = page.getByRole("complementary").getByRole("combobox")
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
  const language = page.getByRole("complementary").getByRole("combobox")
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
  const language = page.getByRole("complementary").getByRole("combobox")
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
  for (const { locale, pages, target, upload, query, run, citation } of [
    {
      locale: "en",
      pages: ["Overview", "Knowledge Base", "Ingestion", "Playground", "Traces", "Components", "Evaluation"],
      target: "Target collection",
      upload: "Upload and import",
      query: "Query",
      run: "Run search",
      citation: "Context citation #1",
    },
    {
      locale: "zh-CN",
      pages: ["概览", "知识库", "导入", "检索实验室", "追踪记录", "组件", "评估"],
      target: "目标集合",
      upload: "上传并导入",
      query: "查询内容",
      run: "运行检索",
      citation: "上下文引用 #1",
    },
    {
      locale: "ja",
      pages: ["概要", "ナレッジベース", "取り込み", "プレイグラウンド", "トレース", "コンポーネント", "評価"],
      target: "取り込み先のコレクション",
      upload: "アップロードして取り込む",
      query: "検索語",
      run: "検索を実行",
      citation: "コンテキストの引用 #1",
    },
  ]) {
    await page.getByRole("complementary").getByRole("combobox").selectOption(locale)
    await expect(nav.getByRole("link")).toHaveText(pages)
    for (const name of pages) {
      await nav.getByRole("link", { name, exact: true }).click()
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(name)
      if (name === pages[1]) {
        await page.getByRole("button", { name: upload }).click()
        await expect(page.getByLabel(target)).toBeFocused()
        await expect(page.getByRole("alert")).toBeVisible()
      }
    }
    await nav.getByRole("link", { name: pages[3] }).click()
    await page.getByLabel(query).fill("hello")
    await page.getByRole("button", { name: run }).click()
    await page.getByRole("main").getByRole("link").click()
    await page.getByRole("button", { name: citation }).click()
    await expect(page.getByText(doc.document_version_id, { exact: true })).toBeVisible()
    await expect(page.getByRole("blockquote")).toHaveText("hello")
  }
})
