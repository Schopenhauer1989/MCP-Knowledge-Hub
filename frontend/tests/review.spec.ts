import { expect, type Page } from "@playwright/test"
import { sidebarLanguage } from "./language"
import { test, upload } from "./workspace"

function click(page: Page, name: string) {
  return page.getByRole("button", { name, exact: true }).click()
}

async function history(page: Page, api: string, kind = "correct") {
  const headers = { Origin: new URL(api).origin }
  const search = await (
    await page.request.post(api + "search", { headers, data: { collection: "demo", query: "hello" } })
  ).json()
  const marked = await page.request.post(api + "traces/" + search.trace_id + "/feedback", {
    headers,
    data: { kind, evidence_id: search.context[0].evidence_id },
  })
  expect(marked.ok()).toBeTruthy()
  await page.getByRole("link", { name: "Traces" }).click()
  await click(page, "Saved feedback")
  await page
    .getByRole("article")
    .filter({ hasText: search.trace_id })
    .getByRole("button", { name: "Use for evaluation" })
    .click()
}

test("M9-11 · AC31 · historical queries and filters need separate consent, including after reload", async ({
  page,
  api,
  workspace,
}) => {
  test.setTimeout(60000)
  let approvals = 0
  page.on("request", (request) => {
    if (request.url().endsWith("/candidate") && request.postDataJSON()?.confirm) approvals++
  })
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await history(page, api)
  const question = page.getByLabel("Evaluation question")
  await question.fill("Where is the guide?")
  await page.getByText("Strict filters").click()
  await page.getByLabel("Document ID", { exact: true }).fill(doc.document_id)
  await sidebarLanguage(page).selectOption("ja")
  await expect(page.getByLabel("評価用の質問")).toHaveValue("Where is the guide?")
  await sidebarLanguage(page).selectOption("en")
  await click(page, "Preview consent")
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText("Entered from history")
  await expect(dialog).toContainText(doc.document_id)
  await expect(dialog).toContainText("Where is the guide?")
  await click(page, "Cancel")
  const list = async () => (await page.request.get(api + "candidates")).json()
  expect(await list()).toEqual([])
  await click(page, "Preview consent")
  await click(page, "Save for review")
  await expect(page.getByRole("link", { name: "Review questions" })).toBeVisible()
  await page.reload()
  await click(page, "Saved feedback")
  expect(await list()).toEqual([
    expect.objectContaining({
      status: "pending",
      query: "Where is the guide?",
      filters: { document_id: doc.document_id },
      sources: [expect.objectContaining({ entry: "manual" })],
    }),
  ])
  expect(approvals).toBe(1)
  const [approved] = JSON.parse(await workspace.command("approve"))
  expect(approved.status).toBe("approved")
  expect(approved.sources[0].entry).toBe("manual")
})

test("M9-11 · Playground consent uses the explicit search input, including filters", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await page.getByRole("link", { name: "Playground" }).click()
  await page.getByLabel("Query").fill("hello")
  await page.getByText("Strict filters").click()
  await page.getByLabel("Document ID", { exact: true }).fill(doc.document_id)
  await click(page, "Run search")
  await click(page, "Search feedback")
  await page.getByLabel("Feedback type").selectOption("correct")
  await click(page, "Save feedback")
  await click(page, "Use for evaluation")
  await click(page, "Preview consent")
  await expect(page.getByRole("dialog")).toContainText("From Playground")
  await click(page, "Save for review")
  await expect(page.getByRole("link", { name: "Review questions" })).toBeVisible()
  expect(await (await page.request.get(api + "candidates")).json()).toEqual([
    expect.objectContaining({
      query: "hello",
      filters: { document_id: doc.document_id },
      sources: [expect.objectContaining({ entry: "playground" })],
    }),
  ])
})

async function saveHistory(page: Page, api: string, kind = "correct", query = "Where is the guide?") {
  await history(page, api, kind)
  await page.getByLabel("Evaluation question").fill(query)
  await click(page, "Preview consent")
  await click(page, "Save for review")
  await page.getByRole("link", { name: "Review questions" }).click()
  await click(page, "Review questions")
}

