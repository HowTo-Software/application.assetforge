import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, ChevronLeft, ChevronRight, Eye, EyeOff, ImagePlus, LayoutGrid, List, ListPlus, RefreshCw, Sparkles, Trash2, Upload, X } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { Link } from "react-router-dom";
import { api, getToken } from "../api";
import { uploadInChunks } from "../chunkUpload";
import { FolderImport } from "../components/FolderImport";
import { PolygonBudget } from "../components/PolygonBudget";
import { MachinePicker, machinesLabel, type Machine } from "../components/MachinePicker";
import { Empty, ErrorNote, Progress } from "../components/ui";
import { useLocale } from "../i18n";
import { formatBytes, timeAgo } from "../lib";
import { zipStored } from "../zipStore";

interface EnginesResponse { items: EngineOption[]; machines?: Partial<Record<Machine, number>> }
interface EngineOption { id: string; label: string; views: string[]; workers?: number }
interface VisionModel { model: string; vision: boolean | null; default: boolean }
interface VisionModels { enabled: boolean; ready: boolean; default: string; items: VisionModel[]; reason?: string | null }
interface Analysis {
  valid?: boolean; open?: boolean; subject?: string; subject_pt?: string; kind?: string; description?: string; colors?: string[];
  materials?: string[]; parts?: string[]; confidence?: number; edited?: boolean; model?: string | null; error?: string | null;
}
interface Item {
  id: string; name: string; status: string; engine: string | null; effective_engine: string | null; machines?: Machine[]; views: string[];
  analysis: Analysis | null; error: string | null; job_id: string | null; front_reference: string | null;
}
interface Shipment {
  id: string; name: string; status: string; engine: string; options?: { machines?: Machine[]; vision?: string | number | null; polygon_budget?: number }; error: string | null; created_at: string | null;
  progress: { phase?: string; assets_done?: number; assets_total?: number; images?: number; ignored?: number; rejected_members?: number; duplicates?: number; analysis?: string; notes?: string[]; archive_deleted?: boolean;
    meshes_total?: number; meshes_done?: number; meshes_created?: number; meshes_updated?: number; meshes_unchanged?: number; meshes_failed?: number; meshes_queued?: number };
  item_counts: Record<string, number>;
  batch?: { total: number; finished: number; progress: number; counts: Record<string, number> };
  items?: Item[];
  items_total?: number;
}

const ARCHIVE = /\.(zip|tar|gz|tgz|bz2|xz)$/i;
const STATUS_LABEL: Record<string, string> = {
  extracting: "Importando", analyzing: "Lendo as imagens", ready: "Pronta", queued: "Na fila", failed: "Falhou", cancelled: "Cancelada",
  duplicate: "Duplicada", rejected: "Recusada", excluded: "Excluída",
};
const TABS = [["ready", "Prontos"], ["queued", "Na fila"], ["duplicate", "Duplicados"], ["rejected", "Recusados"], ["excluded", "Excluídos"], ["", "Todos"]] as const;

/** The LiteLLM model a shipment reads its images with (older shipments stored a service index: they use the default alias). */
function shipmentModel(s: { options?: { vision?: string | number | null } }, fallback: string) {
  return typeof s.options?.vision === "string" && s.options.vision ? s.options.vision : fallback;
}

/** A LiteLLM model the AssetForge key lists; the gateway may say it cannot take images. */
function visionLabel(v: VisionModel, t: (m: string) => string) {
  return `${v.model}${v.default ? ` · ${t("padrão")}` : ""}${v.vision === false ? ` · ${t("sem imagens")}` : ""}`;
}

