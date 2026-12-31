# Histórico de versões do IMD

## v2.0.0-alpha.8 — 31/12/2026

- Adiciona seletores de pasta para destino dos downloads, biblioteca e conversão, usando o diálogo nativo do sistema.
- Mostra caminhos do Windows no formato habitual e salva a pasta escolhida nas preferências compartilhadas do IMD.
- Permite organizar downloads por subpastas no campo de categoria, por exemplo `Vozes/Femininas`.
- Explica que, após entrar, é preciso fechar apenas a janela extra do IMD para salvar a sessão e retomar o download; o Chrome pessoal continua aberto.
- Quando um arquivo da biblioteca não tem capa embutida, a V2 procura uma miniatura correspondente no YouTube.
- Pacotes experimentais para Windows e macOS; Linux ainda não tem instalador.

[Pré-release v2.0.0-alpha.8](https://github.com/rafabios/imd/releases/tag/v2.0.0-alpha.8)

## v2.0.0-alpha.7 — 31/12/2026

- Primeira pré-release instalável da interface IMD V2, com Setup e MSI para Windows e DMGs para Mac Intel e Apple Silicon.
- Inclui busca e player integrado, análise de biblioteca com waveform/BPM/tonalidade, fila em segundo plano, presets e conversão de áudio.
- Pacotes experimentais; a linha estável v1.3.1 continua disponível separadamente.

[Pré-release v2.0.0-alpha.7](https://github.com/rafabios/imd/releases/tag/v2.0.0-alpha.7)

## v1.3.1 — 30/12/2026

### YouTube e downloads

- O IMD tenta baixar sem login. Quando o YouTube exige confirmação, o app usa a sessão salva ou oferece **Conectar ao YouTube**.
- Entre na janela do Chrome aberta pelo IMD e feche apenas essa janela. O pedido continua na mesma aba, com o formato e o destino escolhidos. Se uma lista já teve faixas processadas, reinicie a tarefa para evitar repetir o lote automaticamente.
- No topo do painel, use **Trocar de conta** ou **Desconectar do IMD**. Desconectar impede que o IMD use a conta e preserva o login no perfil local do Chrome.
- O pacote inclui versões compatíveis de yt-dlp e dos scripts EJS para corrigir falhas de leitura dos formatos de áudio do YouTube.

### Painel

- Menu lateral com atalhos de tamanho uniforme e destaque da seção atual. Clique no logo IMD para voltar ao início.
- Novo ícone na aba do navegador e avisos de login adaptados a telas pequenas.

### Instalação

O pacote usa urllib3 2.x, compatível com as dependências do yt-dlp.

No Windows, escolha o **Setup.exe** para a instalação guiada ou o MSI para automação. No Mac, escolha o DMG **Apple Silicon** ou **Intel** conforme o processador. Os DMGs não são notarizados pela Apple.

[Manual e downloads](https://imd.vemcompy.tec.br/#download) · [Como conectar o YouTube](https://imd.vemcompy.tec.br/#youtube-login)

## v1.3.0 — compilação sem publicação

A instalação limpa encontrou um conflito entre urllib3 e yt-dlp. A v1.3.1 corrige as dependências e inclui todas as novidades previstas para a v1.3.0.

## v1.2.0

- Download rápido por link ou nome da música com acompanhamento e cancelamento na tela inicial.
- Suporte a faixas e álbuns do Spotify, além de playlists e artistas.
- Deno incorporado aos instaladores e correções na seleção de formatos e na pasta de destino.

[Arquivos da v1.2.0](https://github.com/rafabios/imd/releases/tag/v1.2.0) · [Versões anteriores](https://github.com/rafabios/imd/releases)
