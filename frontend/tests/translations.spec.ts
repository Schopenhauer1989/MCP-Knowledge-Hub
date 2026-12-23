import { expect, test } from "@playwright/test"
import { spawnSync } from "node:child_process"
import { mkdirSync, writeFileSync } from "node:fs"
import { join } from "node:path"

test("translation check locates missing and extra keys and interpolation parameters", () => {
  const directory = test.info().outputPath("locales")
  mkdirSync(directory)
  const english = { heading: "Test", text: "{{name}} {{total}} {{name}}" }
  for (const [language, page] of Object.entries({
    en: english,
    "zh-CN": { text: "{{name}} {{value}}", extra: "其他" },
    ja: { ...english, text: "{{ total }} {{name}}" },
  })) {
    writeFileSync(join(directory, language + ".json"), JSON.stringify({ page }))
  }
  const result = spawnSync(process.execPath, ["translations.mjs", directory], { encoding: "utf8" })
  expect(result.status).toBe(1)
  expect(result.stderr).toContain("zh-CN page.heading missing key")
  expect(result.stderr).toContain("zh-CN page.extra extra key")
  expect(result.stderr).toContain("zh-CN page.text missing parameter total")
  expect(result.stderr).toContain("zh-CN page.text extra parameter value")
  expect(result.stderr).not.toContain("ja page")
})
