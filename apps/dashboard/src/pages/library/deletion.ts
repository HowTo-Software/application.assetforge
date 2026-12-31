import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "../../api";
import { useDialogs } from "../../components/dialogs";
import { useLocale, type Translate } from "../../i18n";
import { formatBytes } from "../../lib";

export interface DeleteResult {
  deleted: string[];
  skipped: { id: string; name?: string; reason: string }[];
  freed_bytes: number;
}

export const REVIEW: Record<string, string> = { pending: "Pendente", approved: "Aprovado", rejected: "Rejeitado" };

/**
 * Assets being deleted while their page is open. That page must not ask for them again, although it stays for a moment after the deletion
 * and the live event of the server can arrive before the answer.
 */
const leaving = new Set<string>();

/** For the query of an asset page: false once its deletion has started. */
export function useStillThere(id: string): () => boolean {
  useEffect(() => () => void leaving.delete(id), [id]);
  return () => !leaving.has(id);
}

/** Question + request shared by the grid and the detail panel. Deleting is permanent: the files leave the disk. */
export function useDeleteAssets(onDone: (r: DeleteResult) => void) {
  const { t } = useLocale();
  const { confirm } = useDialogs();
  const qc = useQueryClient();
  const deletion = useMutation({
    mutationFn: (ids: string[]) => api<DeleteResult>("/assets/delete", { method: "POST", json: { asset_ids: ids } }),
    onMutate: (ids) => {
      for (const id of ids) if (qc.getQueryCache().findAll({ queryKey: ["asset", id], type: "active" }).length) leaving.add(id);
    },
    onError: (_, ids) => ids.forEach((id) => leaving.delete(id)),
    onSuccess: (r) => {
      for (const { id } of r.skipped) leaving.delete(id);
      onDone(r);
      for (const id of r.deleted) qc.removeQueries({ queryKey: ["asset", id] });
      for (const key of ["assets", "summary"]) qc.invalidateQueries({ queryKey: [key] });
    },
  });
  const ask = async (assets: { id: string; name: string }[]) => {
    if (!assets.length) return;
    const names = assets.slice(0, 6).map((a) => a.name).join(", ") + (assets.length > 6 ? t(" e mais {0}", assets.length - 6) : "");
    const yes = await confirm({
      title: assets.length === 1 ? t("Apagar este modelo?") : t("Apagar {0} modelos?", assets.length),
      text: `${names}\n\n${t("Todas as versões e arquivos (GLB, FBX, BLEND, texturas e ZIP) saem do disco. Isso não pode ser desfeito.")}`,
      action: t("Apagar"), danger: true,
    });
    if (yes) deletion.mutate(assets.map((a) => a.id));
  };
  return { ask, isPending: deletion.isPending, error: deletion.error };
}

export function deleteMessage(r: DeleteResult, t: Translate): string {
  const parts = [];
  if (r.deleted.length) parts.push(t("{0} apagado(s), {1} liberados", r.deleted.length, formatBytes(r.freed_bytes)));
  if (r.skipped.length) parts.push(t("{0} não apagado(s): {1}", r.skipped.length, r.skipped.map((x) => `${x.name ?? x.id} (${t(x.reason)})`).join("; ")));
  return parts.join(" · ");
}
