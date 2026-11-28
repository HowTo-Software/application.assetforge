import { useState } from "react";
import { fileUrl } from "../api";
import { useLocale } from "../i18n";
import type { Asset } from "../types";
import { Viewer3D } from "./Viewer3D";

type ScreenScore = { silhouette_iou: number; color_mae: number; interior_missing: number;
  dark_patches: number; coverage_error: number };
type Candidate = { id: string; method: string; projection?: string | null; issues: string[]; triangles?: number; bytes?: number; primitives?: number;
  materials?: number; texture_rgba8_mip_bytes?: number;
  file?: string; atlas?: string; preview_prefix?: string; screen_scores?: Record<string, Record<string, ScreenScore>> };
type Level = { index: number; status: "missing" | "above_target" | "published"; target: number;
  accepted: Candidate | null; attempts: Candidate[] };
export type ScreenQuality = { schema: 2; screen_sizes: number[]; frames: Record<string, { width: number; object_height: number }>;
  camera_angles: { name: string; azimuth: number; elevation: number }[]; levels: Level[] };

const methods: Record<string, string> = {
  hybrid: "Híbrido de planos e arestas", voxel: "Retopologia voxel com baking",
  instant: "Instant Meshes · experimental", quadri: "QuadriFlow · experimental",
  conservative: "gltfpack · preservação de atributos", preserve_master: "Geometria do master preservada",
  architectural_proxy: "Proxy arquitetônico texturizado", vehicle_components: "Proxy com componentes do veículo",
  planar_proxy_simplified: "Proxy planar simplificado", screen_proxy: "Proxy distante", impostor: "Impostor angular",
  projected_surface: "Superfície simplificada com projeção",
  architectural_planes: "Reconstrução de planos arquitetônicos",
  vehicle_planes: "Reconstrução planar da carroceria",
  architectural_planes_detail: "Planos arquitetônicos com mais detalhe",
  vehicle_planes_detail: "Carroceria planar com mais detalhe",
  anatomy_surface: "Malha com suporte nas articulações",
};
const findings: Record<string, string> = {
  silhouette_iou: "Silhueta abaixo do limiar", interior_missing: "Aberturas ou partes ausentes",
  color_mae: "Diferença de cores e materiais", dark_patches: "Manchas escuras",
  coverage_error: "Variação de área projetada", regional_detail: "Perda de detalhe regional",
  surface_drift_p95: "Desvio de superfície", projection_miss: "Amostras de projeção sem interseção",
  over_target: "Acima do alvo geométrico", method_failed: "Falha do método",
};
const sizesByLevel = [512, 256, 128, 64];
const viewerFlags = { wireframe: false, showBounds: false, autoRotate: false };

