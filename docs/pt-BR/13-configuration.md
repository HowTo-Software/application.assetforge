# Referência de configuração

Toda configuração é uma variável de ambiente com o prefixo `ASSETFORGE_` (ou uma linha no `.env`). Gerada de `apps/api/assetforge_api/config.py` por `scripts/docs/generate_reference.py`; não edite à mão.

| Variável | Tipo | Padrão | Significado |
|---|---|---|---|
| `ASSETFORGE_ENV` | `str` | `"development"` | `development`, `production` ou `test`. Em `production` o servidor se recusa a iniciar sem `SECRET_KEY` e, na primeira inicialização, sem `ADMIN_PASSWORD`. |
| `ASSETFORGE_LOG_LEVEL` | `str` | `Field(default="INFO", pattern="^(DEBUG\|INFO\|WARNING\|ERROR)$")` | `DEBUG`, `INFO`, `WARNING` ou `ERROR`. `DEBUG` também registra cada requisição; um administrador pode ligá-lo por um tempo na página Diagnóstico. |
| `ASSETFORGE_LOG_JSON` | `bool` | `False` | Registra um objeto JSON por linha em vez de texto. |
| `ASSETFORGE_DATABASE_URL` | `str` | `"sqlite:///./data/assetforge.sqlite3"` | URL do SQLAlchemy. SQLite em desenvolvimento e testes; SQL Server (`mssql+pyodbc://`) em uso real. |
| `ASSETFORGE_STORAGE_ROOT` | `Path` | `Path("./data/storage")` | Pasta (ou volume) onde ficam assets, referências e envios. |
| `ASSETFORGE_DB_POOL_SIZE` | `int` | `Field(default=20, ge=1, le=200)` | SQL Server connections kept ready; ~10 polling workers + dashboards + uploads need more than the old 5 |
| `ASSETFORGE_DB_MAX_OVERFLOW` | `int` | `Field(default=20, ge=0, le=200)` | extra connections allowed during a burst |
| `ASSETFORGE_DB_POOL_TIMEOUT` | `int` | `Field(default=30, ge=1, le=300)` | seconds a request waits for a free connection before failing |
| `ASSETFORGE_SECRET_KEY` | `str` | (vazio) | Assina os tokens de login (JWT). Mantenha privada; trocá-la desloga todo mundo. 🔒 *segredo* |
| `ASSETFORGE_ADMIN_USERNAME` | `str` | `"admin"` | Nome do primeiro administrador, criado na inicialização. |
| `ASSETFORGE_ADMIN_PASSWORD` | `str` | (vazio) | Senha do primeiro administrador (só vale se o usuário ainda não existir). 🔒 *segredo* |
| `ASSETFORGE_ACCESS_TOKEN_MINUTES` | `int` | `12 * 60` | Validade do token de login, em minutos. |
| `ASSETFORGE_DOWNLOAD_TOKEN_SECONDS` | `int` | `600` | Validade do token de vida curta usado por `<img>`, downloads e visualizador 3D. |
| `ASSETFORGE_CORS_ORIGINS` | `str` | (vazio) | Origens (separadas por vírgula) autorizadas a chamar a API de outro site. Vazio = só a mesma origem. |
| `ASSETFORGE_MAX_UPLOAD_MB` | `int` | `0` | Maior arquivo que um worker pode enviar (por exemplo `model.glb`). `0` (padrão) = sem limite: o arquivo é gravado em fluxo no disco. Defina um número só para proteger um disco pequeno; arquivos maiores são então recusados com HTTP 413. Também limita o total de um lote de imagens de referência (256 MB quando 0). |
| `ASSETFORGE_MAX_BATCH_JOBS` | `int` | `1000` | Maior número de jobs em um lote. |
| `ASSETFORGE_LEASE_SECONDS` | `int` | `60` | Por quanto tempo um worker é dono de um job sem renová-lo. |
| `ASSETFORGE_CANCEL_GRACE_SECONDS` | `int` | `300` | Um job em execução com cancelamento pedido que o worker não parou até lá é fechado pelo servidor. |
| `ASSETFORGE_HEARTBEAT_SECONDS` | `int` | `10` | De quanto em quanto tempo os workers dão sinal de vida. |
| `ASSETFORGE_WORKER_OFFLINE_SECONDS` | `int` | `45` | Um worker sem sinal por esse tempo aparece como offline. |
| `ASSETFORGE_REAPER_INTERVAL_SECONDS` | `float` | `5.0` | De quanto em quanto tempo leases vencidos são recolhidos e seus jobs voltam à fila. |
| `ASSETFORGE_RETRY_BACKOFF_SECONDS` | `int` | `10` | Espera-base antes de tentar de novo um job que falhou (cresce a cada tentativa). |
| `ASSETFORGE_DEFAULT_MAX_ATTEMPTS` | `int` | `3` | Quantas vezes um job é tentado antes de ser marcado como falho. |
| `ASSETFORGE_ENROLLMENT_TOKEN_HOURS` | `int` | `24` | Validade padrão de um token de registro de worker (uso único). |
| `ASSETFORGE_LOGIN_MAX_FAILURES` | `int` | `8` | Logins errados permitidos em 5 minutos para o mesmo endereço e usuário; depois disso o servidor responde HTTP 429 até a janela passar. |
| `ASSETFORGE_CPU3D_CORES` | `int` | `12` | Núcleos de CPU reservados pelo agendador para cada job de imagem-para-3D em CPU. |
| `ASSETFORGE_CPU3D_RAM_MB` | `int` | `16384` | RAM (MB) reservada para cada job de imagem-para-3D em CPU. |
| `ASSETFORGE_AI_VRAM_MB` | `int` | `7000` | VRAM (MB) reservada para cada job generativo (Intel/ComfyUI). |
| `ASSETFORGE_MAX_REFERENCE_MB` | `int` | `10` | Maior imagem de referência aceita, em MB. |
| `ASSETFORGE_MAX_ARCHIVE_GB` | `float` | `5.0` | Maior arquivo compactado aceito pelo Hank Assets, por arquivo. |
| `ASSETFORGE_UPLOAD_CHUNK_MB` | `int` | `8` | Tamanho padrão da parte oferecido aos clientes de envio. |
| `ASSETFORGE_UPLOAD_MAX_CHUNK_MB` | `int` | `64` | Maior parte que o servidor aceita. |
| `ASSETFORGE_UPLOAD_SESSION_HOURS` | `int` | `72` | Envios incompletos mais antigos que isso são apagados. |
| `ASSETFORGE_IMPORT_MAX_FILES` | `int` | `100_000` | Maior número de itens em um arquivo compactado. |
| `ASSETFORGE_IMPORT_MAX_UNCOMPRESSED_GB` | `float` | `20.0` | Soma dos tamanhos declarados dos itens de um arquivo; protege contra zip bombs. |
| `ASSETFORGE_IMPORT_WORKERS` | `int` | `1` | Threads que extraem e validam arquivos dentro do processo da API. |
| `ASSETFORGE_IMPORT_NICE` | `int` | `19` | Prioridade do sistema operacional dessas threads (Linux). 19 = a mais baixa. |
| `ASSETFORGE_IMPORT_SOURCES` | `str` | (vazio) | Pastas só de leitura para importar, `nome=/caminho` separados por vírgula (um compartilhamento do NAS montado por `scripts/ops/nas_source.sh`); vazio = desligado. |
| `ASSETFORGE_IMPORT_MAX_MESH_MB` | `int` | `1024` | Arquivos de malha maiores que isso numa pasta de origem são pulados. |
| `ASSETFORGE_IMPORT_OFFLOAD` | `str` | `Field(default="auto", pattern="^(auto\|off)$")` | `auto`: as malhas da importação de pasta viram jobs `import.mesh` para os workers de CPU sempre que houver um online que ofereça isso; `off`: sempre convertidas no processo da API. |
| `ASSETFORGE_IMPORT_MIN_FREE_GB` | `float` | `10.0` | A importação é recusada se o disco de armazenamento ficaria com menos espaço livre que isso. |
| `ASSETFORGE_BOOTSTRAP_ENROLLMENT_TOKENS` | `str` | (vazio) | Tokens de registro de uso único (separados por vírgula) criados na inicialização, para que instalações em uma máquina não precisem de passo manual. 🔒 *segredo* |
| `ASSETFORGE_GPU_MAX_PARALLEL` | `int` | `Field(default=4, ge=1, le=16)` | Máximo de jobs ao mesmo tempo em UM worker de GPU. A admissão por memória e um governador de vazão (mantém o nível só enquanto os jobs/hora medidos sobem) decidem quantos rodam de fato. |
| `ASSETFORGE_LLM_GATEWAY_URL` | `str` | (vazio) | URL do HTS AI Gateway (protocolo OpenAI), por exemplo `http://gateway-host:4000`. Com URL e chave, toda consulta de IA passa por ele; é o único caminho da IA, então vazio = IA desligada. |
| `ASSETFORGE_LLM_GATEWAY_KEY` | `str` | `Field(default="", repr=False)` | Chave do AssetForge no HTS AI Gateway. Segredo: nunca no Git. 🔒 *segredo* |
| `ASSETFORGE_LLM_GATEWAY_VISION_MODEL` | `str` | `"assetforge-vision"` | Apelido do AssetForge no gateway para os modelos que leem imagens. |
| `ASSETFORGE_LLM_GATEWAY_TEXT_MODEL` | `str` | `"assetforge"` | Apelido do AssetForge no gateway para os modelos de texto. |
| `ASSETFORGE_LLM_GATEWAY_TIMEOUT_S` | `float` | `Field(default=300.0, ge=5.0, le=900.0)` | Tempo limite de uma chamada ao gateway, em segundos. |
| `ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS` | `int` | `Field(default=3072, ge=0, le=32768)` | Tokens somados ao limite de cada resposta, porque modelos de raciocínio pensam antes de responder. |
| `ASSETFORGE_MEMORY_NETWORK` | `str` | (vazio) | Rede da Memória IA onde as revisões viram experiência sobre assets parecidos, pelo gateway acima e com a mesma chave. Vazio = desligado. |
| `ASSETFORGE_DASHBOARD_DIR` | `Path / None` | `Field(default=None, description="Serve a built dashboard from this folder")` | Pasta com o painel compilado que a API serve. Vazio = só a API. |
