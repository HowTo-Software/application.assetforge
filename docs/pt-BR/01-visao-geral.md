# 1. Visão geral

O AssetForge é uma **fábrica de assets 3D self-hosted e distribuída** para jogos. Você entrega imagens de referência (ou um texto)
e ele produz modelos 3D prontos para jogo (GLB, opcionalmente BLEND/FBX, LODs, miniaturas, manifesto e relatório de validação),
cataloga tudo em uma biblioteca e divide o trabalho entre as máquinas que você possui. Nenhum serviço de nuvem pago é necessário.

## O que ele faz

| Capacidade | Resumo |
|---|---|
| **Hank Assets** | Envio em massa de imagens ou arquivos compactados (zip/tar, até 5 GB cada), leitura automática por uma IA de visão local, um modelo 3D por asset em fila. Veja [Hank Assets](05-hank-assets.md). |
| **Reconstrução 3D (Engine Lab)** | Imagem para 3D com TRELLIS.2 e Pixal3D em GPUs NVIDIA; texto para imagem de referência com Z-Image-Turbo. Veja [Motores e IA](06-motores-e-ia.md). |
| **Geradores procedurais** | Geradores determinísticos de edifícios (13 categorias, 5 estilos, 15 paletas) exportados pelo Blender headless ou por um motor próprio. |
| **Preparação de assets** | Limpeza, LODs pelo tamanho na tela, colisões, bake de texturas, exportação FBX/GLB/BLEND, pacotes prontos para Unity. |
| **Biblioteca** | Catálogo versionado com visualizador 3D, miniaturas coloridas, busca e download. |
| **Fila distribuída** | Workers que puxam trabalho com lease, heartbeat, novas tentativas, cancelamento e admissão por telemetria de hardware. |

## Princípios

1. **Nada é simulado.** Algo só é marcado como pronto depois de uma execução real; limites são documentados como limites.
2. **Vocabulário aberto.** Não existem categorias fixas de asset. A IA de visão nomeia o que vê ("cachorro", "revólver", "moto");
   uma *faixa* interna grosseira (`building`, `vehicle`, `npc`, `prop`) é derivada só para estimar tempo e memória.
3. **Concluído significa arquivos.** Um job só termina quando o servidor recalculou o hash e releu os arquivos enviados.
4. **Ser bom vizinho.** Os workers respeitam limites de CPU/RAM/VRAM e nunca matam o trabalho de outros serviços.
5. **Self-hosted.** Suas imagens, modelos e pesos ficam nas suas máquinas.

## Mapa da documentação

| Documento | Público |
|---|---|
| [2. Arquitetura](02-arquitetura.md) | Quem precisa da visão geral |
| [3. Primeiros passos](03-primeiros-passos.md) | Novos usuários e desenvolvedores |
| [4. Guia do usuário](04-guia-do-usuario.md) | Quem usa o painel |
| [5. Hank Assets](05-hank-assets.md) | Fluxo de imagem para 3D em massa |
| [6. Motores e IA](06-motores-e-ia.md) | Modelos de IA e seus limites |
| [7. Máquinas e implantação](07-maquinas-e-implantacao.md) | Operadores |
| [8. Operação](08-operacao.md) | Operadores |
| [9. Segurança](09-seguranca.md) | Operadores e revisores |
| [10. Desenvolvimento](10-desenvolvimento.md) | Contribuidores |
| [11. Solução de problemas](11-solucao-de-problemas.md) | Todos |
| [12. Referência da API](12-api-reference.md) | Integradores (gerado) |
| [13. Referência de configuração](13-configuration.md) | Operadores (gerado) |

> Os arquivos antigos diretamente em `docs/` (por exemplo `HANDOFF.md`, `DEPLOYMENT.md`) são um **diário técnico histórico**. Eles
> guardam medições e decisões, mas algumas afirmações estão desatualizadas. Quando divergirem desta documentação, vale esta.
