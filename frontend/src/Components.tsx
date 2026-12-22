import { Fields } from "./Fields"
import { ArrowUpRight, Boxes, LockKeyhole } from "lucide-react"
import { Notice, useResource, type Schema } from "./resource"

type Item = Schema["Component"]

function Status({ status }: { status: string }) {
  const label =
    status === "configured"
      ? "已配置"
      : status === "enabled"
        ? "已启用"
        : status === "disabled"
          ? "已禁用"
          : "未安装或不可用"
  return (
    <span className="badge" data-enabled={status === "enabled"}>
      {label}
    </span>
  )
}

export function Components({ compact = false }: { compact?: boolean }) {
  const resource = useResource<Item[]>("/components", compact ? 10_000 : 0)
  const { data } = resource
  const empty = data?.length === 0 && "未发现组件"
  if (compact)
    return (
      <section className="card">
        <h2>
          <Boxes /> 组件状态{" "}
          <a href="#/components">
            查看全部 <ArrowUpRight />
          </a>
        </h2>
        <Notice resource={resource} />
        {empty && <p>{empty}</p>}
        {data?.map((item) => (
          <div className="row" key={item.category + "/" + item.name}>
            <strong>{item.name}</strong>
            <Status status={item.status} />
          </div>
        ))}
      </section>
    )

  return (
    <>
      <header>
        <h1>组件目录</h1>
        <span>
          <LockKeyhole /> 只读
        </span>
      </header>
      <Notice resource={resource} />
      {empty && <p>{empty}</p>}
      <div className="cards">
        {data?.map((item) => (
          <article className="card" key={item.category + "/" + item.name}>
            <div className="row">
              <span>{item.category}</span>
              <Status status={item.status} />
            </div>
            <h2>
              {item.name}
              <code>{item.version ?? "未知"}</code>
            </h2>
            <h3>能力</h3>
            {item.capabilities.map((name) => (
              <code key={name}>{name}</code>
            ))}
            {!item.capabilities.length && "未声明"}
            <h3>参数摘要</h3>
            {Object.keys(item.parameters ?? {}).length ? <Fields values={item.parameters} /> : "无参数"}
            {Object.keys(item.metrics ?? {}).length > 0 ? (
              <>
                <h3>运行指标</h3>
                <Fields values={item.metrics} schema={item.display_schema} />
              </>
            ) : (
              <p>暂无运行指标</p>
            )}
          </article>
        ))}
      </div>
    </>
  )
}
