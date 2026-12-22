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
  await page.getByLabel("目标集合").fill("demo")
  await page
    .getByLabel("评估集 JSONL")
    .setInputFiles({ name: "cases.jsonl", mimeType: "text/plain", buffer: Buffer.from(dataset) })
  await page.getByLabel("上下文 Top-K").fill(String(k))
  const result = page.waitForResponse(
    (response) => response.url().startsWith(api + "evaluations/") && !response.url().includes("/compare"),
  )
  await page.getByRole("button", { name: "发起评估" }).click()
  const report: Schema["Report"] = await (await result).json()
  await expect(page.getByText(report.run_id, { exact: true })).toBeVisible()
  return report
}

test("Agent 关闭时从任务恢复已完成的批跑及有效分母", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  const row = { id: "hello", query: "hello", answerable: true, relevant_documents: [doc.document_version_id] }
  const report = await run(page, api, JSON.stringify(row), 2)
  expect(report.total).toBe(1)
  await expect(page.getByText(/缓存 no_query_cache/)).toBeVisible()
  await page.getByLabel("筛选指标").fill("context.document")
  await expect(page.getByRole("row").filter({ hasText: "custom.dense.document.hit_rate" })).toHaveCount(0)
  await expect(page.getByText("已评估 1 题")).toBeVisible()
  await page.reload()
  await expect(page.getByText(report.run_id, { exact: true })).toBeVisible()
  await expect(page.getByRole("row").filter({ hasText: "custom.context.document.hit_rate" })).toContainText("100%")
  await expect(page.getByRole("link", { name: "hello" })).toHaveAttribute(
    "href",
    "#/traces/" + report.cases.hello.trace_id,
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
  await expect(page.getByLabel("Baseline 报告标识")).toBeVisible()
  await page.getByLabel("Baseline 报告标识").fill(baseline.run_id)
  await page.getByRole("button", { name: "对照", exact: true }).click()
  const metric = page.getByRole("row").filter({ hasText: "custom.context.evidence.full_hit_rate" })
  await expect(metric).toContainText("-100 pp")
  await metric.getByRole("button").click()
  const change = page.getByRole("row").filter({ hasText: "退化" }).filter({ hasText: "both" })
  const item = current.cases.both
  await change.getByRole("link", { name: "both" }).click()
  await expect(page.getByText(item.trace_id, { exact: true })).toBeVisible()
  for (const [index, hit] of item.stages.dense.hits.entries()) {
    const button = page.getByRole("button", { name: hit.chunks[0].chunk_id.slice(0, 10) })
    const row = page.getByRole("row").filter({ has: button })
    await expect(row).toContainText("#" + (index + 1))
    if (index === 1) await expect(row).toContainText("上下文 · Top-K 1")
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
      await expect(page.getByRole("alert")).toContainText("原文不可用")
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
  ]
    .map((item) => JSON.stringify(item))
    .join("\n")
  await run(page, api, data, 1)
  await page.getByLabel("Baseline 报告标识").fill(baseline.run_id)
  await page.getByRole("button", { name: "对照", exact: true }).click()
  await expect(page.getByText("hello · request")).toBeVisible()
  await expect(page.getByText(/old · invalid · unknown_version/)).toBeVisible()
  const metric = page.getByRole("row").filter({ hasText: "custom.context.document.hit_rate" })
  await expect(metric.getByRole("cell").nth(2)).toHaveText("—")
  await metric.getByRole("button").click()
  await expect(page.getByText("无共同有效样本")).toBeVisible()
  await upload(page, api, { "other.txt": "world" })
  await run(page, api, JSON.stringify(row), 1)
  await page.getByLabel("Baseline 报告标识").fill(baseline.run_id)
  await page.getByRole("button", { name: "对照", exact: true }).click()
  await expect(page.getByRole("alert")).toContainText("不兼容 · snapshot_id")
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
  await expect(page.getByRole("button", { name: "设为下一次 Baseline" })).toBeVisible()
  await page.getByRole("button", { name: "设为下一次 Baseline" }).click()
  const result = await run(page, api, dataset, 2)
  expect(result.cases.long.status).toEqual("error")
  await expect(page.getByLabel("Baseline 报告标识")).toHaveValue(baseline.run_id)
  await expect(page.getByText("上下文 Top-K 1 → 2")).toBeVisible()
  await page.setViewportSize({ width: 360, height: 780 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
  const metric = page.getByRole("row").filter({ hasText: "custom.context.document.full_hit_rate" })
  await metric.getByRole("button").click()
  await expect(page.getByRole("row").filter({ hasText: "改善" })).toContainText("both")
  await expect(page.getByRole("link", { name: "long" })).toHaveAttribute(
    "href",
    "#/traces/" + result.cases.long.trace_id,
  )
  await expect(page.getByText(/执行失败 · long/)).toBeVisible()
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
  await expect(page.getByText("暂无运行指标").first()).toBeVisible()
  await page.goto(new URL(api).origin + "/#/traces/" + trace)
  await expect(page.getByText("1 calls")).toBeVisible()
  expect(unsafe).toEqual([])
  await page.getByRole("link", { name: "Knowledge Base" }).click()
  await page.getByLabel("目标集合").fill("demo")
  const repaired = { name: "repair.txt", mimeType: "text/plain", buffer: Buffer.from("repaired") }
  await page.getByLabel("选择文件").setInputFiles([
    { name: "first.txt", mimeType: "text/plain", buffer: Buffer.from("keep") },
    { ...repaired, buffer: Buffer.from([255]) },
  ])
  await page.getByRole("button", { name: "上传并导入" }).click()
  await expect(page.getByRole("button", { name: "单独重试" })).toBeVisible()
  const original = page.url().split("/").at(-1)
  const draft: Schema["Job"] = await (await page.request.get(api + "jobs/" + original)).json()
  expect(draft.status).toBe("failed")
  await page.reload()
  await page.getByLabel(/修复文件/).setInputFiles(repaired)
  await page.getByRole("button", { name: "单独重试" }).click()
  await expect(page.getByRole("article").getByText("已发布", { exact: true })).toHaveCount(2)
  const retry = page.url().split("/").at(-1)
  await page.route(
    api + "jobs/" + retry,
    async (route) => {
      await expect(page.getByText("加载中…")).toBeVisible()
      await route.abort()
    },
    { times: 1 },
  )
  await page.reload()
  await expect(page.getByRole("alert")).toContainText("网络错误")
  await page.getByRole("button", { name: "重试", exact: true }).click()
  await expect(page.getByRole("article").getByText("已发布", { exact: true })).toHaveCount(2)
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
    await expect(page.getByRole("article").filter({ hasText: doc.source_key })).toContainText("本次尝试 1 次")
    expect(protocol).toContainEqual(
      expect.objectContaining({ document_version_id: doc.version_id, text: failed ? "repaired" : "keep" }),
    )
  }
  expect(writes).toEqual([api + "ingestions", api + "jobs/" + original + "/retry"])
})

test("七页空状态与请求中断重试，隐藏和历史页停止刷新", async ({ page, api }) => {
  test.setTimeout(60000)
  const origin = new URL(api).origin + "/#/"
  await expect(page.getByText(/暂无评估结果/)).toBeVisible()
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
    await expect(page.getByText("加载中…").first()).toBeVisible()
    resume()
    await expect(page.getByRole("alert")).toContainText("网络错误")
    await page.getByRole("button", { name: "重试", exact: true }).click()
    await expect(page.getByText(expected).first()).toBeVisible()
  }
  await retry("overview", "overview?minutes=60", "暂无请求样本")
  await retry("traces", "traces?minutes=60", "暂无请求记录")
  await retry("components", "components", "已启用")
  await retry("documents", "documents", "此处还没有文档")
  await retry("playground", "collections", "暂无集合")
  await page.goto(origin + "ingestion")
  await expect(page.getByRole("button", { name: "查看任务" })).toBeVisible()
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await page.goto(origin + "playground")
  await expect(page.getByRole("button", { name: "问答" })).toBeDisabled()
  await page.getByLabel("查询内容").fill("hello")
  await page.getByRole("button", { name: "运行检索" }).click()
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
  await expect(page.getByText("候选排名")).toBeVisible()
  await page.clock.fastForward(12000)
  expect(reads).toEqual([api + "traces/" + report.cases.test.trace_id])
  await page.getByRole("link", { name: "Traces", exact: true }).click()
  await expect(page.getByRole("link").filter({ hasText: report.cases.test.trace_id })).toBeVisible()
  async function visibility(value: string) {
    await page.evaluate((state) => {
      Object.defineProperty(document, "visibilityState", { value: state, configurable: true })
      document.dispatchEvent(new Event("visibilitychange"))
    }, value)
  }
  await visibility("hidden")
  await page.clock.fastForward(12000)
  expect(reads.length).toEqual(2)
  await visibility("visible")
  await expect.poll(() => reads.length).toBe(3)
})