test("M9-11 · supplement negative feedback and recheck evidence after edits with generation off", async ({
  page,
  api,
  workspace,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const [doc] = await upload(page, api, { "guide.txt": "hello again" })
  await saveHistory(page, api, "irrelevant")
  const panel = page.getByRole("region", { name: /Review questions|审核题目/ })
  await expect(panel).toContainText("Needs information")
  await click(page, "Edit question")
  await page.getByLabel("Evaluation question").fill("What comes next?")
  await page.getByLabel("Original text").selectText()
  await click(page, "Add selection")
  await click(page, "Submit for review")
  await expect(panel.getByRole("blockquote")).toHaveText("hello again")
  const approve = page.getByRole("button", { name: "Approve" })
  await expect(approve).toBeDisabled()
  await page.getByRole("checkbox", { name: "Verified this passage" }).check()
  await sidebarLanguage(page).selectOption("zh-CN")
  await expect(panel.getByRole("blockquote")).toHaveText("hello again")
  await expect(panel.getByRole("checkbox", { name: "已核实此选段" })).toBeChecked()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await sidebarLanguage(page).selectOption("en")
  await approve.click()
  await expect(panel).toContainText("Approved")
  const [item] = await (await page.request.get(api + "candidates")).json()
  expect(item.verified_scope.versions).toEqual({ [doc.document_id]: doc.document_version_id })
  await upload(page, api, { "guide.txt": "changed" })
  await click(page, "Refresh questions")
  await expect(panel).toContainText("Evidence unavailable")
  await click(page, "Request information")
  await expect(panel).toContainText("Needs information")
  await click(page, "Reject")
  await expect(panel).toContainText("Rejected")
  const stale = JSON.parse(await workspace.command("stale " + item.candidate_id + " " + item.revision))
  expect(stale).toEqual({ code: "REVISION_CHANGED" })
})

test("M9-11 · no-answer approval is bound to the reviewed scope", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await saveHistory(page, api)
  await click(page, "Edit question")
  await page.getByLabel("No answer in this collection").check()
  await click(page, "Submit for review")
  await expect(page.getByText(doc.document_version_id, { exact: false })).toBeVisible()
  const approve = page.getByRole("button", { name: "Approve" })
  await expect(approve).toBeDisabled()
  await page.getByLabel("I verified that the listed scope has no answer").check()
  await approve.click()
  await expect(page.getByText("Approved", { exact: true })).toBeVisible()
  await upload(page, api, { "second.txt": "hello" })
  await click(page, "Refresh questions")
  await expect(page.getByRole("alert")).toContainText("Scope changed")
})

test("M9-11 · preview, cancel and confirm withdrawal after a merge", async ({ page, api }) => {
  await upload(page, api, { "guide.txt": "hello" })
  await saveHistory(page, api)
  const [first] = await (await page.request.get(api + "candidates")).json()
  await saveHistory(page, api, "correct", "Where is the guide now?")
  await page.getByLabel("Review queue").selectOption(first.candidate_id)
  await expect(page.getByText(/Similar question/)).toBeVisible()
  await click(page, "Merge questions")
  await click(page, "Confirm merge")
  const withdraw = page.getByRole("button", { name: "Withdraw source" })
  await expect(withdraw).toHaveCount(2)
  await withdraw.first().click()
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText("return to review")
  await click(page, "Cancel")
  await expect(withdraw).toHaveCount(2)
  await withdraw.first().click()
  await click(page, "Confirm withdrawal")
  await expect(withdraw).toHaveCount(1)
  await expect(page.getByText("Where is the guide?", { exact: true })).toHaveCount(0)
  await expect(page.getByText("Where is the guide now?", { exact: true })).toBeVisible()
  await withdraw.click()
  await expect(dialog).toContainText("delete the question")
  await click(page, "Confirm withdrawal")
  await expect(page.getByText(/No questions yet/)).toBeVisible()
  expect(await (await page.request.get(api + "candidates")).json()).toEqual([])
})

test("M9-11 · a competing decision invalidates an open review and its verification", async ({ page, api }) => {
  await upload(page, api, { "guide.txt": "hello" })
  await saveHistory(page, api)
  await page.getByLabel("Verified this passage").check()
  const [item] = await (await page.request.get(api + "candidates")).json()
  const changed = await page.request.post(api + "candidates/" + item.candidate_id + "/review", {
    headers: { Origin: new URL(api).origin },
    data: { action: "reject", revision: item.revision },
  })
  expect(changed.ok()).toBeTruthy()
  await click(page, "Approve")
  await expect(page.getByRole("alert")).toContainText("REVISION_CHANGED")
  await sidebarLanguage(page).selectOption("ja")
  await expect(page.getByRole("alert")).toContainText("REVISION_CHANGED")
  await expect(page.getByRole("blockquote")).toHaveCount(0)
  await sidebarLanguage(page).selectOption("en")
  await click(page, "Refresh questions")
  await expect(page.getByText("Rejected", { exact: true })).toBeVisible()
  await expect(page.getByLabel("Verified this passage")).toHaveCount(0)
})

test("M9-11 · history distinguishes unknown filters from a verified unfiltered question", async ({ page, api }) => {
  const [doc] = await upload(page, api, { "guide.txt": "hello" })
  await history(page, api)
  await page.getByLabel("Evaluation question").fill("Unknown filters")
  await expect(page.getByLabel("Original filters unknown")).toBeVisible()
  await page.getByLabel("Original filters unknown").check()
  await click(page, "Preview consent")
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText(doc.document_version_id)
  await expect(dialog).toContainText("Original filters unknown")
  await click(page, "Save for review")
  await page.getByRole("link", { name: "Review questions" }).click()
  await click(page, "Review questions")
  await expect(page.getByText("Needs information", { exact: true })).toBeVisible()
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0)
})
