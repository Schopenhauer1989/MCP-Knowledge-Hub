import { execFileSync } from "node:child_process"
import { readFileSync, writeFileSync } from "node:fs"
import openapiTS from "openapi-typescript"
import ts from "typescript"

const schema = JSON.parse(
  execFileSync("uv", ["run", "--locked", "python", "-m", "mcp_knowledge_hub.interfaces.http"], {
    cwd: "..",
    encoding: "utf8",
  }),
)
const source = ts.createSourceFile("api.d.ts", "", ts.ScriptTarget.Latest)
const nodes = await openapiTS(schema)
const printer = ts.createPrinter({ removeComments: true })
const types = [
  `export type InterfaceVersion = ${JSON.stringify(schema.info.version)}`,
  ...nodes.map((node) => printer.printNode(ts.EmitHint.Unspecified, node, source)),
  "",
].join("\n")
const target = "src/api.d.ts"
if (process.argv.includes("--check")) {
  if (readFileSync(target, "utf8") !== types) {
    throw new Error("OpenAPI changed. Run pnpm generate and review the diff.")
  }
} else {
  writeFileSync(target, types)
}
