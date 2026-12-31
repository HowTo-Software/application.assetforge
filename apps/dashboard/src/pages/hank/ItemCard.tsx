import { useState } from "react";
import { referenceUrl, useDownloadToken } from "../../api";
import { machinesLabel, type Machine } from "../../components/MachinePicker";
import { useLocale } from "../../i18n";
import { STATUS_LABEL, type EngineOption, type Item, type Shipment } from "./model";

export function ItemCard({ item, shipment, engines, machinesAvailable, onPatch, layout = "card", picked = false, onPick }: {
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
  const token = useDownloadToken();
  const engineLabel = (id: string | null) => engines.find((e) => e.id === id)?.label ?? id ?? "—";
  const confidence = a?.confidence ?? 0;
  const src = item.front_reference && token ? referenceUrl(item.front_reference, token) : null;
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
