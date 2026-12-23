import { visibility } from "./visibility"
import { expect, test } from "@playwright/test"
import type { components } from "../src/api"

type Overview = components["schemas"]["Overview"]
const hour: Overview = {
  incomplete: 0,
  count: 1728,
  success_rate: 0.95,
  p50_ms: 125,
  p95_ms: 308,
  p99_ms: 470,
  failures: [
    {
      trace_id: "example-7",
      stage: "retrieval",
      status: "failed",
      timestamp: "2026-12-22T08:00:00Z",
      error_code: "timeout",
      duration_ms: 800,
    },
  ],
}

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/session", (route) =>
    route.fulfill({
      json: { workspace_id: "local-main", interface_version: "1" },
    }),
  )
  await page.route("**/api/v1/components", (route) => route.fulfill({ json: [] }))
  await page.route("**/api/v1/overview?minutes=60", (route) => route.fulfill({ json: hour }))
})

test("overview shows latency, volume, success rate and trace links for the selected time window", async ({ page }) => {
  await page.goto("/")
  for (const value of ["1,728", "95%", "125 ms", "308 ms", "470 ms", "timeout"]) {
    await expect(page.getByText(value, { exact: true })).toBeVisible()
  }
  await expect(page.getByRole("link", { name: /example-7/ })).toHaveAttribute("href", "#/traces/example-7")
})

test("an empty window or a missing percentile never implies a measured zero", async ({ page }) => {
  await page.route("**/api/v1/overview?minutes=1440", (route) =>
    route.fulfill({
      json: { ...hour, p50_ms: 0, p99_ms: null },
    }),
  )
  await page.route("**/api/v1/overview?minutes=10080", (route) =>
    route.fulfill({
      json: { count: 0, success_rate: null, p50_ms: null, p95_ms: null, p99_ms: null, failures: [] },
    }),
  )
  await page.goto("/")
  await page.getByRole("button", { name: "24 hours" }).click()
  await expect(page.getByText("0 ms", { exact: true })).toBeVisible()
  await expect(page.getByText("Unavailable", { exact: true })).toHaveCount(1)
  await page.getByRole("button", { name: "7 days" }).click()
  await expect(page.getByText("Unavailable", { exact: true })).toHaveCount(5)
  await expect(page.getByText("No requests in this window")).toBeVisible()
  const language = page.getByRole("complementary").getByRole("combobox")
  await language.selectOption("ja")
  await expect(page.getByRole("group", { name: "集計期間" }).getByRole("button", { pressed: true })).toHaveText(
    "7 日間",
  )
  await expect(page.getByText("この期間のリクエストはありません")).toBeVisible()
  await language.selectOption("zh-CN")
  await expect(page.getByText("暂无请求样本")).toBeVisible()
  await expect(page.getByText("timeout")).toHaveCount(0)
})

const plugin: SchemaComponent = {
  name: "example_retriever",
  category: "retriever",
  version: "2.0.0",
  status: "enabled",
  trace_id: null,
  capabilities: ["vector", "metadata"],
  parameters: { top_k: 4 },
  display_schema: {},
  metrics: {},
}

type SchemaComponent = components["schemas"]["Component"]

test("component status links to read-only Registry cards including optional components", async ({ page }) => {
  const methods: string[] = []
  await page.route("**/api/v1/components", (route) => {
    methods.push(route.request().method())
    return route.fulfill({ json: [plugin, { ...plugin, name: "reranker", status: "unavailable" }] })
  })
  await page.goto("/")
  await expect(page.getByText("reranker")).toBeVisible()
  await expect(page.getByText("Not installed or unavailable")).toBeVisible()
  await page.getByRole("link", { name: "Components" }).click()
  await expect(page.getByRole("heading", { name: "example_retriever" })).toBeVisible()
  for (const value of ["vector", "metadata", "2.0.0", "top_k", "4", "Enabled", "Not installed or unavailable"]) {
    await expect(page.getByText(value, { exact: true }).first()).toBeVisible()
  }
  expect(methods).toEqual(["GET", "GET"])
})

const metrics = { visited_nodes: 128, cache_hit_rate: 0.87 }
const display = {
  cache_hit_rate: { label: "缓存命中率", type: "number", unit: "ratio", display: "percentage" },
}

