import { useState } from "react";
import { useLocale } from "../i18n";

/** Quick presets. Any value from MIN_BUDGET to MAX_BUDGET can be typed; 0 keeps the AI engine's own (very dense) mesh. */
export const BUDGETS = [1000, 3000, 10000, 30000, 100000, 500000, 0] as const;
export const MIN_BUDGET = 200;
export const MAX_BUDGET = 2000000;
const CUSTOM = "custom";

export function budgetLabel(value: number, t: (text: string) => string, language: string): string {
  if (value === 0) return t("Sem redução (malha bruta do motor)");
  if (value <= 3000) return `${t("Low poly")} · ${t("até")} ${value.toLocaleString(language)} ${t("triângulos")}`;
  if (value <= 10000) return `${t("Mid poly")} · ${t("até")} ${value.toLocaleString(language)} ${t("triângulos")}${value === 10000 ? ` (${t("recomendado")})` : ""}`;
  if (value >= 100000) return `${t("Alta qualidade")} · ${t("até")} ${value.toLocaleString(language)} ${t("triângulos")}`;
  return `${t("Detalhado")} · ${t("até")} ${value.toLocaleString(language)} ${t("triângulos")}`;
}

export function PolygonBudget({ value, onChange, label }: { value: number; onChange: (next: number) => void; label?: string }) {
  const { language, t } = useLocale();
  const title = label ?? t("Polígonos do modelo final");
  const isPreset = (BUDGETS as readonly number[]).includes(value);
  const [custom, setCustom] = useState(!isPreset);
  const [draft, setDraft] = useState(String(value));
  const typing = custom || !isPreset;

  function commit(text: string) {
    setDraft(text);
    const parsed = Math.round(Number(text));
    if (Number.isFinite(parsed) && parsed >= MIN_BUDGET && parsed <= MAX_BUDGET) onChange(parsed);
  }

  return (
    <label className="field"><span>{title}</span>
      <select value={typing ? CUSTOM : value} aria-label={title}
        onChange={(event) => {
          if (event.target.value === CUSTOM) { setCustom(true); setDraft(String(value || 10000)); return; }
          setCustom(false);
          onChange(Number(event.target.value));
        }}>
        {[...BUDGETS].sort((a, b) => (a === 0 ? 1 : b === 0 ? -1 : a - b)).map((option) => <option key={option} value={option}>{budgetLabel(option, t, language)}</option>)}
        <option value={CUSTOM}>{typing && value > 0 ? `${t("Outro valor…")} (${value.toLocaleString(language)})` : t("Outro valor…")}</option>
      </select>
      {typing && (
        <input type="number" inputMode="numeric" min={MIN_BUDGET} max={MAX_BUDGET} step={100} value={draft}
          aria-label={t("Triângulos (200 a 2.000.000)")} placeholder={t("Triângulos (200 a 2.000.000)")}
          onChange={(event) => commit(event.target.value)}
          onBlur={() => setDraft(String(value))} />
      )}
    </label>
  );
}
