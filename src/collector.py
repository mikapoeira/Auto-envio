import os
import re
import unicodedata
import urllib.parse
from typing import List
from playwright.async_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from database import salvar_vaga
from session_manager import criar_contexto_portal, pausa_humana, AUTH_DIR


TIMEOUT_NAVEGACAO_MS = 15_000
LIMITE_POR_BUSCA_PADRAO = 30
MAX_PASSOS_LISTAGEM = 60
ESPERA_NOVOS_LINKS_MS = 2_500
LINKS_INFOJOBS = "a[href*='/vaga-de-']"
LINKS_CATHO = "a[href*='/vagas/']"
CONTROLE_PAGINACAO = re.compile(
    r"^(?:carregar mais(?: vagas)?|ver mais vagas|mostrar mais(?: vagas)?|pr[oó]xima(?: p[aá]gina)?)$",
    re.IGNORECASE,
)


def gerar_slug_url(texto: str) -> str:
    """Converte termos de busca em slugs sem acentos para URLs amigáveis (SEO)."""
    normalizado = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    limpo = re.sub(r"[^\w\s-]", "", normalizado).strip().lower()
    return re.sub(r"[-\s]+", "-", limpo)


async def validar_sessao_ativa(page: Page, portal: str) -> bool:
    """Verifica se os cookies carregados mantiveram o usuário autenticado no portal."""
    url_atual = page.url.lower()
    if any(termo in url_atual for termo in ["signin", "login", "entrar", "account/login"]):
        print(f"[ERRO] Sessão expirada ou inválida para o portal: {portal}. Execute auth_helper.py novamente.")
        return False
    return True


async def navegar_coleta(page: Page, portal: str, url: str) -> bool:
    """Ignora páginas indisponíveis e propaga erros que não sejam de navegação."""
    try:
        resposta = await page.goto(
            url, wait_until="domcontentloaded", timeout=TIMEOUT_NAVEGACAO_MS
        )
    except PlaywrightTimeoutError:
        print(f"[AVISO] [{portal}] Tempo esgotado ao abrir: {url}")
        return False
    except PlaywrightError as erro:
        falha_rede = re.search(r"net::ERR_[A-Z0-9_]+", str(erro))
        if not falha_rede:
            raise
        print(f"[AVISO] [{portal}] {falha_rede.group()} ao abrir: {url}")
        return False

    if resposta is not None and not resposta.ok:
        print(f"[AVISO] [{portal}] HTTP {resposta.status} ao abrir: {url}")
        return False
    return True


