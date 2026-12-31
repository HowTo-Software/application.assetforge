import { Fragment, type Key, type ReactNode } from "react";
import { ApiError, fileUrl, useDownloadToken } from "../api";
import { useLocale } from "../i18n";
import { stateLabel } from "../lib";

export function StatusBadge({ state }: { state: string }) {
  const { t } = useLocale();
  return <span className={`badge st-${state}`}>{stateLabel(state, t)}</span>;
}

export function Progress({ value, tone }: { value: number; tone?: string }) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  return (
    <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
      <div className={`progress-bar ${tone ?? ""}`} style={{ width: `${pct}%` }} />
      <span className="progress-text">{pct}%</span>
    </div>
  );
}

export function Meter({ label, value, max, unit, na }: { label: string; value: number | null; max?: number | null; unit?: string; na?: string }) {
  const { t } = useLocale();
  const hasValue = value !== null && value !== undefined;
  const pct = hasValue ? (max ? (value / max) * 100 : value) : 0;
  return (
    <div className="meter">
      <div className="meter-head">
        <span>{label}</span>
        <span className="mono">{hasValue ? (max ? `${Math.round(value)} / ${Math.round(max)} ${unit ?? ""}` : `${value.toFixed(0)}${unit ?? "%"}`) : (na ?? t("sem dados"))}</span>
      </div>
      <div className="meter-track">
        <div className={`meter-fill ${pct > 85 ? "hot" : ""}`} style={{ width: `${Math.min(100, pct)}%` }} />
      </div>
    </div>
  );
}

export function Stat({ label, value, tone, hint }: { label: string; value: ReactNode; tone?: string; hint?: string }) {
  return (
    <div className={`stat ${tone ?? ""}`}>
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  );
}

export function Panel({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`panel ${className ?? ""}`}>
      {(title || actions) && (
        <header className="panel-head">
          <h3>{title}</h3>
          <div className="panel-actions">{actions}</div>
        </header>
      )}
      <div className="panel-body">{children}</div>
    </section>
  );
}

export function Thumb({ assetId, version, alt, hasThumb = true }: { assetId: string; version?: number; alt: string; hasThumb?: boolean }) {
  const { t } = useLocale();
  const token = useDownloadToken();
  if (!hasThumb) return <div className="thumb empty">{t("sem miniatura")}</div>;
  if (!token) return <div className="thumb skeleton" />;
  return <img className="thumb" loading="lazy" alt={alt} src={fileUrl(assetId, "thumbnail.png", token, version)} />;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** The error in the person's language, with the code that finds its cause in Diagnostics when the server broke. */
export function ErrorNote({ error }: { error: unknown }) {
  const { t } = useLocale();
  if (!error) return null;
  const code = error instanceof ApiError && error.status >= 500 ? error.requestId : "";
  return (
    <div className="error-note" role="alert">
      {t(error instanceof Error ? error.message : String(error))}
      {code && <small>{t("Código para o Diagnóstico:")} <span className="mono">{code}</span></small>}
    </div>
  );
}

export function PageIntro({ children }: { children: ReactNode }) {
  return <p className="page-intro">{children}</p>;
}

export function Tabs<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (next: T) => void }) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {options.map(([id, text]) => <button key={id} type="button" role="tab" aria-selected={value === id} onClick={() => onChange(id)}>{text}</button>)}
    </div>
  );
}

export function DataTable({ title, head, rows, empty }: { title: string; head: string[]; rows: { key: Key; cells: ReactNode[] }[]; empty: ReactNode }) {
  return (
    <Panel title={title}>
      {rows.length ? (
        <div className="table-wrap full">
          <table>
            <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{rows.map((row) => <tr key={row.key}>{row.cells.map((cell, n) => <td key={n}><Fragment>{cell}</Fragment></td>)}</tr>)}</tbody>
          </table>
        </div>
      ) : <Empty>{empty}</Empty>}
    </Panel>
  );
}