export function HankAssets() {
  const { t } = useLocale();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [drag, setDrag] = useState(false);
  const [name, setName] = useState("");
  const [engine, setEngine] = useState("auto");
  const [vision, setVision] = useState<string>("");
  const [autoEnqueue, setAutoEnqueue] = useState(false);
  const [budget, setBudget] = useState(10000);
  const [machines, setMachines] = useState<Machine[]>([]);
  const [sending, setSending] = useState<{ label: string; pct: number; rate: number } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<string>("ready");
  const [query, setQuery] = useState("");
  const [rereadVision, setRereadVision] = useState<string>("");
  const [view, setView] = useState<"list" | "grid">(() => (localStorage.getItem("assetforge.hank.view") === "grid" ? "grid" : "list"));
  const chooseView = (v: "list" | "grid") => { setView(v); localStorage.setItem("assetforge.hank.view", v); };

  const engines = useQuery({ queryKey: ["shipment-engines"], queryFn: () => api<EnginesResponse>("/shipments/engines"), refetchInterval: 15000 });
  const visions = useQuery({ queryKey: ["shipment-vision"], queryFn: () => api<VisionModels>("/shipments/vision"), refetchInterval: 20000 });
  const list = useQuery({ queryKey: ["shipments"], queryFn: () => api<Shipment[]>("/shipments"), refetchInterval: 3000 });
  const [pageSize, setPageSize] = useState<number>(() => Number(localStorage.getItem("assetforge.hank.pageSize") ?? 5));
  const [page, setPage] = useState(0);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [allMatching, setAllMatching] = useState(false);
  const [search, setSearch] = useState("");
  useEffect(() => { const h = setTimeout(() => setSearch(query.trim()), 300); return () => clearTimeout(h); }, [query]);
  useEffect(() => { setPage(0); setPicked(new Set()); setAllMatching(false); }, [selected, tab, search, pageSize]);
  const detail = useQuery({
    queryKey: ["shipment", selected, tab, search, page, pageSize], enabled: !!selected, refetchInterval: 3000,
    queryFn: () => api<Shipment>(`/shipments/${selected}?${new URLSearchParams({
      ...(tab ? { status: tab } : {}), ...(search ? { q: search } : {}),
      limit: String(pageSize || 100000), offset: String(page * (pageSize || 0)),
    })}`),
    placeholderData: (prev) => prev,
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["shipments"] });
    qc.invalidateQueries({ queryKey: ["shipment"] });
  };

  const addFiles = (incoming: FileList | File[]) => {
    const wanted = Array.from(incoming).filter((f) => ARCHIVE.test(f.name) || f.type.startsWith("image/") || /\.(png|jpe?g|webp)$/i.test(f.name));
    setFiles((current) => [...current, ...wanted.filter((f) => !current.some((c) => c.name === f.name && c.size === f.size))]);
  };
  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDrag(false);
    addFiles(event.dataTransfer.files);
  };

  const send = useMutation({
    mutationFn: async () => {
      setError(null);
      const archives = files.filter((f) => ARCHIVE.test(f.name));
      const images = files.filter((f) => !ARCHIVE.test(f.name));
      const jobs: { label: string; make: () => Promise<File | Blob>; filename: string }[] = [
        ...(images.length ? [{ label: `${images.length} ${t("imagens")}`, filename: "imagens.zip", make: () => zipStored(images) }] : []),
        ...archives.map((a) => ({ label: a.name, filename: a.name, make: async () => a as File | Blob })),
      ];
      let last = "";
      for (const job of jobs) {
        setSending({ label: job.label, pct: 0, rate: 0 });
        const blob = await job.make();
        const asFile = blob instanceof File ? blob : new File([blob], job.filename, { type: "application/zip" });
        const uploadId = await uploadInChunks(asFile, { onProgress: (p) => setSending({ label: job.label, pct: p.sentBytes / p.totalBytes, rate: p.mibPerSecond }) });
        const shipmentName = jobs.length === 1 && name ? name : job.filename.replace(/\.[^.]+$/, "");
        const created = await api<Shipment>("/shipments", {
          method: "POST",
          json: { name: shipmentName, upload_id: uploadId, engine, analyze: true, auto_enqueue: autoEnqueue, machines, polygon_budget: budget, ...(vision !== "" ? { vision } : {}) },
        });
        last = created.id;
      }
      setSelected(last);
      setFiles([]);
      setName("");
      if (input.current) input.current.value = "";
    },
    onSettled: () => setSending(null),
    onSuccess: refresh,
    onError: setError,
  });
  const removeShipment = useMutation({
    mutationFn: (id: string) => api(`/shipments/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => { setSelected(null); qc.removeQueries({ queryKey: ["shipment", id] }); refresh(); },
    onError: setError,
  });
  const act = useMutation({
    mutationFn: ({ path, body, method = "POST" }: { path: string; body?: unknown; method?: string }) => api(path, { method, json: body ?? {} }),
    onSuccess: refresh,
    onError: setError,
  });

  const s = detail.data;
  const shown = s?.items ?? [];
  const matching = s?.items_total ?? shown.length;
  const pages = pageSize ? Math.max(1, Math.ceil(matching / pageSize)) : 1;
  const pageIds = shown.map((i) => i.id);
  const allOnPage = pageIds.length > 0 && pageIds.every((id) => picked.has(id));
  const togglePick = (id: string) => {
    setAllMatching(false);
    setPicked((cur) => { const next = new Set(cur); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  };
  const togglePage = () => { setAllMatching(false); setPicked(allOnPage ? new Set() : new Set(pageIds)); };
  const selectedCount = allMatching ? matching : picked.size;
  const bulk = useMutation({
    mutationFn: (action: "reanalyze" | "exclude" | "include" | "delete") => api<{ changed: number; skipped: number }>(`/shipments/${s?.id}/items/bulk`, {
      method: "POST",
      json: { action, ...(allMatching ? { all: true, ...(tab ? { status: tab } : {}), ...(search ? { q: search } : {}) } : { ids: [...picked] }),
              ...(action === "reanalyze" && rereadVision ? { vision: rereadVision } : {}) },
    }),
    onSuccess: () => { setPicked(new Set()); setAllMatching(false); refresh(); },
    onError: setError,
  });
  const totalBytes = files.reduce((sum, f) => sum + f.size, 0);
  const defaultModel = visions.data?.default ?? "assetforge-vision";

  return (
    <div className="hank">
      <header className="hank-head">
        <div>
          <h1>Hank Assets</h1>
          <p className="muted">{t("Envie imagens ou arquivos compactados em massa. A IA de visão identifica e descreve cada coisa sozinha, e a fila gera os modelos 3D.")}</p>
        </div>
      </header>

      <section className="hank-upload">
        <div className={`hank-drop${drag ? " over" : ""}`} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={onDrop}
          onClick={() => input.current?.click()} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && input.current?.click()}>
          <ImagePlus size={30} />
          <strong>{t("Solte aqui imagens e zips")}</strong>
          <span className="muted">{t("PNG, JPEG, WebP, .zip, .tar.gz… até 5 GB por arquivo, enviados em partes e retomáveis")}</span>
          <input ref={input} type="file" multiple hidden accept="image/*,.zip,.tar,.gz,.tgz,.bz2,.xz" onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ""; }} />
        </div>

        <div className="hank-options">
          {files.length > 0 && (
            <div className="hank-files">
              <span className="muted">{files.length} {t("arquivos")} · {formatBytes(totalBytes)}</span>
              <div className="hank-chips">
                {files.slice(0, 24).map((f, n) => (
                  <span className="hank-chip" key={`${f.name}${n}`}>{f.name}<button className="ghost" aria-label={t("Remover")} onClick={() => setFiles(files.filter((_, k) => k !== n))}><X size={12} /></button></span>
                ))}
                {files.length > 24 && <span className="muted">+{files.length - 24}</span>}
              </div>
            </div>
          )}
          <div className="hank-fields">
            <label className="field"><span>{t("Nome")}</span><input value={name} placeholder={t("Nome da remessa")} onChange={(e) => setName(e.target.value)} /></label>
            <label className="field"><span><Eye size={13} /> {t("IA que lê as imagens")}</span>
              <select value={vision} onChange={(e) => setVision(e.target.value)} aria-label={t("IA que lê as imagens")}>
                <option value="">{t("Padrão do LiteLLM ({0})", visions.data?.default ?? "assetforge-vision")}</option>
                {(visions.data?.items ?? []).map((v) => <option key={v.model} value={v.model} disabled={v.vision === false}>{visionLabel(v, t)}</option>)}
              </select>
            </label>
            <label className="field"><span><Sparkles size={13} /> {t("IA que gera o 3D")}</span>
              <select value={engine} onChange={(e) => setEngine(e.target.value)} aria-label={t("IA que gera o 3D")}>
                {(engines.data?.items ?? [{ id: "auto", label: "Automática", views: ["front"] }]).map((e) => (
                  <option key={e.id} value={e.id}>{e.id === "auto" ? t("Automática (escolhe pelo que a imagem é)") : e.label}{e.workers !== undefined ? ` (${e.workers})` : ""}</option>
                ))}
              </select>
            </label>
          </div>
          <PolygonBudget value={budget} onChange={setBudget} />
          <MachinePicker value={machines} onChange={setMachines} available={engines.data?.machines} />
          <div className="row wrap" style={{ gap: 14, alignItems: "center" }}>
            <label><input type="checkbox" checked={autoEnqueue} onChange={(e) => setAutoEnqueue(e.target.checked)} /> {t("Enfileirar tudo ao terminar a leitura")}</label>
            <button className="primary" disabled={!files.length || send.isPending} onClick={() => send.mutate()}><Upload size={14} /> {t("Enviar")}</button>
          </div>
          {visions.data && !visions.data.enabled && <p className="muted">{t("Gateway LiteLLM não configurado neste servidor: os assets entram sem descrição.")}</p>}
          {visions.data?.enabled && !visions.data.ready && <p className="muted">{t("LiteLLM: {0}", visions.data.reason ?? t("indisponível"))}</p>}
          {sending && <div><Progress value={sending.pct} /><span className="muted">{sending.label} · {sending.rate.toFixed(1)} MiB/s</span></div>}
          <ErrorNote error={error} />
        </div>
      </section>

      <FolderImport options={{ name, engine, vision, machines, polygon_budget: budget, auto_enqueue: autoEnqueue }}
        onCreated={(id) => { setSelected(id); setName(""); refresh(); }} />

      <section className="hank-shipments">
        <h2>{t("Remessas")}</h2>
        {list.data?.length ? (
          <div className="hank-ship-list">
            {list.data.map((r) => (
              <button key={r.id} className={`hank-ship${selected === r.id ? " active" : ""}`} onClick={() => setSelected(r.id)}>
                <strong>{r.name}</strong>
                <span className={`hank-state ${r.status}`}>{t(STATUS_LABEL[r.status] ?? r.status)}</span>
                <span className="muted">{r.progress.assets_done ?? 0}/{r.progress.assets_total ?? "?"} {t("assets")} · {timeAgo(r.created_at, Date.now(), t)}</span>
                <span className="muted hank-ai"><Eye size={12} /> {shipmentModel(r, defaultModel)} · {t("Render")}: {machinesLabel(r.options?.machines, t)}</span>
                {r.batch && <Progress value={r.batch.progress} />}
              </button>
            ))}
          </div>
        ) : <Empty>{t("Nenhuma remessa ainda.")}</Empty>}
      </section>

      {s && (
        <section className="hank-detail">
          <div className="hank-detail-head">
            <div>
              <h2>{s.name} <span className={`hank-state ${s.status}`}>{t(STATUS_LABEL[s.status] ?? s.status)}</span></h2>
              <p className="muted">
                {s.progress.images ?? 0} {t("imagens")} · {s.progress.duplicates ?? 0} {t("duplicadas")} · {s.progress.rejected_members ?? 0} {t("recusadas")}
                {s.progress.analysis ? ` · ${t("leitura")}: ${s.progress.analysis}` : ""}
                {s.progress.archive_deleted ? ` · ${t("arquivo removido do servidor")}` : ""}
                {s.progress.meshes_total ? ` · ${t("malhas para a Biblioteca")}: ${s.progress.meshes_done ?? 0}/${s.progress.meshes_total} (${t("{0} novas, {1} atualizadas, {2} iguais, {3} com erro", s.progress.meshes_created ?? 0, s.progress.meshes_updated ?? 0, s.progress.meshes_unchanged ?? 0, s.progress.meshes_failed ?? 0)}${s.progress.meshes_queued ? `, ${t("{0} enviadas aos workers (veja Jobs)", s.progress.meshes_queued)}` : ""})` : ""}
              </p>
            </div>
            <div className="row wrap" style={{ gap: 8 }}>
              <select value={rereadVision} onChange={(e) => setRereadVision(e.target.value)} aria-label={t("Ler de novo com")}>
                <option value="">{t("Ler de novo com: padrão do LiteLLM")}</option>
                {(visions.data?.items ?? []).map((v) => <option key={v.model} value={v.model} disabled={v.vision === false}>{visionLabel(v, t)}</option>)}
              </select>
              <button disabled={act.isPending || !["ready", "queued"].includes(s.status)}
                onClick={() => act.mutate({ path: `/shipments/${s.id}/reanalyze`, body: rereadVision === "" ? {} : { vision: rereadVision } })}>
                <RefreshCw size={14} /> {t("Ler de novo")}
              </button>
              <button className="primary" disabled={act.isPending || ["extracting", "failed", "cancelled"].includes(s.status)} onClick={() => act.mutate({ path: `/shipments/${s.id}/enqueue`, body: {} })}>
                <ListPlus size={14} /> {t("Gerar modelos 3D")}
              </button>
              <button disabled={act.isPending || s.status === "cancelled"} onClick={() => act.mutate({ path: `/shipments/${s.id}/cancel` })}><Ban size={14} /> {t("Cancelar")}</button>
              <button className="danger" disabled={removeShipment.isPending || ["extracting", "analyzing"].includes(s.status)} title={t("Apaga a remessa e seus itens; os modelos da Biblioteca ficam")}
                onClick={() => {
                  if (!window.confirm(t("Apagar a remessa \"{0}\"? Os itens somem; os modelos 3D e as malhas importadas continuam na Biblioteca.", s.name))) return;
                  removeShipment.mutate(s.id);
                }}><Trash2 size={14} /> {t("Apagar")}</button>
            </div>
          </div>
          {s.error && <div className="error-note">{s.error}</div>}
          {(s.status === "extracting" || s.status === "analyzing") && <Progress value={(s.progress.assets_done ?? 0) / Math.max(s.progress.assets_total ?? 1, 1)} />}
          {s.batch && <div><Progress value={s.batch.progress} /> <Link to="/queue">{t("Ver a fila")}</Link> · {Object.entries(s.batch.counts).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div>}
          {!!s.progress.notes?.length && <details><summary>{t("Avisos da importação")}</summary><ul>{s.progress.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></details>}

          <div className="hank-bulk">
            <span className="field hank-ai"><span><Eye size={13} /> {t("IA que lê as imagens")}</span><strong>{shipmentModel(s, defaultModel)}</strong></span>
            <MachinePicker value={s.options?.machines ?? []} available={engines.data?.machines} onChange={(next) => act.mutate({ path: `/shipments/${s.id}`, method: "PATCH", body: { machines: next } })} />
            <PolygonBudget value={s.options?.polygon_budget ?? 10000} label={t("Polígonos para todos")}
              onChange={(next) => act.mutate({ path: `/shipments/${s.id}`, method: "PATCH", body: { polygon_budget: next } })} />
            <label className="field"><span>{t("IA do 3D para todos")}</span>
              <select value={s.engine} aria-label={t("IA do 3D para todos")} onChange={(e) => act.mutate({ path: `/shipments/${s.id}`, method: "PATCH", body: { engine: e.target.value } })}>
                {engines.data?.items.map((e) => <option key={e.id} value={e.id}>{e.id === "auto" ? t("Automática") : e.label}</option>)}
              </select>
            </label>
          </div>

          <div className="hank-tabs">
            {TABS.map(([key, label]) => (
              <button key={key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>
                {t(label)}{key ? ` ${s.item_counts[key] ?? 0}` : ""}
              </button>
            ))}
            <input className="hank-search" value={query} placeholder={t("Buscar por nome ou assunto")} onChange={(e) => setQuery(e.target.value)} />
            <label className="hank-pagesize">{t("Mostrar")}
              <select value={pageSize} aria-label={t("Itens por página")} onChange={(e) => { setPageSize(Number(e.target.value)); localStorage.setItem("assetforge.hank.pageSize", e.target.value); }}>
                {[5, 10, 25, 50, 100, 0].map((n) => <option key={n} value={n}>{n || t("Todos")}</option>)}
              </select>
            </label>
            <div className="hank-view" role="group" aria-label={t("Visualização")}>
              <button className={view === "list" ? "active" : ""} title={t("Lista")} aria-label={t("Lista")} onClick={() => chooseView("list")}><List size={14} /></button>
              <button className={view === "grid" ? "active" : ""} title={t("Grade")} aria-label={t("Grade")} onClick={() => chooseView("grid")}><LayoutGrid size={14} /></button>
            </div>
          </div>

          <div className="hank-bulkbar">
            <label><input type="checkbox" checked={allOnPage} onChange={togglePage} aria-label={t("Selecionar a página")} /> {t("Selecionar a página")}</label>
            {allOnPage && !allMatching && matching > pageIds.length && (
              <button className="ghost" onClick={() => setAllMatching(true)}>{t("Selecionar todos os {0} desta aba", matching)}</button>
            )}
            {selectedCount > 0 && <>
              <strong>{t("{0} selecionados", selectedCount)}</strong>
              <button disabled={bulk.isPending} title={t("A IA de visão lê de novo e preenche \"o que é\"")} onClick={() => bulk.mutate("reanalyze")}><RefreshCw size={14} /> {t("Ler com a IA")}</button>
              <button disabled={bulk.isPending} onClick={() => bulk.mutate("exclude")}><EyeOff size={14} /> {t("Excluir")}</button>
              <button disabled={bulk.isPending} onClick={() => bulk.mutate("include")}><Eye size={14} /> {t("Incluir")}</button>
              <button className="danger" disabled={bulk.isPending} onClick={() => { if (window.confirm(t("Apagar {0} itens? As imagens deles também saem.", selectedCount))) bulk.mutate("delete"); }}><Trash2 size={14} /> {t("Apagar")}</button>
              <button className="ghost" onClick={() => { setPicked(new Set()); setAllMatching(false); }}>{t("Limpar seleção")}</button>
            </>}
            {bulk.data && !bulk.isPending && <span className="muted">{t("{0} alterados", bulk.data.changed)}{bulk.data.skipped ? ` · ${t("{0} ignorados", bulk.data.skipped)}` : ""}</span>}
            <span className="spacer" />
            <span className="muted">{matching ? t("{0}–{1} de {2}", pageSize ? page * pageSize + 1 : 1, pageSize ? Math.min(matching, (page + 1) * pageSize) : matching, matching) : ""}</span>
            {pageSize > 0 && pages > 1 && <>
              <button className="icon" disabled={page === 0} aria-label={t("Página anterior")} onClick={() => setPage(page - 1)}><ChevronLeft size={14} /></button>
              <span className="muted">{page + 1}/{pages}</span>
              <button className="icon" disabled={page + 1 >= pages} aria-label={t("Próxima página")} onClick={() => setPage(page + 1)}><ChevronRight size={14} /></button>
            </>}
          </div>

          {view === "list" ? (
            <div className="hank-table-wrap">
              <table className="hank-table">
                <thead>
                  <tr>
                    <th><input type="checkbox" checked={allOnPage} onChange={togglePage} aria-label={t("Selecionar a página")} /></th>
                    <th aria-label={t("Imagem")} />
                    <th>{t("Nome")}</th>
                    <th>{t("O que é")}</th>
                    <th>{t("Status")}</th>
                    <th>{t("IA do 3D")}</th>
                    <th>{t("Máquina")}</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {shown.map((i) => <ItemCard key={i.id} layout="row" picked={allMatching || picked.has(i.id)} onPick={() => togglePick(i.id)} item={i} shipment={s} engines={engines.data?.items ?? []} machinesAvailable={engines.data?.machines}
                    onPatch={(body) => act.mutate({ path: `/shipments/${s.id}/items/${i.id}`, method: "PATCH", body })} />)}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="hank-grid">
              {shown.map((i) => <ItemCard key={i.id} picked={allMatching || picked.has(i.id)} onPick={() => togglePick(i.id)} item={i} shipment={s} engines={engines.data?.items ?? []} machinesAvailable={engines.data?.machines}
                onPatch={(body) => act.mutate({ path: `/shipments/${s.id}/items/${i.id}`, method: "PATCH", body })} />)}
            </div>
          )}
          {!shown.length && <Empty>{t("Nada nesta aba.")}</Empty>}
        </section>
      )}
    </div>
  );
}

function ItemCard({ item, shipment, engines, machinesAvailable, onPatch, layout = "card", picked = false, onPick }: {
  item: Item; shipment: Shipment; engines: EngineOption[]; machinesAvailable?: Partial<Record<Machine, number>>; onPatch: (body: Record<string, unknown>) => void;
  layout?: "card" | "row"; picked?: boolean; onPick?: () => void;
}) {
  const { t } = useLocale();
  const [editing, setEditing] = useState(false);
  const a = item.analysis;
  const title = a?.subject_pt || a?.subject || item.name;
  const [subject, setSubject] = useState(a?.subject_pt || a?.subject || "");
  const [description, setDescription] = useState(a?.description ?? "");
  const editable = ["ready", "excluded", "duplicate"].includes(item.status);
  const token = getToken();
  const engineLabel = (id: string | null) => engines.find((e) => e.id === id)?.label ?? id ?? "—";
  const confidence = a?.confidence ?? 0;
  const src = item.front_reference && token ? `/api/v1/references/${item.front_reference}?token=${encodeURIComponent(token)}` : null;
  const edit = (
    <div className="hank-edit">
      <input value={subject} aria-label={t("O que é")} onChange={(e) => setSubject(e.target.value)} />
      <textarea rows={layout === "row" ? 2 : 4} value={description} aria-label={t("Descrição")} onChange={(e) => setDescription(e.target.value)} />
      <div className="row" style={{ gap: 6 }}>
        <button className="primary" onClick={() => { onPatch({ subject, description }); setEditing(false); }}>{t("Salvar")}</button>
        <button className="ghost" onClick={() => setEditing(false)}>{t("Cancelar")}</button>
      </div>
    </div>
  );
  const what = a?.description ? <p className="hank-desc">{a.description}</p>
    : <p className="muted">{a?.valid === false ? t("A IA não conseguiu ler esta imagem.") : t("Sem descrição ainda.")}</p>;
  const engineSelect = (
    <select value={item.engine ?? "auto"} aria-label={t("IA do 3D")} disabled={!editable} onChange={(e) => onPatch({ engine: e.target.value })}>
      {engines.map((e) => <option key={e.id} value={e.id}>{e.id === "auto" ? `${t("Automática")}${item.effective_engine ? ` → ${engineLabel(item.effective_engine)}` : ""}` : e.label}</option>)}
    </select>
  );
  const machineSelect = (
    <select value={(item.machines ?? []).join(",")} aria-label={t("Máquina")} disabled={!editable} onChange={(e) => onPatch({ machines: e.target.value ? e.target.value.split(",") : [] })}>
      <option value="">{t("Máquina: como a remessa")}{(shipment.options?.machines ?? []).length ? ` (${machinesLabel(shipment.options?.machines, t)})` : ""}</option>
      <option value="4090">RTX 4090 {machinesAvailable ? `(${machinesAvailable["4090"] ?? 0})` : ""}</option>
      <option value="spark">DGX Spark {machinesAvailable ? `(${machinesAvailable.spark ?? 0})` : ""}</option>
      <option value="4090,spark">{machinesLabel(["4090", "spark"], t)}</option>
    </select>
  );
  const buttons = (
    <>
      <button className="ghost" disabled={!editable} onClick={() => setEditing(true)}>{t("Corrigir")}</button>
      <button className="ghost" disabled={!editable} onClick={() => onPatch({ excluded: item.status !== "excluded" })}>{item.status === "excluded" ? t("Incluir") : t("Excluir")}</button>
    </>
  );

  if (layout === "row") {
    return (
      <tr className={`hank-row ${item.status}${picked ? " picked" : ""}`}>
        <td><input type="checkbox" checked={picked} onChange={onPick} aria-label={t("Selecionar {0}", title)} /></td>
        <td className="hank-row-thumb">{src ? <a href={src} target="_blank" rel="noreferrer"><img loading="lazy" alt={title} src={src} /></a> : <span className="muted">—</span>}</td>
        <td className="hank-row-name"><strong title={item.name}>{title}</strong>{a?.edited && <span className="muted"> ✎</span>}
          {a?.subject && a.subject_pt && <div className="muted hank-en">{a.subject}</div>}</td>
        <td className="hank-row-what">{editing ? edit : what}
          {item.error && <div className="muted hank-warn">⚠ {item.error}</div>}
          {a?.model && <span className="muted hank-ai">{t("Lido por {0}", a.model)}</span>}</td>
        <td><span className={`hank-state ${item.status}`}>{t(STATUS_LABEL[item.status] ?? item.status)}</span></td>
        <td>{engineSelect}</td>
        <td>{machineSelect}</td>
        <td className="hank-row-actions">{!editing && buttons}</td>
      </tr>
    );
  }
  return (
    <article className={`hank-card ${item.status}${picked ? " picked" : ""}`}>
      <div className="hank-thumb">
        <input type="checkbox" className="hank-card-pick" checked={picked} onChange={onPick} aria-label={t("Selecionar {0}", title)} />
        {src ? <img loading="lazy" alt={title} src={src} /> : <span className="muted">—</span>}
        <span className={`hank-state ${item.status}`}>{t(STATUS_LABEL[item.status] ?? item.status)}</span>
      </div>
      <div className="hank-body">
        {editing ? edit : (
          <>
            <h3 title={item.name}>{title}{a?.edited && <span className="muted"> ✎</span>}</h3>
            {a?.subject && a.subject_pt && <span className="muted hank-en">{a.subject}</span>}
            {what}
            <div className="hank-chips">
              {[...(a?.colors ?? []), ...(a?.materials ?? [])].map((c, n) => <span className="hank-tag" key={`${c}${n}`}>{c}</span>)}
              {(a?.parts ?? []).slice(0, 4).map((c, n) => <span className="hank-tag part" key={`p${c}${n}`}>{c}</span>)}
            </div>
            {a?.model && <span className="muted hank-ai">{t("Lido por {0}", a.model)}</span>}
            {a?.valid && a.open && <div className="hank-conf" title={`${t("Confiança")}: ${Math.round(confidence * 100)}%`}><i style={{ width: `${Math.round(confidence * 100)}%` }} /></div>}
          </>
        )}
        {item.error && <div className="muted hank-warn">⚠ {item.error}</div>}
        {editable && !editing && <div className="hank-actions">{engineSelect}{machineSelect}{buttons}</div>}
      </div>
    </article>
  );
}
