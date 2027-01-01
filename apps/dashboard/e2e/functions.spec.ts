/**
 * Verbose function check: every function of the dashboard is used through its real controls, against a real API and worker.
 * One test = one function, so the list reporter shows a named pass or fail for each.
 *
 *     npm run build && npm run check:functions
 */
import { readFile } from "node:fs/promises";
import type { Page } from "@playwright/test";
import { connect, expect, makeAsset, makeWaitingJob, picture, signIn, test } from "./support";

const MENU: [link: string, path: string][] = [
  ["Reconstrução 3D", "/engines"], ["Hank Assets", "/hank"], ["Gerador procedural", "/generator"], ["Lotes", "/batch"], ["Visão geral", "/dashboard"], ["Fila", "/queue"],
  ["Biblioteca", "/library"], ["Preparação de assets", "/prepare"], ["Workers", "/workers"], ["HTS AI Gateway", "/gateway"], ["Diagnóstico", "/diagnostics"],
];
const menu = (page: Page) => page.getByRole("navigation", { name: "Navegação" });
const dialog = (page: Page) => page.getByRole("dialog");
const row = (page: Page, name: string) => page.locator(".q-item", { hasText: name });

/** Uses every option of a select and leaves it on the first one. */
async function tryEveryOption(page: Page, name: string | RegExp): Promise<void> {
  const select = page.getByRole("combobox", { name, exact: typeof name === "string" }).first();
  await expect(select).toBeEnabled();
  const values = await select.locator("option:not([disabled])").evaluateAll((options) => options.map((o) => (o as HTMLOptionElement).value));
  expect(values.length, `${name} should offer options`).toBeGreaterThan(0);
  for (const value of [...values, values[0]]) {
    await select.selectOption(value);
    await expect(select).toHaveValue(value);
  }
}

test.describe("Entrada", () => {
  test("recusa a senha errada, entra com a certa e sai", async ({ page, allowed }) => {
    allowed.push(/401/);
    await page.goto("/");
    await page.getByLabel("Senha").fill("errada");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await page.getByLabel("Senha").fill("e2e-admin-password");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page).toHaveURL(/\/engines$/);
    await page.getByRole("button", { name: "Sair" }).click();
    await expect(page.getByLabel("Senha")).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem("assetforge.token"))).toBeNull();
  });

  test("uma sessão vencida volta para a entrada", async ({ page, api, allowed }) => {
    allowed.push(/401/);
    await signIn(page, api);
    await page.evaluate(() => localStorage.setItem("assetforge.token", "vencido"));
    await menu(page).getByRole("link", { name: "Workers" }).click();
    await expect(page.getByLabel("Senha")).toBeVisible();
  });
});

