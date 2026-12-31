# 11. Solução de problemas

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Worker **offline** / "Manutenção" | O contêiner parou ou a máquina foi reinstalada; token ou URL da API errados | Veja `docker ps` e `docker logs` na máquina do worker; reimplante o worker; cadastre de novo e atualize o arquivo de ambiente ([Máquinas](07-maquinas-e-implantacao.md)). |
| Job **falhou** com HTTP **413** no envio | Só quando um operador definiu `ASSETFORGE_MAX_UPLOAD_MB` com um número (o padrão `0` = sem limite) e o GLB é maior | Aumente ou remova o limite. Os modelos agora são leves por padrão (10.000 triângulos), então isso não deve acontecer. |
| Job fica na fila e só há um **worker antigo** online | Os jobs agora exigem a capacidade `engine.polygon-budget` | Atualize a imagem do worker (precisa conter `fast-simplification`, `xatlas`, `scipy`) — veja [Máquinas](07-maquinas-e-implantacao.md). |
| Motor cai com **saída -11** (segfault) na etapa de UV | Pilha padrão de 8 MB em uma malha enorme | Rode o worker com `--ulimit stack=-1` (já está no `docker-compose.engines.yml`). |
| Motor aborta na resolução 1536 | Falta de memória da GPU | Use 1024, libere VRAM (pare outros serviços de GPU) ou use outra máquina. |
| Job fica em **fila** | Não há worker com o motor na máquina escolhida, ou o worker está pausado/fora da janela/acima do limite de CPU | Veja **Workers**, ou *jobs na fila com worker compatível* em **Diagnóstico**; retire a restrição de máquina; confira as reservas. |
| Miniatura aparece como **pontos cinzas** | Worker antigo sem a prévia colorida | Atualize a imagem do worker (código da prévia em `engine_job.py`). |
| Login retorna **429** | Muitas senhas erradas para aquele usuário e endereço | Espere cinco minutos. |
| A API não inicia em produção | Falta `SECRET_KEY`, ou `ADMIN_PASSWORD` na primeira inicialização | Defina no ambiente ([Configuração](13-configuration.md)). |
| Envio falha ou trava | Limite de corpo do proxy, sem espaço em disco, hash divergente | As partes têm 8 MiB (abaixo dos limites comuns); libere disco (`ASSETFORGE_IMPORT_MIN_FREE_GB`); continue com `--resume`. |
| Hank Assets sem leitura / "assunto" vazio | HTS AI Gateway fora do ar, chave errada ou sem o apelido `assetforge-vision` | Abra **HTS AI Gateway**, ou rode o teste das funções com IA em **Diagnóstico**: ele diz o motivo. Depois confira `ASSETFORGE_LLM_GATEWAY_URL` / `ASSETFORGE_LLM_GATEWAY_KEY` e o apelido no gateway. |
| `.blend` / `.fbx` recusados | Blender indisponível nesse worker | Instale o Blender ou use um worker que o tenha; o GLB continua funcionando. |
| Imagem recusada na importação | Não é PNG/JPEG/WEBP, fora de 64–4096 px, acima de 10 MB, ou de um membro de arquivo recusado | Leia os avisos da remessa; corrija e envie de novo. |
| Implantação em um nó central com limite de CPU é lenta ou arriscada | Reconstruir imagens grandes nele | Use o método de overlay fino ([Máquinas](07-maquinas-e-implantacao.md)). |

## Pedir ajuda
Reúna: o **ID da requisição** mostrado com o erro, o resultado do teste das funções (Diagnóstico), o id do job e seu erro/log, a telemetria do worker, o `docker logs` do contêiner afetado, a versão no rodapé da barra lateral e
o que mudou recentemente. Depois abra uma issue (nunca cole tokens, senhas ou endereços privados).
O `docs/HANDOFF.md` histórico lista muitas armadilhas com as causas medidas.
