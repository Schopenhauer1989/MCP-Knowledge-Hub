import { visibility } from "./visibility"
import { expect, test, type Page } from "@playwright/test"

async function playground(page: Page, agent = false) {
  const workspace = { workspace_id: "test", interface_version: "1" }
  await page.route("**/api/v1/diagnostics", (route) =>
    route.fulfill({ json: { ...workspace, pid: 1, agent, rerank: true } }),
  )
  await page.route("**/api/v1/collections", (route) =>
    route.fulfill({
      json: [
        { collection: "alpha", generation: "1" },
        { collection: "beta", generation: "2" },
      ],
    }),
  )
  await page.goto("/#/playground")
}

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/session", (route) =>
    route.fulfill({ json: { workspace_id: "test", interface_version: "1" } }),
  )
})

const empty = { trace_id: "root-search", status: "success", snapshot_id: "s", candidates: [], context: [] }

test("search runs with hard filters and reranking while answering is disabled", async ({ page }) => {
  await page.route("**/api/v1/search", (route) => route.fulfill({ json: empty }))
  await playground(page)
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeDisabled()
  await page.getByLabel("Query").fill("match")
  await page.getByLabel("Collection").selectOption("beta")
  await page.getByLabel("Top-K").fill("2")
  await page.getByLabel("Rerank").check()
  await page.getByText("Strict filters").click()
  await page.getByLabel("Source key").fill("B.txt")
  const request = page.waitForRequest("**/api/v1/search")
  await page.getByRole("button", { name: "Run search" }).click()
  expect((await request).postDataJSON()).toEqual({
    query: "match",
    collection: "beta",
    top_k: 2,
    rerank: true,
    filters: { source_key: "B.txt" },
  })
  await expect(page.getByText("No matching candidates")).toBeVisible()
  await expect(page.getByRole("link", { name: /root-search/ })).toHaveAttribute("href", "#/traces/root-search")
})

const chunk = "b".repeat(64)
const version = "d".repeat(64)
const reference = {
  document_version_id: version,
  evidence_id: "a".repeat(64) + ":" + chunk,
  source_ranges: [{ start: 0, end: 5, block_id: "line" }],
}
const evidence = {
  ...reference,
  chunk_ids: [chunk],
  text: "match",
  title: "B.txt",
  collection_id: "alpha",
  truncated: false,
}

test("degraded hits stay readable and failed retries cannot show stale evidence", async ({ page }) => {
  let attempts = 0
  await page.route("**/api/v1/search", (route) => {
    attempts++
    if (attempts === 1)
      return route.fulfill({
        json: {
          ...empty,
          status: "degraded",
          failed_routes: { dense: "TIMEOUT" },
          warnings: ["rerank: INVALID_SCORES", "plugin: {{name}}", "rerank: FUTURE_WARNING"],
          candidates: [{ chunk_id: chunk, stage_rank: 1, scores: { bm25: 2 }, route_ranks: { bm25: 1 } }],
          context: [evidence],
          tokens_used: 5,
        },
      })
    if (attempts === 2) return route.fulfill({ status: 403, json: { code: "ACCESS_DENIED" } })
    return route.fulfill({ json: { trace_id: "failed-root", code: "FAILED", retryable: true } })
  })
  await playground(page)
  await page.getByLabel("Query").fill("match")
  const run = page.getByRole("button", { name: "Run search" })
  await run.click()
  await expect(page.getByText(/Degraded.*dense.*TIMEOUT/)).toBeVisible()
  await expect(page.getByText("rerank: FUTURE_WARNING")).toBeVisible()
  const language = page.getByRole("complementary").getByRole("combobox")
  await language.selectOption("zh-CN")
  await expect(page.getByText(/向量检索.*超时.*重排.*分数无效.*INVALID_SCORES.*plugin: {{name}}/)).toBeVisible()
  await language.selectOption("ja")
  await expect(page.getByText(/ベクトル検索.*タイムアウト.*再ランキング.*スコアが無効.*INVALID_SCORES/)).toBeVisible()
  await language.selectOption("en")
  await expect(page.getByText("match", { exact: true }).last()).toBeVisible()
  await run.click()
  await expect(page.getByRole("alert")).toContainText("Request failed")
  await expect(page.getByRole("alert")).toContainText(/403.*Access denied.*ACCESS_DENIED/)
  await language.selectOption("ja")
  await expect(page.getByRole("alert")).toContainText(/403.*アクセスが拒否.*ACCESS_DENIED/)
  await language.selectOption("en")
  expect(attempts).toBe(2)
  await expect(page.getByText("B.txt")).toHaveCount(0)
  await page.getByRole("button", { name: "Retry" }).click()
  await expect(page.getByRole("alert")).toContainText("Execution failed")
  await expect(page.getByRole("link", { name: /failed-root/ })).toBeVisible()
  await expect(page.getByText("No matching candidates")).toHaveCount(0)
})

