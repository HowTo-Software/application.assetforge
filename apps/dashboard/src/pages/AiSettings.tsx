import { useLocale } from "../i18n";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, KeyRound, Plug, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "../api";
import { Empty, ErrorNote, Panel, Stat } from "../components/ui";
import { timeAgo } from "../lib";

interface AiKey {
  id: string;
  provider: string;
  label: string;
  key_hint: string;
  model: string;
  priority: number;
  enabled: boolean;
  supported: boolean;
  rpm_limit: number;
  rpd_limit: number;
  cooldown_until: string | null;
  last_error: string;
  usage: { rpm: number; rpd: number; tokens_today: number };
}
interface Settings {
  agent_iterations: number;
  target_score: number;
}
interface ModelRow {
  name: string;
  display: string;
}
interface Req {
  id: number;
  ts: string;
  provider: string;
  model: string;
  task: string;
  job_id: string;
  status: string;
  total_tokens: number;
  latency_ms: number;
  error: string;
}

const STATUS_LABEL: Record<string, string> = { ok: "ok", cache: "cache", quota: "cota", auth: "chave recusada", error: "erro" };

function AddKey({ onDone }: { onDone: () => void }) {
  const { t } = useLocale();
  const [baseUrl, setBaseUrl] = useState("");
  const [key, setKey] = useState("");
  const [label, setLabel] = useState("");
  const [models, setModels] = useState<ModelRow[] | null>(null);
  const [model, setModel] = useState("");
  const [rpm, setRpm] = useState(0);
  const [rpd, setRpd] = useState(0);
  const probe = useMutation({
    mutationFn: () => api<{ models: ModelRow[]; suggested: string | null }>("/ai/models", { method: "POST", json: { provider: "litellm", api_key: key, base_url: baseUrl } }),
    onSuccess: (r) => {
      setModels(r.models);
      setModel(r.suggested ?? r.models[0]?.name ?? "");
    },
  });
  const save = useMutation({
    mutationFn: () =>
      api("/ai/keys", { method: "POST", json: { provider: "litellm", api_key: key, base_url: baseUrl, label, model, rpm_limit: rpm, rpd_limit: rpd, priority: 100 } }),
    onSuccess: () => {
      setKey("");
      setModels(null);
      setLabel("");
      onDone();
    },
  });
  return (
    <Panel title={<><KeyRound size={15} />{" "}{t("Adicionar chave")}</>}>
      <div className="ai-form">
        <label className="field">{t("URL do gateway LiteLLM")}
          <input value={baseUrl} maxLength={200} spellCheck={false} onChange={(e) => { setBaseUrl(e.target.value.trim()); setModels(null); }} placeholder="http://gateway-host:4000" />
        </label>
        <label className="field">{t("Nome (opcional)")}
          <input value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} placeholder={t("ex.: conta pessoal")} />
        </label>
        <label className="field ai-wide">{t("Chave de API")}
          <input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => { setKey(e.target.value.trim()); setModels(null); }}
            placeholder="sk-…" />
          <span className="hint">{t("Vai direto para o servidor, é guardada criptografada e nunca mais é exibida.")}</span>
        </label>
        <div className="row ai-wide">
          <button disabled={key.length < 8 || !/^https?:\/\//.test(baseUrl) || probe.isPending} onClick={() => probe.mutate()}><Plug size={14} /> {probe.isPending ? t("Testando…") : t("Testar e listar modelos")}</button>
        </div>
        {models && (
          <>
            <label className="field ai-wide">{t("Modelo")}
              <select value={model} onChange={(e) => setModel(e.target.value)}>
                {models.map((m) => <option key={m.name} value={m.name}>{m.display && m.display !== m.name ? `${m.display} (${m.name})` : m.name}</option>)}
              </select>
              {!models.some((m) => m.name === "assetforge-vision") && (
                <span className="hint">{t("O apelido assetforge-vision não aparece para esta chave; peça ao operador do gateway para liberá-lo.")}</span>
              )}
            </label>
            <label className="field">{t("Limite por minuto (0 = o do gateway)")}
              <input type="number" min={0} value={rpm} onChange={(e) => setRpm(Number(e.target.value))} />
            </label>
            <label className="field">{t("Limite por dia (0 = o do gateway)")}
              <input type="number" min={0} value={rpd} onChange={(e) => setRpd(Number(e.target.value))} />
            </label>
            <div className="row ai-wide">
              <button className="primary" disabled={!model || save.isPending} onClick={() => save.mutate()}>{save.isPending ? t("Salvando…") : t("Salvar chave")}</button>
            </div>
          </>
        )}
      </div>
      <ErrorNote error={probe.error ?? save.error} />
    </Panel>
  );
}

