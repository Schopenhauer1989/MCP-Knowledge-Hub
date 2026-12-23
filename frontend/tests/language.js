export function sidebarLanguage(page) {
  return page.getByRole("complementary").getByRole("combobox", { name: /^(Language|语言|言語)$/ })
}