test.describe("Moldura", () => {
  test("cada item do menu abre a sua página", async ({ page, api }) => {
    await signIn(page, api);
    await expect(menu(page).getByRole("link")).toHaveCount(MENU.length);
    for (const [name, path] of MENU) {
      await menu(page).getByRole("link", { name }).click();
      await expect(page).toHaveURL(new RegExp(`${path}$`));
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(name);
      await expect(page.getByText("Esta página parou de funcionar")).toHaveCount(0);
    }
  });

  test("endereços antigos levam às páginas novas", async ({ page, api }) => {
    await signIn(page, api);
    for (const [old, now] of [["/ai", "/gateway"], ["/infra", "/workers"], ["/shipments", "/hank"], ["/image3d", "/legacy"], ["/nao-existe", "/engines"]]) {
      await page.goto(old);
      await expect(page).toHaveURL(new RegExp(`${now}$`));
    }
  });

  test("o tema alterna entre sistema, claro e escuro e é lembrado", async ({ page, api }) => {
    await signIn(page, api);
    const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    await page.getByRole("button", { name: "Tema: do sistema" }).click();
    const light = await background();
    await page.getByRole("button", { name: "Tema: claro" }).click();
    expect(await background()).not.toBe(light);
    await page.reload();
    await page.getByRole("button", { name: "Tema: escuro" }).click();
    await expect(page.getByRole("button", { name: "Tema: do sistema" })).toBeVisible();
  });

  test("o idioma muda na hora e é lembrado", async ({ page, api }) => {
    await signIn(page, api);
    await page.getByLabel("Idioma").selectOption("en");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Overview");
    await page.reload();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Overview");
    await page.getByLabel("Language").selectOption("pt-BR");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Visão geral");
  });

  test("o menu esconde e volta pelo botão e por Ctrl B", async ({ page, api }) => {
    await signIn(page, api);
    await page.getByRole("button", { name: "Esconder o menu" }).click();
    await expect(menu(page)).toBeHidden();
    await page.reload();
    await expect(menu(page)).toBeHidden();
    await page.getByRole("button", { name: "Abrir o menu" }).click();
    await expect(menu(page)).toBeVisible();
    await page.keyboard.press("Control+b");
    await expect(menu(page)).toBeHidden();
    await page.keyboard.press("Control+b");
  });

  test("Ctrl K abre páginas, ações e assets pelo teclado", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa da busca");
    await signIn(page, api);
    await page.keyboard.press("Control+k");
    await dialog(page).getByRole("combobox").fill("work");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/workers$/);
    await page.getByRole("button", { name: /^Buscar/ }).click();
    await dialog(page).getByRole("combobox").fill("casa da busca");
    await page.getByRole("group", { name: "Biblioteca" }).getByRole("option").first().click();
    await expect(page).toHaveURL(new RegExp(id));
    await page.keyboard.press("Control+k");
    await dialog(page).getByRole("combobox").fill("xyzxyz");
    await expect(page.getByText("Nada encontrado.")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(dialog(page)).toHaveCount(0);
  });

  test("a fila pausa e volta", async ({ page, api }) => {
    await signIn(page, api);
    await page.getByRole("button", { name: "Pausar despacho" }).click();
    await expect(page.getByRole("button", { name: /Fila pausada/ })).toBeVisible();
    expect((await api.get<{ paused: boolean }>("/queue/state")).paused).toBe(true);
    await page.getByRole("button", { name: /Fila pausada/ }).click();
    await expect(page.getByRole("button", { name: "Pausar despacho" })).toBeVisible();
    expect((await api.get<{ paused: boolean }>("/queue/state")).paused).toBe(false);
  });

  test("no celular o menu abre por cima e fecha ao escolher", async ({ page, api }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await signIn(page, api);
    await expect(menu(page)).toBeHidden();
    await page.getByRole("button", { name: "Abrir o menu" }).click();
    await menu(page).getByRole("link", { name: "Fila" }).click();
    await expect(page).toHaveURL(/\/queue$/);
    await expect(menu(page)).toBeHidden();
    await page.evaluate(() => localStorage.setItem("assetforge.sidebar", "hidden")); // hidden on the desktop before
    await page.reload();
    await page.getByRole("button", { name: "Abrir o menu" }).click();
    await expect(menu(page)).toBeInViewport();
    for (const [, path] of MENU) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${path} should fit the phone`).toBe(true);
    }
  });

  test("um leitor vê tudo, mas sem os controles de operador e administrador", async ({ page, api, request }) => {
    await api.send("POST", "/auth/users", { username: "leitora", password: "leitora-senha-1", role: "viewer" }).catch(() => undefined);
    await makeWaitingJob(api, "Só para olhar");
    await signIn(page, await connect(request, "leitora", "leitora-senha-1"), "/queue");
    await expect(menu(page).getByRole("link", { name: "Diagnóstico" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Pausar despacho" })).toHaveCount(0);
    await expect(row(page, "Só para olhar").getByRole("button")).toHaveCount(0);
    await page.goto("/workers");
    await expect(page.getByText("e2e-cpu").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Novo token de registro" })).toHaveCount(0);
    await page.goto("/gateway");
    await expect(page.getByText("Conectado", { exact: true })).toBeVisible();
    await expect(page.getByText("Endereço")).toHaveCount(0);
    await page.goto("/diagnostics");
    await expect(page.getByText("Só administradores veem o diagnóstico.")).toBeVisible();
  });
});

test.describe("Gerador procedural", () => {
  test("interpreta uma descrição com a IA e preenche os campos", async ({ page, api }) => {
    await signIn(page, api, "/generator");
    await page.getByLabel("Descrição textual").fill("hospital moderno de cinco andares");
    await page.getByRole("button", { name: "Interpretar" }).click();
    await expect(page.getByText("Interpretado por")).toContainText("a IA");
    await expect(page.getByLabel("Categoria")).toHaveValue("hospital");
    await expect(page.getByLabel("Andares")).toHaveValue("5");
  });

  test("todas as opções do formulário funcionam", async ({ page, api }) => {
    await signIn(page, api, "/generator");
    await expect(page.getByLabel("Categoria").locator("option")).not.toHaveCount(1);
    for (const label of ["Categoria", "Estilo arquitetônico", "Paleta", "Telhado", "Varandas", "Garagem", "Perfil de qualidade", "Resolução das texturas", "Detalhe geométrico", "Worker"]) {
      await tryEveryOption(page, label);
    }
    const seed = page.getByRole("spinbutton", { name: "Seed" });
    const before = await seed.inputValue();
    await page.getByRole("button", { name: "Seed aleatória" }).click();
    await expect(seed).not.toHaveValue(before);
    await page.getByRole("slider", { name: /Prioridade/ }).fill("4");
    await expect(page.getByText("Prioridade (4)")).toBeVisible();
    await page.getByRole("slider", { name: /Conservação/ }).fill("0.5");
    await expect(page.getByText("Conservação: 50%")).toBeVisible();
  });

  test("salva um preset e carrega de volta", async ({ page, api }) => {
    await signIn(page, api, "/generator");
    await page.getByLabel("Nome do asset").fill("Torre do preset");
    await page.getByRole("button", { name: "Salvar configuração atual como preset" }).click();
    await dialog(page).getByLabel("Nome do preset").fill("Preset de teste");
    await dialog(page).getByRole("button", { name: "Salvar" }).click();
    await page.getByLabel("Nome do asset").fill("outro");
    await page.getByLabel("carregar preset…").selectOption({ label: "Preset de teste" });
    await expect(page.getByLabel("Nome do asset")).toHaveValue("Torre do preset");
  });

  test("gera um asset e um lote de variações", async ({ page, api }) => {
    await signIn(page, api, "/generator");
    await page.getByLabel("Nome do asset").fill("Casa pelo formulário");
    await page.getByRole("button", { name: "Gerar asset" }).click();
    await expect(page).toHaveURL(/\/queue$/);
    await expect(row(page, "Casa pelo formulário")).toContainText("Concluído", { timeout: 60_000 });
    await page.goto("/generator");
    await page.getByLabel("Nome do asset").fill("Variações");
    await page.locator(".aside input[type=number]").fill("2");
    await page.getByRole("button", { name: "Gerar 2 variações" }).click();
    await expect(page).toHaveURL(/\/queue$/);
    await expect(row(page, "Variações")).toHaveCount(2);
  });
});

test.describe("Lotes", () => {
  test("lê CSV, JSON e arquivo, e mostra os erros da lista", async ({ page, api }) => {
    await signIn(page, api, "/batch");
    const list = page.getByLabel("Conteúdo da lista");
    await list.fill("name,category,seed,count\nCasa,house,1,3");
    await expect(page.getByText("3 jobs", { exact: true })).toBeVisible();
    await page.locator("select").filter({ hasText: "JSON" }).selectOption("json");
    await expect(page.locator(".error-note").first()).toBeVisible();
    await list.fill('[{"name":"Casa 1","params":{"category":"house","seed":5}}]');
    await expect(page.getByText("1 jobs", { exact: true })).toBeVisible();
    await page.locator('input[type="file"]').setInputFiles({ name: "lista.csv", mimeType: "text/csv", buffer: Buffer.from("name,category,count\nEscola,school,2") });
    await expect(list).toHaveValue(/Escola/);
    await expect(page.getByText("2 jobs", { exact: true })).toBeVisible();
  });

  test("cria um lote, abre seus jobs e cancela", async ({ page, api }) => {
    await api.send("POST", "/queue/pause");
    try {
      await signIn(page, api, "/batch");
      await page.getByLabel("Conteúdo da lista").fill("name,category,seed,count\nCasa do lote,house,1,2");
      await page.getByLabel("Nome do lote").fill("Lote verificado");
      await page.getByRole("button", { name: /Criar lote com/ }).click();
      await expect(page.getByText("Lote criado.")).toBeVisible();
      const line = page.getByRole("row", { name: /Lote verificado/ });
      await line.getByRole("button", { name: "Cancelar" }).click();
      await expect(line.getByRole("button", { name: "Cancelar" })).toBeDisabled();
      await line.getByRole("link", { name: "Lote verificado" }).click();
      await expect(row(page, "Casa do lote")).toHaveCount(2);
      await page.getByRole("link", { name: "✕" }).click();
      await expect(page).toHaveURL(/\/queue$/);
    } finally {
      await api.send("POST", "/queue/resume");
    }
  });
});

test.describe("Fila", () => {
  test("filtra por estado e busca por nome", async ({ page, api }) => {
    await makeWaitingJob(api, "Esperando filtro");
    await signIn(page, api, "/queue");
    for (const name of ["Executando", "Concluídos", "Falhas", "Cancelados"]) {
      await page.getByRole("button", { name, exact: true }).click();
      await expect(row(page, "Esperando filtro")).toHaveCount(0);
    }
    await page.getByRole("button", { name: "Na fila", exact: true }).click();
    await expect(row(page, "Esperando filtro")).toHaveCount(1);
    await page.getByLabel("Buscar por nome…").fill("nada com este nome");
    await expect(page.getByText("Nenhum pedido neste filtro.")).toBeVisible();
  });

  test("muda a prioridade, cancela, tenta de novo e apaga um pedido", async ({ page, api }) => {
    const job = await makeWaitingJob(api, "Pedido manobrado");
    await signIn(page, api, "/queue");
    const item = row(page, "Pedido manobrado").first();
    await item.getByRole("button", { name: "Aumentar prioridade" }).click();
    await expect.poll(async () => (await api.get<{ priority: number }>(`/jobs/${job.id}`)).priority).toBe(1);
    await item.getByRole("button", { name: "Diminuir prioridade" }).click();
    await expect.poll(async () => (await api.get<{ priority: number }>(`/jobs/${job.id}`)).priority).toBe(0);
    await item.getByRole("button", { name: "Cancelar" }).click();
    await item.getByRole("button", { name: /Tentar de novo/ }).click();
    await expect(row(page, "Pedido manobrado")).toHaveCount(2);
    await page.getByRole("button", { name: "Cancelados", exact: true }).click();
    await row(page, "Pedido manobrado").getByRole("button", { name: /Apagar do histórico/ }).click();
    await expect(row(page, "Pedido manobrado")).toHaveCount(0);
  });

  test("limpa falhas e cancelados só depois de confirmar", async ({ page, api }) => {
    const job = await makeWaitingJob(api, "Para limpar");
    await api.send("POST", `/jobs/${job.id}/cancel`);
    await signIn(page, api, "/queue");
    await page.getByRole("button", { name: "Limpar falhas e cancelados" }).click();
    await dialog(page).getByRole("button", { name: "Cancelar" }).click();
    await expect(row(page, "Para limpar")).toHaveCount(1);
    await page.getByRole("button", { name: "Limpar falhas e cancelados" }).click();
    await dialog(page).getByRole("button", { name: "Apagar" }).click();
    await expect(page.getByText(/pedidos apagados/)).toBeVisible();
    await expect(row(page, "Para limpar")).toHaveCount(0);
  });

  test("mostra etapas, tentativas, registros e parâmetros de um job", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa detalhada");
    await signIn(page, api, "/queue");
    await row(page, "Casa detalhada").first().click();
    const drawer = page.getByRole("complementary", { name: "Detalhe do job" });
    await expect(drawer.getByText("concluída").first()).toBeVisible();
    await expect(drawer.getByRole("cell", { name: "e2e-cpu" })).toBeVisible();
    await expect(drawer.getByRole("log")).not.toHaveText("sem logs");
    await expect(drawer.locator("pre")).toContainText('"category": "house"');
    await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
    await row(page, "Casa detalhada").first().click();
    await drawer.getByRole("link", { name: /Abrir asset/ }).click();
    await expect(page).toHaveURL(new RegExp(id));
  });
});

test.describe("Biblioteca", () => {
  test("busca, filtra, ordena e troca entre grade e lista", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa procurada");
    await signIn(page, api, "/library");
    await page.getByLabel("Buscar assets").fill("Casa procurada");
    await expect(page.locator(".card")).toHaveCount(1);
    await tryEveryOption(page, "Ordenar");
    await page.getByLabel("Categoria").selectOption("house");
    await expect(page.locator(".card")).toHaveCount(1);
    await page.getByLabel("Revisão").selectOption("approved");
    await expect(page.getByText("Nenhum asset encontrado.")).toBeVisible();
    await page.getByLabel("Revisão").selectOption("");
    await page.getByLabel("favoritos").check();
    await expect(page.getByText("Nenhum asset encontrado.")).toBeVisible();
    await page.getByLabel("favoritos").uncheck();
    await page.getByLabel("Experimentos CITY+++").check();
    await expect(page.getByText("Nenhum asset encontrado.")).toBeVisible();
    await page.getByLabel("Experimentos CITY+++").uncheck();
    await page.getByRole("button", { name: "Alternar grade/lista" }).click();
    await page.getByRole("row", { name: /Casa procurada/ }).click();
    await expect(page).toHaveURL(new RegExp(id));
    await page.getByRole("button", { name: "Fechar detalhe" }).click();
    await expect(page).toHaveURL(/\/library$/);
  });

  test("baixa vários assets em um ZIP", async ({ page, api }) => {
    await makeAsset(api, "Casa do ZIP");
    await signIn(page, api, "/library");
    await page.getByLabel("Buscar assets").fill("Casa do ZIP");
    await expect(page.locator(".card")).toHaveCount(1);
    await page.getByRole("button", { name: "Selecionar todos" }).click();
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: /Baixar 1/ }).click();
    const file = await (await download).path();
    expect((await readFile(file)).subarray(0, 2).toString()).toBe("PK");
    await page.getByRole("button", { name: "Limpar seleção" }).click();
    await expect(page.getByRole("button", { name: /Baixar/ })).toBeDisabled();
  });

  test("abre todas as abas e as opções do visualizador 3D", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa das abas");
    await signIn(page, api, `/library/${id}`);
    await expect(page.locator(".viewer canvas")).toBeVisible();
    await expect(page.getByText(/triângulos \(orçamento/)).toBeVisible();
    for (const label of ["Wireframe", "Bounding box", "Girar"]) await page.getByLabel(label).check();
    for (const [tab, text] of [["Comparar", /./], ["Geometria e materiais", "Pivô"], ["Validação", "Validação aprovada"], ["Versões", "atual"], ["Arquivos", "model.glb"], ["Preview 3D", "Wireframe"]] as const) {
      await page.getByRole("tab", { name: tab }).click();
      await expect(page.getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
      await expect(page.locator(".lib-layout > .panel").getByText(text).first()).toBeVisible();
    }
  });

  test("aprova, rejeita, favorita e etiqueta", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa revisada");
    const asset = () => api.get<{ review_status: string; favorite: boolean; tags: string[] }>(`/assets/${id}`);
    await signIn(page, api, `/library/${id}`);
    await page.getByRole("button", { name: "Aprovar" }).click();
    await expect.poll(async () => (await asset()).review_status).toBe("approved");
    await page.getByRole("button", { name: "Rejeitar" }).click();
    await expect.poll(async () => (await asset()).review_status).toBe("rejected");
    await page.getByRole("button", { name: "Favorito" }).click();
    await expect.poll(async () => (await asset()).favorite).toBe(true);
    await page.getByPlaceholder("+ tag (Enter)").fill("verificada");
    await page.getByPlaceholder("+ tag (Enter)").press("Enter");
    await page.getByRole("button", { name: "Remover tag verificada" }).click();
    await expect.poll(async () => (await asset()).tags).not.toContain("verificada");
    await expect(page.getByText("Reviewers preferred lower roofs.")).toBeVisible();
  });

  test("os links de GLB, pacote e arquivos baixam de verdade", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa baixada");
    await signIn(page, api, `/library/${id}`);
    await page.getByRole("tab", { name: "Arquivos" }).click();
    const links = [page.getByRole("link", { name: "GLB", exact: true }), page.getByRole("link", { name: "Pacote ZIP" }), page.getByRole("link", { name: "manifest.json" })];
    for (const link of links) {
      const href = (await link.getAttribute("href"))!;
      expect(href).not.toContain(api.token); // a short-lived token, never the session
      const response = await page.request.get(href);
      expect(response.status(), href.split("?")[0]).toBe(200);
      expect((await response.body()).length).toBeGreaterThan(100);
    }
  });

  test("gera uma nova versão e volta para a primeira", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa com versões");
    await signIn(page, api, `/library/${id}`);
    await page.getByRole("button", { name: "Nova versão" }).click();
    await dialog(page).getByLabel(/Seed para a nova versão/).fill("99");
    await dialog(page).getByRole("button", { name: "Gerar" }).click();
    await expect(page.getByText("Nova versão na fila.")).toBeVisible();
    await page.getByRole("tab", { name: "Versões" }).click();
    await expect(page.getByRole("cell", { name: /^v2/ })).toBeVisible({ timeout: 60_000 });
    await page.getByRole("cell", { name: /^v1/ }).click();
    await expect(page.locator(".panel-head").getByText("v1")).toBeVisible();
  });

  test("apaga um asset só depois de confirmar", async ({ page, api, allowed }) => {
    const id = await makeAsset(api, "Casa apagada");
    await signIn(page, api, `/library/${id}`);
    await page.getByRole("button", { name: "Apagar este modelo" }).click();
    await dialog(page).getByRole("button", { name: "Cancelar" }).click();
    await expect(page).toHaveURL(new RegExp(id));
    await page.getByRole("button", { name: "Apagar este modelo" }).click();
    const refused: string[] = [];
    page.on("response", (response) => { if (response.status() >= 400) refused.push(response.url()); });
    // on a slow computer the page of the asset is still there when the deletion ends: it must not ask for it again
    const browser = await page.context().newCDPSession(page);
    await browser.send("Emulation.setCPUThrottlingRate", { rate: 20 });
    await dialog(page).getByRole("button", { name: "Apagar" }).click();
    await expect(page).toHaveURL(/\/library$/);
    await expect(page.getByRole("button", { name: "Apagar este modelo" })).toHaveCount(0);
    await browser.send("Emulation.setCPUThrottlingRate", { rate: 1 });
    await page.getByLabel("Buscar assets").fill("Casa apagada");
    await expect(page.getByText("Nenhum asset encontrado.")).toBeVisible();
    expect(refused).toEqual([]);
    allowed.push(new RegExp(`^404 GET /api/v1/assets/${id}$`)); // asked on purpose now
    await page.goBack();
    await expect(page.getByText("Asset não encontrado.")).toBeVisible();
  });
});

test.describe("Hank Assets", () => {
  async function importFolder(page: Page, name: string): Promise<void> {
    await page.getByPlaceholder("Nome da remessa").fill(name);
    await page.getByRole("button", { name: /caixas/ }).click();
    await expect(page.getByRole("navigation", { name: "Pasta" })).toContainText("caixas");
    await page.getByRole("button", { name: "Importar esta pasta" }).click();
    await expect(page.getByRole("heading", { name: new RegExp(name) })).toContainText("Pronta");
  }
  const items = (page: Page) => page.locator(".hank-row");

  test("importa uma pasta e a IA descreve cada imagem", async ({ page, api }) => {
    await signIn(page, api, "/hank");
    await page.getByRole("button", { name: /caixas/ }).click();
    await page.getByRole("button", { name: "..", exact: true }).click();
    await importFolder(page, "Pasta do NAS");
    await expect(items(page)).toHaveCount(2);
    await expect(items(page).first()).toContainText("caixa vermelha");
    await expect(items(page).first()).toContainText("Lido por fake-assetforge-vision");
    const image = items(page).first().getByRole("img");
    await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
    expect(await image.getAttribute("src")).not.toContain(api.token);
  });

  test("diz como conectar o NAS e quando ele não está montado", async ({ page, api }) => {
    let sources: unknown[] = [];
    await page.route("**/api/v1/shipments/sources", (route) => route.fulfill({ json: sources }));
    await signIn(page, api, "/hank");
    await expect(page.getByText(/Nenhuma pasta do NAS está conectada/)).toBeVisible();
    sources = [{ name: "nas", available: false }];
    await page.reload();
    await expect(page.getByText(/o NAS não está montado no servidor/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Importar esta pasta" })).toBeDisabled();
    sources = [{ name: "nas", available: true }]; // mounted again: the open page notices by itself
    await expect(page.getByRole("button", { name: /caixas/ })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("button", { name: "Importar esta pasta" })).toBeEnabled();
  });

  test("corrige, exclui, inclui e escolhe o motor de um item", async ({ page, api }) => {
    await signIn(page, api, "/hank");
    await importFolder(page, "Itens editados");
    const item = items(page).first();
    await item.getByRole("button", { name: "Corrigir" }).click();
    await item.getByLabel("O que é").fill("cofre antigo");
    await item.getByRole("button", { name: "Salvar" }).click();
    await expect(page.getByText("cofre antigo")).toBeVisible();
    await item.getByLabel("IA do 3D").selectOption("pixal3d-sv");
    await expect(item.getByLabel("IA do 3D")).toHaveValue("pixal3d-sv");
    await item.getByRole("button", { name: "Excluir" }).click();
    await expect(items(page)).toHaveCount(1);
    await page.getByRole("button", { name: /^Excluídos/ }).click();
    await items(page).first().getByRole("button", { name: "Incluir" }).click();
    await page.getByRole("button", { name: /^Prontos/ }).click();
    await expect(items(page)).toHaveCount(2);
  });

  test("busca, pagina e troca entre lista e grade", async ({ page, api }) => {
    await signIn(page, api, "/hank");
    await importFolder(page, "Lista e grade");
    await page.getByPlaceholder("Buscar por nome ou assunto").fill("azul");
    await expect(items(page)).toHaveCount(1);
    await page.getByPlaceholder("Buscar por nome ou assunto").fill("");
    await tryEveryOption(page, "Itens por página");
    await page.getByRole("button", { name: "Grade", exact: true }).click();
    await expect(page.locator("article")).toHaveCount(2);
    await page.getByRole("button", { name: "Lista", exact: true }).click();
    await expect(items(page)).toHaveCount(2);
    for (const tab of ["Na fila", "Duplicados", "Recusados", "Todos"]) await page.locator(".hank-tabs").getByRole("button", { name: new RegExp(`^${tab}`) }).click();
  });

  test("lê, exclui, inclui e apaga vários itens de uma vez", async ({ page, api }) => {
    await signIn(page, api, "/hank");
    await importFolder(page, "Ações em massa");
    const all = page.getByLabel("Selecionar a página").first();
    await all.check();
    await expect(page.getByText("2 selecionados")).toBeVisible();
    await page.getByRole("button", { name: "Limpar seleção" }).click();
    await all.check();
    await page.getByRole("button", { name: "Ler com a IA" }).click();
    await expect(page.getByText("2 alterados")).toBeVisible();
    await expect(page.getByRole("heading", { name: /Ações em massa/ })).toContainText("Pronta");
    await all.check();
    await page.locator(".hank-bulkbar").getByRole("button", { name: "Excluir" }).click();
    await expect(page.getByText("Nada nesta aba.")).toBeVisible();
    await page.getByRole("button", { name: /^Excluídos/ }).click();
    await expect(items(page)).toHaveCount(2);
    await all.check();
    await page.locator(".hank-bulkbar").getByRole("button", { name: "Incluir" }).click();
    await page.getByRole("button", { name: /^Prontos/ }).click();
    await expect(items(page)).toHaveCount(2);
    await all.check();
    await page.locator(".hank-bulkbar").getByRole("button", { name: "Apagar" }).click();
    await dialog(page).getByRole("button", { name: "Apagar" }).click();
    await expect(page.getByText("Nada nesta aba.")).toBeVisible();
  });

  test("lê de novo com outro modelo, gera, cancela e apaga a remessa", async ({ page, api }) => {
    await signIn(page, api, "/hank");
    await importFolder(page, "Remessa completa");
    const detail = page.locator(".hank-detail");
    await detail.getByLabel("Ler de novo com").selectOption("smart");
    await detail.getByRole("button", { name: "Ler de novo" }).click();
    await expect(items(page).first()).toContainText("Lido por fake-smart");
    await detail.getByLabel("IA do 3D para todos").selectOption("trellis2-gguf");
    await expect(detail.getByLabel("IA do 3D para todos")).toHaveValue("trellis2-gguf");
    await detail.getByLabel("Polígonos para todos").selectOption("30000");
    await expect(detail.getByLabel("Polígonos para todos")).toHaveValue("30000");
    await detail.getByRole("button", { name: "Gerar modelos 3D" }).click();
    await expect(detail.getByRole("link", { name: "Ver a fila" })).toBeVisible();
    await detail.getByRole("button", { name: "Cancelar" }).click();
    await expect(detail.getByRole("heading").first()).toContainText("Cancelada");
    await detail.getByRole("button", { name: "Apagar", exact: true }).click();
    await dialog(page).getByRole("button", { name: "Apagar" }).click();
    await expect(detail).toHaveCount(0);
    await expect(page.locator(".hank-ship", { hasText: "Remessa completa" })).toHaveCount(0);
  });
});

test.describe("Estúdios", () => {
  test("todos os ajustes da reconstrução funcionam", async ({ page, api }) => {
    await signIn(page, api, "/engines");
    await page.getByText("Ajustes avançados", { exact: true }).click();
    for (const label of ["Tipo", "Motor", "Resolução", "Textura (px)", "Textura do modelo final (px)", "Polígonos do modelo final"]) await tryEveryOption(page, label);
    await page.getByRole("button", { name: "Múltiplas vistas" }).click();
    await expect(page.getByLabel("Azimute 3/4 (°)")).toBeVisible();
    await page.getByRole("button", { name: "Descrição" }).click();
    await page.getByLabel("Descreva o que quer criar").fill("Um banco de madeira");
    await page.getByRole("button", { name: "Gerar modelo" }).click();
    await expect(page.locator(".st-gen canvas")).toBeVisible();
    await page.locator(".st-gen").getByRole("button", { name: "Cancelar" }).click();
    await expect(page.getByText("Geração cancelada")).toBeVisible();
    await page.locator(".st-empty").getByRole("button", { name: "Fechar" }).click();
    await expect(page.getByText("Pronto para um novo modelo 3D?")).toBeVisible();
  });

  test("casas do kit: escolhe a casa, a etapa e gera", async ({ page, api }) => {
    await signIn(page, api, "/legacy");
    const houses = page.getByRole("radiogroup", { name: "Casa", exact: true }).getByRole("radio");
    await expect(houses).toHaveCount(12);
    for (const house of await houses.all()) await house.click();
    for (const stage of await page.getByRole("radiogroup", { name: "Estado da obra" }).getByRole("radio").all()) await stage.click();
    await page.getByLabel("Gerar os 6 estados de uma vez").check();
    await expect(page.getByRole("button", { name: "Gerar os 6 estados" })).toBeVisible();
    await page.getByLabel("Gerar os 6 estados de uma vez").uncheck();
    for (const format of ["FBX", "BLEND"]) await page.getByLabel(format).uncheck();
    await page.getByRole("button", { name: "Gerar casa" }).click();
    await expect(page.locator(".st-props, .st-gen").first()).toBeVisible();
  });

  test("imagem para casa: a IA descreve, a pessoa corrige e gera", async ({ page, api }) => {
    await signIn(page, api, "/legacy");
    await page.getByRole("tab", { name: "Imagem → casa (IA)" }).click();
    await page.locator('input[type="file"]').setInputFiles(picture("casa.png"));
    await page.getByRole("button", { name: "Analisar com IA" }).click();
    await expect(page.getByText(/Lido pela IA em/)).toBeVisible();
    await expect(page.getByRole("combobox", { name: "Telhado", exact: true })).toHaveValue("hip");
    await expect(page.getByText("Sobrado de tijolo", { exact: true })).toBeVisible();
    for (const label of ["Telhado", "Cor do telhado", "Parede", "Cor da parede", "Cor dos frisos", "Cor da porta", "Porta", "Varanda", "Volumes", "Andares"]) await tryEveryOption(page, label);
    for (const label of ["Tijolo embaixo", "Garagem", "Chaminé", "Janela em bay"]) await page.getByLabel(label).check();
    await page.getByLabel("Gerar os 6 estados de obra").uncheck();
    await tryEveryOption(page, "Estado da obra");
    await page.getByRole("button", { name: "Gerar a casa", exact: true }).click();
    await expect(page.locator(".st-props, .st-gen").first()).toBeVisible();
  });

  test("imagem para casa: dá para preencher à mão e trocar a imagem", async ({ page, api }) => {
    await signIn(page, api, "/legacy");
    await page.getByRole("tab", { name: "Imagem → casa (IA)" }).click();
    await page.locator('input[type="file"]').setInputFiles(picture("casa.png"));
    await page.getByRole("button", { name: "Remover imagem" }).click();
    await expect(page.getByRole("button", { name: "Analisar com IA" })).toBeDisabled();
    await page.getByRole("button", { name: "Preencher à mão" }).click();
    await expect(page.getByLabel("Andares")).toHaveValue("2");
  });

  test("agente de construções: monta o pedido e enfileira", async ({ page, api }) => {
    await signIn(page, api, "/legacy");
    await page.getByRole("tab", { name: "IA na nuvem" }).click();
    await page.locator('input[type="file"]').setInputFiles([picture("frente.png"), picture("lado.png", "blue")]);
    await expect(page.locator(".drop-item")).toHaveCount(2);
    await page.getByRole("button", { name: "Remover imagem" }).first().click();
    await expect(page.locator(".drop-item")).toHaveCount(1);
    for (const label of [/^Tipo/, /^Rodadas/, /^Acabamento/, /^Estado de obra/]) await tryEveryOption(page, label);
    await page.getByRole("button", { name: "Gerar com o agente" }).click();
    await expect(page.locator(".st-gen")).toBeVisible();
    await page.locator(".st-gen").getByRole("button", { name: "Cancelar" }).click();
    await expect(page.getByText("Geração cancelada")).toBeVisible();
  });

  test("TripoSR: níveis, ajustes e pedido", async ({ page, api }) => {
    await signIn(page, api, "/legacy");
    await page.getByRole("tab", { name: "TripoSR" }).click();
    for (const level of await page.getByRole("radiogroup", { name: "Nível de polígonos" }).getByRole("radio").all()) await level.click();
    await page.getByRole("button", { name: "Configurações gerais" }).click();
    await page.getByLabel("Triângulos (LOD0)").fill("3000");
    await page.locator('input[type="file"]').setInputFiles(picture("objeto.png"));
    await page.getByRole("button", { name: /Gerar modelo/ }).click();
    await expect(page.locator(".st-gen")).toBeVisible();
    await page.locator(".st-gen").getByRole("button", { name: "Cancelar" }).click();
    await expect(page.getByText("Geração cancelada")).toBeVisible();
  });

  test("ferramentas do palco com um asset pronto", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa no palco");
    await signIn(page, api, "/legacy");
    await page.getByRole("button", { name: /Casa no palco/ }).first().click();
    await expect(page.locator(".st-stage .viewer canvas")).toBeVisible();
    for (const tool of ["Wireframe", "Caixa delimitadora", "Girar automaticamente"]) {
      const button = page.getByRole("button", { name: tool });
      const before = await button.getAttribute("aria-pressed");
      await button.click();
      await expect(button).toHaveAttribute("aria-pressed", before === "true" ? "false" : "true");
    }
    await page.getByRole("tab", { name: "Propriedades" }).click();
    await expect(page.getByText("aprovada")).toBeVisible();
    await page.getByRole("link", { name: "Abrir na biblioteca" }).click();
    await expect(page).toHaveURL(new RegExp(id));
  });
});

test.describe("Workers", () => {
  test("cria um token, abre os detalhes, muda limites e estado", async ({ page, api }) => {
    await signIn(page, api, "/workers");
    await page.getByRole("button", { name: "Novo token de registro" }).click();
    await expect(page.locator(".note .logbox")).toHaveText(/^enr_/);
    const worker = page.getByRole("row", { name: /e2e-cpu/ });
    await worker.click();
    await expect(page.getByText("Telemetria ao vivo")).toBeVisible();
    const cores = page.getByLabel("Núcleos (reserva)");
    await cores.fill("3");
    await page.getByRole("button", { name: "Aplicar limites" }).click();
    await expect.poll(async () => (await api.get<{ limits: { cpu_cores: number } }[]>("/workers"))[0].limits.cpu_cores).toBe(3);
    try {
      await worker.getByRole("button", { name: "Desabilitar" }).click();
      await expect(worker).toContainText("Desabilitado");
      await worker.getByRole("button", { name: /Modo manutenção/ }).click();
      await expect(worker).toContainText("Manutenção");
      await worker.getByRole("button", { name: "Habilitar" }).click();
      await expect(worker).toContainText("Habilitado");
    } finally {
      const [{ id }] = await api.get<{ id: string }[]>("/workers");
      await api.send("PATCH", `/workers/${id}`, { state: "enabled" });
    }
  });
});

test.describe("HTS AI Gateway", () => {
  test("mostra a conexão, testa e registra o pedido", async ({ page, api }) => {
    await signIn(page, api, "/gateway");
    await expect(page.getByText("Conectado", { exact: true })).toBeVisible();
    await expect(page.getByText("http://127.0.0.1:8131")).toBeVisible();
    await expect(page.getByRole("row", { name: /assetforge-vision/ })).toContainText("padrão para imagens");
    await page.getByRole("button", { name: "Testar conexão" }).click();
    await expect(page.getByText(/fake-assetforge respondeu em/)).toBeVisible();
    await expect(page.getByRole("row", { name: /teste de conexão/ }).first()).toContainText("respondeu");
    await expect(page.locator("body")).not.toContainText("sk-e2e");
  });

  test("guarda os padrões do agente", async ({ page, api }) => {
    await signIn(page, api, "/gateway");
    await page.getByLabel("Rodadas de correção (padrão)").selectOption("1");
    await expect(page.getByText("Salvo.")).toBeVisible();
    await page.getByLabel("Nota alvo (padrão, 0–10)").fill("99");
    await page.getByLabel("Nota alvo (padrão, 0–10)").blur();
    await expect(page.getByLabel("Nota alvo (padrão, 0–10)")).toHaveValue("10");
    await expect.poll(() => api.get("/ai/settings")).toEqual({ agent_iterations: 1, target_score: 10 });
    await api.send("PUT", "/ai/settings", { agent_iterations: 3, target_score: 8 });
  });
});

test.describe("Diagnóstico", () => {
  test("verifica todas as funções do servidor, inclusive a IA", async ({ page, api }) => {
    await signIn(page, api, "/diagnostics");
    await expect(page.locator("[data-check]")).not.toHaveCount(0);
    await page.getByLabel(/Incluir respostas da IA/).check();
    await page.getByRole("button", { name: "Verificar funções" }).click();
    await expect(page.locator('[data-check="gateway.vision"]')).toHaveAttribute("data-status", "pass");
    const results = await page.locator("[data-check]").evaluateAll((rows) => rows.map((r) => [r.getAttribute("data-check"), r.getAttribute("data-status")]));
    console.log(results.map(([id, status]) => `      ${status} ${id}`).join("\n"));
    // jobs that other tests leave waiting for a GPU worker are reported, rightly, as a warning
    expect(results.filter(([id, status]) => status !== "pass" && !(id === "queue.placement" && status === "warn"))).toEqual([]);
  });

  test("baixa o relatório com as verificações", async ({ page, api }) => {
    await signIn(page, api, "/diagnostics");
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Baixar relatório" }).click();
    const text = await readFile(await (await download).path(), "utf8");
    expect(text).toContain("[PASS] database.read");
    expect(text).not.toContain("sk-e2e");
  });

  test("lê os registros do servidor, filtra e liga o modo detalhado", async ({ page, api }) => {
    await signIn(page, api, "/diagnostics");
    await page.getByRole("tab", { name: "Registros do servidor" }).click();
    const log = page.getByRole("log");
    await page.getByLabel("Buscar nos registros").fill("api started");
    await expect(log).toContainText("gateway=true");
    await page.getByLabel("Buscar nos registros").fill("");
    await tryEveryOption(page, "Nível");
    await page.getByRole("button", { name: "Registro detalhado por 30 min" }).click();
    await expect(page.getByLabel("Nível")).toHaveValue("DEBUG");
    await expect(log).toContainText("/api/v1/diagnostics/logs");
    await page.getByLabel("Buscar nos registros").fill("nada disso existe");
    await expect(log).toContainText("Nenhum registro com este filtro.");
    await page.getByLabel("Atualizar sozinho").uncheck();
    await page.getByRole("button", { name: /Detalhado até/ }).click();
    await expect(page.getByRole("button", { name: "Registro detalhado por 30 min" })).toBeVisible();
  });

  test("um erro do servidor mostra um código que acha a causa", async ({ page, api, allowed }) => {
    allowed.push(/500/);
    await page.route("**/api/v1/ai/test", (route) => route.fulfill({ status: 500, headers: { "X-Request-ID": "codigo-de-teste" }, json: { detail: "erro interno do servidor" } }));
    await signIn(page, api, "/gateway");
    await page.getByRole("button", { name: "Testar conexão" }).click();
    await expect(page.getByRole("alert")).toContainText("codigo-de-teste");
    await menu(page).getByRole("link", { name: "Diagnóstico" }).click();
    await page.getByRole("tab", { name: "Este navegador" }).click();
    await page.getByLabel("Só erros").check();
    await expect(page.getByRole("log")).toContainText("codigo-de-teste");
    await page.getByLabel(/console do navegador/).check();
    await page.getByLabel(/console do navegador/).uncheck();
    await page.getByRole("button", { name: "Limpar", exact: true }).click();
    await expect(page.getByRole("log")).toContainText("Nenhum registro com este filtro.");
  });

  test("um servidor fora do ar é explicado, sem quebrar a página", async ({ page, api, allowed }) => {
    allowed.push(/ERR_FAILED|Failed to load/);
    await signIn(page, api, "/gateway");
    await page.route("**/api/v1/ai/test", (route) => route.abort());
    await page.getByRole("button", { name: "Testar conexão" }).click();
    await expect(page.getByRole("alert")).toContainText("O servidor não respondeu");
    await expect(menu(page)).toBeVisible();
  });
});

test.describe("Acessibilidade", () => {
  test("todo controle visível tem um nome", async ({ page, api }) => {
    const id = await makeAsset(api, "Casa nomeada");
    await signIn(page, api);
    const found: string[] = [];
    for (const path of [...MENU.map(([, path]) => path), "/legacy", `/library/${id}`]) {
      await page.goto(path);
      await page.waitForLoadState("load");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.waitForTimeout(400);
      const nameless = await page.locator("button, a[href], input:not([type=hidden]), select, textarea").evaluateAll((controls) =>
        controls.filter((c) => (c as HTMLElement).offsetParent !== null).filter((c) => {
          const labels = (c as HTMLInputElement).labels;
          return !(c.getAttribute("aria-label") || c.getAttribute("title") || c.textContent?.trim() || c.getAttribute("placeholder") || (labels && [...labels].some((l) => l.textContent?.trim())));
        }).map((c) => c.outerHTML.slice(0, 120)));
      found.push(...nameless.map((html) => `${path}: ${html}`));
    }
    expect(found).toEqual([]);
  });
});
