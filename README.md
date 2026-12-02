# Job Hunter

O Job Hunter é uma automação local em Python que coleta vagas na Catho e no InfoJobs, compara cada anúncio com um perfil profissional e gera um currículo em PDF para vagas selecionadas. Também prepara formulários de candidatura e salva prévias para revisão.

**Fase atual em 02/12/2026: MVP local em validação.** A coleta, a triagem e a geração de currículos já deixaram resultados no workspace. A próxima etapa é validar a revisão de candidaturas, o registro de confirmação e a retomada após falhas.

## Como o fluxo funciona

1. **Sessão.** `src/auth_helper.py` abre o navegador para login manual e salva a sessão em `data/auth_state/`. `src/session_manager.py` carrega os estados de sessão para os demais módulos.
2. **Coleta.** `src/collector.py` busca vagas pelas palavras-chave de `src/main.py`, com rotas para São Paulo e trabalho remoto. Grava título, empresa, descrição, portal e URL no SQLite. A URL única evita reinserir o mesmo endereço.
3. **Triagem e currículo.** `src/matcher.py` aplica um pré-filtro local de senioridade, stack e localização. Para as demais vagas, o Gemini avalia a aderência e sugere a adaptação do currículo. Nota 7 ou superior aprova a vaga na triagem. Jinja2 renderiza o HTML e o Chromium salva o PDF em `output/`.
4. **Candidatura.** `src/applier.py` seleciona até cinco vagas aprovadas por execução do CLI, em ordem decrescente de nota. Abre o fluxo do portal ou formulário externo, usa o Gemini para planejar o preenchimento quando encontra campos, consulta o cache de respostas e salva a prévia em `output/previews/`.

O SQLite em `data/jobs.db` guarda as tabelas `vagas` e `respostas_cache`. `src/database.py` inicializa as tabelas e fornece operações de persistência. `run_watchdog.py` supervisiona o processo principal, reinicia em caso de falha e monitora o consumo de memória da árvore de processos. `resumo.py` é um utilitário separado que consolida arquivos locais em `projeto_contexto.txt`.

### Estados registrados no SQLite

| Estado | Significado no código atual |
| --- | --- |
| `coletada` | Vaga registrada e disponível para triagem. |
| `descartada` | Vaga barrada pelo pré-filtro ou com nota abaixo de 7. |
| `aprovada` | Vaga aprovada na triagem, com caminho do PDF gravado. |
| `revisao_pendente` | Prévia salva e vaga encaminhada para revisão pelo fluxo de candidatura. |
| `candidatada` | Estado atribuído no modo de envio automático após o clique final ou quando o código interpreta a ausência de campos como candidatura direta. A confirmação do portal ainda precisa ser verificada. |

## Ambiente local

