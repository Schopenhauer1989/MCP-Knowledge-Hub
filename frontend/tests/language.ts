import type { Page } from "@playwright/test"

export function sidebarLanguage(page: Page) {
  return page.getByRole("complementary").getByRole("combobox", { name: /^(Language|语言|言語)$/ })
}
