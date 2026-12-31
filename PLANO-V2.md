# IMD v2 — Plano de produto

Proposta local na branch `codex/v2`, a partir da v1.3.1. Referência visual em `poc-temp/poc.html`. Manter a v1 disponível enquanto a v2 estiver em validação.

## Primeira entrega — escolher o vídeo certo

Uma única entrada no Início. A ação muda conforme o conteúdo. O usuário pode editar formato, categoria e pasta na linha abaixo, sem abrir Ajustes.

| Entrada | Ação principal | Resultado |
| --- | --- | --- |
| Nome da música, fala ou trecho | Buscar no YouTube | Até cinco resultados com miniatura, título, canal, duração, Ouvir e Baixar |
| Link de vídeo do YouTube ou faixa do SoundCloud | Baixar | Usa exatamente o link informado, sem exigir título ou artista |
| Link do Spotify | Ver faixas | Mostra os títulos e informa que o áudio será procurado no YouTube |
| Link inválido ou não aceito | Corrigir link | Mantém a entrada e explica o que precisa mudar |

- Reaproveitar a busca existente, mas separar a consulta da transferência. Preservar o ID escolhido até o download e nunca substituir um vídeo indisponível sem avisar.
- Exibir o player incorporado do YouTube ao clicar em Ouvir. Se o vídeo não permitir reprodução incorporada, oferecer Abrir no YouTube. Validar o player na origem local e a política de conteúdo antes de finalizar a tela.
- Mostrar o progresso real da tarefa. Reutilizar a conexão da v1.3.1 quando necessária. Preservar a escolha ao retomar.
- **Aceite** — pesquisar, ouvir dois resultados, baixar o segundo em WAV na categoria Vozes e verificar que só o vídeo escolhido foi salvo. Um link direto deve continuar exigindo apenas um clique em Baixar.

## Segunda entrega — biblioteca e reprodução

- Ler a pasta configurada e suas subpastas. Indexar arquivos existentes, metadados, capa, duração e data de inclusão. Atualizar após concluir downloads e oferecer reescaneamento.
- Usar uma base SQLite local para o índice, separada dos arquivos e do histórico da v1. Nenhuma alteração automática em nomes ou tags.
- Reproduzir o arquivo local na barra inferior da POC. Manter posição ao navegar, permitir avançar e voltar, pausar a outra fonte ao trocar de player e tratar arquivos removidos.
- Restringir leitura aos arquivos cadastrados nas pastas autorizadas. Suportar busca por posição no áudio e verificar os formatos nos navegadores suportados.
- **Aceite** — iniciar com uma pasta já populada, tocar uma faixa, navegar para Fila, voltar e reencontrá-la após reiniciar o app.

## Terceira entrega — análise durante a escuta

- Ao tocar uma faixa local, iniciar a reprodução imediatamente. Mostrar a análise na lateral no desktop ou em painel expansível no celular.
- Reaproveitar a análise de arquivo do IMD para formato, duração, taxa de amostragem, volume integrado e pico. Explicar alertas em português simples e deixar os números detalhados disponíveis.
- Processar em segundo plano e armazenar por arquivo, tamanho, modificação e versão do analisador. Priorizar a faixa atual e evitar exibir resultados atrasados na faixa errada.
- A prévia online mostra dados do vídeo. A análise técnica acontece no arquivo local. Ouvir uma prévia nunca baixa uma cópia em segundo plano.
- **Aceite** — trocar de música durante a análise, repetir a reprodução sem recalcular e substituir o arquivo para verificar a atualização.

## Quarta entrega — fila, ajustes e transição

- Fila real com itens aguardando, baixando, concluídos e com erro. Começar com uma transferência por vez. Permitir cancelar e repetir só o item que falhou.
- Ajustes básicos para pasta, formato e conta. Manter conversão, tags, importação, planilhas, análise em lote e logs acessíveis em Ferramentas ou na v1 até a migração.
- Validar janelas pequenas, teclado, pastas vazias, ausência de internet, login expirado, arquivos repetidos e instalação no Windows e macOS. Preservar configurações e histórico.
- **Aceite** — validar o fluxo inteiro em uma cópia de teste da biblioteca e revisar a paridade com a v1 antes de substituir a interface.

## Alpha 4 — Downloads em segundo plano