for (const [locale, search, ask, query, run, heading] of [
  ["en", "Search", "Ask", "Question", "Get answer", "Answer"],
  ["zh-CN", "检索", "问答", "问题", "运行问答", "问答结果"],
  ["ja", "検索", "質問応答", "質問", "回答を生成", "回答結果"],
]) {
  test(`${locale} answering uses its own request and root Trace`, async ({ page }) => {
    await page.route("**/api/v1/ask", (route) =>
      route.fulfill({
        json: {
          trace_id: "agent-root",
          answer: "结果摘要",
          degraded: true,
          missing_aspects: ["年份"],
          status: "partial",
          citations: [{ ...reference, document_id: "doc", collection_id: "alpha", title: "B.txt" }],
        },
      }),
    )
    await playground(page, true)
    const language = page.getByRole("complementary").getByRole("combobox")
    await language.selectOption(locale)
    await expect(page.getByRole("button", { name: search, exact: true })).toHaveAttribute("aria-pressed", "true")
    await page.getByRole("button", { name: ask, exact: true }).click()
    await expect(page.getByLabel("Top-K")).toHaveCount(0)
    await page.getByLabel(query).fill("概括要点")
    const request = page.waitForRequest("**/api/v1/ask")
    await page.getByRole("button", { name: run }).click()
    expect((await request).postDataJSON()).toEqual({
      question: "概括要点",
      collection: "alpha",
      filters: {},
      policy: "partial",
    })
    await expect(page.getByRole("blockquote")).toHaveText("结果摘要")
    await expect(page.getByRole("textbox")).toHaveValue("概括要点")
    await expect(page.getByRole("heading", { name: new RegExp(heading) })).toBeVisible()
    await language.selectOption("en")
    await expect(page.getByRole("blockquote")).toHaveText("结果摘要")
    await expect(page.getByRole("textbox")).toHaveValue("概括要点")
    await expect(page.getByText(/Degraded.*年份/)).toBeVisible()
    await expect(page.getByText("B.txt")).toBeVisible()
    await expect(page.getByRole("link", { name: /agent-root/ })).toHaveAttribute("href", "#/traces/agent-root")
  })
}
test("only the visible Trace list polls, and failed updates can be retried", async ({ page }) => {
  const requests: string[] = []
  await page.route("**/api/v1/traces?minutes=60", (route) => {
    requests.push("list")
    if (requests.length === 2) return route.fulfill({ status: 500, json: { code: "FAILED" } })
    return route.fulfill({
      json: [
        {
          trace_id: "trace-" + requests.length,
          stage: "root",
          status: "success",
          duration_ms: 12,
          timestamp: "2026-12-22T08:00:00Z",
          error_code: null,
        },
      ],
    })
  })
  await page.route("**/api/v1/traces/trace-4", (route) => {
    requests.push("detail")
    return route.fulfill({ json: { trace_id: "trace-4", candidates: [], events: [] } })
  })
  await page.clock.install()
  await page.goto("/#/traces")
  await expect(page.getByRole("link", { name: /trace-1/ })).toBeVisible()
  await page.clock.fastForward(3000)
  await expect(page.getByRole("alert")).toContainText("Last success")
  await page.getByRole("button", { name: "Retry" }).click()
  await expect(page.getByRole("link", { name: /trace-3/ })).toBeVisible()
  await visibility(page, "hidden")
  await page.clock.fastForward(12000)
  expect(requests.length).toBe(3)
  await visibility(page, "visible")
  await page.getByRole("link", { name: /trace-4/ }).click()
  await expect(page.getByText("No metrics available")).toBeVisible()
  await page.clock.fastForward(12000)
  expect(requests).toEqual(["list", "list", "list", "list", "detail"])
  await page.getByRole("link", { name: "Traces", exact: true }).click()
  await expect(page.getByRole("link", { name: /trace-6/ })).toBeVisible()
})

