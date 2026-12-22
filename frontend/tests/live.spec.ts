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

test("AC17 · Top-K 退化题进入根 Trace，按原始区间回读",async({page,api})=>{
  const files:Record<string,string>={"day.txt":"Sunlight 🌞", "night.txt":"Moonlight 🌙"}
  const docs=await upload(page,api,files)
  const dataset=JSON.stringify({id:"both",query:"light",answerable:true,evidence:docs.map(doc=>({document_version_id:doc.document_version_id,start_char:0,end_char:5}))})
  const baseline=await run(page,api,dataset,2)
  const current=await run(page,api,dataset,1)
  expect(current.snapshot_id).toBe(baseline.snapshot_id)
  await expect(page.getByLabel("Baseline 报告标识")).toBeVisible()
  await page.getByLabel("Baseline 报告标识").fill(baseline.run_id)
  await page.getByRole("button",{name:"对照",exact:true}).click()
  const metric=page.getByRole("row").filter({hasText:"custom.context.evidence.full_hit_rate"})
  await expect(metric).toContainText("-100 pp")
  await metric.getByRole("button").click()
  const change=page.getByRole("row").filter({hasText:"退化"}).filter({hasText:"both"})
  const item=current.cases.both
  await change.getByRole("link",{name:"both"}).click()
  await expect(page.getByText(item.trace_id,{exact:true})).toBeVisible()
  for(const [index,hit] of item.stages.dense.hits.entries()){
    const button=page.getByRole("button",{name:hit.chunks[0].chunk_id.slice(0,10)})
    const row=page.getByRole("row").filter({has:button})
    await expect(row).toContainText("#"+(index+1))
    if(index===1)await expect(row).toContainText("上下文 · Top-K 1")
    await button.click()
    const doc=docs.find(d=>d.document_version_id===hit.document_version_id)!
    await expect(page.getByText(doc.document_version_id,{exact:true})).toBeVisible()
    const expected=hit.source_ranges.map(r=>Array.from(files[doc.source_key]).slice(r.start,r.end).join("")).join("")
    await expect(page.getByRole("blockquote")).toHaveText(expected)
  }
})

test("对照排除请求改变及未知文档版本，快照冲突不显示零差值",async({page,api})=>{
  const [doc]=await upload(page,api,{"guide.txt":"hello"})
  const row={id:"hello",query:"hello",answerable:true,relevant_documents:[doc.document_version_id]}
  const baseline=await run(page,api,JSON.stringify(row),2)
  const data=[{...row,query:"changed"},{...row,id:"old",relevant_documents:["missing"]}].map(item=>JSON.stringify(item)).join("\n")
  await run(page,api,data,1)
  await page.getByLabel("Baseline 报告标识").fill(baseline.run_id)
  await page.getByRole("button",{name:"对照",exact:true}).click()
  await expect(page.getByText("hello · request")).toBeVisible()
  await expect(page.getByText(/old · invalid · unknown_version/)).toBeVisible()
  const metric=page.getByRole("row").filter({hasText:"custom.context.document.hit_rate"})
  await expect(metric.getByRole("cell").nth(2)).toHaveText("—")
  await metric.getByRole("button").click()
  await expect(page.getByText("无共同有效样本")).toBeVisible()
  await upload(page,api,{"other.txt":"world"})
  await run(page,api,JSON.stringify(row),1)
  await page.getByLabel("Baseline 报告标识").fill(baseline.run_id)
  await page.getByRole("button",{name:"对照",exact:true}).click()
  await expect(page.getByRole("alert")).toContainText("不兼容 · snapshot_id")
  await expect(metric.getByRole("cell").nth(2)).toHaveText("—")
})
