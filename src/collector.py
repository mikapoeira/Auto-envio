import re
import unicodedata
import urllib.parse
from typing import List
from playwright.async_api import async_playwright, Page

from database import salvar_vaga
from session_manager import criar_contexto_portal, pausa_humana, AUTH_DIR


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


async def coletar_infojobs(page: Page, palavras_chave: List[str], limite_por_url: int = 8) -> int:
    """Busca vagas no InfoJobs filtrando nativamente por São Paulo - SP e Home Office."""
    novas_vagas = 0

    await page.goto("https://www.infojobs.com.br/Candidate/Default.aspx", wait_until="domcontentloaded")
    await pausa_humana(2.0, 3.5)

    if not await validar_sessao_ativa(page, "infojobs"):
        return 0

    for termo in palavras_chave:
        slug = gerar_slug_url(termo)
        query = urllib.parse.quote_plus(termo)

        rotas_busca = [
            ("SP Capital", f"https://www.infojobs.com.br/vagas-de-emprego-{slug}-em-sao-paulo,-sp.aspx"),
            ("Home Office", f"https://www.infojobs.com.br/empregos.aspx?palabra={query}&teletrabajo=1"),
        ]

        for filtro_nome, url_busca in rotas_busca:
            print(f"[INFO] [InfoJobs | {filtro_nome}] Buscando: '{termo}'")
            await page.goto(url_busca, wait_until="domcontentloaded")
            await pausa_humana(2.5, 4.0)

            links_locator = page.locator("a[href*='/vaga-de-']")
            total_encontrados = await links_locator.count()

            urls_vagas = []
            for i in range(total_encontrados):
                href = await links_locator.nth(i).get_attribute("href")
                if href:
                    url_completa = href if href.startswith("http") else f"https://www.infojobs.com.br{href}"
                    url_limpa = url_completa.split("?")[0]
                    if url_limpa not in urls_vagas:
                        urls_vagas.append(url_limpa)
                if len(urls_vagas) >= limite_por_url:
                    break

            print(f"[INFO] [InfoJobs | {filtro_nome}] {len(urls_vagas)} URLs extraídas para '{termo}'.")

            for url_vaga in urls_vagas:
                try:
                    await page.goto(url_vaga, wait_until="domcontentloaded")
                    await pausa_humana(2.0, 3.2)

                    titulo_el = page.locator("h1, h2").first
                    titulo = (await titulo_el.inner_text()).strip() if await titulo_el.count() > 0 else "Título não identificado"

                    empresa_el = page.locator("[class*='company'], [data-testid*='company'], .h4").first
                    empresa = (await empresa_el.inner_text()).strip() if await empresa_el.count() > 0 else "Confidencial"

                    corpo_el = page.locator("main, article, [class*='description']").first
                    descricao = (await corpo_el.inner_text()).strip() if await corpo_el.count() > 0 else ""

                    if not descricao:
                        continue

                    if salvar_vaga("infojobs", url_vaga, titulo, empresa, descricao):
                        novas_vagas += 1
                        print(f"[SUCESSO] [InfoJobs] Vaga salva: {titulo} | {empresa}")

                except Exception as e:
                    print(f"[AVISO] [InfoJobs] Falha ao processar vaga {url_vaga}: {e}")

    return novas_vagas


async def coletar_catho(page: Page, palavras_chave: List[str], limite_por_url: int = 8) -> int:
    """Busca vagas na Catho filtrando nativamente por São Paulo - SP e Home Office."""
    novas_vagas = 0

    await page.goto("https://www.catho.com.br/area-candidato/", wait_until="domcontentloaded")
    await pausa_humana(2.0, 3.5)

    if not await validar_sessao_ativa(page, "catho"):
        return 0

    for termo in palavras_chave:
        slug = gerar_slug_url(termo)

        rotas_busca = [
            ("SP Capital", f"https://www.catho.com.br/vagas/{slug}/sp/sao-paulo/"),
            ("Home Office", f"https://www.catho.com.br/vagas/{slug}/home-office/"),
        ]

        for filtro_nome, url_busca in rotas_busca:
            print(f"[INFO] [Catho | {filtro_nome}] Buscando: '{termo}'")
            await page.goto(url_busca, wait_until="domcontentloaded")
            await pausa_humana(2.5, 4.5)

            links_locator = page.locator("article a[href*='/vagas/'], h2 a[href*='/vagas/']")
            total_encontrados = await links_locator.count()

            urls_vagas = []
            for i in range(total_encontrados):
                href = await links_locator.nth(i).get_attribute("href")
                if href and "/vagas/?" not in href and "/sp/sao-paulo" not in href and "/home-office" not in href:
                    url_completa = href if href.startswith("http") else f"https://www.catho.com.br{href}"
                    url_limpa = url_completa.split("?")[0]
                    if url_limpa not in urls_vagas:
                        urls_vagas.append(url_limpa)
                if len(urls_vagas) >= limite_por_url:
                    break

            print(f"[INFO] [Catho | {filtro_nome}] {len(urls_vagas)} URLs extraídas para '{termo}'.")

            for url_vaga in urls_vagas:
                try:
                    await page.goto(url_vaga, wait_until="domcontentloaded")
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

                    if salvar_vaga("catho", url_vaga, titulo, empresa, descricao):
                        novas_vagas += 1
                        print(f"[SUCESSO] [Catho] Vaga salva: {titulo} | {empresa}")

                except Exception as e:
                    print(f"[AVISO] [Catho] Falha ao processar vaga {url_vaga}: {e}")

    return novas_vagas


async def executar_coleta(palavras_chave: List[str]) -> None:
    """Orquestra a coleta nos portais configurados e renova os cookies de sessão."""
    async with async_playwright() as p:
        ctx_infojobs = await criar_contexto_portal(p, "infojobs")
        page_ij = await ctx_infojobs.new_page()
        total_ij = await coletar_infojobs(page_ij, palavras_chave)
        await ctx_infojobs.storage_state(path=str(AUTH_DIR / "infojobs.json"))
        await ctx_infojobs.browser.close()

        ctx_catho = await criar_contexto_portal(p, "catho")
        page_ca = await ctx_catho.new_page()
        total_ca = await coletar_catho(page_ca, palavras_chave)
        await ctx_catho.storage_state(path=str(AUTH_DIR / "catho.json"))
        await ctx_catho.browser.close()

        print(f"\n[RESUMO COLETA] InfoJobs: +{total_ij} vagas | Catho: +{total_ca} vagas.")