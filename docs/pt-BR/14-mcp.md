# 14 · MCP: pedir modelos 3D de dentro do Claude, do Codex e de outras IAs

> 🌐 [English](../en/14-mcp.md) · Português (pt-BR)

O servidor MCP (`integrations/mcp`) deixa um agente de IA (Claude Code, Codex, Cursor, qualquer cliente MCP) **pedir modelos 3D ao seu AssetForge** e **receber o arquivo pronto** para usar no projeto. A geração roda nas suas GPUs, então não gasta créditos de API de modelo 3D; o agente gasta só alguns tokens para pedir e receber o caminho do arquivo.

## Como ele poupa créditos e tokens
1. **Reaproveita antes de gerar.** `find_assets` procura na Biblioteca. Pedir de novo o mesmo `name` devolve o modelo pronto (ou o job já na fila) em vez de gerar outro.
2. **Respostas pequenas.** Cada ferramenta devolve só o essencial (id, estado, triângulos, caminho). O arquivo `.glb` **nunca passa pelo contexto do modelo**: vai para o disco ou para um link.
3. **Uma chamada espera.** `generate_3d(wait_seconds=...)` e `job_status(wait_seconds=...)` esperam dentro da chamada (até 900 s) e mandam progresso; o agente não precisa repetir consultas.
4. **Lote.** `generate_3d_batch` enfileira até 20 itens em uma chamada.
5. **Melhor motor automático.** O servidor escolhe o motor e a máquina (4090 ou Spark) pela mesma recomendação do painel; o agente só diz o quê e quantos triângulos.

## Ferramentas
| Ferramenta | Para quê |
|---|---|
| `find_assets(query)` | Procura na Biblioteca por nome/id/categoria. Use antes de gerar. |
| `generate_3d(name, prompt \| image, triangles=10000, category, wait_seconds, machines, texture_size=2048, normal_map=true, keep_master=false)` | Gera **um** modelo texturizado a partir de texto ou de uma imagem. `triangles`: 3000 low poly, 10000 mid poly, até 2000000 (100000+ = alta qualidade); `texture_size` 512–8192; `keep_master` guarda também a malha densa; `0` = malha bruta do motor. |
| `generate_3d_batch(items, triangles, wait_seconds)` | Vários modelos em uma chamada. |
| `job_status(job_ids, wait_seconds)` | Estado/progresso; com `wait_seconds` espera terminar. Traz `waiting_because` quando está na fila (outro job, máquina desativada, sem memória...). |
| `get_model(asset_id)` | Entrega um modelo já existente (arquivo ou link). |
| `queue()` | Jobs em execução e na fila, com o motivo da espera. |
| `cancel_job(job_id)` | Cancela (e cancela a imagem de referência do pedido por texto, se ninguém mais a usa). |
| `assetforge_status()` | A API está no ar? fila pausada? quais GPUs estão online. |

## Como o modelo chega ao agente
* **Modo local (stdio):** o servidor roda na sua máquina, iniciado pelo agente, e **salva o `.glb` na pasta do projeto** (`./assetforge-models/<nome>.glb`, ou `ASSETFORGE_MCP_DOWNLOAD_DIR`). A resposta traz `path`. Se o mesmo arquivo já existe, não baixa de novo (`cached`).
* **Modo remoto (HTTP):** um servidor compartilhado, protegido por token. A resposta traz `download_url`, um link assinado que expira (10 min) para o agente baixar com `curl`. Imagens de referência entram por URL ou base64.

## Produção (a 206)
O container `assetforge-mcp` (porta `8765`, 0,25 CPU, 256 MB) roda ao lado da API usando `deployment/Dockerfile.mcp` e `deployment/docker-compose.mcp.yml`:
* um usuário **operador** próprio (`mcp-agent`): pode gerar e cancelar, não apaga ativos nem administra;
* `ASSETFORGE_MCP_TOKEN` (mínimo 24 caracteres): exigido em todo pedido (`Authorization: Bearer ...`);
* `ASSETFORGE_MCP_PUBLIC_URL`: como o agente alcança a API nos links de download (ex.: `http://IP_DA_API:8000`).
Segredos ficam em arquivo `600` fora do Git. O endereço do MCP é `http://<ip-da-206>:8765/mcp` (`/health` fica aberto para o healthcheck).

## Conectar o agente
**Claude Code (remoto, 206):**
```
claude mcp add --transport http --scope user assetforge http://<ip-da-206>:8765/mcp --header "Authorization: Bearer <TOKEN>"
```
**Claude Code (local, salva o modelo na pasta do projeto):**
```
claude mcp add --scope user assetforge -e ASSETFORGE_URL=http://<ip-da-206>:8000 -e ASSETFORGE_USERNAME=mcp-agent -e ASSETFORGE_PASSWORD=<SENHA> -- python -m assetforge_mcp
```
(instale antes: `pip install mcp httpx` e deixe `integrations/mcp` no `PYTHONPATH`, ou `pip install ./integrations/mcp`.)

**Codex** (`~/.codex/config.toml`):
```toml
[mcp_servers.assetforge]
url = "http://<ip-da-206>:8765/mcp"
bearer_token_env_var = "ASSETFORGE_MCP_TOKEN"
```
Depois peça: *"gere um baú de madeira low poly (3000 triângulos) e use no projeto"*. O agente chama `find_assets`, `generate_3d` e recebe o caminho do `.glb`.

## Limites e cuidados
* O token dá acesso a gerar modelos na sua infraestrutura: trate como senha, não coloque em repositório (o repositório é público).
* Se os workers de GPU estiverem **desativados** no painel (Infraestrutura), o pedido entra na fila e fica esperando: `waiting_because` mostra "desativado".
* Imagens de referência: até 10 MB. Prompt de texto: até 1600 caracteres, um objeto por pedido.
* Testes: `tests/integration/test_mcp_server.py` (cliente MCP real contra a API).
