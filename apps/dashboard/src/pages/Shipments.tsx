import { useLocale } from "../i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, ListPlus, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { uploadInChunks } from "../chunkUpload";
import { MachinePicker, machinesLabel, type Machine } from "../components/MachinePicker";
import { Empty, ErrorNote, Panel, Progress } from "../components/ui";
import { formatBytes, timeAgo } from "../lib";

const CATEGORIES = ["building", "vehicle", "npc", "prop"] as const;
type Category = (typeof CATEGORIES)[number];

interface EnginesResponse { items: EngineOption[]; machines?: Partial<Record<Machine, number>> }
interface EngineOption { id: string; label: string; views: string[]; workers?: number; by_category?: Record<string, string>; note?: string }
interface Item {
  id: string; name: string; status: string; category: Category | null; engine: string | null; effective_engine: string | null;
  machines?: Machine[]; views: string[]; analysis: { category?: string; subject?: string; valid?: boolean } | null; error: string | null; job_id: string | null;
}
interface Shipment {
  id: string; name: string; status: string; engine: string; options?: { machines?: Machine[] }; default_category: Category | null; error: string | null; created_at: string | null; batch_id: string | null;
  progress: { phase?: string; assets_done?: number; assets_total?: number; images?: number; ignored?: number; rejected_members?: number; duplicates?: number; analysis?: string; notes?: string[]; archive_deleted?: boolean };
  item_counts: Record<string, number>; ready_by_category: Record<string, number>;
  batch?: { total: number; finished: number; progress: number; counts: Record<string, number> };
  items?: Item[];
}

const STATUS_LABEL: Record<string, string> = {
  extracting: "Importando", analyzing: "Lendo com a IA local", ready: "Pronta para enfileirar", queued: "Na fila", failed: "Falhou", cancelled: "Cancelada",
  duplicate: "Duplicada", rejected: "Recusada", excluded: "Excluída",
};

