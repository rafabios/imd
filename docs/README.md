# Site e manual do IMD

O GitHub Pages publica a pasta `/docs` da branch `main` em [imd.vemcompy.tec.br](https://imd.vemcompy.tec.br/). O domínio fica em `CNAME`.

## Atualização da página

1. Atualize o guia, o número de versão e os links de `index.html`. O arquivo `site.js` consulta a última release publicada e mantém a versão do HTML se a consulta falhar.
2. Atualize a captura do painel em `assets` com dados de exemplo. Use o mesmo favicon do painel local.
3. Registre as mudanças no [changelog](../CHANGELOG.md) e siga o [processo de release](../README.md#gerar-uma-release).
4. Confira o [guia de conexão](https://imd.vemcompy.tec.br/#youtube-login) e os [quatro instaladores](https://imd.vemcompy.tec.br/#download) após a publicação.

Os instaladores ficam no GitHub Releases. Os links do site usam os nomes estáveis descritos em [downloads](downloads/README.md).