async def carregar_urls_vagas(
    page: Page, portal: str, urls_processadas: set[str], limite: int, rotulo: str
) -> list[str]:
    if portal == "catho":
        dominio, seletor = "catho.com.br", LINKS_CATHO
        caminho_vaga = re.compile(r"/vagas/[^/]+/\d+/?$")
    else:
        dominio, seletor = "infojobs.com.br", LINKS_INFOJOBS
        caminho_vaga = re.compile(r"/vaga-de-[^/]+__\d+\.aspx$", re.IGNORECASE)

    base = f"https://www.{dominio}"
    links = page.locator(seletor)
    urls: dict[str, None] = {}
    rodadas_sem_novos = 0
    for passo in range(MAX_PASSOS_LISTAGEM + 1):
        hrefs = await links.evaluate_all("(links) => links.map(link => link.getAttribute('href'))")
        quantidade_anterior = len(urls)
        for href in hrefs:
            if not href:
                continue
            destino = urllib.parse.urlsplit(urllib.parse.urljoin(base, href))
            if destino.hostname not in (dominio, f"www.{dominio}") or not caminho_vaga.fullmatch(destino.path):
                continue
            url = f"{base}{destino.path}"
            if url not in urls_processadas:
                urls.setdefault(url, None)
            if len(urls) == limite:
                break

        novas = len(urls) - quantidade_anterior
        if novas:
            print(f"[INFO] [{rotulo}] Listagem {passo + 1}: +{novas} URLs, {len(urls)} no total.")
            rodadas_sem_novos = 0
        if len(urls) >= limite or passo == MAX_PASSOS_LISTAGEM:
            break

        moveu = await page.evaluate(
            """(seletor) => {
                let area = document.querySelector(seletor)?.parentElement;
                while (area && area !== document.body) {
                    if (/(auto|scroll)/.test(getComputedStyle(area).overflowY)
                        && area.scrollHeight > area.clientHeight) break;
                    area = area.parentElement;
                }
                if (!area || area === document.body) area = document.scrollingElement;
                const topo = area.scrollTop;
                area.scrollBy({top: Math.max(240, area.clientHeight * 0.8), behavior: 'instant'});
                return area.scrollTop > topo;
            }""",
            seletor,
        )
        if moveu:
            await page.wait_for_timeout(300)
            continue

        controles = page.get_by_role("button", name=CONTROLE_PAGINACAO).or_(
            page.get_by_role("link", name=CONTROLE_PAGINACAO)
        ).or_(page.locator("a[rel~='next']"))
        if portal == "catho":
            pagina = urllib.parse.parse_qs(urllib.parse.urlsplit(page.url).query).get("page", ["1"])[0]
            if pagina.isdecimal():
                proxima = int(pagina) + 1
                controles = controles.or_(page.locator(f"a[href*='page={proxima}']").and_(
                    page.get_by_role("link", name=str(proxima), exact=True)
                ))
        for controle in await controles.all():
            if await controle.is_visible() and await controle.is_enabled():
                try:
                    await controle.click(timeout=ESPERA_NOVOS_LINKS_MS)
                except PlaywrightTimeoutError:
                    pass
                break

        try:
            await page.wait_for_function(
                """({seletor, anteriores}) => {
                    const vistos = new Set(anteriores);
                    return Array.from(document.querySelectorAll(seletor))
                        .some(link => !vistos.has(link.getAttribute('href')));
                }""",
                arg={"seletor": seletor, "anteriores": hrefs},
                timeout=ESPERA_NOVOS_LINKS_MS,
            )
        except PlaywrightTimeoutError:
            rodadas_sem_novos += 1
            if rodadas_sem_novos >= 2:
                break

    return list(urls)


async def ler_localidade_infojobs(page: Page) -> tuple[list[str], str]:
    """Lê a localização e a modalidade do anúncio, apartadas das recomendações."""
    dados = await page.evaluate(
        """() => {
            const anuncios = [...document.querySelectorAll('script[type="application/ld+json"]')]
                .flatMap(script => {
                    try {
                        const json = JSON.parse(script.textContent);
                        return json?.['@graph'] || json || [];
                    } catch {
                        return [];
                    }
                }).filter(item => [item?.['@type']].flat().includes('JobPosting'));
            const enderecos = anuncios.flatMap(item => [item.jobLocation].flat())
                .map(local => local?.address).filter(endereco => endereco?.addressLocality && endereco?.addressRegion);
            const modalidade = [...document.querySelectorAll(
                '.js_applyVacancyHidden.js_visibleWhileKillers .text-medium.small.font-weight-bold'
            )].map(el => el.innerText.trim()).find(texto => /^(home office|remoto|presencial|h[íi]brido)$/i.test(texto));
            return {
                enderecos: enderecos.map(endereco => [endereco.addressLocality, endereco.addressRegion]),
                modalidade: modalidade || (anuncios.some(item => item.jobLocationType === 'TELECOMMUTE') ? 'Home office' : ''),
                titulo: document.title,
            };
        }"""
    )
    localidades = [f"{cidade.strip()} - {uf.strip()}" for cidade, uf in dados["enderecos"]]
    if not localidades:
        titulo = re.sub(r"\s*\|\s*InfoJobs\s*$", "", dados["titulo"], flags=re.IGNORECASE)
        trecho_local = re.split(r"\s+em\s+", titulo, flags=re.IGNORECASE)
        if len(trecho_local) > 1:
            local = re.fullmatch(r"(.+?)\s*,?\s*[-/]\s*([A-Z]{2})", trecho_local[-1])
            if local:
                localidades.append(f"{local[1].strip()} - {local[2]}")
    return localidades, dados["modalidade"]


