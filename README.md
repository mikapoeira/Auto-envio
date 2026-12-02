# Job Hunter

O Job Hunter é uma automação em Python para execução diária no Windows. Coleta vagas na Catho e no InfoJobs, compara cada anúncio com um perfil profissional e gera um currículo em PDF para vagas selecionadas. Também prepara formulários de candidatura e salva prévias para revisão.

**Fase atual em 02/12/2026: MVP local em validação.** A coleta, a triagem e a geração de currículos já deixaram resultados no workspace. A próxima etapa é validar a revisão de candidaturas, o registro de confirmação e a retomada após falhas.

## Como o fluxo funciona

1. **Sessão.** `src/auth_helper.py` abre o navegador para login manual e salva a sessão em `data/auth_state/`. `src/session_manager.py` carrega os estados de sessão para os demais módulos.
2. **Coleta.** `src/collector.py` usa termos amplos de uma ou duas palavras definidos em `src/main.py`: `desenvolvedor`, `python`, `php`, `wordpress`, `sistemas`, `suporte técnico` e `assistente ti`. Cada portal tem rotas para São Paulo e trabalho remoto. Na Catho, a rota da capital termina em `/sao-paulo-sp/` e a plataforma pode sugerir cidades vizinhas. O coletor acumula URLs durante a rolagem, usa os controles de continuação quando disponíveis e segue a paginação numerada da Catho. Cada termo e filtro tem um limite padrão de 30 URLs. O log informa o avanço da listagem e a coleta para quando atinge o limite ou deixa de encontrar links novos no fim da página. Falhas de navegação geram um aviso e a coleta segue com os demais itens. A URL única no SQLite evita reinserir o mesmo endereço entre rodadas.
   No InfoJobs, a rota de São Paulo só salva anúncios que confirmam o município de São Paulo, SP. A busca nacional usa a rota `-trabalho-home-office.aspx` e só salva anúncios classificados como remotos. O coletor verifica o anúncio antes de gravar e informa no log quantas vagas ficaram fora do filtro.
3. **Triagem e currículo.** `src/matcher.py` aplica um pré-filtro local de senioridade, stack e localização. Para as demais vagas, o modelo avalia as responsabilidades e os requisitos, atribui uma nota de 0 a 10 e adapta o currículo com base nos fatos do perfil. Nota 7 ou superior aprova a vaga na triagem. Jinja2 renderiza o HTML com escape automático e o Chromium salva o PDF em `output/`. Uma resposta incompleta do Ollama deixa aquela vaga pendente e a triagem segue para a próxima.
4. **Candidatura.** `src/applier.py` seleciona até cinco vagas aprovadas por execução do CLI. Com vagas disponíveis nos dois portais, intercala Catho e InfoJobs, priorizando as notas mais altas dentro de cada portal. Com `AUTO_SUBMIT=false`, abre o anúncio para prévia sem acionar o botão inicial. Se o portal já confirma o envio, registra a vaga como `candidatada`. Com `AUTO_SUBMIT=true`, o clique inicial pode concluir o envio direto ou abrir um questionário. O script procura uma confirmação explícita do portal após qualquer etapa de envio.
   Quando há questionário, o navegador localiza o botão final no formulário ou no rodapé do modal. Se o botão estiver fora da área visível, a captura complementar termina em `_envio.png`. As prévias ficam em `output/previews/`. Campos obrigatórios pendentes, botões ambíguos e cliques sem confirmação encaminham a vaga para revisão.

O SQLite em `data/jobs.db` guarda as tabelas `vagas` e `respostas_cache`. `src/database.py` inicializa as tabelas e fornece operações de persistência. `run_watchdog.py` supervisiona o processo principal, reinicia em caso de falha e monitora o consumo de memória da árvore de processos. `resumo.py` é um utilitário separado que consolida arquivos locais em `projeto_contexto.txt`.

### Estados registrados no SQLite

| Estado | Significado no código atual |
| --- | --- |
| `coletada` | Vaga registrada e disponível para triagem. |
| `descartada` | Vaga barrada pelo pré-filtro ou com nota abaixo de 7. |
| `aprovada` | Vaga aprovada na triagem, com caminho do PDF gravado. |
| `revisao_pendente` | Prévia salva e vaga encaminhada para revisão pelo fluxo de candidatura. |
| `candidatada` | O anúncio exibe uma confirmação do portal. Pode ser uma candidatura anterior, direta ou concluída após um questionário. |

## Ambiente local

O plano de operação é executar o projeto todos os dias no computador Windows, com Chromium, SQLite e Ollama locais. A triagem e os formulários usam `qwen3.5:4b` por padrão. Os dois fluxos validam as respostas estruturadas com Pydantic.

