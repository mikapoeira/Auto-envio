import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from dotenv import load_dotenv
from google import genai
from google.genai import types
from playwright.async_api import async_playwright, BrowserContext, Page
from pydantic import BaseModel, Field

from database import get_connection, buscar_resposta_cache
from session_manager import criar_contexto_portal, pausa_humana, AUTH_DIR

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
PROFILE_PATH = BASE_DIR / "profile" / "master_profile.json"
PREVIEW_DIR = BASE_DIR / "output" / "previews"

MODELOS_FALLBACK = [
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.5-flash",
]

PLACEHOLDERS_IGNORADOS = {
    "escreva a sua resposta aqui",
    "digite sua resposta",
    "digite aqui",
    "selecione",
    "selecione uma opção",
    "sua resposta",
}


class AcaoFormulario(BaseModel):
    bot_id: str = Field(description="O atributo data-bot-id exato do elemento a ser preenchido.")
    acao: str = Field(description="Tipo de ação: 'fill' (texto/número), 'select' (dropdown), 'click' (radio/checkbox/botão) ou 'upload' (arquivo PDF).")
    valor: str = Field(description="Texto a digitar, opção a selecionar ou 'CV_PDF' caso seja upload de currículo.")
    pergunta_identificada: str = Field(description="Enunciado real e completo da pergunta associada a este campo.")


class PlanoPreenchimento(BaseModel):
    acoes: List[AcaoFormulario]
    botao_submit_id: Optional[str] = Field(
        default=None,
        description="O data-bot-id do botão final de conclusão/envio do formulário (ex: CONCLUIR CANDIDATURA, Enviar meu currículo)."
    )