export function AiSettings() {
  const { language, t } = useLocale();
  const qc = useQueryClient();
  const keys = useQuery({ queryKey: ["ai-keys"], queryFn: () => api<AiKey[]>("/ai/keys"), refetchInterval: 10000 });
  const settings = useQuery({ queryKey: ["ai-settings"], queryFn: () => api<Settings>("/ai/settings") });
  const reqs = useQuery({ queryKey: ["ai-requests"], queryFn: () => api<Req[]>("/ai/requests?limit=30"), refetchInterval: 10000 });
  const usage = useQuery({ queryKey: ["ai-usage"], queryFn: () => api<{ week: { requests: number; tokens: number } }>("/ai/usage"), refetchInterval: 15000 });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["ai-keys"] });
    qc.invalidateQueries({ queryKey: ["ai-status"] });
  };
  const patch = useMutation({ mutationFn: ({ id, ...b }: { id: string } & Record<string, unknown>) => api(`/ai/keys/${id}`, { method: "PATCH", json: b }), onSuccess: refresh });
  const del = useMutation({ mutationFn: (id: string) => api(`/ai/keys/${id}`, { method: "DELETE" }), onSuccess: refresh });
  const test = useMutation({ mutationFn: (id: string) => api<{ ok: boolean; error?: string; model_available?: boolean }>(`/ai/keys/${id}/test`, { method: "POST" }), onSuccess: refresh });
  const putSettings = useMutation({
    mutationFn: (b: Partial<Settings>) => api<Settings>("/ai/settings", { method: "PUT", json: b }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["ai-settings"] }); refresh(); },
  });
  const list = keys.data ?? [];
  const s = settings.data;
  const move = (i: number, dir: -1 | 1) => {
    const j = i + dir;
    if (j < 0 || j >= list.length) return;
    const order = list.map((k) => k.id);
    [order[i], order[j]] = [order[j], order[i]];
    order.forEach((id, n) => patch.mutate({ id, priority: (n + 1) * 10 }));
  };
  const todayTokens = list.reduce((a, k) => a + k.usage.tokens_today, 0);

  return (
    <div className="grid" style={{ gap: 14 }}>
      <div className="note">
        {t("As chaves ficam só no servidor (criptografadas). A ordem da lista é a ordem de uso: quando uma chave atinge a cota, o sistema passa para a próxima e volta a ela quando a cota renova.")} {t("Toda a IA passa pelo gateway LiteLLM; quais modelos respondem é decidido lá.")}
      </div>
      <div className="grid cols-4">
        <Stat label={t("Chaves ativas")} value={list.filter((k) => k.enabled && k.supported).length} />
        <Stat label={t("Disponíveis agora")} value={list.filter((k) => k.enabled && k.supported && !k.cooldown_until).length} />
        <Stat label={t("Tokens hoje")} value={todayTokens.toLocaleString(language)} />
        <Stat label={t("Pedidos (7 dias)")} value={usage.data?.week.requests ?? "—"} hint={`${(usage.data?.week.tokens ?? 0).toLocaleString(language)} tokens`} />
      </div>

      {s && (
        <Panel title={t("Comportamento")}>
          <div className="ai-form">
            <label className="field">{t("Rodadas de correção (padrão)")}
              <select value={s.agent_iterations} onChange={(e) => putSettings.mutate({ agent_iterations: Number(e.target.value) })}>
                {[0, 1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </label>
            <label className="field">{t("Nota alvo (padrão, 0–10)")}
              <input type="number" min={0} max={10} step={0.5} defaultValue={s.target_score}
                onBlur={(e) => putSettings.mutate({ target_score: Math.max(0, Math.min(10, Number(e.target.value))) })} />
            </label>
          </div>
          <ErrorNote error={putSettings.error} />
        </Panel>
      )}

      <Panel title={t("Chaves (em ordem de uso)")}>
        {list.length === 0 ? (
          <Empty>{t("Nenhuma chave. Defina ASSETFORGE_LLM_GATEWAY_URL e ASSETFORGE_LLM_GATEWAY_KEY no servidor, ou adicione abaixo a chave do time AssetForge no gateway LiteLLM.")}</Empty>
        ) : (
          <div className="panel-body flush table-wrap" style={{ margin: -14 }}>
            <table>
              <thead>
                <tr><th>#</th><th>{t("Chave")}</th><th>{t("Modelo")}</th><th>{t("Uso (min / dia)")}</th><th>{t("Estado")}</th><th /></tr>
              </thead>
              <tbody>
                {list.map((k, i) => (
                  <tr key={k.id} className={k.enabled ? "" : "muted"}>
                    <td className="row" style={{ gap: 2 }}>
                      <button className="icon" aria-label={t("Subir")} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={13} /></button>
                      <button className="icon" aria-label={t("Descer")} disabled={i === list.length - 1} onClick={() => move(i, 1)}><ArrowDown size={13} /></button>
                    </td>
                    <td>
                      <strong>{k.supported ? t("LiteLLM (gateway)") : k.provider}</strong> {k.label && <span className="muted">· {k.label}</span>}
                      <div className="mono muted">{k.key_hint}</div>
                    </td>
                    <td className="mono">{k.model || "—"}</td>
                    <td className="mono">{k.usage.rpm}/{k.rpm_limit || "∞"} · {k.usage.rpd}/{k.rpd_limit || "∞"}</td>
                    <td>
                      {!k.supported ? t("provedor removido (não é usada)") : !k.enabled ? t("desativada") : k.cooldown_until ? t("em espera até {0}", new Date(k.cooldown_until).toLocaleString(language)) : t("pronta")}
                      {k.last_error && <div className="check-fail" title={k.last_error}>{k.last_error.slice(0, 90)}</div>}
                    </td>
                    <td className="row" style={{ gap: 4, justifyContent: "flex-end" }}>
                      <button onClick={() => test.mutate(k.id)} disabled={test.isPending}>{t("Testar")}</button>
                      {k.cooldown_until && <button onClick={() => patch.mutate({ id: k.id, clear_cooldown: true })}>{t("Liberar")}</button>}
                      <button onClick={() => patch.mutate({ id: k.id, enabled: !k.enabled })}>{k.enabled ? t("Desativar") : t("Ativar")}</button>
                      <button className="icon" aria-label={t("Remover chave")} onClick={() => confirm(t("Remover esta chave?")) && del.mutate(k.id)}><Trash2 size={14} /></button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {test.data && <div className={test.data.ok ? "check-ok" : "check-fail"}>{test.data.ok ? (test.data.model_available === false ? t("Chave ok, mas o modelo escolhido não está mais disponível.") : t("Chave ok.")) : test.data.error}</div>}
        <ErrorNote error={patch.error ?? del.error ?? test.error} />
      </Panel>

      <AddKey onDone={refresh} />

      <Panel title={t("Histórico de pedidos")}>
        {(reqs.data ?? []).length === 0 ? (
          <Empty>{t("Nenhum pedido ainda.")}</Empty>
        ) : (
          <div className="panel-body flush table-wrap" style={{ margin: -14 }}>
            <table>
              <thead><tr><th>{t("Quando")}</th><th>{t("Tarefa")}</th><th>{t("Modelo")}</th><th>{t("Resultado")}</th><th>Tokens</th><th>{t("Tempo")}</th></tr></thead>
              <tbody>
                {(reqs.data ?? []).map((r) => (
                  <tr key={r.id}>
                    <td>{timeAgo(r.ts, undefined, t)}</td>
                    <td>{r.task === "spec" ? t("especificação") : r.task === "critique" ? t("comparação") : r.task}</td>
                    <td className="mono">{r.provider}/{r.model}</td>
                    <td className={r.status === "ok" || r.status === "cache" ? "check-ok" : "check-fail"} title={r.error}>{t(STATUS_LABEL[r.status] ?? r.status)}</td>
                    <td className="mono">{r.total_tokens.toLocaleString(language)}</td>
                    <td className="mono">{r.latency_ms ? `${(r.latency_ms / 1000).toFixed(1)} s` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
