import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, FileDown, Minus, Play, X } from "lucide-react";
import { useState } from "react";
import { api, saveBlob, useMe } from "../api";
import { Empty, ErrorNote, PageIntro, Panel, Tabs } from "../components/ui";
import { useLocale, type Translate } from "../i18n";
import { clearTrace, setVerbose, useTrace, useVerbose } from "../trace";

interface CheckRow { id: string; group: string; title: string; status: "pass" | "warn" | "fail" | "skip"; message: string; values: (string | number)[]; detail: string; ms: number }
interface Report { version: string; ran_at: string; ms: number; deep: boolean; counts: Record<CheckRow["status"], number>; checks: CheckRow[] }
interface LogLine { id: number; ts: string; level: string; logger: string; msg: string; request_id?: string; fields?: Record<string, unknown>; exc?: string }
interface LogState { level: string; configured: string; verbose_until: string | null }

const MARK = { pass: Check, warn: AlertTriangle, fail: X, skip: Minus };
const WORD = { pass: "passou", warn: "atenção", fail: "falhou", skip: "não se aplica" };
const LEVELS = [["DEBUG", "Tudo (DEBUG)"], ["INFO", "Informação e acima"], ["WARNING", "Avisos e erros"], ["ERROR", "Só erros"]] as const;

export function Diagnostics() {
  const { t } = useLocale();
  const { me, isAdmin } = useMe();
  const [tab, setTab] = useState<"checks" | "logs" | "browser">("checks");
  if (!me) return <Empty>{t("Carregando…")}</Empty>;
  if (!isAdmin) return <Empty>{t("Só administradores veem o diagnóstico.")}</Empty>;
  return (
    <div className="page">
      <PageIntro>{t("Confere cada função do servidor de verdade e mostra o que ele e este navegador registraram.")}</PageIntro>
      <Tabs label={t("Diagnóstico")} value={tab} onChange={setTab} options={[["checks", t("Funções")], ["logs", t("Registros do servidor")], ["browser", t("Este navegador")]]} />
      {tab === "checks" ? <Checks /> : tab === "logs" ? <ServerLogs /> : <BrowserTrace />}
    </div>
  );
}

const messageOf = (c: CheckRow, t: Translate) => t(c.message, ...c.values);

function asText(report: Report, logs: LogLine[], t: Translate): string {
  const lines = report.checks.map((c) => `[${c.status.toUpperCase()}] ${c.id} — ${messageOf(c, t)}${c.detail ? ` — ${c.detail}` : ""} (${c.ms} ms)`);
  const problems = logs.map((l) => `${l.ts} ${l.level} [${l.logger}] ${l.msg} ${l.request_id ?? ""} ${l.fields ? JSON.stringify(l.fields) : ""}${l.exc ? `\n${l.exc}` : ""}`);
  return [`AssetForge ${report.version} · ${report.ran_at} · ${navigator.userAgent}`, "", ...lines, "", `# ${t("Avisos e erros recentes")}`, ...problems, ""].join("\n");
}

function Checks() {
  const { language, t } = useLocale();
  const qc = useQueryClient();
  const [deep, setDeep] = useState(false);
  const first = useQuery({ queryKey: ["diagnostics"], queryFn: () => api<Report>("/diagnostics/checks", { method: "POST", json: { deep: false } }), staleTime: Infinity });
  const run = useMutation({
    mutationFn: () => api<Report>("/diagnostics/checks", { method: "POST", json: { deep } }),
    onSuccess: (report) => qc.setQueryData(["diagnostics"], report),
  });
  const download = useMutation({
    mutationFn: async (report: Report) => {
      const { items } = await api<{ items: LogLine[] }>("/diagnostics/logs?level=WARNING&limit=100");
      saveBlob(new Blob([asText(report, items, t)], { type: "text/plain" }), `assetforge-diagnostico-${report.ran_at.slice(0, 19).replace(/[:T]/g, "-")}.txt`);
    },
  });
  const report = first.data;
  const busy = run.isPending || first.isFetching;
  const groups = [...new Set((report?.checks ?? []).map((c) => c.group))];
  return (
    <>
      <div className="row wrap">
        <button className="primary" disabled={busy} onClick={() => run.mutate()}><Play size={15} /> {busy ? t("Verificando…") : t("Verificar funções")}</button>
        <label className="check"><input type="checkbox" checked={deep} onChange={(e) => setDeep(e.target.checked)} /> {t("Incluir respostas da IA (gasta alguns tokens)")}</label>
        <div className="spacer" />
        {report && <button disabled={download.isPending} onClick={() => download.mutate(report)}><FileDown size={15} /> {t("Baixar relatório")}</button>}
      </div>
      <ErrorNote error={run.error ?? first.error ?? download.error} />
      {report && (
        <p className="check-summary" role="status">
          <strong>{report.counts.fail ? t("{0} função(ões) com falha", report.counts.fail) : report.counts.warn ? t("Funcionando, com {0} aviso(s)", report.counts.warn) : t("Tudo funcionando")}</strong>
          <span className="muted">{t("{0} passaram · {1} avisos · {2} falhas · {3} não se aplicam", report.counts.pass, report.counts.warn, report.counts.fail, report.counts.skip)} · {new Date(report.ran_at).toLocaleTimeString(language)} · v{report.version}</span>
        </p>
      )}
      {groups.map((group) => (
        <Panel key={group} title={t(group)}>
          <ul className="checks">
            {report!.checks.filter((c) => c.group === group).map((c) => {
              const Mark = MARK[c.status];
              return (
                <li key={c.id} className={c.status} data-check={c.id} data-status={c.status}>
                  <Mark size={16} aria-label={t(WORD[c.status])} />
                  <div><strong>{t(c.title)}</strong><span>{messageOf(c, t)}</span>{c.detail && <code>{c.detail}</code>}</div>
                  <small>{c.ms} ms</small>
                </li>
              );
            })}
          </ul>
        </Panel>
      ))}
    </>
  );
}

