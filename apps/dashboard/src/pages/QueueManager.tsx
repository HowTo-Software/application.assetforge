import { portuguese, useLocale, type Translate } from "../i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, RotateCcw, Trash2, X, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, referenceUrl, useDownloadToken, useMe } from "../api";
import { useDialogs } from "../components/dialogs";
import { Empty, ErrorNote, Progress, StatusBadge, Thumb } from "../components/ui";
import { formatDuration, stageLabel, timeAgo } from "../lib";
import type { Job, JobLog, Worker } from "../types";

const FILTERS: [string, string][] = [
  ["", "Todos"],
  ["running", "Executando"],
  ["queued", "Na fila"],
  ["succeeded", "Concluídos"],
  ["failed", "Falhas"],
  ["cancelled", "Cancelados"],
];

const STATUS_WORD: Record<string, string> = { failed: "com falha", cancelled: "cancelados", succeeded: "concluídos" };

const KIND: Record<string, string> = { "experimental.reconstruct": "Reconstrução 3D", "reference.generate": "Referência por descrição",
  "asset.prepare": "Preparação de assets", "ai.image_to_3d": "Imagem → 3D", "ai.text_to_3d": "Texto → 3D", "procedural.building": "Procedural" };

/** Short, readable message for the most common failures; the full text stays in the tooltip and in the job detail. */
export function friendlyError(e: string | null, t: Translate = portuguese): string {
  if (!e) return t("Falhou (veja os detalhes)");
  if (e.includes("output validation failed")) return t("O modelo gerado não passou na validação automática");
  if (e.includes("timeout")) return t("Demorou mais que o limite");
  return e.length > 90 ? `${e.slice(0, 90)}…` : e;
}

/** The scheduler's reason is "worker: motivo · worker: motivo"; the fixed phrases are translated, the worker names stay. */
function waitText(reason: string, t: Translate): string {
  return reason.split(" · ").map((part) => {
    const at = part.indexOf(": ");
    return at > 0 && !part.startsWith("RAM") && !part.startsWith("VRAM") ? `${part.slice(0, at)}: ${t(part.slice(at + 2))}` : t(part);
  }).join(" · ");
}

