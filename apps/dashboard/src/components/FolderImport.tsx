import { useMutation, useQuery } from "@tanstack/react-query";
import { Box, ChevronRight, CornerLeftUp, FolderInput, FolderOpen, Image as ImageIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";
import { useLocale } from "../i18n";
import { ErrorNote } from "./ui";

interface Source { name: string; available: boolean }
interface Listing {
  source: string; path: string; folders: { name: string; images: number | null; meshes: number | null }[]; folders_total: number; images: number; meshes: number;
}

/** Import a folder of a read-only server source (a NAS share): each sub-folder becomes one item, images go to Hank Assets
 *  and finished meshes go straight to the Library. Uses the choices of the upload form (vision model, 3D AI, polygons...). */
export function FolderImport({ options, onCreated }: {
  options: { name: string; engine: string; vision: string; polygon_budget: number; auto_enqueue: boolean };
  onCreated: (shipmentId: string) => void;
}) {
  const { t } = useLocale();
  const sources = useQuery({ queryKey: ["import-sources"], queryFn: () => api<Source[]>("/shipments/sources"), refetchInterval: 15000 }); // a NAS comes and goes
  const [source, setSource] = useState("");
  const [path, setPath] = useState("");
  const [images, setImages] = useState(true);
  const [meshes, setMeshes] = useState(true);
  useEffect(() => {
    if (!source && sources.data?.length) setSource((sources.data.find((s) => s.available) ?? sources.data[0]).name);
  }, [source, sources.data]);
  const available = !!sources.data?.find((s) => s.name === source)?.available;
  const listing = useQuery({
    queryKey: ["import-browse", source, path], enabled: available,
    queryFn: () => api<Listing>(`/shipments/sources/${encodeURIComponent(source)}?path=${encodeURIComponent(path)}`),
  });
  const start = useMutation({
    mutationFn: () => api<{ id: string }>("/shipments/from-folder", {
      method: "POST",
      json: { source, path, images, meshes, engine: options.engine, polygon_budget: options.polygon_budget,
              auto_enqueue: options.auto_enqueue, ...(options.name ? { name: options.name } : {}), ...(options.vision ? { vision: options.vision } : {}) },
    }),
    onSuccess: (s) => onCreated(s.id),
  });
  if (!sources.data) return sources.error ? <ErrorNote error={sources.error} /> : null;
  if (!sources.data.length) return (
    <section className="hank-folder">
      <h2><FolderInput size={16} /> {t("Importar de uma pasta do NAS")}</h2>
      <p className="muted">{t("Nenhuma pasta do NAS está conectada a este servidor. O administrador conecta uma com scripts/ops/add-nas-source.ps1 (veja docs/pt-BR/05-hank-assets.md).")}</p>
    </section>
  );

  const crumbs = path ? path.split("/") : [];
  const l = listing.data;
  const counted = !!l && l.folders.every((f) => f.images !== null);
  const inside = (l?.folders ?? []).reduce((acc, f) => ({ images: acc.images + (f.images ?? 0), meshes: acc.meshes + (f.meshes ?? 0) }), { images: 0, meshes: 0 });
  return (
    <section className="hank-folder">
      <h2><FolderInput size={16} /> {t("Importar de uma pasta do NAS")}</h2>
      <p className="muted">{t("Cada imagem vira um item próprio no Hank Assets (mapas de textura são pulados) e as malhas prontas (.glb, .obj, .fbx) vão direto para a Biblioteca. A pasta só é lida, nunca alterada.")}</p>
      <div className="row wrap" style={{ gap: 10, alignItems: "center" }}>
        <select value={source} aria-label={t("Origem")} onChange={(e) => { setSource(e.target.value); setPath(""); }}>
          {sources.data.map((s) => <option key={s.name} value={s.name} disabled={!s.available}>{s.name}{s.available ? "" : ` (${t("indisponível")})`}</option>)}
        </select>
        <nav className="hank-crumbs" aria-label={t("Pasta")}>
          <button className="ghost" onClick={() => setPath("")}>{source}</button>
          {crumbs.map((c, i) => (
            <span key={i}><ChevronRight size={12} /><button className="ghost" onClick={() => setPath(crumbs.slice(0, i + 1).join("/"))}>{c}</button></span>
          ))}
        </nav>
      </div>
      {source && !available && <p className="muted">{t("Esta pasta está vazia ou o NAS não está montado no servidor.")}</p>}
      <div className="hank-folders">
        {path && <button className="ghost hank-folder-row" onClick={() => setPath(crumbs.slice(0, -1).join("/"))}><CornerLeftUp size={14} /> ..</button>}
        {(l?.folders ?? []).map((f) => (
          <button key={f.name} className="ghost hank-folder-row" onClick={() => setPath(path ? `${path}/${f.name}` : f.name)}>
            <FolderOpen size={14} /> <span>{f.name}</span>
            {f.images !== null && <span className="muted"><ImageIcon size={12} /> {f.images} · <Box size={12} /> {f.meshes}</span>}
          </button>
        ))}
        {l && l.folders_total > l.folders.length && <span className="muted">+{l.folders_total - l.folders.length} {t("pastas")}</span>}
        {listing.isLoading && <span className="muted">{t("Lendo a pasta…")}</span>}
      </div>
      <div className="row wrap" style={{ gap: 14, alignItems: "center" }}>
        <span className="muted">
          {!l ? "" : counted ? t("{0} subpastas · {1} imagens e {2} malhas", l.folders_total, inside.images + l.images, inside.meshes + l.meshes)
            : t("{0} subpastas (muitas para contar; todas as imagens e malhas, em qualquer profundidade, serão importadas)", l.folders_total)}
        </span>
        <label><input type="checkbox" checked={images} onChange={(e) => setImages(e.target.checked)} /> {t("Imagens → Hank Assets")}</label>
        <label><input type="checkbox" checked={meshes} onChange={(e) => setMeshes(e.target.checked)} /> {t("Malhas → Biblioteca")}</label>
        <button className="primary" disabled={start.isPending || !available || (!images && !meshes)} onClick={() => start.mutate()}>
          <FolderInput size={14} /> {t("Importar esta pasta")}
        </button>
      </div>
      <ErrorNote error={listing.error ?? start.error} />
    </section>
  );
}