Na v2, **Baixar** inicia o primeiro pedido. Durante a transferência, **Adicionar à fila** guarda os próximos na ordem de envio, cada um com seu formato e destino. Um pedido de lista ocupa uma posição. O servidor continua com a aba fechada enquanto o IMD estiver em execução. A Fila permite remover pedidos em espera e cancelar o atual. Falhas liberam a próxima posição. O histórico permite tentar novamente um áudio individual, inclusive após encerrar e reabrir o IMD. A ação **Pausar fila** deixa a transferência atual terminar. Arraste os itens em espera ou use as setas para alterar a sequência. Depois de reiniciar o IMD, a fila recuperada fica pausada até clicar em **Retomar fila**. O pedido interrompido volta ao início da fila. Uma lista depende do CSV local preservado pelo IMD.

Antes de iniciar cada áudio individual, o IMD confere a origem, o formato e o destino. O YouTube também pode ser identificado pelo ID no nome do arquivo. Para o SoundCloud, o IMD precisa de um download registrado com o caminho do arquivo. Os avisos de conclusão são opcionais em Ajustes no Windows e dependem das permissões do sistema.

## Análise em lote disponível na v2

Em Biblioteca, **Analisar todas** processa a biblioteca inteira, mesmo com filtros ativos. O painel verifica o cache antes de iniciar e salva cada análise individualmente. O servidor local continua o lote mesmo com a aba fechada. A Biblioteca e a Fila mostram o progresso e permitem cancelar. Se o IMD for encerrado, a tarefa fica interrompida e pode ser retomada manualmente. Cancelar termina a faixa atual e permite retomar apenas as pendentes. Falhas aparecem por arquivo e não interrompem o lote.

A Fila permite filtrar o histórico por Análises ou Downloads e mostra as 30 tarefas mais recentes do filtro. Cada lote registra quantas faixas foram analisadas, já estavam salvas, falharam ou ficaram por processar. A retomada cria um novo lote com as pendências da biblioteca atual.

Na análise e no player, **Ajustes** permite escolher entre nota musical e código Camelot. A roda destaca a tonalidade estimada e mostra os dois formatos. A estimativa continua no índice local junto com BPM e forma de onda.

## Alpha 5 — Biblioteca inteligente

- Marque o coração para favoritar. Em **Selecionar**, marque as faixas ou todos os resultados filtrados e escolha **+ Playlist**. Digite um nome ou escolha uma lista existente. A reprodução segue a ordem e os filtros da tela. Remover itens ou excluir uma playlist mantém os arquivos no disco.
- Combine formato, intervalo de BPM, tonalidade, estilo e qualidade. A análise fornece BPM, tonalidade e qualidade. **Editar dados** atualiza apenas os campos preenchidos no índice local. **Editar → Abrir pasta** mostra o arquivo no sistema.
- **Duplicatas** compara o conteúdo de arquivos de mesmo tamanho e mostra grupos idênticos. Arquivos recodificados ou com tags diferentes não são classificados como cópias exatas.
- **Selecionar → Organizar por estilo** usa o gênero salvo ou lido das tags. Confira a prévia e confirme para mover os arquivos no disco. Pastas sem suporte a links físicos podem impedir a operação. Não há substituição de nomes ocupados. Projetos do Ableton podem precisar localizar os arquivos novamente.

## Alpha 6 — Player e produção musical

O player mostra a forma de onda com zoom de até 16×. Marque A e B, repita o trecho e exporte um WAV PCM de 24 bits para Exports, ao lado da biblioteca. O nome inclui os tempos e nunca sobrescreve outro arquivo. Mostrar no Explorer abre o arquivo exportado. O controle de velocidade muda também o tom enquanto estiver abaixo ou acima de 1×. O original fica intacto.

## Alpha 7 — Ajustes e ferramentas integradas

A v2 salva o formato e a pasta padrão no config do IMD, oferece presets para Vozes, Samples e Músicas, configura a sessão do YouTube em um perfil próprio do Chrome e remove esse perfil ao desconectar. A conversão está disponível em Ajustes com pasta, formatos e opção de remover a origem após conversão validada. O IMD bloqueia a conversão enquanto uma análise ou download está ativo.

A página de versões do GitHub reúne os instaladores do aplicativo. A atualização automática do yt-dlp continua no início do IMD.

## Backlog

- **Pasta por gênero em Baixar lista** — permitir escolher manualmente a subpasta de gênero para o lote. Adiado por decisão do usuário. Manter a pasta de destino e a leitura dos gêneros informados na planilha.

1. Bandeja do sistema no Windows para manter o IMD acessível ao fechar a janela.
2. Verificação e instalação automática de atualizações do app.