function ServerLogs() {
  const { language, t } = useLocale();
  const qc = useQueryClient();
  const [level, setLevel] = useState<string>("INFO");
  const [search, setSearch] = useState("");
  const [following, setFollowing] = useState(true);
  const logs = useQuery({
    queryKey: ["server-logs", level, search],
    queryFn: () => api<LogState & { items: LogLine[] }>(`/diagnostics/logs?${new URLSearchParams({ level, q: search, limit: "300" })}`),
    refetchInterval: following ? 3000 : false,
    placeholderData: (before) => before,
  });
  const verbose = useMutation({
    mutationFn: (minutes: number) => api<LogState>("/diagnostics/logs/verbose", { method: "PUT", json: { minutes } }),
    onSuccess: (_, minutes) => { setLevel(minutes ? "DEBUG" : "INFO"); qc.invalidateQueries({ queryKey: ["server-logs"] }); },
  });
  const until = logs.data?.verbose_until;
  return (
    <>
      <div className="row wrap">
        <select className="auto" value={level} aria-label={t("Nível")} onChange={(e) => setLevel(e.target.value)}>
          {LEVELS.map(([id, label]) => <option key={id} value={id}>{t(label)}</option>)}
        </select>
        <input className="search" type="search" value={search} aria-label={t("Buscar nos registros")} placeholder={t("Texto, job ou código do erro")} onChange={(e) => setSearch(e.target.value)} />
        <label className="check"><input type="checkbox" checked={following} onChange={(e) => setFollowing(e.target.checked)} /> {t("Atualizar sozinho")}</label>
        <div className="spacer" />
        {until
          ? <button className="attention" disabled={verbose.isPending} onClick={() => verbose.mutate(0)}>{t("Detalhado até {0} — desligar", new Date(until).toLocaleTimeString(language, { hour: "2-digit", minute: "2-digit" }))}</button>
          : <button disabled={verbose.isPending} onClick={() => verbose.mutate(30)}>{t("Registro detalhado por 30 min")}</button>}
      </div>
      <ErrorNote error={logs.error ?? verbose.error} />
      <div className="logbox tall" role="log" aria-label={t("Registros do servidor")}>
        {(logs.data?.items ?? []).map((l) => (
          <details key={l.id} className={`l-${l.level.toLowerCase()}`}>
            <summary>{new Date(l.ts).toLocaleTimeString(language)} {l.level} <b>{l.msg}</b> {Object.entries(l.fields ?? {}).map(([k, v]) => `${k}=${v}`).join(" ")}</summary>
            <pre>{l.logger}{l.request_id ? ` · ${l.request_id}` : ""}{l.exc ? `\n${l.exc}` : ""}</pre>
          </details>
        ))}
        {logs.data && !logs.data.items.length && t("Nenhum registro com este filtro.")}
      </div>
      <p className="muted">{t("As últimas 2.000 linhas desta API, sem senhas nem tokens. O registro completo fica no log do contêiner.")}</p>
    </>
  );
}

function BrowserTrace() {
  const { language, t } = useLocale();
  const entries = useTrace();
  const verbose = useVerbose();
  const [onlyErrors, setOnlyErrors] = useState(false);
  const shown = entries.filter((e) => !onlyErrors || e.error);
  return (
    <>
      <div className="row wrap">
        <label className="check"><input type="checkbox" checked={onlyErrors} onChange={(e) => setOnlyErrors(e.target.checked)} /> {t("Só erros")}</label>
        <label className="check"><input type="checkbox" checked={verbose} onChange={(e) => setVerbose(e.target.checked)} /> {t("Mostrar também no console do navegador")}</label>
        <div className="spacer" />
        <button onClick={clearTrace}>{t("Limpar")}</button>
      </div>
      <div className="logbox tall" role="log" aria-label={t("Este navegador")}>
        {shown.map((e) => (
          <div key={e.id} className={e.error ? "l-error" : ""}>
            {new Date(e.at).toLocaleTimeString(language)} {e.method} <b>{e.path}</b> {e.status || "—"} {e.ms} ms {e.requestId}{e.error ? ` · ${e.error}` : ""}
          </div>
        ))}
        {!shown.length && t("Nenhum registro com este filtro.")}
      </div>
      <p className="muted">{t("Os últimos 300 pedidos desta aba. Somem ao recarregar a página.")}</p>
    </>
  );
}
