import asyncio
import sys
from database import init_db, get_connection
from collector import executar_coleta
from matcher import processar_triagem_pendentes
from applier import processar_candidaturas_aprovadas


PALAVRAS_CHAVE = [
    "desenvolvedor",
    "python",
    "php",
    "wordpress",
    "sistemas",
    "suporte técnico",
    "assistente ti",
]


def reabilitar_vagas_descartadas() -> None:
    """Retorna vagas com status 'descartada' para 'coletada' para nova triagem."""
    with get_connection() as conn:
        cursor = conn.execute("UPDATE vagas SET status = 'coletada' WHERE status = 'descartada'")
        print(f"[INFO] {cursor.rowcount} vagas descartadas foram reabilitadas para nova triagem.")


def reabilitar_vagas_revisao() -> None:
    """Retorna vagas com status 'revisao_pendente' para 'aprovada' para nova tentativa de candidatura."""
    with get_connection() as conn:
        cursor = conn.execute("UPDATE vagas SET status = 'aprovada' WHERE status = 'revisao_pendente'")
        print(f"[INFO] {cursor.rowcount} vagas em revisão foram reabilitadas para candidatura.")


def limpar_cache_e_reavaliar() -> None:
    """Limpa o cache de respostas incorretas e retorna vagas pendentes para nova triagem."""
    with get_connection() as conn:
        conn.execute("DELETE FROM respostas_cache")
        cursor = conn.execute(
            "UPDATE vagas SET status = 'coletada' WHERE status IN ('aprovada', 'revisao_pendente')"
        )
        print(f"[INFO] Cache de respostas limpo e {cursor.rowcount} vagas devolvidas para triagem.")


async def main() -> None:
    """Orquestra a execução modular ou completa do pipeline de vagas."""
    init_db()
    modo = sys.argv[1].strip().lower() if len(sys.argv) > 1 else "tudo"

    if modo == "reset":
        reabilitar_vagas_descartadas()
        return

    if modo == "reset-aplicar":
        reabilitar_vagas_revisao()
        return

    if modo == "limpar-cache":
        limpar_cache_e_reavaliar()
        return

    if modo in ("tudo", "coletar", "diario"):
        await executar_coleta(PALAVRAS_CHAVE)

    if modo in ("tudo", "triagem", "diario"):
        await processar_triagem_pendentes()

    if modo in ("tudo", "aplicar"):
        await processar_candidaturas_aprovadas(limite_execucao=5)


if __name__ == "__main__":
    asyncio.run(main())
