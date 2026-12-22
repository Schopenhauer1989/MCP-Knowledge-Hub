import "@fontsource-variable/inter"
import { Evaluation } from "./Evaluation"
import { Documents } from "./Documents"
import { Ingestion } from "./Ingestion"
import "./style.css"
import { Traces } from "./Traces"
import { Playground } from "./Playground"
import { TraceDetail } from "./TraceDetail"
import { useMemo, useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import {
  ChartNoAxesCombined,
  Library,
  Import,
  Boxes,
  Layers,
  LayoutDashboard,
  Monitor,
  Search,
  Activity,
} from "lucide-react"
import { Overview } from "./Overview"
import { Components } from "./Components"
import { Connection, Notice, useResource, type Schema } from "./resource"

const routes = [
  { path: "overview", label: "Overview", icon: LayoutDashboard, page: Overview },
  { path: "documents", label: "Knowledge Base", icon: Library, page: Documents },
  { path: "ingestion", label: "Ingestion", icon: Import, page: Ingestion },
  { path: "playground", label: "Playground", icon: Search, page: Playground },
  { path: "traces", label: "Traces", icon: Activity, page: Traces },
  { path: "components", label: "Components", icon: Boxes, page: Components },
  { path: "evaluation", label: "Evaluation", icon: ChartNoAxesCombined, page: Evaluation },
]

function Dashboard() {
  const session = useResource<Schema["Session"]>("/session")
  const [disconnected, disconnect] = useState(false)
  const connection = useMemo(
    () => session.data && { workspace: session.data.workspace_id, disconnect: () => disconnect(true) },
    [session.data],
  )
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const navigate = () => setHash(location.hash)
    window.addEventListener("hashchange", navigate)
    return () => window.removeEventListener("hashchange", navigate)
  }, [])
  if (disconnected || session.error === 409) return <div role="alert">工作区或接口版本已改变，请刷新页面重新连接。</div>
  if (!connection) return <Notice resource={session} />
  const [, section, id] = hash.split("/")
  const path = section || "overview"
  const route = routes.find((entry) => entry.path === path)
  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <Layers /> Knowledge Hub
        </div>
        <nav>
          {routes.map(({ path: name, label, icon: Icon }) => (
            <a key={name} href={"#/" + name} aria-current={name === path ? "page" : undefined}>
              <Icon />
              {label}
            </a>
          ))}
        </nav>
        <div className="workspace">
          <Monitor />
          {connection.workspace}
        </div>
      </aside>
      <Connection value={connection}>
        <main>
          {path === "traces" && id ? <TraceDetail key={id} id={id} /> : route ? <route.page /> : <h1>页面不存在</h1>}
        </main>
      </Connection>
    </div>
  )
}

createRoot(document.getElementById("root")!).render(<Dashboard />)