export function QueueManager() {
  const { t } = useLocale();
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const { confirm } = useDialogs();
  const { canOperate } = useMe();
  const batch = params.get("batch") ?? "";
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(params.get("job"));
  useEffect(() => { if (params.get("job")) setOpen(params.get("job")); }, [params]);
  const jobs = useQuery({
    queryKey: ["jobs", status, batch, q],
    queryFn: () => api<{ total: number; items: Job[] }>(`/jobs?limit=200${status ? `&status=${status}` : ""}${batch ? `&batch_id=${batch}` : ""}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
    refetchInterval: 3000,
  });
  const workers = useQuery({ queryKey: ["workers"], queryFn: () => api<Worker[]>("/workers") });
  const wname = (id: string | null) => workers.data?.find((w) => w.id === id)?.name ?? (id ? id.slice(0, 8) : "—");
  const inv = () => qc.invalidateQueries({ queryKey: ["jobs"] });
  const cancel = useMutation({ mutationFn: (id: string) => api(`/jobs/${id}/cancel`, { method: "POST" }), onSuccess: inv });
  const retry = useMutation({ mutationFn: (id: string) => api(`/jobs/${id}/retry`, { method: "POST" }), onSuccess: inv });
  const remove = useMutation({ mutationFn: (id: string) => api(`/jobs/${id}`, { method: "DELETE" }), onSuccess: inv });
  const clear = useMutation({
    mutationFn: (statuses: string[]) => api<{ deleted: number }>("/jobs/delete", { method: "POST", json: { statuses } }),
    onSuccess: inv,
  });
  const clearStatuses = status === "failed" || status === "cancelled" || status === "succeeded" ? [status] : ["failed", "cancelled"];
  const patch = useMutation({ mutationFn: ({ id, ...b }: { id: string; priority?: number; clear_schedule?: boolean }) => api(`/jobs/${id}`, { method: "PATCH", json: b }), onSuccess: inv });
  const items = jobs.data?.items ?? [];
  return (
    <div className="grid" style={{ gap: 12 }}>
      <div className="row wrap">
        {FILTERS.map(([v, l]) => (
          <button key={v} className={status === v ? "primary" : ""} onClick={() => setStatus(v)}>
            {t(l)}
          </button>
        ))}
        <input style={{ width: 220 }} placeholder={t("Buscar por nome…")} aria-label={t("Buscar por nome…")} value={q} onChange={(e) => setQ(e.target.value)} />
        {batch && (
          <span className="chip">
            {t("lote")} {batch} <Link to="/queue">✕</Link>
          </span>
        )}
        <div className="spacer" />
        <span className="muted">{jobs.data?.total ?? 0} jobs</span>
        <button className="danger" disabled={clear.isPending || !canOperate} title={t("Apaga do histórico; os modelos da Biblioteca ficam")}
          onClick={async () => {
            const which = clearStatuses.map((s) => t(STATUS_WORD[s])).join(" / ");
            if (await confirm({ title: t("Apagar todos os pedidos {0}?", which), text: t("Eles saem do histórico. Os modelos da Biblioteca ficam."), action: t("Apagar"), danger: true })) clear.mutate(clearStatuses);
          }}>
          <Trash2 size={14} /> {status === "succeeded" ? t("Limpar concluídos") : status === "failed" ? t("Limpar falhas") : status === "cancelled" ? t("Limpar cancelados") : t("Limpar falhas e cancelados")}
        </button>
      </div>
      {clear.data && <div className="muted">{t("{0} pedidos apagados.", clear.data.deleted)}</div>}
      <ErrorNote error={jobs.error ?? cancel.error ?? retry.error ?? patch.error ?? remove.error ?? clear.error} />
      <div className="q-list">
        {items.length === 0 ? (
          <Empty>{t("Nenhum pedido neste filtro.")}</Empty>
        ) : (
          items.map((j) => (
            <div key={j.id} className={`q-item st-${j.status}`} tabIndex={0} aria-label={j.name} onClick={() => setOpen(j.id)} onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && setOpen(j.id)}>
              <div className="q-thumb">{j.status === "succeeded" && j.asset_exists ? <Thumb assetId={j.asset_id} alt={j.name} /> : <span className={j.status === "running" ? "spin" : "q-dot"} />}</div>
              <div className="q-main">
                <div className="q-title">
                  {j.name} <span className="chip">{t(KIND[j.job_type] ?? j.job_type)}</span>
                </div>
                {j.status === "running" || j.status === "queued" ? (
                  <>
                    <div className="st-bar"><i style={{ width: `${Math.max(2, j.progress * 100)}%` }} /></div>
                    <div className="muted q-sub">{j.status === "queued" ? (j.wait_reason ? waitText(j.wait_reason, t) : t("Aguardando um worker livre")) : `${Math.round(j.progress * 100)}% · ${stageLabel(j.current_stage, t)}`}{j.eta_seconds ? ` · ~${formatDuration(j.eta_seconds)}` : ""}</div>
                  </>
                ) : j.status === "failed" ? (
                  <div className="check-fail q-sub" title={j.error ?? ""}>{friendlyError(j.error, t)}</div>
                ) : (
                  <div className="muted q-sub">{j.status === "cancelled" ? t("Cancelado") : t("Concluído")} · {timeAgo(j.finished_at ?? j.created_at, undefined, t)}</div>
                )}
              </div>
              <div className="q-actions" onClick={(e) => e.stopPropagation()}>
                <StatusBadge state={j.state} />
                {canOperate && <>
                {j.status === "queued" && (
                  <>
                    <button className="icon" title={t("Aumentar prioridade")} onClick={() => patch.mutate({ id: j.id, priority: Math.min(100, j.priority + 1) })}><ArrowUp size={13} /></button>
                    <button className="icon" title={t("Diminuir prioridade")} onClick={() => patch.mutate({ id: j.id, priority: Math.max(-100, j.priority - 1) })}><ArrowDown size={13} /></button>
                  </>
                )}
                {(j.status === "queued" || j.status === "running") && !j.cancel_requested && (
                  <button className="icon danger" title={t("Cancelar")} onClick={() => cancel.mutate(j.id)}><XCircle size={14} /></button>
                )}
                {(j.status === "failed" || j.status === "cancelled") && (
                  <button title={t("Tentar de novo (cria um novo pedido)")} onClick={() => retry.mutate(j.id)}><RotateCcw size={14} />{" "}{t("Tentar de novo")}</button>
                )}
                {(j.status === "failed" || j.status === "cancelled" || j.status === "succeeded") && (
                  <button className="icon danger" title={t("Apagar do histórico (o modelo da Biblioteca fica)")} onClick={() => remove.mutate(j.id)}><Trash2 size={14} /></button>
                )}
                </>}
              </div>
            </div>
          ))
        )}
      </div>
      {open && <JobDrawer id={open} onClose={() => setOpen(null)} wname={wname} />}
    </div>
  );
}

function JobDrawer({ id, onClose, wname }: { id: string; onClose: () => void; wname: (id: string | null) => string }) {
  const { language, t } = useLocale();
  const job = useQuery({ queryKey: ["job", id], queryFn: () => api<Job>(`/jobs/${id}`), refetchInterval: 2000 });
  const logs = useQuery({ queryKey: ["job", id, "logs"], queryFn: () => api<{ items: JobLog[] }>(`/jobs/${id}/logs?limit=1000`), refetchInterval: 2000 });
  const j = job.data;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape" && !document.querySelector("dialog[open]")) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const token = useDownloadToken();
  const reference = typeof j?.result?.reference_id === "string" ? j.result.reference_id : null;
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer" aria-label={t("Detalhe do job")}>
        <div className="row" style={{ marginBottom: 10 }}>
          <h2 style={{ fontSize: 16 }}>{j?.name ?? id}</h2>
          <div className="spacer" />
          <button className="icon ghost" onClick={onClose} aria-label={t("Fechar")}>
            <X size={16} />
          </button>
        </div>
        <ErrorNote error={job.error ?? logs.error} />
        {j && (
          <>
            <div className="row wrap" style={{ marginBottom: 10 }}>
              <StatusBadge state={j.state} />
              <span className="mono muted">{j.id}</span>
              {j.job_type === "experimental.reconstruct" && (
                <Link to={`/engines?job=${encodeURIComponent(j.id)}`} className="btn">{t("Abrir no estúdio")}</Link>
              )}
              {reference && token && <a className="btn" href={referenceUrl(reference, token)}>{t("Abrir referência")}</a>}
              {j.asset_exists && (
                <Link to={`/library/${j.asset_id}?version=${j.asset_version}`} className="btn">
                  {t("Abrir asset v")}{j.asset_version}
                </Link>
              )}
            </div>
            <Progress value={j.progress} tone={j.status === "succeeded" ? "ok" : ""} />
            {j.error && <div className="error-note">{j.error}</div>}
            <h3>{t("Etapas")}</h3>
            <div className="stage-list">
              {(j.plan ?? []).map((p) => {
                const st = j.stages?.[p.name];
                return (
                  <div className="stage" key={p.name}>
                    <span className={`dot ${st?.status === "done" ? "ok" : st?.status === "failed" ? "err" : st?.status === "running" ? "warn" : ""}`} />
                    <span style={{ width: 170 }}>{stageLabel(p.name, t)}</span>
                    <span className="muted">{st?.status === "done" ? t("concluída") : st?.status === "running" ? t("em andamento") : st?.status === "failed" ? t("falhou") : t("pendente")}</span>
                    {st?.detail && <span className="muted mono">{st.detail}</span>}
                  </div>
                );
              })}
              {!(j.plan ?? []).length && <span className="muted">{t("O worker ainda não reportou etapas.")}</span>}
            </div>
            <h3>{t("Tentativas")}</h3>
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>Worker</th>
                  <th>{t("Início")}</th>
                  <th>{t("Resultado")}</th>
                </tr>
              </thead>
              <tbody>
                {(j.attempt_history ?? []).map((a) => (
                  <tr key={a.attempt}>
                    <td>{a.attempt}</td>
                    <td>{wname(a.worker_id)}</td>
                    <td className="muted">{timeAgo(a.started_at, undefined, t)}</td>
                    <td>
                      <span className={`badge st-${a.outcome === "succeeded" ? "succeeded" : a.outcome === "running" ? "running" : "failed"}`}>{a.outcome}</span>
                      {a.error && <div className="muted" style={{ fontSize: 12 }}>{a.error.slice(0, 120)}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <h3>Logs</h3>
            <div className="logbox" role="log">
              {(logs.data?.items ?? []).map((l) => (
                <div key={l.id} className={l.source === "server" ? "l-server" : `l-${l.level}`}>
                  {new Date(l.ts).toLocaleTimeString(language)} [{l.source === "server" ? t("servidor") : `t${l.attempt}`}] {l.message}
                </div>
              ))}
              {!logs.data?.items.length && <span className="muted">{t("sem logs")}</span>}
            </div>
            <h3>{t("Parâmetros")}</h3>
            <pre className="logbox">{JSON.stringify(j.params, null, 2)}</pre>
          </>
        )}
      </aside>
    </>
  );
}
