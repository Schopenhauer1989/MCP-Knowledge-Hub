import { spawn } from "node:child_process"
import { once } from "node:events"
import { createInterface } from "node:readline"
import { expect, test as base, type Page } from "@playwright/test"
import type { Schema } from "../src/resource"

const test = base.extend<{ api: string }>({
  api: async ({ page }, use) => {
    const hub = spawn("uv", ["run", "--locked", "python", "-m", "tests.dashboard"], { cwd: "..", stdio: ["pipe","pipe","inherit"] })
    const done = once(hub, "exit")
    const lines = createInterface({ input: hub.stdout })[Symbol.asyncIterator]()
    try {
      const api = (await lines.next()).value
      const origin = new URL(api).origin
      await page.route(origin + "/", route => route.fulfill({path: "dist/index.html"}))
      await page.route(origin + "/assets/*", route => route.fulfill({path: "dist" + new URL(route.request().url()).pathname}))
      await page.goto(origin + "/#/evaluation")
      await page.getByRole("navigation").waitFor()
      await use(api)
    } finally {
      hub.stdin.end()
      expect((await done)[0]).toBe(0)
    }
  }
})

async function upload(page: Page, api:string, documents: Record<string,string>) {
  const files = Object.entries(documents).map(([name,text])=>({name,content_base64:Buffer.from(text).toString("base64")}))
  const submitted = await page.request.post(api+"ingestions",{ headers:{Origin:new URL(api).origin},data:{collection:"demo", files}})
  const { job_id } = await submitted.json()
  await expect.poll(async ()=>(await (await page.request.get(api+"jobs/"+job_id)).json()).status).toBe("succeeded")
  const docs:Schema["DocumentSummary"][] = await (await page.request.get(api+"documents")).json()
  return docs
}

async function run(page: Page,api:string,dataset:string,k:number) {
  await page.getByLabel("目标集合").fill("demo")
  await page.getByLabel("评估集 JSONL").setInputFiles({name:"cases.jsonl",mimeType:"text/plain",buffer:Buffer.from(dataset)})
  await page.getByLabel("上下文 Top-K").fill(String(k))
  const result=page.waitForResponse(response=>response.url().startsWith(api+"evaluations/")&&!response.url().includes("/compare"))
  await page.getByRole("button",{name:"发起评估"}).click()
  const report:Schema["Report"]=await (await result).json()
  await expect(page.getByText(report.run_id,{exact:true})).toBeVisible()
  return report
}

test("Agent 关闭时从任务恢复已完成的批跑及有效分母",async({page,api})=>{
  const [doc]=await upload(page,api,{"guide.txt":"hello"})
  const row={id:"hello",query:"hello",answerable:true,relevant_documents:[doc.document_version_id]}
  const report=await run(page,api,JSON.stringify(row),2)
  expect(report.total).toBe(1)
  await expect(page.getByText("已评估 1 题")).toBeVisible()
  await page.reload()
  await expect(page.getByText(report.run_id,{exact:true})).toBeVisible()
  await expect(page.getByRole("row").filter({hasText:"custom.context.document.hit_rate"})).toContainText("100%")
  await expect(page.getByRole("link",{name:"hello"})).toHaveAttribute("href","#/traces/"+report.cases.hello.trace_id)
})