async def coletar_infojobs(
    page: Page, palavras_chave: List[str], limite_por_url: int = LIMITE_POR_BUSCA_PADRAO
) -> int:
    """Busca vagas no InfoJobs filtrando nativamente por São Paulo - SP e Home Office."""
    novas_vagas = 0

    urls_processadas = set()
    if not await navegar_coleta(page, "InfoJobs", "https://www.infojobs.com.br/Candidate/Default.aspx"):
        return 0
    await pausa_humana(2.0, 3.5)

    if not await validar_sessao_ativa(page, "infojobs"):
        return 0

    for termo in palavras_chave:
        slug = gerar_slug_url(termo)

        rotas_busca = [
            ("SP Capital", f"https://www.infojobs.com.br/vagas-de-emprego-{slug}-em-sao-paulo,-sp.aspx"),
            ("Home Office", f"https://www.infojobs.com.br/vagas-de-emprego-{slug}-trabalho-home-office.aspx"),
        ]

        for filtro_nome, url_busca in rotas_busca:
            print(f"[INFO] [InfoJobs | {filtro_nome}] Buscando: '{termo}'")
            if not await navegar_coleta(page, "InfoJobs", url_busca):
                continue
            await pausa_humana(2.5, 4.0)

            urls_vagas = await carregar_urls_vagas(
                page, "infojobs", urls_processadas, limite_por_url, f"InfoJobs | {filtro_nome} | {termo}"
            )

            print(f"[INFO] [InfoJobs | {filtro_nome}] {len(urls_vagas)} URLs extraídas para '{termo}'.")

            fora_do_filtro = 0
            for url_vaga in urls_vagas:
                try:
                    if not await navegar_coleta(page, "InfoJobs", url_vaga):
                        continue
                    await pausa_humana(2.0, 3.2)

                    localidades, modalidade = await ler_localidade_infojobs(page)
                    if filtro_nome == "SP Capital":
                        corresponde_ao_filtro = any(gerar_slug_url(local) == "sao-paulo-sp" for local in localidades)
                    else:
                        corresponde_ao_filtro = gerar_slug_url(modalidade) in {"home-office", "remoto"}
                    if not corresponde_ao_filtro:
                        fora_do_filtro += 1
                        continue

                    titulo_el = page.locator("h1, h2").first
                    titulo = (await titulo_el.inner_text()).strip() if await titulo_el.count() > 0 else "Título não identificado"

                    empresa_el = page.locator("[class*='company'], [data-testid*='company'], .h4").first
                    empresa = (await empresa_el.inner_text()).strip() if await empresa_el.count() > 0 else "Confidencial"

                    corpo_el = page.locator("main, article, [class*='description']").first
                    descricao = (await corpo_el.inner_text()).strip() if await corpo_el.count() > 0 else ""

                    if not descricao:
                        continue
                    metadados = [
                        f"Localidade anunciada: {', '.join(localidades) or 'Não informada'}",
                        f"Modalidade anunciada: {modalidade or 'Não informada'}",
                    ]
                    descricao = "\n".join([*metadados, "", descricao])

                    vaga_nova = salvar_vaga("infojobs", url_vaga, titulo, empresa, descricao)
                    urls_processadas.add(url_vaga)
                    if vaga_nova:
                        novas_vagas += 1
                        print(f"[SUCESSO] [InfoJobs] Vaga salva: {titulo} | {empresa}")

                except Exception as e:
                    print(f"[AVISO] [InfoJobs] Falha ao processar vaga {url_vaga}: {e}")

            if fora_do_filtro:
                print(f"[INFO] [InfoJobs | {filtro_nome}] {fora_do_filtro} vagas ignoradas por localidade ou modalidade.")

    return novas_vagas