const a = "1".repeat(64)
const c = "c".repeat(64)
const ok = { status: "success" }
const trace_id = "root-search"
function span(stage: string, start: number, end: number, data: object = {}, pipeline = trace_id) {
  const id = pipeline + "-" + stage
  const event = {
    stage,
    trace_id,
    span_id: id,
    pipeline_trace_id: pipeline,
    parent_span_id: stage === "root" ? null : "root-search-root",
  }
  const timestamp = (ms: number) => new Date(Date.UTC(2026, 11, 22, 8, 0, 0, ms)).toISOString()
  return [
    { ...event, event_id: id + "-start", kind: "start", timestamp: timestamp(start) },
    { ...event, event_id: id + "-end", kind: "success", duration_ms: end - start, timestamp: timestamp(end), ...data },
  ]
}
function ordered(events: ReturnType<typeof span>) {
  return events.sort((x, y) => x.timestamp.localeCompare(y.timestamp)).map((event, seq) => ({ ...event, seq }))
}
const replay = {
  trace_id,
  ...ok,
  first_drop: "rerank",
  stages: {
    dense: { ...ok, rank: 2, score: 0.4, reference },
    bm25: { ...ok, rank: 1, score: 2.4, reference },
    fusion: { ...ok, rank: 1, score: 0.03252 },
    rerank: { ...ok, rank: 3, score: 1, reason: "top_k", top_k: 2 },
    context: { ...ok, rank: null },
  },
}
const leader = { chunk_id: chunk, replay }
const fixedTrace = {
  trace_id,
  events: ordered([
    ...span("root", 0, 100),
    ...span("dense", 10, 60, {
      dense: {
        candidate_count: 2,
        minimum: 0.4,
        median: 0.65,
        maximum: 0.9,
        hits: [
          { chunk_id: a, rank: 1, score: 0.9 },
          { chunk_id: chunk, rank: 2, score: 0.4 },
        ],
      },
    }),
    ...span("bm25", 15, 55, {
      bm25: {
        candidate_count: 2,
        minimum: 1.2,
        median: 1.8,
        maximum: 2.4,
        hits: [
          { chunk_id: chunk, rank: 1, score: 2.4 },
          { chunk_id: c, rank: 2, score: 1.2 },
        ],
      },
    }),
    ...span("fusion", 65, 70),
    ...span("rerank", 70, 90),
    ...span("context", 90, 95),
  ]),
  candidates: [
    leader,
    {
      chunk_id: a,
      replay: {
        trace_id,
        ...ok,
        first_drop: null,
        stages: {
          dense: { ...ok, rank: 1, score: 0.9 },
          bm25: { ...ok, rank: null, score: null },
          fusion: { ...ok, rank: 2, score: 0.01639 },
          rerank: { ...ok, rank: 2, score: 2 },
          context: { ...ok, rank: 2 },
        },
      },
    },
    {
      chunk_id: c,
      replay: {
        trace_id,
        ...ok,
        first_drop: null,
        stages: {
          dense: { ...ok, rank: null, score: null },
          bm25: { ...ok, rank: 2, score: 1.2 },
          fusion: { ...ok, rank: 3, score: 0.01613 },
          rerank: { ...ok, rank: 1, score: 3 },
          context: { ...ok, rank: 1 },
        },
      },
    },
  ],
}

