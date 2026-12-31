import type { Page } from "@playwright/test";
import { PNG, expect, signIn, test } from "./support";

/** The heading shows what the AI saw; the name of the file stays in its title. */
const card = (page: Page, file: string) => page.locator("article").filter({ has: page.locator(`h3[title="${file}"]`) });

/** Minimal uncompressed tar (ustar) with the given files. */
function tar(files: Record<string, Buffer>): Buffer {
  const blocks: Buffer[] = [];
  for (const [name, data] of Object.entries(files)) {
    const header = Buffer.alloc(512);
    header.write(name, 0, "utf8");
    header.write("0000644\0", 100);
    header.write("0000000\0", 108);
    header.write("0000000\0", 116);
    header.write(data.length.toString(8).padStart(11, "0") + "\0", 124);
    header.write("00000000000\0", 136);
    header.write("        ", 148); // checksum placeholder (spaces)
    header.write("0", 156);
    header.write("ustar\0" + "00", 257);
    const sum = header.reduce((acc, byte) => acc + byte, 0);
    header.write(sum.toString(8).padStart(6, "0") + "\0 ", 148);
    blocks.push(header, data, Buffer.alloc((512 - (data.length % 512)) % 512));
  }
  blocks.push(Buffer.alloc(1024));
  return Buffer.concat(blocks);
}

test("Hank Assets: archive upload in chunks, import, machine choice per shipment and per item, and the queue", async ({ page, api }) => {
  await page.addInitScript(() => localStorage.setItem("assetforge.hank.view", "grid"));
  await signIn(page, api, "/hank");
  await expect(page.getByRole("heading", { name: "Hank Assets", level: 1 })).toBeVisible();
  // no fixed category anywhere in the upload form
  await expect(page.getByText("Categoria")).toHaveCount(0);

  const archive = tar({ "lote/a.png": Buffer.from(PNG.red, "base64"), "lote/b.png": Buffer.from(PNG.blue, "base64"), "leia-me.txt": Buffer.from("x") });
  await page.locator('input[type="file"]').setInputFiles({ name: "lote.tar", mimeType: "application/x-tar", buffer: archive });
  await page.getByPlaceholder("Nome da remessa").fill("Remessa do navegador");
  await page.getByLabel("IA que gera o 3D").selectOption("trellis2-gguf");
  await page.getByLabel("DGX Spark").first().check(); // render only on the Spark
  await page.getByRole("button", { name: "Enviar", exact: true }).click();

  await expect(page.getByRole("heading", { name: /Remessa do navegador/ })).toBeVisible();
  await expect(card(page, "lote - a")).toBeVisible();
  await expect(card(page, "lote - b")).toBeVisible();

  // item "lote - b" gets the 4090 instead; the first keeps the shipment's choice (Spark)
  const second = card(page, "lote - b");
  await second.getByLabel("Máquina").selectOption("4090");
  await expect(second.getByLabel("Máquina")).toHaveValue("4090");

  await page.getByRole("button", { name: "Gerar modelos 3D" }).click();
  await expect(page.getByRole("link", { name: "Ver a fila" })).toBeVisible();

  const machines: Record<string, unknown> = {};
  for (const job of (await api.get<{ items: { id: string }[] }>("/jobs?limit=20")).items) {
    const detail = await api.get<{ name: string; requirements: { machines?: string[] } }>(`/jobs/${job.id}`);
    machines[detail.name] = detail.requirements.machines;
  }
  expect(machines).toMatchObject({ "lote - a": ["spark"], "lote - b": ["4090"] });
});

test("Hank Assets: loose images are packed in the browser, uploaded and imported as one asset each", async ({ page, api }) => {
  await page.addInitScript(() => localStorage.setItem("assetforge.hank.view", "grid"));
  await signIn(page, api, "/hank");
  await page.locator('input[type="file"]').setInputFiles([
    { name: "cachorro.png", mimeType: "image/png", buffer: Buffer.from(PNG.red, "base64") },
    { name: "moto.png", mimeType: "image/png", buffer: Buffer.from(PNG.blue, "base64") },
  ]);
  await page.getByPlaceholder("Nome da remessa").fill("Imagens soltas");
  await page.getByRole("button", { name: "Enviar", exact: true }).click();
  await expect(card(page, "cachorro")).toBeVisible();
  await expect(card(page, "moto")).toBeVisible();
  await card(page, "cachorro").getByRole("button", { name: "Corrigir" }).click();
  await page.getByLabel("O que é").fill("cachorro marrom");
  await page.getByRole("button", { name: "Salvar" }).click();
  await expect(card(page, "cachorro").getByRole("heading", { name: /cachorro marrom/ })).toBeVisible();
});
