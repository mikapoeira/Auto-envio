import os
import random
import asyncio
from pathlib import Path
from dotenv import load_dotenv
from playwright.async_api import BrowserContext

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
AUTH_DIR = BASE_DIR / "data" / "auth_state"


async def pausa_humana(min_seg: float = 1.5, max_seg: float = 4.0) -> None:
    """Aplica atraso aleatório entre interações para mitigar bloqueios anti-bot."""
    await asyncio.sleep(random.uniform(min_seg, max_seg))


async def criar_contexto_portal(playwright, portal: str) -> BrowserContext:
    """
    Inicializa o navegador reutilizando cookies salvos do portal (catho ou infojobs).
    Adapta-se automaticamente ao modo headless e executável conforme o ambiente (.env).
    """
    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    state_file = AUTH_DIR / f"{portal}.json"

    headless_mode = os.getenv("HEADLESS", "false").strip().lower() == "true"
    chromium_path = os.getenv("CHROMIUM_EXECUTABLE_PATH")

    launch_args = {
        "headless": headless_mode,
        "args": [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
        ],
    }
    if chromium_path and Path(chromium_path).exists():
        launch_args["executable_path"] = chromium_path

    browser = await playwright.chromium.launch(**launch_args)

    context_args = {
        "viewport": {"width": 1366, "height": 768},
        "locale": "pt-BR",
        "timezone_id": "America/Sao_Paulo",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }

    if state_file.exists():
        context_args["storage_state"] = str(state_file)
        print(f"[INFO] Sessão carregada com sucesso para o portal: {portal}")
    else:
        print(f"[AVISO] Arquivo de sessão não encontrado para {portal}. Necessário autenticar.")

    return await browser.new_context(**context_args)