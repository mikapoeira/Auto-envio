import sqlite3
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "jobs.db"


def get_connection() -> sqlite3.Connection:
    """Estabelece conexão com o banco SQLite com suporte a acesso por nome de coluna."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Inicializa as tabelas necessárias para controle de vagas e cache de respostas."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS vagas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                portal TEXT NOT NULL,
                url TEXT UNIQUE NOT NULL,
                titulo TEXT NOT NULL,
                empresa TEXT,
                descricao TEXT,
                tipo_candidatura TEXT DEFAULT 'desconhecido',
                score_aderencia INTEGER,
                justificativa_llm TEXT,
                caminho_curriculo_pdf TEXT,
                status TEXT DEFAULT 'coletada',
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS respostas_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pergunta_normalizada TEXT UNIQUE NOT NULL,
                resposta TEXT NOT NULL,
                origem TEXT DEFAULT 'manual_ou_llm',
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def salvar_vaga(portal: str, url: str, titulo: str, empresa: str, descricao: str) -> bool:
    """Insere uma nova vaga caso a URL ainda não exista no banco."""
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO vagas (portal, url, titulo, empresa, descricao)
            VALUES (?, ?, ?, ?, ?)
            """,
            (portal, url, titulo, empresa, descricao),
        )
        return cursor.rowcount > 0


def buscar_resposta_cache(pergunta: str) -> Optional[str]:
    """Consulta se já existe uma resposta aprovada para perguntas recorrentes."""
    chave = pergunta.strip().lower()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT resposta FROM respostas_cache WHERE pergunta_normalizada = ?",
            (chave,),
        ).fetchone()
        return row["resposta"] if row else None