export function ScreenLodComparison({ asset, version, token, report }: {
  asset: Asset; version: number; token?: string; report: ScreenQuality;
}) {
  const { t, language } = useLocale();
  const [index, setIndex] = useState(0);
  const [pixels, setPixels] = useState(512);
  const [view, setView] = useState(report.camera_angles[0].name);
  const [selectedId, setSelectedId] = useState<string>();
  const [orbit, setOrbit] = useState(false);
  const level = report.levels.find((entry) => entry.index === index) ?? report.levels[0];
  const candidates = level.accepted
    ? [level.accepted, ...level.attempts.filter((entry) => entry.id !== level.accepted?.id)]
    : level.attempts;
  const selected = candidates.find((entry) => entry.id === selectedId) ??
    candidates.find((entry) => entry.preview_prefix) ?? candidates[0];
  const hasPayloadMetrics = candidates.some((entry) => entry.materials !== undefined);
  const sourceVersion = Number(asset.manifest?.provenance.source_version);
  const shot = report.frames[view];
  const width = shot ? Math.round(shot.width * pixels / shot.object_height) : pixels;
  const format = new Intl.NumberFormat(language, { maximumFractionDigits: 2 });
  const percent = new Intl.NumberFormat(language, { style: "percent", maximumFractionDigits: 1 });
  const size = (bytes: number) => `${format.format(bytes / 1024 / 1024)} MiB`;
  const url = (file: string, download = false, from = version) => fileUrl(asset.id, file, token, from, download);
  const label = (entry: Candidate) => t(methods[entry.method] ?? entry.method) + (entry.projection
    ? ` · ${t(entry.projection === "adaptive" ? "Cage adaptativo" : "Distância fixa")}` : "");
  const score = selected?.screen_scores?.[pixels]?.[view];
  const candidateName = selected && label(selected);
  const status = level.status === "missing" ? "Sem candidato adequado para este LOD" :
    level.status === "above_target" ? "LOD publicado acima do alvo" : "LOD publicado";
  return <div className="af-optimization-compare af-screen-compare">
    <div className="row wrap" aria-label={t("Níveis de detalhe")}>
      {report.levels.map((entry) => <button key={entry.index} type="button" aria-pressed={entry.index === level.index}
        onClick={() => { setIndex(entry.index); setPixels(sizesByLevel[entry.index]); setSelectedId(undefined); setOrbit(false); }}>
        LOD{entry.index}{entry.status === "missing" && <span className="af-screen-unavailable" aria-label={t("Ausente")}> •</span>}
      </button>)}
    </div>
    <div className="af-screen-status" data-status={level.status}>
      <strong>{t(status)}</strong>
      <span>{t("Alvo")} {format.format(level.target)} △</span>
    </div>
    <div className="af-screen-toolbar">
      <div className="row wrap" aria-label={t("Altura projetada")}>
        {report.screen_sizes.map((value) => <button key={value} type="button" aria-pressed={pixels === value && !orbit}
          onClick={() => { setPixels(value); setOrbit(false); }}>{value} px</button>)}
      </div>
      <label className="row">{t("Câmera")}
        <select value={view} onChange={(event) => { setView(event.target.value); setOrbit(false); }}>
          {report.camera_angles.map((angle) => <option value={angle.name} key={angle.name}>{angle.azimuth}° / {angle.elevation}°</option>)}
        </select>
      </label>
      {selected?.file && <button type="button" aria-pressed={orbit} onClick={() => setOrbit((value) => !value)}>{t("Visualizar em 3D")}</button>}
    </div>
    <div className="engine-compare">
      <section>
        <h3>Master v{sourceVersion}</h3>
        {orbit ? <Viewer3D url={token && sourceVersion ? url("model.glb", false, sourceVersion) : null} {...viewerFlags} />
          : <div className="af-screen-image">{token && <img style={{ width }} alt={`Master · ${pixels} px`} src={url(`quality/master-${view}.png`)} />}</div>}
      </section>
      <section>
        <h3>{candidateName ?? t("Candidato")}</h3>
        {orbit ? <Viewer3D url={token && selected?.file ? url(selected.file) : null} {...viewerFlags} />
          : <div className="af-screen-image">{token && selected?.preview_prefix
            ? <img style={{ width }} alt={`LOD${level.index} · ${pixels} px`} src={url(`quality/${selected.preview_prefix}-${view}.png`)} />
            : <p className="muted">{t("Prévia indisponível para este candidato.")}</p>}</div>}
      </section>
    </div>
    {score && <dl className="af-screen-metrics">
      <div><dt>{t("Silhueta")}</dt><dd>{percent.format(score.silhouette_iou)}</dd></div>
      <div><dt>{t("Diferença de cores e materiais")}</dt><dd>{percent.format(score.color_mae)}</dd></div>
      <div><dt>{t("Variação de área projetada")}</dt><dd>{percent.format(score.coverage_error)}</dd></div>
      <div><dt>{t("Manchas escuras")}</dt><dd>{percent.format(score.dark_patches)}</dd></div>
    </dl>}
    <section className="af-screen-candidates">
      <h3>{t("Candidatos")}</h3>
      <div className="af-screen-table">
        <table>
          <thead><tr><th scope="col">{t("Método")}</th><th scope="col">{t("Triângulos")}</th><th scope="col">{t("Tamanho")}</th>
            <th scope="col">{t("Primitivas de renderização")}</th>
            {hasPayloadMetrics && <><th scope="col">{t("Materiais")}</th><th scope="col">{t("Texturas RGBA8 estimadas")}</th></>}
            <th scope="col">{t("Controle de qualidade")}</th></tr></thead>
          <tbody>{candidates.map((entry) => {
            const measured = entry.screen_scores?.[pixels]?.[view];
            return <tr key={entry.id} data-selected={entry.id === selected?.id}>
            <td><button type="button" aria-pressed={entry.id === selected?.id} onClick={() => {
              setSelectedId(entry.id);
              setOrbit(false);
            }}>{label(entry)}</button></td>
            <td>{entry.triangles === undefined ? "–" : format.format(entry.triangles)}</td>
            <td>{entry.bytes === undefined ? "–" : size(entry.bytes)}</td>
            <td>{entry.primitives ?? "–"}</td>
            {hasPayloadMetrics && <>
              <td>{entry.materials ?? "–"}</td>
              <td>{entry.texture_rgba8_mip_bytes === undefined ? "–" : size(entry.texture_rgba8_mip_bytes)}</td>
            </>}
            <td>{entry.issues.length ? entry.issues.map((issue) => t(findings[issue] ?? issue)).join(" · ")
              : t(entry.id === level.accepted?.id ? "Publicado" : "Passou na triagem")}
              {measured && <div className="muted">{t("Silhueta")} {percent.format(measured.silhouette_iou)} · {t("Diferença de cor")} {percent.format(measured.color_mae)}</div>}
            </td>
          </tr>;
          })}</tbody>
        </table>
      </div>
      <div className="row wrap">
        {token && (selected?.file || selected?.atlas) && <a className="btn" href={url((selected.file ?? selected.atlas)!, true)}>{t("Baixar candidato")}</a>}
        {token && <a href={url("quality.json", true)}>{t("Baixar medições completas")}</a>}
      </div>
    </section>
  </div>;
}
