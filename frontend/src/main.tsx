import "./style.css"
import { TraceMetrics } from "./TraceMetrics"
import { useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import { Boxes, Layers, LayoutDashboard, Monitor } from "lucide-react"
import { Overview } from "./Overview"
import { Components } from "./Components"
import { Notice, useResource, type Schema } from "./resource"

const routes = [
  { path: "overview", label: "Overview", icon: LayoutDashboard, page: Overview },
  { path: "components", label: "Components", icon: Boxes, page: Components },
]

function Dashboard() {
  const session = useResource<Schema["Session"]>("/session")
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const navigate = () => setHash(location.hash)
    window.addEventListener("hashchange", navigate)
    return () => window.removeEventListener("hashchange", navigate)
  }, [])
  if (!session.data) return <Notice resource={session} />
  const path = hash.split("/")[1] || "overview"
  const route = routes.find(entry => entry.path === path)
  return <div className="shell">
    <aside>
      <div className="brand"><Layers /> Knowledge Hub</div>
      <nav>{routes.map(({ path: name, label, icon: Icon }) =>
        <a key={name} href={"#/" + name} aria-current={name === path ? "page" : undefined}><Icon />{label}</a>
      )}</nav>
      <div className="workspace"><Monitor />{session.data.workspace_id}</div>
    </aside>
    <main>{path === "traces" && hash.split("/")[2] ? <TraceMetrics id={hash.split("/")[2]} /> : route ? <route.page /> : <h1>页面不存在</h1>}</main>
  </div>
}

createRoot(document.getElementById("root")!).render(<Dashboard />)
