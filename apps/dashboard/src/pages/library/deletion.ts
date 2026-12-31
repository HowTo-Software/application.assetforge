import { useMutation, useQueryClient } from "@tanstack/react-query";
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

/** Question + request shared by the grid and the detail panel. Deleting is permanent: the files leave the disk. */
export function useDeleteAssets(onDone: (r: DeleteResult) => void) {
  const { t } = useLocale();
  const { confirm } = useDialogs();
  const qc = useQueryClient();
  const deletion = useMutation({
    mutationFn: (ids: string[]) => api<DeleteResult>("/assets/delete", { method: "POST", json: { asset_ids: ids } }),
    onSuccess: (r) => {
      onDone(r); // first: it leaves the page of a deleted asset, which must not be asked for again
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
