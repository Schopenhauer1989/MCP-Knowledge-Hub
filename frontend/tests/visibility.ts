import type { Page } from "@playwright/test"

export function visibility(page: Page, state: DocumentVisibilityState) {
  return page.evaluate((value) => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value })
    document.dispatchEvent(new Event("visibilitychange"))
  }, state)
}