test("new metrics are discovered without requiring display hints", async ({ page }) => {
  let display_schema: Record<string, unknown> = { schema_version: "1", display }
  await page.route("**/api/v1/components", (route) =>
    route.fulfill({
      json: [{ ...plugin, metrics, display_schema }],
    }),
  )
  await page.goto("/#/components")
  await expect(page.getByText("缓存命中率")).toBeVisible()
  await expect(page.getByText("87%", { exact: true })).toBeVisible()
  await expect(page.getByText("128", { exact: true })).toBeVisible()
  display_schema = {}
  await page.reload()
  await expect(page.getByText("cache_hit_rate")).toBeVisible()
  await expect(page.getByText("0.87", { exact: true })).toBeVisible()
  await expect(page.getByText("128", { exact: true })).toBeVisible()
})

test("a failed Trace reads its own snapshot after an upgrade and removal", async ({ page }) => {
  const trace_id = "example-7"
  const updated = { schema_version: "2", display: { visited_nodes: { unit: "batches" } } }
  let installed = [{ ...plugin, metrics, display_schema: updated }]
  await page.route("**/api/v1/components", (route) => route.fulfill({ json: installed }))
  await page.route("**/api/v1/traces/example-7", (route) =>
    route.fulfill({
      json: {
        trace_id,
        candidates: [],
        events: [
          {
            trace_id,
            event_id: "event-1",
            seq: 1,
            span_id: "s1",
            parent_span_id: null,
            stage: "retrieval",
            kind: "failed",
            timestamp: "2026-12-22T08:00:00Z",
            component_id: plugin.name,
            component_version: "1.5",
            metrics: { ...metrics, visited_nodes: 1234, precision: 0.00000125, tiny_rate: 0.00000125 },
            display_schema: {
              schema_version: "1",
              properties: {
                ...display,
                tiny_rate: { type: "number", unit: "ratio", display: "percentage" },
                visited_nodes: { type: "integer", unit: "nodes" },
              },
            },
          },
        ],
      },
    }),
  )
  await page.goto("/#/components")
  await expect(page.getByText("128 batches")).toBeVisible()
  await page.getByRole("link", { name: "Overview" }).click()
  await page.getByRole("link", { name: /example-7/ }).click()
  await expect(page.getByText("1,234 nodes")).toBeVisible()
  await expect(page.getByText("87%")).toBeVisible()
  installed = []
  await page.reload()
  for (const [locale, stage, status] of [
    ["en", "Retrieval", "Failed"],
    ["zh-CN", "检索", "失败"],
    ["ja", "検索", "失敗"],
  ]) {
    await page.getByRole("complementary").getByRole("combobox").selectOption(locale)
    const timeline = page.getByRole("region")
    await expect(timeline).toContainText(stage)
    await expect(timeline).toContainText(status)
    for (const value of ["1,234 nodes", "87%", "缓存命中率", "1.5", "0.00000125", "0.000125%"])
      await expect(page.getByText(value, { exact: true })).toBeVisible()
  }
})

test("untrusted extensions remain readable as inert values and cannot break adjacent fields", async ({ page }) => {
  const requests: string[] = []
  await page.route("**/plugin*", (route) => {
    requests.push(route.request().url())
    return route.abort()
  })
  const label = '<img src="/plugin" onerror="fetch(\'/plugin-error\')">'
  const value = "<script>fetch('/plugin-script')</script>"
  const fields = {
    unsafe: value,
    unsupported: 0.78,
    invalid: { toString: null, nested: "inside" },
    numbers: Array.from({ length: 11 }, (_, index) => "value-" + index),
    ...metrics,
  }
  await page.route("**/api/v1/components", (route) =>
    route.fulfill({
      json: [
        {
          ...plugin,
          metrics: fields,
          display_schema: {
            display: {
              unsafe: { label },
              unsupported: { display: "/plugin.js" },
              invalid: { label: {} },
              ...display,
            },
          },
        },
      ],
    }),
  )
  await page.goto("/#/components")
  for (const text of [label, value, "0.78", "87%", "128", "value-0"]) {
    await expect(page.getByText(text, { exact: true })).toBeVisible()
  }
  await expect(page.getByText("inside")).toBeHidden()
  await page.getByText("Expand object").click()
  await expect(page.getByText("inside")).toBeVisible()
  await expect(page.getByText("value-10")).toBeHidden()
  await page.getByRole("button", { name: "Next page" }).click()
  await expect(page.getByText("value-10")).toBeVisible()
  expect(requests).toEqual([])
})

test("overview polling pauses while hidden and resumes in the selected window", async ({ page }) => {
  let requests = 0
  await page.route("**/api/v1/overview?minutes=1440", (route) =>
    route.fulfill({ json: { ...hour, count: ++requests * 11 } }),
  )
  await page.clock.install()
  await page.goto("/")
  await page.getByRole("button", { name: "24 hours" }).click()
  await expect(page.getByText("11", { exact: true })).toBeVisible()
  await page.clock.fastForward(10_000)
  await expect(page.getByText("22", { exact: true })).toBeVisible()
  await visibility(page, "hidden")
  await page.clock.fastForward(40_000)
  expect(requests).toBe(2)
  await visibility(page, "visible")
  await expect(page.getByText("33", { exact: true })).toBeVisible()
})