test("the fusion leader falls below the rerank cutoff in overlapping recall spans", async ({ page }) => {
  await page.route("**/api/v1/traces/root-search", (route) => route.fulfill({ json: fixedTrace }))
  await page.goto("/#/traces/root-search")
  const spans = page.getByRole("region", { name: "Timeline" })
  await expect(spans).toContainText("100 ms")
  await expect(spans).toContainText(/dense.*\+10 ms.*50 ms/)
  await expect(spans).toContainText(/BM25.*\+15 ms.*40 ms/)
  await expect(page.getByRole("region", { name: "Score distribution" })).toContainText(/dense.*0.4.*0.65.*0.9/)
  const row = page.getByRole("row", { name: /bbbbbbbb/ })
  await expect(row.getByRole("cell")).toHaveText(["#2 0.4", "#1 2.4", "#1 0.03252", "#3 1", "", /Rerank.*Top-K 2/])
  await expect(
    page
      .getByRole("row", { name: /11111111/ })
      .getByRole("cell")
      .nth(1),
  ).toBeEmpty()
})

test("a dropped row reads its original evidence, without switching versions after cleanup or denial", async ({
  page,
}) => {
  await page.route("**/api/v1/traces/root-search", (route) => route.fulfill({ json: fixedTrace }))
  const reads: string[] = []
  await page.route("**/api/v1/evidence/**", (route) => {
    reads.push(decodeURIComponent(new URL(route.request().url()).pathname))
    if (reads.length === 1) return route.fulfill({ json: evidence })
    if (reads.length === 2) return route.fulfill({ status: 403, json: { code: "ACCESS_DENIED" } })
    return route.fulfill({ status: 404, json: { code: "EVIDENCE_UNAVAILABLE" } })
  })
  await page.goto("/#/traces/root-search")
  const row = page.getByRole("row", { name: /bbbbbbbb/ })
  await row.getByText(/Top-K 2/).click()
  await expect(page.getByText("match", { exact: true })).toBeVisible()
  await expect(page.getByText(version, { exact: true })).toBeVisible()
  await row.getByRole("button").click()
  await expect(page.getByRole("alert")).toContainText("Source unavailable")
  await expect(page.getByText("match", { exact: true })).toHaveCount(0)
  await page.getByRole("button", { name: "Retry" }).click()
  await expect.poll(() => reads).toEqual(Array(3).fill("/api/v1/evidence/" + reference.evidence_id))
  await expect(page.getByRole("alert")).toContainText("Source unavailable")
  await expect(row).toContainText("Top-K 2")
})

const merged = {
  ...reference,
  evidence_id: reference.evidence_id + "," + a + "," + c + ":4",
  source_ranges: [{ start: 0, end: 4, block_id: "line" }],
}
const supplement = {
  trace_id,
  events: ordered([
    ...span("root", 0, 200),
    ...span("dense", 10, 50, { attempt: 1 }, "first"),
    ...span("bm25", 100, 140, { attempt: 2 }, "second"),
    ...span(
      "context",
      150,
      180,
      {
        attempt: 2,
        context: {
          max_tokens: 4,
          top_k: 3,
          hits: [
            {
              rank: 1,
              chunk_ids: [chunk, a, c],
              omitted_chunk_ids: [c],
              reference: merged,
              truncated: true,
              reason: "max_tokens",
              tokens_used: 4,
            },
          ],
        },
      },
      "second",
    ),
  ]),
  candidates: [
    {
      chunk_id: chunk,
      replay: {
        ...ok,
        trace_id: "first",
        first_drop: null,
        stages: { dense: { ...ok, rank: 1, score: 0.8, reference } },
      },
    },
    ...[a, chunk, c].map((id, index) => ({
      chunk_id: id,
      replay: {
        ...ok,
        trace_id: "second",
        first_drop: id === c ? "context" : null,
        stages: {
          bm25: { ...ok, rank: index + 1 },
          context: {
            ...ok,
            rank: id === c ? null : 1,
            reference: id === c ? null : merged,
            reason: "max_tokens",
            max_tokens: 4,
          },
        },
      },
    })),
  ],
}

