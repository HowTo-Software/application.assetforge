# 7. Máquinas e implantação

O AssetForge é um conjunto de contêineres Docker. A implantação de referência tem três papéis; uma máquina física pode reunir vários.

| Papel | Executa | Hardware |
|---|---|---|
| **Nó central** | API + painel + scheduler, serviço de visão em CPU (reserva) | Qualquer máquina Linux com Docker. Sem GPU. |
| **Worker de motor NVIDIA** | Motores de reconstrução (TRELLIS.2 / Pixal3D) e o serviço de visão em GPU | GPU NVIDIA com 24 GB ou mais (referência: uma máquina RTX 4090 e uma DGX Spark). |
| **Outros workers** (opcional) | Workers CPU / Intel para etapas procedurais, de preparação e Blender | Qualquer máquina Linux com núcleos sobrando. |

> Endereços concretos, credenciais e as regras por máquina da instalação de referência são dados operacionais e **não** ficam neste
> repositório público de propósito.

## Arquivos Compose (`deployment/`)

| Arquivo | Sobe |
|---|---|
| `docker-compose.yml` (+ `single-node.env.example`) | Instalação em um nó: API, painel, scheduler, workers. O banco é um SQL Server existente. |
| `release/compose.yml` | A versão de produção instalada pelo GitHub Actions (abaixo). |
| `docker-compose.central.yml` | Somente o nó central. |
| `docker-compose.engines.yml` | O worker de motor NVIDIA (serviço `nvidia`) e o worker Pixal3D Python (perfil `pixal3d-python`). |
| `docker-compose.text-reference.yml` | O worker texto→referência do Z-Image. |
| `docker-compose.worker-cpu.yml`, `docker-compose.worker-intel.yml` | Workers CPU e Intel. |

## Banco de dados
SQL Server 2022 ou mais novo, com banco e login próprios (`scripts/db/create_assetforge_db.sql`). A API recusa um banco sem collation
que diferencie maiúsculas e sem READ_COMMITTED_SNAPSHOT. PostgreSQL não é mais suportado. SQLite é só para desenvolvimento e testes.

## Versões pelo GitHub
Cada push em `master` roda `.github/workflows/deploy.yml`: testes (SQLite e SQL Server) → imagens criadas no runner próprio
`build-node` e publicadas no GHCR → aprovação no ambiente `production` → a máquina se atualiza. A chave de deploy só pode pedir
`deploy` ou `rollback`. A máquina salva o banco antes, espera as verificações de saúde e volta à versão anterior se falharem.
*Run workflow* com **rollback** volta uma versão; o banco mantém o esquema mais novo.

Preparação única, a partir de um checkout revisado no PC do administrador (pede as senhas do sudo e não implanta nada):
```powershell
pwsh deployment/release/setup.ps1 -App <host> -Database <host> -Builder <host> -Proxy <host> -SqlCert <certificado fixado, no host App>
```
Configurações e segredos são gerados em `/etc/assetforge/deploy.env` na máquina, inclusive a primeira senha do admin. Quando
`assetforge-deploy` ou `release/compose.yml` mudam, o deploy para até o `setup.ps1` rodar de novo. Conectar uma pasta do NAS
([Hank Assets](05-hank-assets.md#importar-de-uma-pasta-do-nas)) também instala esses dois arquivos.

## Adicionar uma máquina com GPU
1. Instale o driver NVIDIA, o Docker e o NVIDIA container toolkit. Confirme com `docker run --gpus all … nvidia-smi`.
2. Clone o repositório e construa a imagem do motor (`Dockerfile.pixal3d-cuda`) e depois a do worker (`Dockerfile.engine-worker`).
3. Coloque os pesos em um diretório e monte-o somente leitura em `/models`. Confira o SHA-256 de cada arquivo.
4. No painel, cadastre um worker para obter o token e grave-o, com a URL da API, no arquivo de ambiente do worker (`.env.engine-worker`).
5. Inicie o worker. O comando de referência é:
   ```bash
   docker run -d --name assetforge-4090-worker --restart unless-stopped --init \
     --gpus all --ipc host --ulimit stack=-1 --cap-drop ALL --security-opt no-new-privileges:true \
     --env-file .env.engine-worker -v assetforge-4090-state:/state -v ~/assetforge-models:/models:ro \
     assetforge-engine-worker:local
   ```
6. Confirme em **Workers** que o worker está online com a máquina e a VRAM corretas e rode um job de uma imagem.

## Escolha de máquina e limites
Clientes da API podem restringir um job a `machines` (o painel não: a melhor máquina livre o pega); o scheduler só oferece o job a um worker cuja máquina (pela telemetria ou pelo nome) seja permitida.
Todo worker declara núcleos, RAM e VRAM reservados, janelas de horário e uma lista de processos a "ceder"; o scheduler só admite um job
quando há folga. Trate máquinas compartilhadas de acordo: use reservas e janelas conservadoras em hosts que rodam outros serviços.

## Implantação de baixo impacto ("overlay fino")
Em um nó central com orçamento de CPU rígido, não reconstrua as imagens grandes nele. Gere o `dist` do painel em uma estação de trabalho
e crie uma **imagem fina**: `FROM` a imagem existente, `COPY` do código novo. Suba com um arquivo de override do compose; o rollback é
recompor sem o override. Mantenha a tag anterior até validar a nova.
No Windows, `scripts\ops\deploy-api.ps1` envia o master commitado e o executa. `scripts/ops/deploy_api.sh plan|apply <pasta-do-código>` faz isso para a API: `deployment/Dockerfile.central-update` parte da imagem
em uso (só o build do painel e os pacotes pip que faltarem gastam CPU), `api-image.override.yml` a seleciona, só a API é recriada e
ela precisa ficar saudável e com todas as colunas do banco que o código novo espera; senão a imagem anterior volta.

## Atualização
`git pull`, depois reconstrua ou aplique o overlay nas imagens afetadas, reinicie só esses serviços e confira o painel.
`scripts/update.sh` faz um backup antes e reconstrói o projeto de um nó. Leia o changelog antes: o esquema do banco é criado com
`create_all` (ainda sem ferramenta de migração), então mudanças de esquema podem exigir passos manuais.
