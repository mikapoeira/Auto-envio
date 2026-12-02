import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

BASE_DIR = Path(__file__).resolve().parent.parent
AUTH_DIR = BASE_DIR / "data" / "auth_state"

PORTAIS = {
    "catho": "https://seguro.catho.com.br/signin/",
    "infojobs": "https://www.infojobs.com.br/Candidate/Default.aspx",
}


async def capturar_sessao(portal: str) -> None:
    """
    Abre uma instância visível do navegador para autenticação manual no portal
    e persiste os cookies e o armazenamento local para uso posterior em modo headless.
    """
    if portal not in PORTAIS:
        print(f"[ERRO] Portal inválido: '{portal}'. Opções disponíveis: {list(PORTAIS.keys())}")
        return

    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    state_file = AUTH_DIR / f"{portal}.json"

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="pt-BR",
            timezone_id="America/Sao_Paulo",
        )
        page = await context.new_page()

        print(f"[INFO] Acessando {PORTAIS[portal]}...")
        await page.goto(PORTAIS[portal], wait_until="domcontentloaded")

        print("\n[AÇÃO NECESSÁRIA] Realize o login manualmente na janela do navegador.")
        print("Após concluir a autenticação e visualizar seu painel, pressione ENTER neste terminal.")
        await asyncio.to_thread(input)

        await context.storage_state(path=str(state_file))
        print(f"[SUCESSO] Sessão salva em: {state_file}")

        await browser.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso correto: python src/auth_helper.py <catho|infojobs>")
        sys.exit(1)

    portal_alvo = sys.argv[1].strip().lower()
    asyncio.run(capturar_sessao(portal_alvo))