test("a failed refresh keeps the last sample and offers a retry for that same window", async ({ page }) => {
  let requests = 0
  await page.route("**/api/v1/overview?minutes=1440", (route) =>
    ++requests === 2
      ? route.fulfill({ status: 503, json: { code: "unavailable" } })
      : route.fulfill({ json: { ...hour, count: requests * 100 } }),
  )
  await page.clock.install()
  await page.goto("/")
  await page.getByRole("button", { name: "24 hours" }).click()
  await expect(page.getByText("100", { exact: true })).toBeVisible()
  await page.clock.fastForward(10_000)
  await expect(page.getByRole("alert")).toHaveText(/Last success.*\d+:\d+:\d+/)
  await expect(page.getByText("100", { exact: true })).toBeVisible()
  await page.getByRole("button", { name: "Retry" }).click()
  await expect(page.getByText("300", { exact: true })).toBeVisible()
  await expect(page.getByRole("alert")).toHaveCount(0)
})

test("long identifiers stay readable on narrow screens", async ({ page }) => {
  const name = "external_" + "retriever_".repeat(9)
  await page.setViewportSize({ width: 360, height: 760 })
  await page.route("**/api/v1/components", (route) => route.fulfill({ json: [{ ...plugin, name }] }))
  await page.goto("/")
  await expect(page.getByText(name)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
  await page.getByRole("link", { name: "Components" }).click()
  await expect(page.getByRole("heading", { name })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
})

test("invalid metric types fall back to raw values without hiding the next component", async ({ page }) => {
  await page.route("**/api/v1/components", (route) =>
    route.fulfill({
      json: [
        {
          ...plugin,
          metrics: { miss: 0.75, ...metrics },
          display_schema: { display: { miss: { type: "integer", unit: "count" }, ...display } },
        },
        { ...plugin, name: "optional", parameters: null, metrics: null, status: "unavailable" },
      ],
    }),
  )
  await page.goto("/#/components")
  await expect(page.getByText("0.75", { exact: true })).toBeVisible()
  await expect(page.getByText("87%", { exact: true })).toBeVisible()
  await expect(page.getByText("Not installed or unavailable")).toBeVisible()
})

test("the same failure and measurements follow the selected language", async ({ page }) => {
  const timestamp = hour.failures[0].timestamp
  await page.route("**/api/v1/overview?minutes=60", (route) =>
    route.fulfill({
      json: {
        ...hour,
        success_rate: 0.9535,
        p50_ms: 1234.125,
        failures: [{ ...hour.failures[0], error_code: "TIMEOUT" }],
      },
    }),
  )
  await page.goto("/")
  const failure = page.getByRole("link", { name: /example-7/ })
  for (const [locale, stage, reason] of [
    ["en", "Retrieval", "Timed out"],
    ["zh-CN", "检索", "超时"],
    ["ja", "検索", "タイムアウト"],
  ]) {
    await page.getByRole("complementary").getByRole("combobox").selectOption(locale)
    const date = await page.evaluate(
      ([locale, timestamp]) => new Date(timestamp).toLocaleString(locale),
      [locale, timestamp],
    )
    await expect(failure).toContainText(date)
    await expect(failure).toContainText(stage)
    await expect(failure).toContainText(reason)
    await expect(failure).toContainText("TIMEOUT")
    for (const text of ["1,728", "95.35%", "1,234.125 ms"])
      await expect(page.getByText(text, { exact: true })).toBeVisible()
  }
})

test("configured component capabilities have explanations without rewriting plugin data", async ({ page }) => {
  const model = {
    ...plugin,
    name: "model-A",
    category: "llm",
    status: "configured",
    capabilities: ["tools", "streaming"],
    parameters: { provider: "example" },
  }
  await page.route("**/api/v1/components", (route) =>
    route.fulfill({ json: [model, { ...plugin, capabilities: ["tools"] }] }),
  )
  await page.goto("/#/components")
  await page.getByRole("complementary").getByRole("combobox").selectOption("ja")
  const configured = page.getByRole("article").filter({ hasText: "model-A" })
  await expect(configured).toContainText("言語モデル")
  await expect(configured).toContainText("ツール呼び出し")
  await expect(configured).toContainText("tools")
  await expect(configured).toContainText("example")
  await expect(
    page.getByRole("article").filter({ hasText: plugin.name }).getByText("tools", { exact: true }),
  ).toBeVisible()
})
