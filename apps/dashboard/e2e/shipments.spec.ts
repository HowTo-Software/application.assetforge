import { expect, test } from "@playwright/test";

const PNG = {
  red: "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAATElEQVR42u3PQQ0AAAgEoNP+nTWCbzdoQE1+6wgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIHBZShQF/CY4YrwAAAABJRU5ErkJggg==",
  blue: "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAATUlEQVR42u3PQQ0AAAgEoNP+nTWFDzdoQCWTzzrPCQgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICNxbUIcBf7p/yPgAAAAASUVORK5CYII=",
};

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

test("shipment: chunked upload, import, machine choice per shipment and per item, and the queue", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Senha").fill("e2e-admin-password");
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page).toHaveURL(/\/engines$/);

  await page.getByRole("link", { name: "Remessas" }).click();
  await expect(page.getByText("Nova remessa")).toBeVisible();
  const archive = tar({ "lote/a.png": Buffer.from(PNG.red, "base64"), "lote/b.png": Buffer.from(PNG.blue, "base64"), "leia-me.txt": Buffer.from("x") });
  await page.locator('input[type="file"]').setInputFiles({ name: "lote.tar", mimeType: "application/x-tar", buffer: archive });
  await page.getByLabel("Nome da remessa").fill("Remessa do navegador");
  await page.getByLabel("IA de reconstrução").first().selectOption("trellis2-gguf");
  await page.getByRole("combobox").filter({ hasText: "(a IA local decide)" }).selectOption("prop");
  await page.getByLabel("Ler as imagens com a IA local (categoria e assunto)").uncheck();
  await page.getByLabel("DGX Spark").first().check(); // render only on the Spark
  await page.getByRole("button", { name: "Enviar remessa" }).click();

  await expect(page.getByRole("heading", { name: /Remessa do navegador — Pronta para enfileirar/ })).toBeVisible();
  await expect(page.getByRole("cell", { name: "lote - a" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "lote - b" })).toBeVisible();

  // item "lote - b" gets the 4090 instead; the first keeps the shipment's choice (Spark)
  const row = page.getByRole("row", { name: /lote - b/ });
  await row.getByLabel("Máquina").selectOption("4090");
  await expect(row.getByLabel("Máquina")).toHaveValue("4090");

  await page.getByRole("button", { name: "Enfileirar modelos 3D" }).click();
  await expect(page.getByRole("link", { name: "Ver a fila" })).toBeVisible();

  const token = await page.evaluate(() => localStorage.getItem("assetforge.token"));
  const jobs = await (await page.request.get("/api/v1/jobs?limit=20", { headers: { Authorization: `Bearer ${token}` } })).json();
  const rows = (jobs.items ?? jobs) as { id: string; name: string }[];
  const machines: Record<string, unknown> = {};
  for (const job of rows) {
    const detail = await (await page.request.get(`/api/v1/jobs/${job.id}`, { headers: { Authorization: `Bearer ${token}` } })).json();
    machines[detail.name] = detail.requirements.machines;
  }
  expect(machines).toMatchObject({ "lote - a": ["spark"], "lote - b": ["4090"] });
});