async def coletar_catho(
    page: Page, palavras_chave: List[str], limite_por_url: int = LIMITE_POR_BUSCA_PADRAO
) -> int:
    """Busca vagas na Catho filtrando nativamente por São Paulo - SP e Home Office."""
    novas_vagas = 0

    urls_processadas = set()
    if not await navegar_coleta(page, "Catho", "https://www.catho.com.br/area-candidato/"):
        return 0
    await pausa_humana(2.0, 3.5)

    if not await validar_sessao_ativa(page, "catho"):
        return 0

    for termo in palavras_chave:
        slug = gerar_slug_url(termo)

        rotas_busca = [
            ("SP Capital", f"https://www.catho.com.br/vagas/{slug}/sao-paulo-sp/"),
            ("Home Office", f"https://www.catho.com.br/vagas/{slug}/home-office/"),
        ]

        for filtro_nome, url_busca in rotas_busca:
            print(f"[INFO] [Catho | {filtro_nome}] Buscando: '{termo}'")
            if not await navegar_coleta(page, "Catho", url_busca):
                continue
            await pausa_humana(2.5, 4.5)

            urls_vagas = await carregar_urls_vagas(
                page, "catho", urls_processadas, limite_por_url, f"Catho | {filtro_nome} | {termo}"
            )

            print(f"[INFO] [Catho | {filtro_nome}] {len(urls_vagas)} URLs extraídas para '{termo}'.")

            for url_vaga in urls_vagas:
                try:
                    if not await navegar_coleta(page, "Catho", url_vaga):
                        continue
                    await pausa_humana(2.2, 3.8)

                    titulo_el = page.locator("h1").first
                    titulo = (await titulo_el.inner_text()).strip() if await titulo_el.count() > 0 else "Título não identificado"

                    empresa_el = page.locator("[class*='company'], [data-testid*='company-name']").first
                    empresa_raw = (await empresa_el.inner_text()).strip() if await empresa_el.count() > 0 else "Empresa Confidencial"
                    empresa = empresa_raw.split("\n")[-1].strip()

                    corpo_el = page.locator("main, article, [class*='job-description']").first
                    descricao = (await corpo_el.inner_text()).strip() if await corpo_el.count() > 0 else ""

                    if not descricao:
                        continue

                    vaga_nova = salvar_vaga("catho", url_vaga, titulo, empresa, descricao)
                    urls_processadas.add(url_vaga)
                    if vaga_nova:
                        novas_vagas += 1
                        print(f"[SUCESSO] [Catho] Vaga salva: {titulo} | {empresa}")

                except Exception as e:
                    print(f"[AVISO] [Catho] Falha ao processar vaga {url_vaga}: {e}")

    return novas_vagas


async def executar_coleta(palavras_chave: List[str]) -> None:
    """Orquestra a coleta nos portais configurados e renova os cookies de sessão."""
    try:
        limite = int(os.getenv("COLETA_LIMITE_POR_BUSCA", str(LIMITE_POR_BUSCA_PADRAO)))
        if limite < 1:
            raise ValueError
    except ValueError:
        print(f"[AVISO] COLETA_LIMITE_POR_BUSCA inválido. Usando {LIMITE_POR_BUSCA_PADRAO}.")
        limite = LIMITE_POR_BUSCA_PADRAO

    totais = {"infojobs": 0, "catho": 0}
    async with async_playwright() as p:
        for portal, coletar in (("infojobs", coletar_infojobs), ("catho", coletar_catho)):
            contexto = await criar_contexto_portal(p, portal)
            try:
                pagina = await contexto.new_page()
                totais[portal] = await coletar(pagina, palavras_chave, limite_por_url=limite)
                await contexto.storage_state(path=str(AUTH_DIR / f"{portal}.json"))
            except PlaywrightTimeoutError as erro:
                print(f"[AVISO] [{portal}] Coleta interrompida por tempo esgotado: {erro}")
            finally:
                await contexto.browser.close()

    print(f"\n[RESUMO COLETA] InfoJobs: +{totais['infojobs']} vagas | Catho: +{totais['catho']} vagas.")