def salvar_resposta_cache(pergunta: str, resposta: str, origem: str = "llm") -> None:
    """Armazena no SQLite respostas geradas apenas quando o enunciado da pergunta for válido."""
    chave = pergunta.strip().lower()
    if not chave or not resposta or len(chave) < 12 or chave in PLACEHOLDERS_IGNORADOS:
        return
    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO respostas_cache (pergunta_normalizada, resposta, origem)
            VALUES (?, ?, ?)
            """,
            (chave, resposta.strip(), origem),
        )


async def fechar_banners_cookies(page: Page) -> None:
    """Aceita ou remove overlays de consentimento de cookies que interceptam cliques."""
    seletores_cookies = [
        "#didomi-notice-agree-button",
        "button:has-text('Concordar e fechar')",
        "button:has-text('Aceitar todos')",
        "button:has-text('Aceitar cookies')",
        "button:has-text('Entendi')",
    ]
    for seletor in seletores_cookies:
        try:
            btn = page.locator(seletor).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(timeout=2000)
                await asyncio.sleep(0.5)
                break
        except Exception:
            continue

    await page.evaluate(
        """() => {
            const didomi = document.getElementById('didomi-host');
            if (didomi) didomi.remove();
            document.querySelectorAll('[class*="cookie-banner"], [id*="cookie"]').forEach(el => {
                if (window.getComputedStyle(el).position === 'fixed') el.remove();
            });
        }"""
    )


async def mapear_campos_visiveis(page: Page) -> List[Dict[str, Any]]:
    """
    Extrai elementos interativos de questionários internos e externos,
    reconstruindo o enunciado real da pergunta mesmo quando está em divs irmãs sem <label>.
    """
    script_mapeamento = """
    () => {
        const containerAlvo = document.querySelector(
            '#form-apply-kq, #divKillerQuestions, [data-content-popup] form, [role="dialog"] form, .modal.show form'
        ) || document.querySelector(
            '[data-content-popup], [role="dialog"], .modal.show'
        );
        const escopo = containerAlvo || document.querySelector('main') || document.body;
        const elementos = Array.from(escopo.querySelectorAll('input, select, textarea, button, a[role="button"]'));
        const mapa = [];
        let contador = 1;

        function extrairEnunciadoPergunta(el, raiz, labelAssociado) {
            const containerExplicito = el.closest('[data-input-container], .field_checkbox, .field_textarea, .form-group, fieldset');
            if (containerExplicito) {
                const candidatos = Array.from(containerExplicito.querySelectorAll('label, legend, .font-weight-bold, .t4'));
                const titulo = candidatos.find(c => c !== labelAssociado && !c.classList.contains('radiocheck_box'));
                if (titulo && titulo.innerText.trim().length > 4) {
                    return titulo.innerText.trim();
                }
            }

            let atual = el;
            for (let nivel = 0; nivel < 4; nivel++) {
                const pai = atual.parentElement;
                if (!pai || pai === raiz || pai.tagName === 'FORM') break;

                let irmao = pai.previousElementSibling;
                while (irmao) {
                    const contemCampo = irmao.querySelector('input, select, textarea');
                    const isHiddenOuValidacao = irmao.tagName === 'INPUT' || irmao.hasAttribute('data-valmsg-for');
                    if (!contemCampo && !isHiddenOuValidacao) {
                        const txt = irmao.innerText ? irmao.innerText.trim() : '';
                        if (txt.length > 4) {
                            return txt;
                        }
                    }
                    irmao = irmao.previousElementSibling;
                }
                atual = pai;
            }

            return '';
        }

        for (const el of elementos) {
            if (el.closest('header, nav, footer, template, .modal:not(.show)')) continue;
            if (el.hasAttribute('data-modal-close') || el.classList.contains('button_close')) continue;

            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            const isFile = el.type === 'file';
            const isCheckOrRadio = el.type === 'radio' || el.type === 'checkbox';

            let labelAssociado = null;
            if (el.id) {
                labelAssociado = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
            }
            if (!labelAssociado) {
                labelAssociado = el.closest('label');
            }

            const labelVisivel = labelAssociado && labelAssociado.getBoundingClientRect().width > 0;
            const visivel = isFile
                || (isCheckOrRadio && labelVisivel)
                || (style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0);

            if (!visivel || el.disabled || el.type === 'hidden' || el.type === 'search') continue;

            let textoOpcao = labelAssociado ? labelAssociado.innerText.trim() : '';
            if (!textoOpcao) {
                textoOpcao = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.innerText?.trim() || el.name || '';
            }

            const enunciadoPergunta = extrairEnunciadoPergunta(el, escopo, labelAssociado);
            const labelCompleto = (enunciadoPergunta && enunciadoPergunta !== textoOpcao)
                ? `Pergunta: ${enunciadoPergunta} | Campo/Opção: ${textoOpcao}`
                : textoOpcao;

            const labelLower = labelCompleto.toLowerCase();
            if (['buscar', 'pesquisar', 'compartilhar', 'imprimir', 'denunciar', 'salvar vaga', 'envio turbo', 'abandonar', 'fechar'].some(t => labelLower.includes(t))) {
                continue;
            }

            const botId = `bot-field-${contador++}`;
            el.setAttribute('data-bot-id', botId);

            let opcoes = [];
            if (el.tagName === 'SELECT') {
                opcoes = Array.from(el.options).map(o => o.text.trim()).filter(t => t);
            }

            mapa.push({
                bot_id: botId,
                tag: el.tagName.toLowerCase(),
                type: el.type || '',
                name: el.name || '',
                pergunta: (enunciadoPergunta || textoOpcao).replace(/\\s+/g, ' ').slice(0, 300),
                label: labelCompleto.replace(/\\s+/g, ' ').slice(0, 300),
                value_atual: el.value || '',
                required: el.required || false,
                opcoes: opcoes.slice(0, 30)
            });
        }
        return mapa;
    }
    """
    return await page.evaluate(script_mapeamento)


def gerar_plano_preenchimento(
    client: genai.Client,
    perfil: dict,
    vaga: dict,
    campos_dom: List[Dict[str, Any]],
) -> PlanoPreenchimento:
    """Consulta a LLM com fallback automático de modelos para mapear os campos do formulário."""
    for campo in campos_dom:
        chave_busca = (campo.get("pergunta") or "").strip().lower()
        if chave_busca and len(chave_busca) >= 12 and chave_busca not in PLACEHOLDERS_IGNORADOS:
            cache = buscar_resposta_cache(chave_busca)
            if cache:
                campo["resposta_sugerida_cache"] = cache

    data_hoje = datetime.now().strftime("%d/%m/%Y")
    prompt = f"""
    DATA ATUAL DO SISTEMA: {data_hoje}. Considere esta data como o presente real.
    Você é um assistente de automação preenchendo um formulário de candidatura a emprego.
    Leia atentamente o campo 'pergunta' de cada elemento detectado e responda diretamente ao que foi perguntado usando exclusivamente os dados reais do perfil do candidato.

    REGRAS OBRIGATÓRIAS:
    1. Responda TODOS os campos de entrada obrigatórios ou perguntas abertas ('textarea', 'input', 'select', 'radio') presentes no formulário. Nunca deixe uma pergunta aberta sem resposta.
    2. NUNCA responda com o nome completo ou URL do LinkedIn do candidato a menos que a pergunta peça explicitamente por nome ou LinkedIn.
    3. Para perguntas de múltipla escolha (type='radio' agrupadas pelo mesmo 'name'), selecione APENAS UMA opção usando acao='click' no bot_id da opção escolhida.
    4. Para campos <select>, o 'valor' DEVE corresponder exatamente a uma das strings listadas em 'opcoes'.
    5. Para campos de upload de currículo (type='file'), defina acao='upload' e valor='CV_PDF'.
    6. Respeite formatos solicitados no enunciado (ex: se pedir previsão de término da faculdade em 'MM/AAAA', responda '12/2026').
    7. Preencha 'pergunta_identificada' com o enunciado exato da pergunta (nunca com o placeholder genérico).
    8. Identifique o botão final de envio do questionário (ex: 'Enviar meu currículo', 'CONCLUIR CANDIDATURA') e preencha 'botao_submit_id' com o 'bot_id' dele.

    PERFIL DO CANDIDATO:
    {json.dumps(perfil, ensure_ascii=False)}

    VAGA ALVO:
    Título: {vaga['titulo']}
    Empresa: {vaga['empresa']}
    Resumo da Descrição: {vaga['descricao'][:2500]}

    CAMPOS INTERATIVOS DETECTADOS NA TELA:
    {json.dumps(campos_dom, ensure_ascii=False)}
    """

    ultimo_erro = None
    for modelo in MODELOS_FALLBACK:
        try:
            response = client.models.generate_content(
                model=modelo,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=PlanoPreenchimento,
                    temperature=0.1,
                ),
            )
            return PlanoPreenchimento.model_validate_json(response.text)
        except Exception as e:
            ultimo_erro = e
            if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                print(f"[AVISO] Cota atingida no modelo '{modelo}'. Alternando para modelo de contingência...")
                continue
            raise e

    raise RuntimeError(f"Todos os modelos de fallback atingiram limite de cota: {ultimo_erro}")


async def executar_acoes_dom(page: Page, plano: PlanoPreenchimento, caminho_pdf: Optional[str]) -> None:
    """Executa no navegador as ações planejadas pela LLM, incluindo controles customizados."""
    for item in plano.acoes:
        locator = page.locator(f"[data-bot-id='{item.bot_id}']").first
        if await locator.count() == 0:
            continue

        try:
            await locator.scroll_into_view_if_needed()

            if item.acao == "fill":
                await locator.fill(item.valor)
                salvar_resposta_cache(item.pergunta_identificada, item.valor)
            elif item.acao == "select":
                await locator.select_option(label=item.valor)
            elif item.acao == "click":
                await locator.click(force=True)
                salvar_resposta_cache(item.pergunta_identificada, item.valor)
            elif item.acao == "upload" and caminho_pdf and Path(caminho_pdf).exists():
                await locator.set_input_files(caminho_pdf)

            await pausa_humana(0.6, 1.3)
        except Exception as e:
            print(f"[AVISO] Falha ao executar ação '{item.acao}' no campo {item.bot_id} ({item.pergunta_identificada}): {e}")


async def acionar_botao_candidatura(context: BrowserContext, page: Page, portal: str) -> tuple[Page, str]:
    """
    Remove bloqueios visuais, localiza e clica no botão principal de candidatura da Catho ou InfoJobs.
    Aguarda a abertura de modais de questionário ou redirecionamentos externos.
    """
    await fechar_banners_cookies(page)

    seletores_botao = [
        "a.js_btApplyVacancy",
        "#form-apply-simple button[data-apply='normal']",
        "button[data-apply='normal']",
        "button:has-text('Quero me candidatar')",
        "button:has-text('Candidatar-me')",
        "a:has-text('Candidatar-me')",
        "button:has-text('Enviar currículo')",
        "a:has-text('Enviar currículo')",
    ]

    botao_alvo = None
    for seletor in seletores_botao:
        loc = page.locator(seletor).first
        if await loc.count() > 0:
            botao_alvo = loc
            break

    if not botao_alvo:
        return page, "botao_nao_encontrado"

    await botao_alvo.scroll_into_view_if_needed()
    await pausa_humana(0.5, 1.0)

    paginas_antes = len(context.pages)
    await botao_alvo.click(force=True)

    try:
        await page.wait_for_selector(
            "#form-apply-kq, #divKillerQuestions, [data-content-popup], form[id*='question'], [role='dialog']",
            timeout=5000,
        )
    except Exception:
        await pausa_humana(3.0, 4.5)

    if len(context.pages) > paginas_antes:
        nova_pagina = context.pages[-1]
        await nova_pagina.wait_for_load_state("domcontentloaded")
        await fechar_banners_cookies(nova_pagina)
        return nova_pagina, "externo"

    url_atual = page.url.lower()
    if portal not in url_atual:
        return page, "externo"

    return page, "interno"


async def processar_candidaturas_aprovadas(limite_execucao: int = 5) -> None:
    """Processa vagas com status 'aprovada' respeitando a trava AUTO_SUBMIT."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("[ERRO] GEMINI_API_KEY não encontrada no .env.")
        return

    auto_submit = os.getenv("AUTO_SUBMIT", "false").strip().lower() == "true"
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(api_version="v1beta"))

    with open(PROFILE_PATH, "r", encoding="utf-8") as f:
        perfil = json.load(f)

    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)

    with get_connection() as conn:
        vagas = conn.execute(
            """
            SELECT id, portal, url, titulo, empresa, descricao, caminho_curriculo_pdf
            FROM vagas
            WHERE status = 'aprovada'
            ORDER BY score_aderencia DESC
            LIMIT ?
            """,
            (limite_execucao,),
        ).fetchall()

    if not vagas:
        print("[INFO] Nenhuma vaga com status 'aprovada' aguardando candidatura.")
        return

    print(f"[INFO] Processando {len(vagas)} candidaturas aprovadas (AUTO_SUBMIT={auto_submit})...\n")

    async with async_playwright() as p:
        contextos: Dict[str, BrowserContext] = {}

        for row in vagas:
            vaga = dict(row)
            portal = vaga["portal"]

            if portal not in contextos:
                contextos[portal] = await criar_contexto_portal(p, portal)

            ctx = contextos[portal]
            page = await ctx.new_page()

            try:
                print(f"[INFO] Acessando vaga ID {vaga['id']}: {vaga['titulo']} ({vaga['empresa']})")
                await page.goto(vaga["url"], wait_until="domcontentloaded")
                await pausa_humana(2.5, 4.0)

                pagina_form, tipo_fluxo = await acionar_botao_candidatura(ctx, page, portal)
                print(f"[INFO] Fluxo detectado para vaga ID {vaga['id']}: {tipo_fluxo} | URL: {pagina_form.url}")

                if tipo_fluxo == "botao_nao_encontrado":
                    print(f"[AVISO] Botão de candidatura não localizado ou vaga já candidatada: {vaga['url']}")
                    await page.close()
                    continue

                campos_dom = await mapear_campos_visiveis(pagina_form)
                campos_entrada = [c for c in campos_dom if c["tag"] in ("input", "select", "textarea")]
                plano = None

                if campos_entrada:
                    print(f"[INFO] {len(campos_entrada)} campos detectados. Perguntas extraídas:")
                    for c in campos_entrada:
                        print(f"       - [{c['bot_id']}] {c['pergunta']}")
                    plano = gerar_plano_preenchimento(client, perfil, vaga, campos_dom)
                    await executar_acoes_dom(pagina_form, plano, vaga["caminho_curriculo_pdf"])
                    await asyncio.sleep(2)
                else:
                    print("[INFO] Nenhum questionário adicional detectado na tela.")

                preview_path = PREVIEW_DIR / f"preview_vaga_{vaga['id']}.png"
                await pagina_form.screenshot(path=str(preview_path), full_page=True)
                print(f"[SUCESSO] Screenshot de verificação salvo em: {preview_path}")

                novo_status = "revisao_pendente"
                if auto_submit:
                    if plano and plano.botao_submit_id:
                        btn_final = pagina_form.locator(f"[data-bot-id='{plano.botao_submit_id}']").first
                        if await btn_final.count() > 0:
                            await btn_final.scroll_into_view_if_needed()
                            await btn_final.click(force=True)
                            await pausa_humana(3.0, 5.0)
                            novo_status = "candidatada"
                            print(f"[SUCESSO] Candidatura submetida automaticamente para vaga ID {vaga['id']}!")
                    elif not campos_entrada:
                        novo_status = "candidatada"
                        print(f"[SUCESSO] Candidatura direta concluída para vaga ID {vaga['id']}!")

                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE vagas
                        SET tipo_candidatura = ?,
                            status = ?,
                            atualizado_em = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (tipo_fluxo, novo_status, vaga["id"]),
                    )

                if pagina_form != page:
                    await pagina_form.close()
                await page.close()

            except Exception as e:
                print(f"[ERRO] Falha durante candidatura da vaga ID {vaga['id']}: {e}")
                await page.close()

        for portal_nome, ctx in contextos.items():
            await ctx.storage_state(path=str(AUTH_DIR / f"{portal_nome}.json"))
            await ctx.browser.close()