O ambiente virtual do workspace usa Python 3.14. Num ambiente novo no Windows, execute os comandos a partir da raiz do projeto.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pip install pydantic psutil
.\venv\Scripts\python.exe -m playwright install chromium
```

O comando adicional instala dependências usadas diretamente pelo código. `pydantic` é importado na triagem e na candidatura. `psutil` é usado pelo watchdog. Ambas estão presentes no ambiente virtual atual e faltam como declarações diretas em `requirements.txt`.

| Configuração | Uso |
| --- | --- |
| `GEMINI_API_KEY` | Chave do Gemini, necessária para triagem e candidatura. Configure em um `.env` local. |
| `HEADLESS` | Com `true`, os contextos dos portais rodam sem janela. O padrão é `false`. O login manual abre uma janela e a geração de PDF usa Chromium sem janela. |
| `CHROMIUM_EXECUTABLE_PATH` | Caminho opcional para um Chromium existente nos contextos dos portais. |
| `AUTO_SUBMIT` | Padrão `false`. Controla o clique final separado e a marcação de envio automático. O botão inicial de candidatura é clicado antes dessa etapa e, dependendo do portal, pode concluir uma candidatura direta. |
| `profile/master_profile.json` | Perfil usado na triagem e na adaptação, com dados pessoais, resumos, experiências, projetos e competências. |
| `profile/template_cv.html` | Layout Jinja2 do currículo. |

### Comandos do CLI

| Comando | Efeito |
| --- | --- |
| `python src/auth_helper.py catho` | Abre o login manual e salva a sessão após pressionar Enter no terminal. |
| `python src/auth_helper.py infojobs` | Abre o login manual e salva a sessão após pressionar Enter no terminal. |
| `python src/main.py coletar` | Coleta vagas dos dois portais e grava novas URLs no SQLite. |
| `python src/main.py triagem` | Avalia vagas coletadas e gera currículos para as aprovadas. |
| `python src/main.py aplicar` | Interage com os portais ou formulários externos para processar até cinco vagas aprovadas. Inclui o clique inicial descrito acima. |
| `python src/main.py tudo` | Executa coleta, triagem e candidatura. É o modo padrão sem argumento. |
| `python src/main.py reset` | Volta as vagas descartadas para `coletada`. |
| `python src/main.py reset-aplicar` | Volta as vagas com revisão pendente para `aprovada`. |
| `python src/main.py limpar-cache` | Apaga as respostas em cache e devolve vagas aprovadas ou em revisão para a triagem. |
| `python run_watchdog.py <modo>` | Executa o modo escolhido sob supervisão. Sem argumento, o modo é `tudo`. |

Os comandos da tabela pressupõem que `python` aponta para o ambiente virtual. Para conferir apenas os resultados da busca e os currículos, execute `coletar` e `triagem` separadamente. A triagem envia o perfil completo e dados da vaga ao Gemini. O preenchimento também envia os campos identificados e inclui respostas em cache quando disponíveis. Trate o perfil real, `.env`, os estados de sessão, o banco, os PDFs e as capturas como arquivos privados.

## Diagnóstico em 02/12/2026

| Portal | Coletadas aguardando triagem | Aprovadas | Descartadas | Total |
| --- | ---: | ---: | ---: | ---: |
| Catho | 35 | 24 | 43 | 102 |
| InfoJobs | 39 | 12 | 62 | 113 |
| **Total** | **74** | **36** | **105** | **215** |

O banco aponta para 36 PDFs acessíveis. O diretório contém 39 PDFs e 7 imagens de prévia. O SQLite tem zero registros nos estados `revisao_pendente` e `candidatada`, e o cache de respostas está vazio. As prévias mostram que a etapa de captura já produziu arquivos, mas o banco atual não permite confirmar o resultado dessas tentativas nos portais.

O código Python foi analisado e os pontos de entrada foram importados no ambiente virtual. O diagnóstico usou o SQLite em modo somente leitura e arquivos já presentes. A coleta real, o Gemini e a candidatura nos portais ainda precisam de validação específica para esta avaliação. `Dockerfile` e `docker-compose.yml` estão vazios.

## Fases de desenvolvimento

| Fase | Situação | Critério para concluir |
| --- | --- | --- |
| 1. Fundação e coleta | Implementada no ambiente local | Registrar vagas de ambos os portais e deduplicar por URL. |
| 2. Triagem e currículos | Implementada no ambiente local | Aplicar a nota de corte, persistir a decisão e disponibilizar o PDF das vagas aprovadas. |
| **3. Candidatura assistida e validação do MVP** | **Fase atual** | Revisar o currículo e as respostas antes de qualquer envio. Registrar confirmação, erro ou situação incerta com evidência e testar a retomada sem duplicar candidaturas. |
| 4. Operação recorrente | Planejada | Reproduzir a instalação, validar recuperação e conseguir acompanhar por execução o que foi coletado, triado, revisado e confirmado. |

## Melhorias prioritárias

| Prioridade | Mudança sugerida | Como verificar |
| --- | --- | --- |
| P0 | Criar um modo de revisão que gere a prévia local ou abra o anúncio sem acionar controles do portal capazes de enviar ou anexar dados. Exigir aprovação explícita antes da interação que pode efetivar a candidatura. | Simular candidatura direta, questionário interno e formulário externo com páginas de teste. No modo de revisão, nenhuma ação de envio ou upload deve ocorrer. |
| P0 | Registrar `candidatada` somente com confirmação verificável do portal. Gravar tentativas separadamente e tratar falhas e resultados incertos antes de permitir uma nova tentativa da mesma vaga. | Simular erro, confirmação tardia e queda após o clique. Ao reiniciar, uma tentativa incerta vai para revisão e uma confirmação anterior impede reenvio. |
| P0 | Reduzir os dados enviados ao Gemini ao necessário para cada etapa. Validar campos e ações sugeridos pelo modelo, manter respostas novas sujeitas a revisão e habilitar escape automático no template HTML. | Conferir com dados fictícios que campos pessoais desnecessários ficam fora das requisições e que conteúdo do anúncio ou da resposta do modelo é tratado como texto no PDF. |
| P1 | Declarar `pydantic` e `psutil`, adicionar `.env.example` e `.gitignore`, usar caminhos relativos para PDFs com compatibilidade para os registros atuais e limitar `resumo.py` a uma lista explícita de arquivos compartilháveis. | Instalar em um ambiente novo, mover uma cópia do projeto e gerar um resumo que exclua segredos, sessões, perfil real e o próprio arquivo de saída. |
| P1 | Tratar erros de triagem por vaga e reservar a interrupção do lote para falhas gerais, como cota indisponível. Validar notas no intervalo de 0 a 10 e revisar exemplos de aprovação e descarte. | Uma vaga com dados inválidos fica identificada para revisão e as demais seguem. Uma amostra de vagas permite medir erros de aderência e conferir se os currículos preservam os fatos do perfil. |
| P2 | Adicionar logs por execução e por vaga, limites de tempo, testes locais e empacotamento Docker quando houver necessidade de execução recorrente. | Recriar o ambiente a partir das instruções e acompanhar um lote de teste do início ao fim, incluindo expiração de sessão e retomada. |
