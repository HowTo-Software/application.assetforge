import { useMutation, useQuery } from "@tanstack/react-query";
import { Grid3x3, List, Package, Trash2, X } from "lucide-react";
import { useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, request, saveBlob, useMe } from "../../api";
import { Empty, ErrorNote, Panel, Thumb } from "../../components/ui";
import { useLocale } from "../../i18n";
import { timeAgo } from "../../lib";
import type { Asset } from "../../types";
import { AssetDetail } from "./AssetDetail";
import { REVIEW, deleteMessage, useDeleteAssets } from "./deletion";

export function Library() {
  const { language, t } = useLocale();
  const { assetId } = useParams();
  const [queryParams] = useSearchParams();
  const requestedVersion = Number(queryParams.get("version"));
  const initialVersion = Number.isSafeInteger(requestedVersion) && requestedVersion > 0 ? requestedVersion : undefined;
  const nav = useNavigate();
  const [view, setView] = useState<"grid" | "list">("grid");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [review, setReview] = useState("");
  const [favOnly, setFavOnly] = useState(false);
  const [experimentsOnly, setExperimentsOnly] = useState(false);
  const [sort, setSort] = useState("-created_at");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const { canOperate } = useMe();
  const del = useDeleteAssets((r) => {
    setNotice(deleteMessage(r, t));
    setSelected(new Set());
    if (assetId && r.deleted.includes(assetId)) nav("/library");
  });
  const query = `/assets?limit=200&sort=${sort}${q ? `&q=${encodeURIComponent(q)}` : ""}${category ? `&category=${category}` : ""}${review ? `&review_status=${review}` : ""}${favOnly ? "&favorite=true" : ""}${experimentsOnly ? "&tag=city-experimentos" : ""}`;
  const list = useQuery({ queryKey: ["assets", query], queryFn: () => api<{ total: number; items: Asset[]; facets: { category: Record<string, number> } }>(query), refetchInterval: 8000 });
  const items = list.data?.items ?? [];
  const toggle = (id: string) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const downloadZip = useMutation({
    mutationFn: async () => saveBlob(await (await request("/assets/download", { method: "POST", json: { asset_ids: [...selected], include: "package" } })).blob(), "assetforge_assets.zip"),
  });
  const allVisible = items.length > 0 && items.every((a) => selected.has(a.id));
  return (
    <div className={`lib-layout ${assetId ? "" : "no-detail"}`}>
      <div className="grid" style={{ gap: 12, minWidth: 0 }}>
        <div className="row wrap">
          <input style={{ width: 240 }} placeholder={t("Buscar por nome, id, categoria…")} value={q} onChange={(e) => setQ(e.target.value)} aria-label={t("Buscar assets")} />
          <select style={{ width: 170 }} value={category} onChange={(e) => setCategory(e.target.value)} aria-label={t("Categoria")}>
            <option value="">{t("todas as categorias")}</option>
            {Object.entries(list.data?.facets.category ?? {}).map(([c, n]) => (
              <option key={c} value={c}>
                {c} ({n})
              </option>
            ))}
          </select>
          <select style={{ width: 140 }} value={review} onChange={(e) => setReview(e.target.value)} aria-label={t("Revisão")}>
            <option value="">{t("qualquer revisão")}</option>
            {Object.entries(REVIEW).map(([k, v]) => (
              <option key={k} value={k}>
                {t(v)}
              </option>
            ))}
          </select>
          <select style={{ width: 150 }} value={sort} onChange={(e) => setSort(e.target.value)} aria-label={t("Ordenar")}>
            <option value="-created_at">{t("mais recentes")}</option>
            <option value="name">{t("nome")}</option>
            <option value="-triangle_count">{t("mais triângulos")}</option>
            <option value="triangle_count">{t("menos triângulos")}</option>
          </select>
          <label className="check">
            <input type="checkbox" checked={favOnly} onChange={(e) => setFavOnly(e.target.checked)} /> {t("favoritos")}
          </label>
          <label className="check">
            <input type="checkbox" checked={experimentsOnly} onChange={(e) => setExperimentsOnly(e.target.checked)} /> {t("Experimentos CITY+++")}
          </label>
          <div className="spacer" />
          <span className="muted">{list.data?.total ?? 0} assets</span>
          <button className="icon" onClick={() => setView(view === "grid" ? "list" : "grid")} aria-label={t("Alternar grade/lista")} title={t("Alternar grade/lista")}>
            {view === "grid" ? <List size={15} /> : <Grid3x3 size={15} />}
          </button>
          <button disabled={!items.length} onClick={() => setSelected(allVisible ? new Set() : new Set(items.map((a) => a.id)))}>
            {allVisible ? t("Limpar seleção") : t("Selecionar todos")}
          </button>
          <button disabled={!selected.size || downloadZip.isPending} onClick={() => downloadZip.mutate()}>
            <Package size={14} />{" "}{t("Baixar")}{" "}{selected.size || ""} (ZIP)
          </button>
          {canOperate && (
            <button className="danger" disabled={!selected.size || del.isPending} onClick={() => del.ask(items.filter((a) => selected.has(a.id)))} title={t("Apaga do disco os modelos selecionados")}>
              <Trash2 size={14} /> {del.isPending ? t("Apagando…") : t("Apagar {0}", selected.size || "")}
            </button>
          )}
        </div>
        {notice && (
          <div className="note" role="status">
            {notice} <button className="icon ghost" onClick={() => setNotice(null)} aria-label={t("Fechar aviso")}><X size={12} /></button>
          </div>
        )}
        <ErrorNote error={list.error ?? del.error ?? downloadZip.error} />
        {items.length === 0 ? (
          <Empty>{list.isLoading ? t("Carregando…") : t("Nenhum asset encontrado.")}</Empty>
        ) : view === "grid" ? (
          <div className="cards">
            {items.map((a) => (
              <div key={a.id} className={`card ${assetId === a.id ? "selected" : ""}`} tabIndex={0} aria-label={a.name} onClick={() => nav(`/library/${a.id}`)} onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && nav(`/library/${a.id}`)}>
                <Thumb assetId={a.id} alt={a.name} hasThumb={a.has_thumbnail} />
                <div className="corner">
                  {a.favorite && <span className="chip">♥</span>}
                  {a.review_status !== "pending" && <span className={`chip ${a.review_status === "approved" ? "check-ok" : "check-fail"}`}>{t(REVIEW[a.review_status] ?? a.review_status)}</span>}
                </div>
                <input className="check-box" type="checkbox" checked={selected.has(a.id)} onClick={(e) => e.stopPropagation()} onChange={() => toggle(a.id)} aria-label={t("Selecionar {0}", a.name)} />
                <div className="meta">
                  <div className="title">{a.name}</div>
                  <div className="sub">
                    <span>{a.category}</span>
                    <span>{a.triangle_count.toLocaleString(language)} △</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <Panel>
            <div className="table-wrap full">
              <table>
                <thead>
                  <tr>
                    <th />
                    <th>{t("Nome")}</th>
                    <th>{t("Categoria")}</th>
                    <th>{t("Triângulos")}</th>
                    <th>{t("Dimensões (m)")}</th>
                    <th>{t("Versão")}</th>
                    <th>{t("Revisão")}</th>
                    <th>{t("Criado")}</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((a) => (
                    <tr key={a.id} className={`clickable ${assetId === a.id ? "selected" : ""}`} onClick={() => nav(`/library/${a.id}`)}>
                      <td onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" checked={selected.has(a.id)} onChange={() => toggle(a.id)} aria-label={t("Selecionar {0}", a.name)} />
                      </td>
                      <td>
                        {a.favorite ? "♥ " : ""}
                        {a.name}
                        <div className="muted mono">{a.id}</div>
                      </td>
                      <td>{a.category}</td>
                      <td className="mono">{a.triangle_count.toLocaleString(language)}</td>
                      <td className="mono">{a.dimensions_m?.map((d) => d.toFixed(1)).join(" × ") ?? "—"}</td>
                      <td>v{a.current_version}</td>
                      <td>{t(REVIEW[a.review_status] ?? a.review_status)}</td>
                      <td className="muted">{timeAgo(a.created_at, undefined, t)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
      </div>
      {assetId && <AssetDetail key={`${assetId}:${initialVersion ?? ""}`} id={assetId} initialVersion={initialVersion} onClose={() => nav("/library")} />}
    </div>
  );
}
