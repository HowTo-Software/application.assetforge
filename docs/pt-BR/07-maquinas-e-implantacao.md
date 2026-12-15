# 7. Máquinas e implantação

O AssetForge é um conjunto de contêineres Docker. A implantação de referência tem três papéis; uma máquina física pode reunir vários.

| Papel | Executa | Hardware |
|---|---|---|
| **Nó central** | API + painel + scheduler, PostgreSQL, serviço de visão em CPU (reserva) | Qualquer máquina Linux com Docker. Sem GPU. |
| **Worker de motor NVIDIA** | Motores de reconstrução (TRELLIS.2 / Pixal3D) e o serviço de visão em GPU | GPU NVIDIA com 24 GB ou mais (referência: uma máquina RTX 4090 e uma DGX Spark). |
| **Outros workers** (opcional) | Workers CPU / Intel para etapas procedurais, de preparação e Blender | Qualquer máquina Linux com núcleos sobrando. |

> Endereços concretos, credenciais e as regras por máquina da instalação de referência são dados operacionais e **não** ficam neste
> repositório público de propósito.

## Arquivos Compose (`deployment/`)

| Arquivo | Sobe |
|---|---|
| `docker-compose.yml` (+ `standalone.env.example` / `external-db.env.example`) | Instalação em um nó: API, painel, scheduler, workers, PostgreSQL local opcional. |
| `docker-compose.central.yml` | Somente o nó central. |
| `docker-compose.engines.yml` | O worker de motor NVIDIA (serviço `nvidia`) e o worker Pixal3D Python (perfil `pixal3d-python`). |
| `docker-compose.text-reference.yml` | O worker texto→referência do Z-Image. |
| `docker-compose.worker-cpu.yml`, `docker-compose.worker-intel.yml` | Workers CPU e Intel. |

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
6. Confirme em **Infraestrutura → Workers** que o worker está online com a máquina e a VRAM corretas e rode um job de uma imagem.

## Escolha de máquina e limites
Os jobs podem restringir `machines`; o scheduler só oferece o job a um worker cuja máquina (pela telemetria ou pelo nome) seja permitida.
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
