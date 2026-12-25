import { useDisplay } from "./display"
import "@fontsource-variable/inter"
import { LanguageSelector } from "./LanguageSelector"
import { Documents } from "./Documents"
import { Ingestion } from "./Ingestion"
import "./style.css"
import { Traces } from "./Traces"
import { Playground } from "./Playground"
import { lazy, Suspense, useMemo, useEffect, useState } from "react"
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

const TraceDetail = lazy(() => import("./TraceDetail"))
const Evaluation = lazy(() => import("./Evaluation"))

const routes = [
  { path: "overview", icon: LayoutDashboard, page: Overview },
  { path: "documents", icon: Library, page: Documents },
  { path: "ingestion", icon: Import, page: Ingestion },
  { path: "playground", icon: Search, page: Playground },
  { path: "traces", icon: Activity, page: Traces },
  { path: "components", icon: Boxes, page: Components },
  { path: "evaluation", icon: ChartNoAxesCombined, page: Evaluation },
]

function Dashboard() {
  const { t, describe } = useDisplay()
  const session = useResource<Schema["Session"]>("/session")
  const [disconnected, disconnect] = useState<string>()
  const connection = useMemo(() => session.data && { workspace: session.data.workspace_id, disconnect }, [session.data])
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const navigate = () => setHash(location.hash)
    window.addEventListener("hashchange", navigate)
    return () => window.removeEventListener("hashchange", navigate)
  }, [])
  const reconnect = disconnected || session.error?.status === 409
  const connected = connection && !reconnect
  const [, section, id] = hash.split("/")
  const path = section || "overview"
  const route = routes.find((entry) => entry.path === path)
  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <Layers /> Knowledge Hub
        </div>
        {connected && (
          <nav>
            {routes.map(({ path: name, icon: Icon }) => (
              <a key={name} href={"#/" + name} aria-current={name === path ? "page" : undefined}>
                <Icon />
                {t(`navigation.${name}`)}
              </a>
            ))}
          </nav>
        )}
        <LanguageSelector />
        {connected && (
          <div className="workspace">
            <Monitor />
            {connection.workspace}
          </div>
        )}
      </aside>
      <main>
        {reconnect ? (
          <div role="alert">
            {t("common.reconnect")} {describe("error", disconnected ?? session.error?.code)}
          </div>
        ) : !connection ? (
          <Notice resource={session} />
        ) : (
          <Connection value={connection}>
            <Suspense fallback={<p role="status">{t("common.loading")}</p>}>
              {path === "traces" && id ? (
                <TraceDetail key={id} id={id} />
              ) : route ? (
                <route.page />
              ) : (
                <h1>{t("common.notFound")}</h1>
              )}
            </Suspense>
          </Connection>
        )}
      </main>
    </div>
  )
}

createRoot(document.getElementById("root")!).render(<Dashboard />)
