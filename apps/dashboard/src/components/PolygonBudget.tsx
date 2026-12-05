import { useLocale } from "../i18n";

/** Triangles of the delivered model. 0 keeps the AI engine's own (very dense) mesh. */
export const BUDGETS = [3000, 10000, 30000, 0] as const;

export function budgetLabel(value: number, t: (text: string) => string): string {
  if (value === 0) return t("Sem redução (malha bruta do motor)");
  if (value <= 3000) return `${t("Low poly")} · ${t("até")} ${value.toLocaleString("pt-BR")} ${t("triângulos")}`;
  if (value <= 10000) return `${t("Mid poly")} · ${t("até")} ${value.toLocaleString("pt-BR")} ${t("triângulos")} (${t("recomendado")})`;
  return `${t("Detalhado")} · ${t("até")} ${value.toLocaleString("pt-BR")} ${t("triângulos")}`;
}

export function PolygonBudget({ value, onChange, label }: { value: number; onChange: (next: number) => void; label?: string }) {
  const { t } = useLocale();
  const options = [...new Set([...BUDGETS, value])].sort((a, b) => (a === 0 ? 1 : b === 0 ? -1 : a - b));
  return (
    <label className="field"><span>{label ?? t("Polígonos do modelo final")}</span>
      <select value={value} aria-label={label ?? t("Polígonos do modelo final")} onChange={(event) => onChange(Number(event.target.value))}>
        {options.map((option) => <option key={option} value={option}>{budgetLabel(option, t)}</option>)}
      </select>
    </label>
  );
}
