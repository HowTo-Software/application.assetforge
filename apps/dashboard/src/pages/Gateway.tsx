import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug } from "lucide-react";
import { useEffect, useState } from "react";
import { api, useMe } from "../api";
import { DataTable, Empty, ErrorNote, PageIntro, Panel, Stat } from "../components/ui";
import { useLocale } from "../i18n";
import { timeAgo } from "../lib";

export interface AiStatus {
  configured: boolean;
  ready: boolean;
  reason: string | null;
  vision_model?: string;
  text_model?: string;
  url?: string;
  memory_enabled: boolean;
  agent_iterations: number;
  target_score: number;
}
interface ModelRow { model: string; vision: boolean | null; use: "vision" | "text" | null }
interface Usage { today: { requests: number; tokens: number }; week: { requests: number; tokens: number; failed: number } }
interface HistoryRow { id: number; ts: string; model: string; task: string; status: string; total_tokens: number; latency_ms: number; error: string }

const STATUS: Record<string, string> = { ok: "respondeu", cache: "do cache", quota: "limite do gateway", auth: "chave recusada", error: "erro" };
const TASK: Record<string, string> = { spec: "especificação", critique: "comparação", test: "teste de conexão", "asset.visual_review": "avaliação visual" };

export function Gateway() {
  const { language, t } = useLocale();
  const qc = useQueryClient();
  const { isAdmin } = useMe();
  const status = useQuery({ queryKey: ["ai-status"], queryFn: () => api<AiStatus>("/ai/status"), refetchInterval: 60_000 });
  const models = useQuery({ queryKey: ["ai-models"], queryFn: () => api<{ items: ModelRow[]; reason: string | null }>("/ai/models"), enabled: !!status.data?.configured });
  const usage = useQuery({ queryKey: ["ai-usage"], queryFn: () => api<Usage>("/ai/usage"), refetchInterval: 15_000 });
  const history = useQuery({ queryKey: ["ai-requests"], queryFn: () => api<HistoryRow[]>("/ai/requests?limit=30"), refetchInterval: 15_000 });
  const test = useMutation({
    mutationFn: () => api<{ ok: boolean; model?: string; seconds?: number; error?: string }>("/ai/test", { method: "POST" }),
    onSettled: () => ["ai-status", "ai-models", "ai-usage", "ai-requests"].forEach((key) => qc.invalidateQueries({ queryKey: [key] })),
  });
  const s = status.data;
  const number = (n: number | undefined) => (n === undefined ? "—" : n.toLocaleString(language));
  if (status.error) return <ErrorNote error={status.error} />;
  if (!s) return <Empty>{t("Carregando…")}</Empty>;

  return (
    <div className="page">
      <PageIntro>{t("Toda a IA do AssetForge passa pelo HTS AI Gateway. Chaves, limites, custos e a escolha dos modelos ficam lá.")}</PageIntro>

      <Panel title={t("Conexão")} actions={isAdmin && s.configured && (
        <button onClick={() => test.mutate()} disabled={test.isPending}><Plug size={15} /> {test.isPending ? t("Testando…") : t("Testar conexão")}</button>
      )}>
        <dl className="kv">
          <dt>{t("Estado")}</dt>
          <dd><span className={`state ${s.ready ? "ok" : s.configured ? "err" : ""}`}>{t(s.ready ? "Conectado" : s.configured ? "Sem conexão" : "Não configurado")}</span>{s.reason && s.configured && <div className="muted">{t(s.reason)}</div>}</dd>
          {s.url && <><dt>{t("Endereço")}</dt><dd className="mono">{s.url}</dd></>}
          {s.configured && <>
            <dt>{t("Lê imagens com")}</dt><dd className="mono">{s.vision_model}</dd>
            <dt>{t("Escreve textos com")}</dt><dd className="mono">{s.text_model}</dd>
          </>}
          <dt>Memória IA</dt>
          <dd>{s.memory_enabled ? t("Ligada: as revisões viram experiência para modelos parecidos") : t("Desligada")}</dd>
        </dl>
        {!s.configured && <p className="note">{t("A IA está desligada. Defina ASSETFORGE_LLM_GATEWAY_URL e ASSETFORGE_LLM_GATEWAY_KEY no servidor e reinicie a API.")}</p>}
        {test.data && <p className={test.data.ok ? "check-ok" : "check-fail"} role="status">{test.data.ok ? t("{0} respondeu em {1} s.", test.data.model ?? "", test.data.seconds ?? 0) : test.data.error}</p>}
        <ErrorNote error={test.error} />
      </Panel>

      <div className="grid g4">
        <Stat label={t("Pedidos hoje")} value={number(usage.data?.today.requests)} />
        <Stat label={t("Tokens hoje")} value={number(usage.data?.today.tokens)} />
        <Stat label={t("Pedidos em 7 dias")} value={number(usage.data?.week.requests)} hint={t("{0} tokens", number(usage.data?.week.tokens))} />
        <Stat label={t("Falhas em 7 dias")} value={number(usage.data?.week.failed)} tone={usage.data?.week.failed ? "err" : undefined} />
      </div>

      <AgentSettings status={s} canEdit={isAdmin} />

      {s.configured && (
        <DataTable title={t("Modelos liberados para o AssetForge")} head={[t("Modelo"), t("Lê imagens"), t("Uso")]} empty={models.data?.reason ?? t("Carregando…")}
          rows={(models.data?.items ?? []).map((m) => ({
            key: m.model,
            cells: [<span className="mono">{m.model}</span>, m.vision === null ? "—" : t(m.vision ? "sim" : "não"), m.use ? t(m.use === "vision" ? "padrão para imagens" : "padrão para textos") : ""],
          }))} />
      )}

      <DataTable title={t("Últimos pedidos")} head={[t("Quando"), t("Tarefa"), t("Modelo"), t("Resultado"), "Tokens", t("Tempo")]} empty={t("Nenhum pedido ainda.")}
        rows={(history.data ?? []).map((r) => ({
          key: r.id,
          cells: [timeAgo(r.ts, undefined, t), t(TASK[r.task] ?? r.task), <span className="mono">{r.model}</span>,
            <span className={r.status === "ok" || r.status === "cache" ? "check-ok" : "check-fail"}>{t(STATUS[r.status] ?? r.status)}{r.error && <small className="block">{r.error}</small>}</span>,
            number(r.total_tokens), r.latency_ms ? `${(r.latency_ms / 1000).toFixed(1)} s` : "—"],
        }))} />
    </div>
  );
}