O ambiente virtual do workspace usa Python 3.14. Num ambiente novo no Windows, execute os comandos a partir da raiz do projeto.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pip install psutil
.\venv\Scripts\python.exe -m playwright install chromium
```

O comando adicional instala `psutil`, usado pelo watchdog. Em um venv existente, rode novamente o comando que instala o `requirements.txt` para atualizar as dependências.

### Ollama no Windows

Instale o Ollama e baixe o modelo uma vez. Se o PowerShell ainda não encontrar `ollama` após a instalação, abra um terminal novo.

```powershell
winget install --id Ollama.Ollama --exact --source winget
ollama pull qwen3.5:4b
ollama list
```

Mantenha o aplicativo Ollama em execução durante a triagem. O projeto chama `http://127.0.0.1:11434/api/chat` com contexto de 8.192 tokens. Enquanto o modelo estiver carregado, `ollama ps` mostra a divisão entre GPU e CPU na coluna `PROCESSOR`. Em uma RX 6600 no Windows, o Ollama pode usar Vulkan. [Instalação do Ollama no Windows](https://docs.ollama.com/windows) · [Suporte de GPU](https://docs.ollama.com/gpu)

Use `.env.example` como referência para o `.env`. Se quiser usar a Responses API da OpenAI, selecione `LLM_PROVIDER=openai` e configure a chave do projeto. O uso da API tem faturamento separado da assinatura do ChatGPT. Um `HTTP 429 (credit_balance_exhausted)` indica falta de saldo na organização associada à chave. [Guia rápido da OpenAI](https://developers.openai.com/api/docs/quickstart)

| Configuração | Uso |
| --- | --- |
| `LLM_PROVIDER` | `ollama` (padrão) ou `openai`. Um provedor indisponível gera um erro em vez de mudar de provedor. |
| `OLLAMA_MODEL` | Modelo instalado no Ollama para triagem e formulários. O padrão é `qwen3.5:4b`. |
| `COLETA_LIMITE_POR_BUSCA` | Máximo de URLs por termo e filtro, em cada portal. O padrão é `30`. |
| `OPENAI_API_KEY` | Chave do projeto da OpenAI, necessária somente com `LLM_PROVIDER=openai`. |
| `OPENAI_MODEL_TRIAGEM` | Modelo da OpenAI para avaliar vagas e adaptar currículos. O padrão é `gpt-6-luna`. |
| `OPENAI_MODEL_FORMULARIOS` | Modelo da OpenAI para sugerir respostas nos formulários. O padrão é `gpt-6-luna`. |
| `HEADLESS` | Com `true`, os contextos dos portais rodam sem janela. O padrão é `false`. O login manual abre uma janela e a geração de PDF usa Chromium sem janela. |
| `CHROMIUM_EXECUTABLE_PATH` | Caminho opcional para um Chromium existente nos contextos dos portais. |
| `AUTO_SUBMIT` | Padrão `false`. Nesse modo, `aplicar` salva a prévia do anúncio e verifica confirmações existentes. Com `true`, habilita os cliques de candidatura, inclusive o envio direto em um único clique. |
| `profile/master_profile.json` | Perfil usado na triagem e na adaptação, com dados pessoais, resumos, experiências, projetos e competências. |
| `profile/template_cv.html` | Layout Jinja2 do currículo. |

### Comandos do CLI

| Comando | Efeito |
| --- | --- |
| `python src/auth_helper.py catho` | Abre o login manual e salva a sessão após pressionar Enter no terminal. |
| `python src/auth_helper.py infojobs` | Abre o login manual e salva a sessão após pressionar Enter no terminal. |
| `python src/main.py coletar` | Coleta vagas dos dois portais e grava novas URLs no SQLite. |
| `python src/main.py triagem` | Avalia vagas coletadas e gera currículos para as aprovadas. |
| `python src/main.py diario` | Faz a coleta e a triagem em sequência, sem abrir o fluxo de candidatura. |
| `python src/main.py aplicar` | Processa até cinco vagas aprovadas. O modo de prévia ou envio depende de `AUTO_SUBMIT`. |
| `python src/main.py tudo` | Executa coleta, triagem e candidatura. É o modo padrão sem argumento. |
| `python src/main.py reset` | Volta as vagas descartadas para `coletada`. |
| `python src/main.py reset-aplicar` | Volta as vagas com revisão pendente para `aprovada`. |
| `python src/main.py limpar-cache` | Apaga as respostas em cache e devolve vagas aprovadas ou em revisão para a triagem. |
| `python run_watchdog.py <modo>` | Executa o modo escolhido sob supervisão. Sem argumento, o modo é `tudo`. |

Os comandos da tabela pressupõem que `python` aponta para o ambiente virtual. Com `qwen3.5:4b` no Ollama, a inferência roda no computador. Ao selecionar a OpenAI, as requisições vão para o provedor. A triagem usa informações profissionais e dados da vaga. Nome e contatos do cabeçalho vêm do perfil local na geração do PDF. O preenchimento usa o perfil, os rótulos e opções dos campos e sugestões do cache quando disponíveis. Os valores atuais dos campos ficam no navegador e novas respostas geradas deixam de ser adicionadas automaticamente ao cache. Trate o perfil real, `.env`, os estados de sessão, o banco, os PDFs e as capturas como arquivos privados.

### Rotina diária no Windows

Na raiz do projeto, execute o modo `diario`. O comando usa o Python do ambiente virtual diretamente e pode ser chamado com o venv desativado.

```powershell
.\venv\Scripts\python.exe src/main.py diario
```

Ao terminar, confira o resumo da coleta no terminal e os novos PDFs em `output/`. Se uma sessão expirar, rode `src/auth_helper.py` para o portal indicado e refaça a coleta. Se aparecerem avisos repetidos de `ERR_NAME_NOT_RESOLVED` para o mesmo portal, confira se ele abre no navegador e repita a coleta quando voltar a responder. As vagas já salvas continuam disponíveis para triagem. Para usar o supervisor de memória na mesma rotina, execute `.\venv\Scripts\python.exe run_watchdog.py diario`.

## Diagnóstico em 02/12/2026

| Portal | Coletadas aguardando triagem | Aprovadas | Descartadas | Total |
| --- | ---: | ---: | ---: | ---: |
| Catho | 35 | 24 | 43 | 102 |
| InfoJobs | 39 | 12 | 62 | 113 |
| **Total** | **74** | **36** | **105** | **215** |

O banco aponta para 36 PDFs acessíveis. O diretório contém 39 PDFs e 7 imagens de prévia. O SQLite tem zero registros nos estados `revisao_pendente` e `candidatada`, e o cache de respostas está vazio. As prévias mostram que a etapa de captura já produziu arquivos, mas o banco atual não permite confirmar o resultado dessas tentativas nos portais.

O código Python foi analisado e os pontos de entrada foram importados no ambiente virtual. O diagnóstico usou o SQLite em modo somente leitura e arquivos já presentes. A seção registra o estado naquele dia. `Dockerfile` e `docker-compose.yml` estão vazios.

## Fases de desenvolvimento

| Fase | Situação | Critério para concluir |
| --- | --- | --- |
| 1. Fundação e coleta | Implementada no ambiente local | Registrar vagas de ambos os portais e deduplicar por URL. |
| 2. Triagem e currículos | Implementada no ambiente local | Aplicar a nota de corte, persistir a decisão e disponibilizar o PDF das vagas aprovadas. |
| **3. Candidatura assistida e validação do MVP** | **Fase atual** | Revisar o currículo e as respostas antes de qualquer envio. Registrar confirmação, erro ou situação incerta com evidência e testar a retomada sem duplicar candidaturas. |
| 4. Operação diária no Windows | Comando diário disponível | Validar a rotina local em dias consecutivos, incluindo renovação de sessão, recuperação após falhas e acompanhamento dos resultados. |

## Melhorias prioritárias

| Prioridade | Mudança sugerida | Como verificar |
| --- | --- | --- |
| P0 | Adicionar revisão interativa de respostas e aprovação por vaga antes de um envio real. | Simular candidatura direta, questionário interno e formulário externo com páginas de teste, preservando as prévias sem clique de candidatura. |
| P0 | Registrar cada tentativa separadamente e reconciliar confirmações tardias antes de permitir uma nova tentativa. | Simular erro, confirmação tardia e queda após o clique, incluindo fluxos em sites externos. |
| P0 | Reduzir os dados do perfil enviados para os formulários a partir dos campos detectados e revisar a aderência das sugestões em formulários reais. | Conferir com dados fictícios o conteúdo das requisições e testar perguntas sem resposta, opções inválidas e controles de envio. |
| P1 | Declarar `psutil`, usar caminhos relativos para PDFs com compatibilidade para os registros atuais e limitar `resumo.py` a uma lista explícita de arquivos compartilháveis. | Instalar em um ambiente novo, mover uma cópia do projeto e gerar um resumo que exclua segredos, sessões, perfil real e o próprio arquivo de saída. |
| P1 | Tratar erros de triagem por vaga e reservar a interrupção do lote para falhas gerais, como cota indisponível. Validar notas no intervalo de 0 a 10 e revisar exemplos de aprovação e descarte. | Uma vaga com dados inválidos fica identificada para revisão e as demais seguem. Uma amostra de vagas permite medir erros de aderência e conferir se os currículos preservam os fatos do perfil. |
| P2 | Adicionar logs por execução e por vaga e validar o fluxo diário no Windows com testes locais. | Recriar o ambiente a partir das instruções e acompanhar um lote de teste do início ao fim, incluindo expiração de sessão e retomada. |
