import { readFileSync } from "node:fs"
import { join } from "node:path"
import process from "node:process"
import languages from "./src/languages.json" with { type: "json" }

function messages(language) {
  const path = join(process.argv[2] ?? "src/locales", language + ".json")
  const entries = new Map()
  function visit(node, key) {
    if (typeof node === "string" && node.trim()) {
      const params = node.matchAll(/{{-?\s*([^,{}]+?)(?:,[^{}]*)?}}/g)
      entries.set(key, new Set(Array.from(params, (match) => match[1].trim())))
    } else if (node && typeof node === "object" && !Array.isArray(node) && Object.keys(node).length) {
      for (const [name, value] of Object.entries(node)) visit(value, key ? key + "." + name : name)
    } else {
      process.stderr.write(`${language} ${key} invalid translation\n`)
      process.exitCode = 1
    }
  }
  visit(JSON.parse(readFileSync(path, "utf8")), "")
  return entries
}

const english = messages("en")
for (const language of Object.keys(languages)) {
  if (language === "en") continue
  const translated = messages(language)
  function report(key, issue) {
    process.stderr.write(`${language} ${key} ${issue}\n`)
    process.exitCode = 1
  }
  for (const [key, parameters] of english) {
    const actual = translated.get(key)
    if (!actual) report(key, "missing key")
    else {
      for (const name of parameters) if (!actual.has(name)) report(key, "missing parameter " + name)
      for (const name of actual) if (!parameters.has(name)) report(key, "extra parameter " + name)
    }
  }
  for (const key of translated.keys()) if (!english.has(key)) report(key, "extra key")
}