function AgentSettings({ status, canEdit }: { status: AiStatus; canEdit: boolean }) {
  const { t } = useLocale();
  const qc = useQueryClient();
  const [score, setScore] = useState(String(status.target_score));
  useEffect(() => setScore(String(status.target_score)), [status.target_score]);
  const save = useMutation({
    mutationFn: (values: { agent_iterations?: number; target_score?: number }) => api("/ai/settings", { method: "PUT", json: values }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ai-status"] }),
  });
  return (
    <Panel title={t("Agente de construções")}>
      <div className="form-grid">
        <label className="field">{t("Rodadas de correção (padrão)")}
          <select value={status.agent_iterations} disabled={!canEdit} onChange={(e) => save.mutate({ agent_iterations: Number(e.target.value) })}>
            {[0, 1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
        <label className="field">{t("Nota alvo (padrão, 0–10)")}
          <input type="number" min={0} max={10} step={0.5} value={score} disabled={!canEdit} onChange={(e) => setScore(e.target.value)}
            onBlur={() => { const next = Math.max(0, Math.min(10, Number(score) || 0)); setScore(String(next)); if (next !== status.target_score) save.mutate({ target_score: next }); }} />
        </label>
      </div>
      {save.isSuccess && <p className="check-ok" role="status">{t("Salvo.")}</p>}
      <ErrorNote error={save.error} />
    </Panel>
  );
}