test("supplemental retrieval keeps separate ranks and reads only the merged visible prefix", async ({ page }) => {
  await page.route("**/api/v1/traces/root-search", (route) => route.fulfill({ json: supplement }))
  const reads: string[] = []
  await page.route("**/api/v1/evidence/**", (route) => {
    reads.push(decodeURIComponent(new URL(route.request().url()).pathname))
    return route.fulfill({
      json: {
        ...evidence,
        ...merged,
        text: "甲🔎乙丙",
        chunk_ids: [chunk, a, c],
        truncated: true,
      },
    })
  })
  await page.goto("/#/traces/root-search")
  const first = page.getByRole("region", { name: "Retrieval round 1" })
  const second = page.getByRole("region", { name: "Retrieval round 2" })
  await expect(first.getByRole("row", { name: /bbbbbbbb/ })).toContainText("#1")
  await expect(first.getByRole("columnheader", { name: /BM25|Rerank/ })).toHaveCount(0)
  await expect(second.getByRole("row", { name: /bbbbbbbb/ })).toContainText("#2")
  await expect(second.getByRole("row", { name: /cccccccc/ })).toContainText("Context · Token budget 4")
  await expect(second).toContainText(/Merged.*3.*Truncated.*4.*Excluded.*cccccccc/)
  await second.getByRole("button", { name: /Context citation #1/ }).click()
  await expect(second.getByText("甲🔎乙丙")).toBeVisible()
  await expect(second.getByText("[0, 4)")).toBeVisible()
  expect(reads).toEqual(["/api/v1/evidence/" + merged.evidence_id])
})

test("narrow views keep the page within the viewport even with long identifiers", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  await page.route("**/api/v1/traces/root-search", (route) => route.fulfill({ json: fixedTrace }))
  await page.route("**/api/v1/evidence/**", (route) => route.fulfill({ json: evidence }))
  await page.goto("/#/traces/root-search")
  await page.getByRole("button", { name: /bbbbbbbb/ }).click()
  await expect(page.getByText("match", { exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
})

test("a published import keeps both retry diagnostics when the language changes", async ({ page }) => {
  const trace_id = "document"
  const stage = "ingest"
  const error = { trace_id, stage, code: "STAGE_FAILED", safe_message: "stage execution failed", retryable: true }
  const events = ["start", "retry_attempt", "retry_attempt", "staged", "published"].map((kind, index) => ({
    trace_id,
    stage,
    kind,
    span_id: "import",
    event_id: "event-" + index,
    seq: index + 1,
    timestamp: new Date(Date.UTC(2026, 11, 22, 8, 0, 0, 100 * index)).toISOString(),
    duration_ms: 100 * index,
    error: kind === "retry_attempt" ? error : null,
  }))
  await page.route("**/api/v1/traces/document", (route) =>
    route.fulfill({ json: { trace_id, events, candidates: [] } }),
  )
  await page.goto("/#/traces/document")
  const language = page.getByRole("complementary").getByRole("combobox")
  await expect(page.getByText("Published (published)")).toBeVisible()
  await expect(page.getByText("Retry (retry_attempt) · Stage failed (STAGE_FAILED)")).toHaveCount(2)
  await language.selectOption("zh-CN")
  await expect(page.getByText("重试 (retry_attempt) · 阶段执行失败 (STAGE_FAILED)")).toHaveCount(2)
  await language.selectOption("ja")
  await expect(page.getByText("再試行 (retry_attempt) · 処理段階でエラーが発生しました (STAGE_FAILED)")).toHaveCount(2)
  await expect(page.getByText("公開済み (published)")).toBeVisible()
})

test("sub-millisecond recall offsets stay distinct in short Traces", async ({ page }) => {
  const events = [...span("root", 0, 1), ...span("dense", 0, 1, { duration_ms: 0.5 })]
  events[0].timestamp = "2026-12-22T08:00:00.000000Z"
  events[2].timestamp = "2026-12-22T08:00:00.000315Z"
  events[3].timestamp = "2026-12-22T08:00:00.000815Z"
  await page.route("**/api/v1/traces/root-search", (route) =>
    route.fulfill({
      json: {
        trace_id,
        events: ordered(events),
        candidates: [],
      },
    }),
  )
  await page.goto("/#/traces/root-search")
  await expect(page.getByRole("region", { name: "Timeline" })).toContainText(/dense.*\+0.315 ms.*0.5 ms/)
})

test("a changed query cannot be mistaken for the previous root Trace", async ({ page }) => {
  await page.route("**/api/v1/search", (route) => route.fulfill({ json: empty }))
  await playground(page)
  await page.getByLabel("Query").fill("match")
  await page.getByRole("button", { name: "Run search" }).click()
  await expect(page.getByRole("link", { name: /root-search/ })).toBeVisible()
  await page.getByLabel("Collection").selectOption("beta")
  await expect(page.getByRole("link", { name: /root-search/ })).toHaveCount(0)
})

test("language changes keep drafts, pending searches, results and open Trace evidence", async ({ page }) => {
  const language = page.getByRole("complementary").getByRole("combobox")
  const nav = page.getByRole("navigation")
  await page.route("**/api/v1/search", async (route) => {
    await expect(nav.getByRole("link", { name: "プレイグラウンド" })).toBeVisible()
    await route.fulfill({ json: empty })
  })
  await page.route("**/api/v1/traces/root-search", (route) => route.fulfill({ json: fixedTrace }))
  await page.route("**/api/v1/evidence/**", (route) => route.fulfill({ json: evidence }))
  await playground(page)
  const query = page.getByRole("textbox")
  await page.getByRole("button", { name: "Run search" }).click()
  await expect(page.getByRole("alert")).toHaveText("Fill in the required field.")
  await language.selectOption("ja")
  await expect(page.getByRole("alert")).toHaveText("必須項目を入力してください。")
  await query.fill("match")
  await language.selectOption({ label: "简体中文" })
  await expect(nav.getByRole("link", { name: "检索实验室" })).toBeVisible()
  await expect(query).toHaveValue("match")
  await page.getByRole("button", { name: "运行检索" }).click()
  await expect(query).toBeDisabled()
  await language.selectOption({ label: "日本語" })
  const trace = page.getByRole("link", { name: /root-search/ })
  await expect(trace).toBeVisible()
  await language.selectOption({ label: "English" })
  await expect(nav.getByRole("link", { name: "Playground" })).toBeVisible()
  await expect(query).toHaveValue("match")
  await expect(page.getByText("No matching candidates")).toBeVisible()
  await language.selectOption("ja")
  await expect(page.getByText("候補が見つかりません")).toBeVisible()
  await trace.click()
  await expect(page.getByRole("heading", { name: "トレースの詳細" })).toBeVisible()
  await page
    .getByRole("row", { name: /bbbbbbbb/ })
    .getByRole("button")
    .click()
  await expect(page.getByText("match", { exact: true })).toBeVisible()
  await language.selectOption({ label: "简体中文" })
  await expect(nav.getByRole("link", { name: "检索实验室" })).toBeVisible()
  await expect(page.getByRole("heading", { name: "候选排名" })).toBeVisible()
  await expect(page).toHaveURL(/#\/traces\/root-search$/)
  await expect(page.getByText("[0, 5)", { exact: true })).toBeVisible()
  await expect(page.getByText(version, { exact: true })).toBeVisible()
  await expect(page.getByText("match", { exact: true })).toBeVisible()
})