export function Shipments() {
  const { t } = useLocale();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [engine, setEngine] = useState("auto");
  const [category, setCategory] = useState<"" | Category>("");
  const [analyze, setAnalyze] = useState(true);
  const [autoEnqueue, setAutoEnqueue] = useState(false);
  const [keepArchive, setKeepArchive] = useState(false);
  const [machines, setMachines] = useState<Machine[]>([]);
  const [bulkMachines, setBulkMachines] = useState<Machine[]>([]);
  const [sending, setSending] = useState<{ pct: number; rate: number; done: number; total: number } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [bulkCategory, setBulkCategory] = useState<Category | "none">("none");
  const [bulkEngine, setBulkEngine] = useState("pixal3d-sv");

  const engines = useQuery({ queryKey: ["shipment-engines"], queryFn: () => api<EnginesResponse>("/shipments/engines"), refetchInterval: 15000 });
  const list = useQuery({ queryKey: ["shipments"], queryFn: () => api<Shipment[]>("/shipments"), refetchInterval: 3000 });
  const detail = useQuery({
    queryKey: ["shipment", selected], enabled: !!selected, refetchInterval: 3000,
    queryFn: () => api<Shipment>(`/shipments/${selected}?limit=300`),
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["shipments"] });
    qc.invalidateQueries({ queryKey: ["shipment"] });
  };

  const send = useMutation({
    mutationFn: async () => {
      if (!file) return;
      setError(null);
      setSending({ pct: 0, rate: 0, done: 0, total: 0 });
      try {
        const uploadId = await uploadInChunks(file, {
          onProgress: (p) => setSending({ pct: p.sentBytes / p.totalBytes, rate: p.mibPerSecond, done: p.done, total: p.total }),
        });
        const created = await api<Shipment>("/shipments", {
          method: "POST",
          json: { name: name || file.name.replace(/\.[^.]+$/, ""), upload_id: uploadId, engine, analyze, auto_enqueue: autoEnqueue, keep_archive: keepArchive, machines, ...(category ? { default_category: category } : {}) },
        });
        setSelected(created.id);
        setFile(null);
        if (input.current) input.current.value = "";
      } finally {
        setSending(null);
      }
    },
    onSuccess: refresh,
    onError: setError,
  });
  const act = useMutation({
    mutationFn: ({ path, body, method = "POST" }: { path: string; body?: unknown; method?: string }) => api(path, { method, json: body ?? {} }),
    onSuccess: refresh,
    onError: setError,
  });

  const s = detail.data;
  const engineLabel = (id: string | null) => engines.data?.items.find((e) => e.id === id)?.label ?? id ?? "—";
  return (
    <div className="grid" style={{ gap: 14 }}>
      <Panel title={t("Nova remessa")}>
        <p className="muted">
          {t("Envie um arquivo compactado (.zip, .tar.gz, .tar.bz2, .tar.xz) com imagens de referência, até 5 GB por arquivo. O envio é feito em partes pequenas, em paralelo e retomável; a importação, a leitura pela IA local e a fila de modelos 3D rodam no servidor.")}
        </p>
        <div className="row wrap" style={{ gap: 10, alignItems: "end" }}>
          <label className="field" style={{ minWidth: 260 }}>
            <span>{t("Arquivo")}</span>
            <input ref={input} type="file" accept=".zip,.tar,.gz,.tgz,.bz2,.xz,application/zip,application/gzip" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          <label className="field">
            <span>{t("Nome da remessa")}</span>
            <input value={name} placeholder={file?.name ?? ""} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="field">
            <span>{t("IA de reconstrução")}</span>
            <select value={engine} onChange={(e) => setEngine(e.target.value)} aria-label={t("IA de reconstrução")}>
              {(engines.data?.items ?? [{ id: "auto", label: "Automático", views: ["front"] }]).map((e) => (
                <option key={e.id} value={e.id}>{e.label}{e.workers !== undefined ? ` (${e.workers} ${t("workers")})` : ""}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>{t("Categoria padrão")}</span>
            <select value={category} onChange={(e) => setCategory(e.target.value as "" | Category)}>
              <option value="">{t("(a IA local decide)")}</option>
              {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
        </div>
        <div style={{ marginTop: 10 }}><MachinePicker value={machines} onChange={setMachines} available={engines.data?.machines} /></div>
        <div className="row wrap" style={{ gap: 16, marginTop: 8 }}>
          <label><input type="checkbox" checked={analyze} onChange={(e) => setAnalyze(e.target.checked)} /> {t("Ler as imagens com a IA local (categoria e assunto)")}</label>
          <label><input type="checkbox" checked={autoEnqueue} onChange={(e) => setAutoEnqueue(e.target.checked)} /> {t("Enfileirar tudo automaticamente ao terminar")}</label>
          <label><input type="checkbox" checked={keepArchive} onChange={(e) => setKeepArchive(e.target.checked)} /> {t("Manter o arquivo no servidor")}</label>
        </div>
        <div className="row" style={{ gap: 10, marginTop: 10 }}>
          <button className="primary" disabled={!file || send.isPending} onClick={() => send.mutate()}>
            <Upload size={14} /> {t("Enviar remessa")}
          </button>
          {file && <span className="muted">{file.name} · {formatBytes(file.size)}</span>}
        </div>
        {sending && (
          <div style={{ marginTop: 10 }}>
            <Progress value={sending.pct} />
            <span className="muted">{sending.rate.toFixed(1)} MiB/s · {sending.done}/{sending.total} {t("partes")}</span>
          </div>
        )}
        <ErrorNote error={error} />
      </Panel>

      <Panel title={t("Remessas")}>
        {list.data?.length ? (
          <table className="table">
            <thead><tr><th>{t("Nome")}</th><th>{t("Estado")}</th><th>{t("Assets")}</th><th>{t("Fila")}</th><th>{t("Criada")}</th></tr></thead>
            <tbody>
              {list.data.map((r) => (
                <tr key={r.id} className={selected === r.id ? "selected" : ""} onClick={() => setSelected(r.id)} style={{ cursor: "pointer" }}>
                  <td>{r.name}</td>
                  <td>{t(STATUS_LABEL[r.status] ?? r.status)}</td>
                  <td>{r.progress.assets_done ?? 0}/{r.progress.assets_total ?? "?"}</td>
                  <td>{r.batch ? `${r.batch.finished}/${r.batch.total}` : "—"}</td>
                  <td>{timeAgo(r.created_at, Date.now(), t)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>{t("Nenhuma remessa ainda.")}</Empty>}
      </Panel>

      {s && (
        <Panel
          title={`${s.name} — ${t(STATUS_LABEL[s.status] ?? s.status)}`}
          actions={
            <>
              <button className="primary" disabled={act.isPending || ["extracting", "failed", "cancelled"].includes(s.status)}
                onClick={() => act.mutate({ path: `/shipments/${s.id}/enqueue`, body: {} })}>
                <ListPlus size={14} /> {t("Enfileirar modelos 3D")}
              </button>
              <button disabled={act.isPending || s.status === "cancelled"} onClick={() => act.mutate({ path: `/shipments/${s.id}/cancel` })}>
                <Ban size={14} /> {t("Cancelar")}
              </button>
            </>
          }
        >
          {s.error && <div className="error-note">{s.error}</div>}
          {s.status === "extracting" || s.status === "analyzing"
            ? <Progress value={(s.progress.assets_done ?? 0) / Math.max(s.progress.assets_total ?? 1, 1)} /> : null}
          <p className="muted">
            {t("Imagens")}: {s.progress.images ?? 0} · {t("ignorados")}: {s.progress.ignored ?? 0} · {t("membros recusados")}: {s.progress.rejected_members ?? 0} · {t("duplicadas")}: {s.progress.duplicates ?? 0}
            {s.progress.analysis ? ` · ${t("IA local")}: ${s.progress.analysis}` : ""}
            {s.progress.archive_deleted ? ` · ${t("arquivo removido do servidor após a importação")}` : ""}
          </p>
          <p className="muted">{Object.entries(s.item_counts).map(([k, v]) => `${t(STATUS_LABEL[k] ?? k)}: ${v}`).join(" · ")}</p>
          {s.batch && (
            <div><Progress value={s.batch.progress} /> <Link to="/queue">{t("Ver a fila")}</Link> · {Object.entries(s.batch.counts).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div>
          )}
          {!!s.progress.notes?.length && <details><summary>{t("Avisos da importação")}</summary><ul>{s.progress.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></details>}

          <div style={{ margin: "10px 0" }}>
            <MachinePicker value={s.options?.machines ?? []} available={engines.data?.machines}
              onChange={(next) => act.mutate({ path: `/shipments/${s.id}`, method: "PATCH", body: { machines: next } })} />
          </div>
          <div className="row wrap" style={{ gap: 8, margin: "10px 0" }}>
            <span>{t("Quando a categoria for")}</span>
            <select value={bulkCategory} onChange={(e) => setBulkCategory(e.target.value as Category | "none")}>
              <option value="none">{t("indefinida")}</option>
              {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <span>{t("usar")}</span>
            <select value={bulkEngine} onChange={(e) => setBulkEngine(e.target.value)}>
              {engines.data?.items.map((e) => <option key={e.id} value={e.id}>{e.label}</option>)}
            </select>
            <button disabled={act.isPending} onClick={() => act.mutate({ path: `/shipments/${s.id}/items/assign`, body: { where_category: bulkCategory, set_engine: bulkEngine } })}>
              {t("Aplicar a todos")}
            </button>
            <MachinePicker value={bulkMachines} onChange={setBulkMachines} available={engines.data?.machines} />
            <button disabled={act.isPending} onClick={() => act.mutate({ path: `/shipments/${s.id}/items/assign`, body: { where_category: bulkCategory, set_machines: bulkMachines } })}>
              {t("Aplicar a máquina a todos")}
            </button>
            {bulkCategory === "none" && <button disabled={act.isPending} onClick={() => act.mutate({ path: `/shipments/${s.id}/items/assign`, body: { where_category: "none", set_category: category || "prop" } })}>
              {t("Definir categoria das indefinidas")}
            </button>}
          </div>

          <table className="table">
            <thead><tr><th>{t("Asset")}</th><th>{t("Estado")}</th><th>{t("Vistas")}</th><th>{t("Categoria")}</th><th>{t("IA de reconstrução")}</th><th>{t("Máquina")}</th><th>{t("Leitura da IA local")}</th><th /></tr></thead>
            <tbody>
              {(s.items ?? []).map((i) => {
                const editable = i.status === "ready" || i.status === "excluded" || i.status === "duplicate";
                return (
                  <tr key={i.id} title={i.error ?? undefined}>
                    <td>{i.name}</td>
                    <td>{t(STATUS_LABEL[i.status] ?? i.status)}{i.error ? " ⚠" : ""}</td>
                    <td>{i.views.join(", ")}</td>
                    <td>
                      <select disabled={!editable} value={i.category ?? ""} onChange={(e) => act.mutate({ path: `/shipments/${s.id}/items/${i.id}`, method: "PATCH", body: { category: e.target.value } })}>
                        <option value="" disabled>—</option>
                        {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                    </td>
                    <td>
                      <select disabled={!editable} value={i.engine ?? "auto"} onChange={(e) => act.mutate({ path: `/shipments/${s.id}/items/${i.id}`, method: "PATCH", body: { engine: e.target.value } })}>
                        {engines.data?.items.map((e) => <option key={e.id} value={e.id}>{e.id === "auto" ? `${t("Automático")}${i.effective_engine ? ` → ${engineLabel(i.effective_engine)}` : ""}` : e.label}</option>)}
                      </select>
                    </td>
                    <td>
                      <select disabled={!editable} value={(i.machines ?? []).join(",")} aria-label={t("Máquina")}
                        onChange={(e) => act.mutate({ path: `/shipments/${s.id}/items/${i.id}`, method: "PATCH", body: { machines: e.target.value ? e.target.value.split(",") : [] } })}>
                        <option value="">{t("Como a remessa")}</option>
                        <option value="4090">RTX 4090</option>
                        <option value="spark">DGX Spark</option>
                        <option value="4090,spark">{machinesLabel(["4090", "spark"], t)}</option>
                      </select>
                    </td>
                    <td className="muted">{i.analysis?.valid ? `${i.analysis.category}: ${i.analysis.subject ?? ""}` : i.analysis ? t("leitura inválida") : "—"}</td>
                    <td>{editable && <button className="ghost" onClick={() => act.mutate({ path: `/shipments/${s.id}/items/${i.id}`, method: "PATCH", body: { excluded: i.status !== "excluded" } })}>
                      {i.status === "excluded" ? t("Incluir") : t("Excluir")}</button>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Panel>
      )}
    </div>
  );
}
