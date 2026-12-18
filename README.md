# KWISATZ — Sessão 1 (Fatia Vertical)

O KWISATZ é um agente pessoal de IA em desenvolvimento. A arquitetura do projeto combina **FastAPI, PostgreSQL, um worker separado e uma PWA instalável**, com independência de provedor de modelo e compatibilidade planejada/configurável com OpenAI e OmniRoute.

> **Estado real do projeto:** este repositório contém uma implementação inicial. As capacidades descritas em “O que existe hoje” são as funcionalidades implementadas nesta versão. A autonomia técnica e o autoaperfeiçoamento do próprio código fazem parte da visão e dos requisitos do projeto, mas ainda não estão implementados de ponta a ponta. Este README distingue o que já funciona do que ainda é objetivo.

## O que existe hoje

### Agente e tarefas

- O agente recebe uma tarefa, planeja etapas e executa as ferramentas disponíveis para aquela tarefa.
- A implementação inclui pesquisa em fontes públicas, leitura de páginas, cálculos, uso de memória e criação de arquivos disponibilizados para download.
- Há uma etapa de revisão da resposta. Se a revisão reprovar, o agente pode replanejar as etapas uma vez; a revisão também depende do modelo e pode falhar.
- O agente **não executa comandos de terminal**. Código escrito pelo modelo só é executado no modo de autoprogramação (desligado por padrão), depois que você aprova o diff.
- A criação de arquivos significa produzir arquivos para o usuário baixar. Não significa que o agente possa editar livremente os arquivos do projeto ou os arquivos do computador.

### Pesquisa e fontes

O módulo de pesquisa consulta fontes específicas por meio de suas APIs:

- **Wikipedia:** pesquisa e resumos por meio das APIs da Wikipedia/MediaWiki.
- **Hacker News:** busca de publicações por meio da API Algolia do Hacker News.
- **GitHub:** busca de repositórios públicos pela API de pesquisa do GitHub. Isso não concede acesso para alterar repositórios, criar commits ou administrar contas.
- **SearXNG:** fonte opcional, utilizada quando a variável `SEARXNG_URL` está configurada.

As consultas têm limites e tempo máximo de espera definidos no código. A implementação atual limita a quantidade de resultados por fonte e usa timeout de 15 segundos. Portanto, isso **não é uma varredura irrestrita de toda a internet**: a disponibilidade, a cobertura e a atualidade dependem das APIs, da configuração e da conexão.

### Memória

- A memória pode recuperar informações por palavras-chave.
- A busca semântica depende da configuração de embeddings.
- O comportamento efetivo depende das variáveis de ambiente e dos componentes instalados.

### Evolução atual

O ciclo de evolução implementado pode coletar métricas, observar falhas, pesquisar o foco definido e pedir ao modelo propostas de melhoria.

- Propostas classificadas como estratégias podem ser aprovadas e registradas como memória procedural.
- Propostas de código **nunca são aplicadas sozinhas**. Com a autoprogramação ligada, aprovar o ciclo cria uma tarefa de código, que precisa de uma segunda aprovação.
- A aprovação de uma proposta estratégica não equivale a alterar o código-fonte do KWISATZ.

## Autoprogramação (desligada por padrão)

Funciona só rodando pelo **código-fonte** (não pelo `.exe`), com `KWISATZ_SELFDEV=1` no `.env`.

1. Em Tarefas, escolha **Programar a si mesmo** e descreva a mudança, citando o arquivo se souber (ex.: `em app/research.py, ...`).
2. O modelo propõe um diff. Nada é executado ainda.
3. Leia o diff e aprove. Os testes rodam numa cópia; se algum falhar, nada muda.
4. Se passar, o original vai para `.kwisatz-backups/` e a mudança é gravada. Reinicie o KWISATZ.
5. Para desfazer: botão **Reverter código** ou `python -m app.selfdev rollback <id>`.

Limites:

- A cópia de teste **não é um sandbox**. Aprovar um diff é executar esse código no seu PC, com acesso aos seus arquivos.
- Quem tiver o seu token pode aprovar. Não ligue isso com o KWISATZ exposto na rede.
- Autenticação, ferramentas de rede, chaves, configuração, o próprio módulo e os testes existentes não podem ser editados pelo modelo. Outros arquivos (como `app/main.py`) podem, por isso leia o diff.
- Os testes não cobrem o JavaScript da interface.
- Modelos pequenos (locais) erram muito nessa tarefa; um modelo maior tende a ir melhor.

## Se as respostas estiverem lentas

Com modelo local, o tempo depende quase todo do seu PC.

1. **Deixe o modelo carregado.** Por padrão o Ollama o descarrega após 5 minutos parado, e a próxima pergunta espera o carregamento. Crie a variável de ambiente `OLLAMA_KEEP_ALIVE=30m` no Windows e reinicie o Ollama.
2. **Use um modelo menor.** Na primeira abertura o KWISATZ já escolhe pelo tamanho da sua memória (menos de 6 GB: 1.5b; menos de 10 GB: 3b; senão 7b), mas só se nenhum modelo estiver instalado. Rode `ollama pull qwen2.5:3b` e troque `LLM_MODEL` no `.env`. Ele responde mais rápido e erra mais que o 7b.
3. **Confira o tempo** na aba de logs (`Duração`).
4. Tarefas e ciclos de evolução em andamento usam o mesmo modelo: o chat pode esperar por eles.

