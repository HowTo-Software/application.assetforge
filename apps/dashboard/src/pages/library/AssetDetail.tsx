import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Download, Heart, Package, RefreshCw, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api, fileUrl, packageUrl, useDownloadToken, useMe } from "../../api";
import { AssetComparison } from "../../components/AssetComparison";
import { useDialogs } from "../../components/dialogs";
import { OptimizationComparison } from "../../components/OptimizationComparison";
import { Empty, ErrorNote, Panel, Tabs } from "../../components/ui";
import { Viewer3D, type ViewerStats } from "../../components/Viewer3D";
import { useLocale } from "../../i18n";
import { formatBytes, timeAgo } from "../../lib";
import type { Asset } from "../../types";
import { AgentRounds } from "../CloudAgent";
import { deleteMessage, useDeleteAssets, useStillThere } from "./deletion";

export function AssetDetail({ id, initialVersion, onClose }: { id: string; initialVersion?: number; onClose: () => void }) {
  const { language, t } = useLocale();
  const qc = useQueryClient();
  const token = useDownloadToken();
  const [version, setVersion] = useState(initialVersion);
  const [detailQuery] = useSearchParams();
  const [tab, setTab] = useState<"preview" | "compare" | "info" | "validation" | "versions" | "files">(
    detailQuery.get("tab") === "compare" ? "compare" : "preview",
  );
  const [wire, setWire] = useState(false);
  const [bounds, setBounds] = useState(false);
  const [rotate, setRotate] = useState(false);
  const [stats, setStats] = useState<ViewerStats | null>(null);
  const [lod, setLod] = useState(0);
  const stillThere = useStillThere(id);
  const asset = useQuery({ queryKey: ["asset", id, version], queryFn: () => api<Asset>(`/assets/${id}${version ? `?version=${version}` : ""}`), enabled: stillThere });
  const a = asset.data;
  const shown = a?.version_info?.version ?? a?.current_version;
  const experience = useQuery({
    queryKey: ["experience", id, shown],
    queryFn: () => api<{ enabled: boolean; items: { summary: string; confirmed: boolean }[] }>(`/assets/${id}/experience?version=${shown}`),
    enabled: !!shown,
    staleTime: 120_000,
    retry: false,
  });
  const patch = useMutation({
    mutationFn: (b: Record<string, unknown>) => api(`/assets/${id}${version && b.review_status ? `?version=${version}` : ""}`, { method: "PATCH", json: b }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["asset", id] });
      qc.invalidateQueries({ queryKey: ["assets"] });
    },
  });
  const nav = useNavigate();
  const { canOperate } = useMe();
  const { prompt, toast } = useDialogs();
  const del = useDeleteAssets((r) => {
    if (r.deleted.includes(id)) {
      nav("/library");
      return;
    }
    toast(deleteMessage(r, t));
  });
  const regen = useMutation({
    mutationFn: async () => {
      if (!a?.manifest) throw new Error(t("sem manifesto"));
      if (a.manifest.generator_id === "agent.object") {
        const { best_score: _b, rounds: _r, picture_projected: _p, ...params } = a.manifest.generation_params as Record<string, unknown>;
        void [_b, _r, _p];
        return api("/jobs", { method: "POST", json: { name: a.name, asset_id: a.id, job_type: "agent.object", params, formats: ["glb"] } });
      }
      const seedText = await prompt({ title: t("Gerar nova versão"), text: t("A versão atual continua disponível."), label: t("Seed para a nova versão (vazio = mesma seed)"), value: String(a.seed ?? ""), type: "number", optional: true, action: t("Gerar") });
      if (seedText === null) return null;
      const { summary: _s, ...params } = a.manifest.generation_params as Record<string, unknown>;
      void _s;
      if (seedText.trim()) params.seed = Number(seedText);
      const formats = [...new Set((a.files ?? []).filter((f) => ["glb", "blend", "fbx"].includes(f.format) && f.role !== "texture").map((f) => f.format))];
      return api("/jobs", { method: "POST", json: { name: a.name, asset_id: a.id, params, quality_profile: a.manifest.quality_profile, formats } });
    },
    onSuccess: (job) => {
      if (!job) return;
      qc.invalidateQueries({ queryKey: ["jobs"] });
      toast(t("Nova versão na fila."));
    },
  });
  if (asset.error instanceof ApiError && asset.error.status === 404) return <Panel title="Asset"><Empty>{t("Asset não encontrado.")}</Empty></Panel>;
  if (!a) return <Panel title="Asset"><Empty>{t("Carregando…")}</Empty></Panel>;
  const m = a.manifest;
  const archive = m?.generation_params.archive as { worker: string; requested_resolution: number; effective_resolution: number | null; wall_seconds: number } | undefined;
  const ver = a.version_info?.version ?? a.current_version;
  const lodFile = m?.lods?.[lod]?.file ?? "model.glb";
  const glb = token ? fileUrl(a.id, lodFile, token, ver) : null;
  const over = m?.triangle_budget && stats ? stats.triangles > m.triangle_budget[1] : false;
  return (
    <Panel
      title={
        <span>
          {a.name} <span className="muted mono">v{ver}{m?.generator_id === "asset.prepare" ? t(" · Derivado") : m?.generator_id === "experimental.reconstruct" ? " · Master" : ""}</span>
        </span>
      }
      actions={
        <span className="row" style={{ gap: 4 }}>
          {canOperate && (
            <button className="icon ghost danger" disabled={del.isPending} onClick={() => del.ask([a])} aria-label={t("Apagar este modelo")} title={t("Apagar este modelo (remove os arquivos do disco)")}>
              <Trash2 size={15} />
            </button>
          )}
          <button className="icon ghost" onClick={onClose} aria-label={t("Fechar detalhe")}>
            <X size={15} />
          </button>
        </span>
      }
    >
      <Tabs label={a.name} value={tab} onChange={setTab} options={[["preview", t("Preview 3D")], ["compare", t("Comparar")], ["info", t("Geometria e materiais")],
        ["validation", t("Validação")], ["versions", t("Versões")], ["files", t("Arquivos")]]} />
      {tab === "compare" && (m?.generator_id === "asset.prepare" && a.files?.some((file) => file.name === "quality.json")
        ? <OptimizationComparison key={`${id}-${ver}`} asset={a} version={ver} token={token} />
        : <AssetComparison key={`${id}-${ver}`} asset={a} version={ver} token={token} />)}
      {tab === "preview" && (
        <>
          <Viewer3D url={glb} wireframe={wire} showBounds={bounds} autoRotate={rotate} onStats={setStats} />
          <div className="row wrap" style={{ marginTop: 8 }}>
            <label className="check">
              <input type="checkbox" checked={wire} onChange={(e) => setWire(e.target.checked)} /> Wireframe
            </label>
            <label className="check">
              <input type="checkbox" checked={bounds} onChange={(e) => setBounds(e.target.checked)} /> Bounding box
            </label>
            <label className="check">
              <input type="checkbox" checked={rotate} onChange={(e) => setRotate(e.target.checked)} /> {t("Girar")}
            </label>
            {(m?.lods?.length ?? 0) > 1 && (
              <label className="check">
                LOD
                <select style={{ width: 150 }} value={lod} onChange={(e) => setLod(Number(e.target.value))} aria-label={t("Nível de detalhe")}>
                  {m!.lods.map((x, i) => (
                    <option key={i} value={i}>
                      LOD{x.level} · {x.triangles.toLocaleString(language)} △
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          {stats && (
            <div className="row wrap muted" style={{ marginTop: 6, fontSize: 12 }}>
              <span className={over ? "check-warn" : ""}>{stats.triangles.toLocaleString(language)}{" "}{t("triângulos")}{" "}{m?.triangle_budget ? t("(orçamento {0})", m.triangle_budget.join("–")) : ""}</span>
              <span>· {stats.size.map((s) => s.toFixed(1)).join(" × ")} {m?.generator_id === "experimental.reconstruct" ? "u." : "m"}</span>
              <span>· {stats.meshes}{" "}{t("malhas/materiais")}</span>
            </div>
          )}
          {token && a.files?.some((f) => f.name === "agent/history.json") && (
            <AgentRounds url={fileUrl(a.id, "agent/history.json", token, ver)} fileUrlFor={(p) => fileUrl(a.id, p, token, ver)} />
          )}
        </>
      )}
      {tab === "info" && m && (
        <div className="grid" style={{ gap: 12 }}>
          <dl className="kv">
            <dt>{t("Categoria")}</dt>
            <dd>{a.category}</dd>
            <dt>{t("Dimensões")}</dt>
            <dd>{a.dimensions_m?.map((d) => d.toFixed(2)).join(" × ")} {m.generator_id === "experimental.reconstruct" ? t("unidades do motor") : "m"}{" "}{t("(L×A×P)")}</dd>
            <dt>{t("Pivô")}</dt>
            <dd>{m.generator_id === "experimental.reconstruct" ? t("Sistema de coordenadas original do motor") : t("Centro da base (Y-up)")}</dd>
            {m.provenance.weights_revision && <>
              <dt>{t("Pesos")}</dt><dd className="mono">{m.provenance.weights} @ {m.provenance.weights_revision}</dd>
            </>}
            {m.provenance.master_sha256 && <><dt>{t("SHA-256 do master")}</dt><dd className="mono">{m.provenance.master_sha256}</dd></>}
            {m.provenance.source_version && <><dt>{t("Origem do derivado")}</dt><dd>Master v{m.provenance.source_version}</dd></>}
            {archive && <>
              <dt>{t("Worker original")}</dt><dd>{archive.worker === "4090" ? "RTX 4090" : "DGX Spark"}</dd>
              <dt>{t("Resolução")}</dt><dd>{archive.requested_resolution}{" "}{t("solicitada ·")}{" "}{archive.effective_resolution ?? "—"}{" "}{t("efetiva")}</dd>
              <dt>{t("Tempo de geração")}</dt><dd>{archive.wall_seconds.toLocaleString(language)} s</dd>
            </>}
            <dt>{t("Triângulos")}</dt>
            <dd>
              {m.triangle_count.toLocaleString(language)} (LOD0){m.triangle_budget && t(" · orçamento {0}", m.triangle_budget.join("–"))}
            </dd>
            <dt>{t("Gerador")}</dt>
            <dd className="mono">
              {m.generator_id}@{m.generator_version} · seed {a.seed}
            </dd>
            <dt>{t("Motor de export")}</dt>
            <dd>{a.engine}</dd>
            <dt>{t("Perfil visual")}</dt>
            <dd>{a.art_profile}</dd>
            <dt>{t("Licença")}</dt>
            <dd>{t(m.license)}</dd>
            <dt>LODs</dt>
            <dd>{m.lods.map((l) => `LOD${l.level}: ${l.triangles}`).join(", ")}</dd>
            <dt>{t("Colisão")}</dt>
            <dd>{m.colliders.map((c) => `${c.type} ${c.size.map((s) => s.toFixed(1)).join("×")}`).join(", ")}</dd>
            <dt>{t("Pontos de conexão")}</dt>
            <dd>{m.connection_points.map((c) => c.name).join(", ") || "—"}</dd>
          </dl>
          <div>
            <h4 style={{ margin: "0 0 6px" }}>{t("Materiais")}</h4>
            <div className="row wrap">
              {m.materials.map((mt) => (
                <span className="chip" key={mt.name} title={t("{0} · rugosidade {1} · metal {2}", mt.texture ?? t("cor lisa"), mt.roughness, mt.metallic)}>
                  <span className="swatch" style={{ background: mt.base_color }} />
                  {mt.name}
                </span>
              ))}
            </div>
          </div>
          <div>
            <h4 style={{ margin: "0 0 6px" }}>{t("Texturas")}</h4>
            <div className="row wrap">
              {token &&
                m.textures.map((t) => (
                  <a key={t} href={fileUrl(a.id, t, token, ver)} target="_blank" rel="noreferrer" title={t}>
                    <img alt={t} src={fileUrl(a.id, t, token, ver)} width={64} height={64} style={{ borderRadius: 4, border: "1px solid var(--border)" }} />
                  </a>
                ))}
            </div>
          </div>
        </div>
      )}
      {tab === "validation" && a.validation && (
        <div className="grid" style={{ gap: 6 }}>
          <div className={a.validation.passed ? "check-ok" : "check-fail"}>{a.validation.passed ? t("✔ Validação aprovada") : t("✘ Validação reprovada")}</div>
          {a.validation.checks.map((c, i) => (
            <div key={i} className={`check-${c.status === "pass" ? "ok" : c.status}`} style={{ fontSize: 12 }}>
              {c.status === "pass" ? "✔" : c.status === "warn" ? "⚠" : "✘"} <strong>{c.name}</strong> <span className="muted">{c.detail}</span>
            </div>
          ))}
        </div>
      )}
      {tab === "versions" && (
        <table>
          <thead>
            <tr>
              <th>{t("Versão")}</th>
              <th>{t("Triângulos")}</th>
              <th>{t("Motor")}</th>
              <th>{t("Criada")}</th>
            </tr>
          </thead>
          <tbody>
            {(a.versions ?? []).slice().reverse().map((v) => (
              <tr key={v.version} className="clickable" onClick={() => setVersion(v.version)}>
                <td>
                  v{v.version} {v.version === a.current_version && <span className="chip">{t("atual")}</span>} {v.version === ver && <span className="chip">{t("vendo")}</span>}
                </td>
                <td className="mono">{v.triangle_count.toLocaleString(language)}</td>
                <td>{v.engine}</td>
                <td className="muted">{timeAgo(v.created_at, undefined, t)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {tab === "files" && (
        <table>
          <tbody>
            {(a.files ?? []).map((f) => (
              <tr key={f.name}>
                <td>
                  <a href={fileUrl(a.id, f.name, token, ver, true)}>{f.name}</a>
                  <div className="muted mono" title={f.sha256}>
                    sha256 {f.sha256.slice(0, 16)}…
                  </div>
                </td>
                <td>{f.role}</td>
                <td className="mono">{formatBytes(f.size)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <hr style={{ border: 0, borderTop: "1px solid var(--border)", margin: "14px 0" }} />
      {!!experience.data?.items.length && (
        <section aria-label={t("Experiência com modelos parecidos")} style={{ marginBottom: 14 }}>
          <strong>{t("Experiência com modelos parecidos")}</strong>
          {experience.data.items.map((item) => (
            <p key={item.summary} className="muted" style={{ margin: "6px 0 0" }}>
              {item.summary} {!item.confirmed && <span className="chip">{t("não confirmada")}</span>}
            </p>
          ))}
        </section>
      )}
      <ErrorNote error={patch.error ?? regen.error ?? del.error} />
      <div className="row wrap">
        <button className={a.review_status === "approved" ? "primary" : ""} onClick={() => patch.mutate({ review_status: a.review_status === "approved" ? "pending" : "approved" })}>
          <Check size={14} /> {t("Aprovar")}
        </button>
        <button className={a.review_status === "rejected" ? "danger" : ""} onClick={() => patch.mutate({ review_status: a.review_status === "rejected" ? "pending" : "rejected" })}>
          <X size={14} /> {t("Rejeitar")}
        </button>
        <button onClick={() => patch.mutate({ favorite: !a.favorite })} aria-pressed={a.favorite}>
          <Heart size={14} fill={a.favorite ? "currentColor" : "none"} /> {t("Favorito")}
        </button>
        {m?.generator_id === "experimental.reconstruct" ? <Link className="btn"
          to={`/engines?${new URLSearchParams({ asset: a.id, version: String(ver) })}`}>
          <RefreshCw size={14} /> {t("Repetir geração")}
        </Link> : m?.generator_id !== "asset.prepare" && <button onClick={() => regen.mutate()} disabled={regen.isPending}>
          <RefreshCw size={14} /> {t("Nova versão")}
        </button>}
        {m && m.generator_id !== "asset.prepare" && ["building", "vehicle", "npc", "prop"].includes(a.category) &&
          <Link className="btn" to={`/prepare?${new URLSearchParams({ asset: a.id, version: String(ver) })}`}>{t("Preparar para Unity")}</Link>}
      </div>
      <div className="row wrap" style={{ marginTop: 8 }}>
        <a className="btn" href={fileUrl(a.id, "model.glb", token, ver, true)}>
          <Download size={14} /> GLB
        </a>
        {a.files?.some((f) => f.format === "fbx") && (
          <a className="btn" href={fileUrl(a.id, "model.fbx", token, ver, true)}>
            <Download size={14} /> FBX
          </a>
        )}
        {a.files?.some((f) => f.format === "blend") && (
          <a className="btn" href={fileUrl(a.id, "model.blend", token, ver, true)}>
            <Download size={14} /> BLEND
          </a>
        )}
        <a className="btn" href={packageUrl(a.id, token, ver)}>
          <Package size={14} /> {t("Pacote ZIP")}
        </a>
      </div>
      <div className="row wrap" style={{ marginTop: 10 }}>
        {a.tags.map((tag) => (
          <span key={tag} className="chip">
            #{tag}{" "}
            <button className="ghost icon" style={{ padding: 0, border: 0 }} aria-label={t("Remover tag {0}", tag)} onClick={() => patch.mutate({ tags: a.tags.filter((x) => x !== tag) })}>
              ×
            </button>
          </span>
        ))}
        <input
          style={{ width: 130 }}
          placeholder="+ tag (Enter)"
          onKeyDown={(e) => {
            const v = (e.target as HTMLInputElement).value.trim();
            if (e.key === "Enter" && v) {
              patch.mutate({ tags: [...a.tags, v] });
              (e.target as HTMLInputElement).value = "";
            }
          }}
        />
      </div>
    </Panel>
  );
}
