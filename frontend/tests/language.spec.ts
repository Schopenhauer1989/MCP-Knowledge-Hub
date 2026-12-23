import { sidebarLanguage } from "./language"
import { expect, test } from "@playwright/test"

for (const locale of ["zh-CN", "ja-JP"]) {
  test.describe(locale, () => {
    test.use({ locale })
    test("a new browser starts in English even before the session is ready", async ({ page }) => {
      await page.route("**/api/v1/session", async (route) => {
        await expect(page.getByRole("status")).toHaveText("Loading…")
        await route.fulfill({ json: { workspace_id: "demo", interface_version: "1" } })
      })
      await page.route("**/api/v1/components", (route) => route.fulfill({ json: [] }))
      await page.goto("/#/components")
      await expect(page.getByRole("navigation")).toBeVisible()
      const selector = sidebarLanguage(page)
      await expect(selector).toHaveAccessibleName("Language")
      await expect(selector.locator("option")).toHaveText(["English", "简体中文", "日本語"])
      await expect(selector.locator("option:checked")).toHaveText("English")
    })
  })
}

test("refresh restores the selected language for session failures, retries and disconnects", async ({ page }) => {
  const session = { workspace_id: "demo", interface_version: "1" }
  await page.route("**/api/v1/session", (route) => route.fulfill({ json: session }))
  await page.route("**/api/v1/components", (route) => route.fulfill({ json: [] }))
  await page.goto("/#/components")
  await expect(page.getByRole("navigation")).toBeVisible()
  const language = sidebarLanguage(page)
  await language.selectOption({ label: "日本語" })
  await page.route(
    "**/api/v1/session",
    async (route) => {
      await expect(page.getByRole("status")).toHaveText("読み込み中…")
      await route.abort()
    },
    { times: 1 },
  )
  await page.reload()
  const alert = page.getByRole("alert")
  await expect(alert).toContainText("ネットワークエラー")
  await expect(language.locator("option:checked")).toHaveText("日本語")
  await page.route("**/api/v1/components", (route) =>
    route.fulfill({ status: 409, json: { code: "WORKSPACE_MISMATCH" } }),
  )
  await page.getByRole("button", { name: "再試行" }).click()
  await expect(alert).toContainText("再接続")
  await language.selectOption({ label: "简体中文" })
  await expect(alert).toContainText("重新连接")
  await page.reload()
  await expect(alert).toContainText("重新连接")
  await language.selectOption({ label: "English" })
  await expect(alert).toContainText("reconnect")
})