## Modelos e configuração

- O modelo principal e as credenciais são definidos no arquivo `.env`.
- Consulte `.env.example` para conhecer as variáveis e os provedores previstos.
- O OmniRoute pode ser usado como rota/provedor quando configurado; a disponibilidade de cada modelo depende do serviço e das credenciais fornecidas.
- Modelos que falham podem ser rebaixados na ordem de tentativa, conforme a lógica implementada.

**Segurança:** não compartilhe o arquivo `.env`, tokens ou chaves. A versão documentada utiliza configurações e conexões cuja segurança depende do ambiente em que o sistema é executado. Verifique especialmente a exposição de serviços e o uso de HTTP antes de disponibilizar o sistema em uma rede.

## Instalação no Windows — aplicativo

1. Instale o [Ollama](https://ollama.com/) e baixe o modelo recomendado para a configuração do seu computador, por exemplo: `ollama pull qwen2.5:3b`.
2. Baixe o [KWISATZ.exe](https://github.com/cronicasdedavi/Kwisatz/releases/latest/download/KWISATZ.exe) na página de releases e execute-o.
3. Se o Windows exibir um aviso, confira a origem do arquivo e use “Mais informações” → “Executar assim mesmo” somente se confiar no executável baixado.

O programa não é assinado. Conversas e configurações ficam na pasta de dados local indicada pelo aplicativo e devem ser preservadas ao atualizar.

Para mudar o modo de uso no celular, edite `KWISATZ_CELULAR` (1 ou 0) no arquivo `.env` da pasta de dados, conforme as instruções distribuídas com a versão.

## Instalação pelo código-fonte

1. Instale [Python](https://www.python.org/downloads/) 3.12 ou mais recente e o [Ollama](https://ollama.com/).
2. Baixe o modelo apropriado para seu hardware, por exemplo `ollama pull qwen2.5:3b` (ou uma variante maior se o computador suportar).
3. Execute `iniciar.bat` no Windows. Em Linux/macOS, use `python3 start.py`.
4. Abra no navegador o endereço local apresentado pelo aplicativo e informe o token exibido para conectar.

Os dados ficam em `kwisatz.db` e a configuração em `.env`. Para trocar o modelo, ajuste `LLM_MODEL` no `.env` e reinicie.

## Usar no celular (Android, mesmo Wi-Fi)

1. No computador, execute `iniciar-celular.bat`.
2. Se o Windows perguntar, permita o acesso somente em redes privadas.
3. No Chrome do celular, abra o endereço de rede exibido no computador e informe o token apresentado.
4. Opcionalmente, use o menu do Chrome → **Adicionar à tela inicial**.

O computador precisa permanecer ligado. A conexão local descrita nesta versão usa HTTP, sem criptografia de transporte. **Não use em Wi-Fi público nem exponha a porta do aplicativo à internet.** Se não conectar, confira se a rede do Windows está marcada como “Privada” e se os dois dispositivos estão na mesma rede.

## Com Docker (PostgreSQL)

```bash
cp .env.example .env
# Configure .env com KWISATZ_AUTH_TOKEN e as variáveis do provedor/modelo.
docker compose up --build
```

Acesse `http://localhost:8000`, informe o token configurado e instale a PWA pelo navegador, se desejar.

## Backup e restauração

```bash
# Gerar backup compactado
docker compose exec api python -m app.backup backups/snapshot.json.gz

# Restaurar backup
docker compose exec api python -m app.restore backups/snapshot.json.gz
```

Guarde os backups em local seguro e teste a restauração antes de depender deles.

## Testes

```bash
pytest
```

A execução dos testes verifica apenas os casos cobertos pela suíte; não garante ausência de defeitos.

## Hospedagem

A hospedagem depende dos limites e das condições atuais de cada provedor. A arquitetura pode ser distribuída entre serviço web, worker e banco PostgreSQL. Planos gratuitos podem suspender serviços ociosos, limitar horas, memória ou armazenamento e mudar suas condições. Verifique os limites diretamente com cada provedor antes de publicar.

## Limitações importantes desta versão

- O sistema depende do modelo configurado, das APIs externas e da conectividade.
- Pesquisa pública é feita nas fontes e endpoints implementados; não representa acesso universal à internet.
- A busca semântica depende de embeddings configurados.
- O agente não executa comandos arbitrários e não modifica o próprio código sem aprovação humana.
- A integração de pesquisa do GitHub não equivale a uma integração de escrita: commits e alterações no repositório não fazem parte das capacidades implementadas do agente nesta versão.
- A segurança da implantação depende da configuração de rede, dos tokens e do ambiente. Não exponha serviços locais sem adicionar HTTPS, autenticação adequada e controles de acesso.

## Repositório

Código-fonte, documentação, issues e releases: [github.com/cronicasdedavi/Kwisatz](https://github.com/cronicasdedavi/Kwisatz)
