import { useLocale } from "../i18n";

export type Machine = "4090" | "spark";
export const MACHINES: { id: Machine; label: string }[] = [
  { id: "4090", label: "RTX 4090" },
  { id: "spark", label: "DGX Spark" },
];

/** Which GPU machine(s) may render the 3D model. Nothing checked = automatic (the scheduler picks the best free machine); both = either one. */
export function MachinePicker({ value, onChange, available, disabled }: {
  value: Machine[]; onChange: (next: Machine[]) => void; available?: Partial<Record<Machine, number>>; disabled?: boolean;
}) {
  const { t } = useLocale();
  const toggle = (id: Machine) => onChange(value.includes(id) ? value.filter((m) => m !== id) : [...value, id]);
  return (
    <fieldset className="af-machines" style={{ border: 0, margin: 0, padding: 0, display: "flex", gap: 14, flexWrap: "wrap", alignItems: "center" }}>
      <legend style={{ padding: 0, marginBottom: 4 }}>{t("Renderizar na máquina")}</legend>
      {MACHINES.map(({ id, label }) => (
        <label key={id} style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" disabled={disabled} checked={value.includes(id)} onChange={() => toggle(id)} />
          {label}
          {available && <span className="muted">({available[id] ?? 0} {t("workers")})</span>}
        </label>
      ))}
      <span className="muted">
        {value.length === 0 ? t("Automático: a melhor máquina livre") : value.length === 2 ? t("Qualquer uma das duas, a que estiver livre") : t("Somente nesta máquina")}
      </span>
    </fieldset>
  );
}

export function machinesLabel(machines: Machine[] | undefined, t: (m: string) => string): string {
  if (!machines?.length) return t("Automático");
  return machines.map((m) => MACHINES.find((x) => x.id === m)?.label ?? m).join(" + ");
}
