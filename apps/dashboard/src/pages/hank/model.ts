export interface EnginesResponse { items: EngineOption[] }
export interface EngineOption { id: string; label: string; views: string[]; workers?: number }
export interface VisionModel { model: string; vision: boolean | null; default: boolean }
export interface VisionModels { enabled: boolean; ready: boolean; default: string; items: VisionModel[]; reason?: string | null }
export interface Analysis {
  valid?: boolean; open?: boolean; subject?: string; subject_pt?: string; kind?: string; description?: string; colors?: string[];
  materials?: string[]; parts?: string[]; confidence?: number; edited?: boolean; model?: string | null; error?: string | null;
}
export interface Item {
  id: string; name: string; status: string; engine: string | null; effective_engine: string | null; views: string[];
  analysis: Analysis | null; error: string | null; job_id: string | null; front_reference: string | null;
}
export interface Shipment {
  id: string; name: string; status: string; engine: string; options?: { machines?: string[]; vision?: string | number | null; polygon_budget?: number }; error: string | null; created_at: string | null;
  progress: { phase?: string; assets_done?: number; assets_total?: number; images?: number; ignored?: number; rejected_members?: number; duplicates?: number; analysis?: string; notes?: string[]; archive_deleted?: boolean;
    meshes_total?: number; meshes_done?: number; meshes_created?: number; meshes_updated?: number; meshes_unchanged?: number; meshes_failed?: number; meshes_queued?: number };
  item_counts: Record<string, number>;
  batch?: { total: number; finished: number; progress: number; counts: Record<string, number> };
  items?: Item[];
  items_total?: number;
}

export const ARCHIVE = /\.(zip|tar|gz|tgz|bz2|xz)$/i;
export const STATUS_LABEL: Record<string, string> = {
  extracting: "Importando", analyzing: "Lendo as imagens", ready: "Pronta", queued: "Na fila", failed: "Falhou", cancelled: "Cancelada",
  duplicate: "Duplicada", rejected: "Recusada", excluded: "Excluída",
};
export const TABS = [["ready", "Prontos"], ["queued", "Na fila"], ["duplicate", "Duplicados"], ["rejected", "Recusados"], ["excluded", "Excluídos"], ["", "Todos"]] as const;

/** The gateway model a shipment reads its images with (older shipments stored a service index: they use the default alias). */
export function shipmentModel(s: { options?: { vision?: string | number | null } }, fallback: string) {
  return typeof s.options?.vision === "string" && s.options.vision ? s.options.vision : fallback;
}

const MACHINE_LABEL: Record<string, string> = { "4090": "RTX 4090", spark: "DGX Spark" };

/** The machines a shipment is limited to. Only API clients set them: the dashboard leaves the choice to the scheduler. */
export function machinesLabel(machines: string[]) {
  return machines.map((m) => MACHINE_LABEL[m] ?? m).join(" + ");
}

/** A gateway model the AssetForge key lists; the gateway may say it cannot take images. */
export function visionLabel(v: VisionModel, t: (m: string) => string) {
  return `${v.model}${v.default ? ` · ${t("padrão")}` : ""}${v.vision === false ? ` · ${t("sem imagens")}` : ""}`;
}
