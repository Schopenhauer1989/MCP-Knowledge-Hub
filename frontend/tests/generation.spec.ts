import { expect, type Page } from "@playwright/test"
import { sidebarLanguage } from "./language"
import { test, upload } from "./workspace"

test.use({ model: true })

function click(page: Page, name: string) {
  return page.getByRole("button", { name, exact: true }).click()
}

test("M9-11 · AC31 · cancelling the remote transfer sends nothing and markup stays inert after consent", async ({
  page,
  api,
  workspace,
}) => {
  test.setTimeout(60000)
  await upload(page, api, { "guide.txt": "secret 😀hello hidden" })
  await click(page, "Generate questions")
  await page.getByLabel("Question language").selectOption("ja")
  await page.getByLabel("Question type").selectOption("paraphrase")
  await page.getByLabel("Number of questions").fill("2")
  await page.getByLabel("Original text").evaluate((area: HTMLTextAreaElement) => area.setSelectionRange(7, 14))
  await click(page, "Add selection")
  await click(page, "Preview generation")
  const dialog = page.getByRole("dialog")
  await expect(dialog).toContainText("openai")
  await expect(dialog).toContainText("fixed-vector")
  await expect(dialog).toContainText("😀hello")
  await expect(dialog).not.toContainText(/secret|hidden/)
  const start = page.getByRole("button", { name: "Start generation" })
  await expect(start).toBeDisabled()
  await click(page, "Cancel")
  expect(await workspace.command("calls")).toBe("0")
  await sidebarLanguage(page).selectOption("zh-CN")
  await expect(page.getByLabel("问题语言")).toHaveValue("ja")
  await sidebarLanguage(page).selectOption("en")
  await click(page, "Preview generation")
  await dialog.getByRole("checkbox").check()
  await start.click()
  await expect(page.getByText(/INVALID_QUESTION/)).toBeVisible()
  await page.reload()
  await click(page, "Review questions")
  const review = page.getByRole("region", { name: "Review questions" })
  await expect(review).toContainText('<img src=x onerror="document.title=123">')
  await expect(review.locator("img")).toHaveCount(0)
  await expect(review).toContainText("Pending review")
  await expect(review).toContainText("fixed-vector")
  await expect(review.getByRole("blockquote")).toHaveText("😀hello")
  expect(await workspace.command("calls")).toBe("1")
  const [approved] = JSON.parse(await workspace.command("approve"))
  expect(approved.status).toBe("approved")
  expect(approved.sources[0].kind).toBe("model")
})

async function multiple(page: Page, api: string) {
  await upload(page, api, { "guide.txt": "hello again" })
  await click(page, "Generate questions")
  await click(page, "Add entire document")
  await page.getByLabel("Number of questions").fill("11")
  await click(page, "Preview generation")
  await expect(page.getByRole("dialog")).toContainText("Model calls · 3")
  await page.getByRole("dialog").getByRole("checkbox").check()
  await click(page, "Start generation")
  await expect(page.getByText(/Batches completed · 1 · Saved for review · 4/)).toBeVisible()
}

test("M9-11 · stop between batches and review validated model output", async ({ page, api, workspace }) => {
  test.setTimeout(60000)
  await multiple(page, api)
  await click(page, "Stop generation")
  await expect(page.getByRole("alert")).toContainText("CANCELLED")
  await expect(page.getByText(/Batches completed · 1 · Saved for review · 4/)).toBeVisible()
  await click(page, "Review questions")
  await expect(page.getByLabel("Review queue").locator("option")).toHaveCount(4)
  await click(page, "Request information")
  await expect(page.getByText("Needs information", { exact: true })).toBeVisible()
  await click(page, "Edit question")
  await page.getByLabel("Evaluation question").fill("What is the greeting?")
  await click(page, "Submit for review")
  await page.getByLabel("Verified this passage").check()
  await click(page, "Approve")
  await expect(page.getByText("Approved", { exact: true })).toBeVisible()
  await click(page, "Reject")
  await expect(page.getByText("Rejected", { exact: true })).toBeVisible()
  await click(page, "Merge questions")
  await click(page, "Confirm merge")
  await expect(page.getByRole("button", { name: "Withdraw source" })).toHaveCount(2)
  await expect(page.getByLabel("Review queue").locator("option")).toHaveCount(3)
  expect(await workspace.command("calls")).toBe("2")
})

test("M9-11 · AC31 · revoke during batch two and deny the third call", async ({ page, api, workspace }) => {
  test.setTimeout(90000)
  await multiple(page, api)
  await click(page, "Review questions")
  await expect(page.getByRole("blockquote")).toHaveText("hello again")
  await workspace.command("revoke")
  await expect(page.getByRole("alert").first()).toContainText("403")
  await expect(page.getByRole("blockquote")).toHaveCount(0)
  await expect(page.getByLabel("Original text")).toHaveCount(0)
  await expect(page.getByText(/document.title=123/)).toHaveCount(0)
  expect(await workspace.command("calls")).toBe("2")
  expect(await (await page.request.get(api + "candidates")).json()).toEqual([])
  await workspace.command("restore")
  const approved = JSON.parse(await workspace.command("approve"))
  expect(approved).toHaveLength(4)
  for (const item of approved) {
    expect(item.status).toBe("approved")
    expect(item.sources[0].batch).toBe(1)
  }
})
