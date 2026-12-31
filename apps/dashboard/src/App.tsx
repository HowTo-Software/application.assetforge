import { useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useState, type ComponentType } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { getToken, setToken, useDownloadToken } from "./api";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Frame } from "./components/Frame";
import { useLocale } from "./i18n";
import { Login } from "./pages/Login";

/** Each page is its own download: the 3D viewer is only fetched by the pages that show models. */
const page = <K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) => lazy(async () => ({ default: (await load())[name] }));
const Dashboard = page(() => import("./pages/Dashboard"), "Dashboard");
const Generator = page(() => import("./pages/Generator"), "Generator");
const Studio = page(() => import("./pages/Studio"), "Studio");
const EngineLab = page(() => import("./pages/EngineLab"), "EngineLab");
const BatchStudio = page(() => import("./pages/BatchStudio"), "BatchStudio");
const QueueManager = page(() => import("./pages/QueueManager"), "QueueManager");
const Library = page(() => import("./pages/library/Library"), "Library");
const WorkersManager = page(() => import("./pages/WorkersManager"), "WorkersManager");
const Gateway = page(() => import("./pages/Gateway"), "Gateway");
const Diagnostics = page(() => import("./pages/Diagnostics"), "Diagnostics");
const Preparation = page(() => import("./pages/Preparation"), "Preparation");
const HankAssets = page(() => import("./pages/hank/HankAssets"), "HankAssets");

/** Which cached queries an event of the server makes old. */
const AFFECTS: [prefixes: string[], keys: string[]][] = [
  [["job.", "batch.", "queue."], ["jobs", "job", "batches", "summary", "queue"]],
  [["asset."], ["assets", "asset", "summary"]],
  [["worker."], ["workers"]],
  [["shipment."], ["shipments", "shipment"]],
];
const EVENTS = ["job.created", "job.started", "job.succeeded", "job.failed", "job.cancelled", "job.cancelling", "job.requeued", "job.updated", "batch.created",
  "shipment.enqueued", "queue.paused", "queue.resumed", "asset.created", "asset.updated", "asset.deleted", "asset.version_created", "worker.registered", "worker.updated"];

/** Real-time updates (Server-Sent Events). */
function useLiveEvents(): boolean {
  const qc = useQueryClient();
  const token = useDownloadToken();
  const [live, setLive] = useState(false);
  useEffect(() => {
    if (!token) return;
    const source = new EventSource(`/api/v1/events?token=${encodeURIComponent(token)}`);
    source.onopen = () => setLive(true);
    source.onerror = () => setLive(false);
    for (const type of EVENTS) {
      const keys = AFFECTS.find(([prefixes]) => prefixes.some((prefix) => type.startsWith(prefix)))?.[1] ?? [];
      source.addEventListener(type, () => keys.forEach((key) => qc.invalidateQueries({ queryKey: [key] })));
    }
    return () => source.close();
  }, [token, qc]);
  return live;
}

function Workspace({ onSignOut }: { onSignOut: () => void }) {
  const { t } = useLocale();
  const { pathname } = useLocation();
  const live = useLiveEvents();
  return (
    <Frame live={live} onSignOut={onSignOut}>
      <ErrorBoundary key={pathname.split("/")[1]}>
        <Suspense fallback={<div className="empty">{t("Carregando…")}</div>}>
          <Routes>
            <Route path="/engines" element={<EngineLab />} />
            <Route path="/legacy" element={<Studio />} />
            <Route path="/hank" element={<HankAssets />} />
            <Route path="/prepare" element={<Preparation />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/generator" element={<Generator />} />
            <Route path="/batch" element={<BatchStudio />} />
            <Route path="/queue" element={<QueueManager />} />
            <Route path="/library" element={<Library />} />
            <Route path="/library/:assetId" element={<Library />} />
            <Route path="/workers" element={<WorkersManager />} />
            <Route path="/gateway" element={<Gateway />} />
            <Route path="/diagnostics" element={<Diagnostics />} />
            {/* addresses of earlier versions */}
            <Route path="/ai" element={<Navigate to="/gateway" replace />} />
            <Route path="/infra" element={<Navigate to="/workers" replace />} />
            <Route path="/image3d" element={<Navigate to="/legacy" replace />} />
            <Route path="/shipments" element={<Navigate to="/hank" replace />} />
            <Route path="*" element={<Navigate to="/engines" replace />} />
          </Routes>
        </Suspense>
      </ErrorBoundary>
    </Frame>
  );
}

export function App() {
  const qc = useQueryClient();
  const [authed, setAuthed] = useState(() => !!getToken());
  useEffect(() => {
    const expired = () => setAuthed(false);
    window.addEventListener("assetforge:logout", expired);
    return () => window.removeEventListener("assetforge:logout", expired);
  }, []);
  if (!authed) return <Login onDone={() => { qc.clear(); setAuthed(true); }} />;
  return <Workspace onSignOut={() => { setToken(null); qc.clear(); setAuthed(false); }} />;
}
