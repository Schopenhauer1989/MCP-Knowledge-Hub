import { expect, test, type Page } from "@playwright/test"

async function playground(page: Page, agent = false) {
  const workspace = { workspace_id: "test", interface_version: "1" }
  await page.route("**/api/v1/diagnostics", route =>
    route.fulfill({ json: { ...workspace, pid: 1, agent, rerank: true } }))
  await page.route("**/api/v1/collections", route => route.fulfill({ json: [
    { collection: "alpha", generation: "1" }, { collection: "beta", generation: "2" },
  ] }))
  await page.goto("/#/playground")
}

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/session", route =>
    route.fulfill({ json: { workspace_id: "test", interface_version: "1" } }))
})

const empty = { trace_id: "root-search", status: "success", snapshot_id: "s", candidates: [], context: [] }

test("search runs with hard filters and reranking while answering is disabled", async ({ page }) => {
  await page.route("**/api/v1/search", route => route.fulfill({ json: empty }))
  await playground(page)
  await expect(page.getByRole("button", { name: "问答" })).toBeDisabled()
  await page.getByLabel("查询内容").fill("match")
  await page.getByLabel("集合").selectOption("beta")
  await page.getByLabel("Top-K").fill("2")
  await page.getByLabel("重排").check()
  await page.getByText("硬过滤").click()
  await page.getByLabel("来源键").fill("B.txt")
  const request = page.waitForRequest("**/api/v1/search")
  await page.getByRole("button", { name: "运行检索" }).click()
  expect((await request).postDataJSON()).toEqual({
    query: "match", collection: "beta", top_k: 2, rerank: true, filters: { source_key: "B.txt" },
  })
  await expect(page.getByText("未命中候选")).toBeVisible()
  await expect(page.getByRole("link", { name: /root-search/ })).toHaveAttribute("href", "#/traces/root-search")
})

const chunk = "b".repeat(64)
const version = "d".repeat(64)
const reference = {
  document_version_id: version, evidence_id: "a".repeat(64) + ":" + chunk,
  source_ranges: [{ start: 0, end: 5, block_id: "line" }],
}
const evidence = {
  ...reference, chunk_ids: [chunk], text: "match", title: "B.txt", collection_id: "alpha", truncated: false,
}

test("degraded hits stay readable and failed retries cannot show stale evidence", async ({ page }) => {
  let attempts = 0
  await page.route("**/api/v1/search", route => {
    attempts++
    if (attempts === 1) return route.fulfill({ json: {
      ...empty, status: "degraded", failed_routes: { dense: "TIMEOUT" },
      candidates: [{ chunk_id: chunk, stage_rank: 1, scores: { bm25: 2 }, route_ranks: { bm25: 1 } }],
      context: [evidence], tokens_used: 5,
    } })
    if (attempts === 2) return route.fulfill({ status: 403, json: { code: "ACCESS_DENIED" } })
    return route.fulfill({ json: { trace_id: "failed-root", code: "FAILED", retryable: true } })
  })
  await playground(page)
  await page.getByLabel("查询内容").fill("match")
  const run = page.getByRole("button", { name: "运行检索" })
  await run.click()
  await expect(page.getByText(/降级.*dense.*TIMEOUT/)).toBeVisible()
  await expect(page.getByText("match", { exact: true }).last()).toBeVisible()
  await run.click()
  await expect(page.getByRole("alert")).toContainText("请求失败")
  await expect(page.getByText("B.txt")).toHaveCount(0)
  await page.getByRole("button", { name: "重试" }).click()
  await expect(page.getByRole("alert")).toContainText("执行失败")
  await expect(page.getByRole("link", { name: /failed-root/ })).toBeVisible()
  await expect(page.getByText("未命中候选")).toHaveCount(0)
})

test("answering uses its own request and root Trace", async ({ page }) => {
  await page.route("**/api/v1/ask", route => route.fulfill({ json: {
    trace_id: "agent-root", answer: "结果摘要", degraded: true, missing_aspects: ["年份"],
    status: "partial", citations: [{ ...reference, document_id: "doc", collection_id: "alpha", title: "B.txt" }],
  } }))
  await playground(page, true)
  await page.getByRole("button", { name: "问答" }).click()
  await expect(page.getByLabel("Top-K")).toHaveCount(0)
  await page.getByLabel("查询内容").fill("概括要点")
  const request = page.waitForRequest("**/api/v1/ask")
  await page.getByRole("button", { name: "运行问答" }).click()
  expect((await request).postDataJSON()).toEqual({ question: "概括要点", collection: "alpha", filters: {}, policy: "partial" })
  await expect(page.getByText("结果摘要")).toBeVisible()
  await expect(page.getByText(/降级.*年份/)).toBeVisible()
  await expect(page.getByText("B.txt")).toBeVisible()
  await expect(page.getByRole("link", { name: /agent-root/ })).toHaveAttribute("href", "#/traces/agent-root")
})

test("only the visible Trace list polls, and failed updates can be retried", async ({ page }) => {
  const visibility = (state: string) => page.evaluate(value => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value })
    document.dispatchEvent(new Event("visibilitychange"))
  }, state)
  const requests: string[] = []
  await page.route("**/api/v1/traces?minutes=60", route => {
    requests.push("list")
    if (requests.length === 2) return route.fulfill({ status: 500, json: { code: "FAILED" } })
    return route.fulfill({ json: [{
      trace_id: "trace-" + requests.length, stage: "root", status: "success", duration_ms: 12,
      timestamp: "2026-12-22T08:00:00Z", error_code: null,
    }] })
  })
  await page.route("**/api/v1/traces/trace-4", route => {
    requests.push("detail")
    return route.fulfill({ json: { trace_id: "trace-4", candidates: [], events: [] } })
  })
  await page.clock.install()
  await page.goto("/#/traces")
  await expect(page.getByRole("link", { name: /trace-1/ })).toBeVisible()
  await page.clock.fastForward(3000)
  await expect(page.getByRole("alert")).toContainText("上次成功")
  await page.getByRole("button", { name: "重试" }).click()
  await expect(page.getByRole("link", { name: /trace-3/ })).toBeVisible()
  await visibility("hidden")
  await page.clock.fastForward(12000)
  expect(requests.length).toBe(3)
  await visibility("visible")
  await page.getByRole("link", { name: /trace-4/ }).click()
  await expect(page.getByText("暂无指标")).toBeVisible()
  await page.clock.fastForward(12000)
  expect(requests).toEqual(["list", "list", "list", "list", "detail"])
  await page.getByRole("link", { name: "Traces", exact: true }).click()
  await expect(page.getByRole("link", { name: /trace-6/ })).toBeVisible()
})
