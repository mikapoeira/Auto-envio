import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple
from dotenv import load_dotenv
from google import genai
from google.genai import types
from jinja2 import Environment, FileSystemLoader
from playwright.async_api import async_playwright
from pydantic import BaseModel, Field

from database import get_connection

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
PROFILE_PATH = BASE_DIR / "profile" / "master_profile.json"
TEMPLATE_DIR = BASE_DIR / "profile"
OUTPUT_DIR = BASE_DIR / "output"

NOTA_CORTE = 7
INTERVALO_ENTRE_VAGAS_SEG = 4

MODELOS_TRIAGEM = [
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]


class ExperienciaAdaptada(BaseModel):
    empresa: str
    cargo: str
    periodo: str
    destaques: List[str]


class ProjetoAdaptado(BaseModel):
    nome: str
    stack: List[str]
    descricao: str


class AvaliacaoVaga(BaseModel):
    score: int = Field(description="Nota de 0 a 10 de aderência entre o candidato e a vaga.")
    modelo_trabalho: str = Field(description="Remoto, Híbrido, Presencial ou Não informado.")
    regime_contratacao: str = Field(description="CLT, PJ, Estágio ou Não informado.")
    justificativa: str = Field(description="Explicação objetiva do motivo da nota atribuída.")
    titulo_alvo: str = Field(description="Título profissional adaptado para o cabeçalho do currículo.")
    resumo_adaptado: str = Field(description="Resumo profissional de 3 a 4 linhas focado nos requisitos desta vaga.")
    skills_destaque: List[str] = Field(description="Lista das 10 a 14 tecnologias ou competências mais relevantes para a vaga.")
    experiencias: List[ExperienciaAdaptada]
    projetos: List[ProjetoAdaptado]


def carregar_perfil_mestre() -> dict:
    """Lê o arquivo JSON contendo o histórico completo e projetos do candidato."""
    with open(PROFILE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def limpar_nome_arquivo(texto: str) -> str:
    """Remove caracteres inválidos para criação segura de nomes de arquivos."""
    limpo = re.sub(r"[^\w\s-]", "", texto).strip().lower()
    return re.sub(r"[-\s]+", "_", limpo)[:50]


def pre_filtrar_vaga_local(titulo: str, descricao: str) -> Optional[Tuple[int, str]]:
    """
    Aplica regras determinísticas locais antes de acionar a LLM para economizar cota de API.
    Retorna (score, justificativa) caso a vaga deva ser descartada imediatamente.
    """
    titulo_lower = titulo.lower()
    cabecalho_desc = descricao[:800].lower()
    texto_completo = f"{titulo_lower} {descricao[:1500].lower()}"

    termos_senioridade_alta = [
        "sênior", "senior", " sr", "especialista", "tech lead",
        "coordenador", "gerente", "staff", "principal", "arquiteto"
    ]
    if any(termo in titulo_lower for termo in termos_senioridade_alta):
        return 2, "Descartada no pré-filtro local: cargo de nível Sênior ou Liderança fora do alvo Júnior/Entrada."

    stacks_fora_escopo = ["java ", "java/", ".net", "c#", "ruby", "cobol", "sap abap", "ios swift", "android kotlin"]
    if any(stack in titulo_lower for stack in stacks_fora_escopo):
        return 2, "Descartada no pré-filtro local: stack principal fora do escopo do candidato."

    estados_fora_sp = ["/go", "/pe", "/pr", "/rj", "/mg", "/rs", "/sc", "/ba", "/df", "/ce"]
    cidades_distantes_sp = [
        "cajamar", "barueri", "alphaville", "osasco", "cotia", "itapevi", "jandira",
        "carapicuíba", "embu das artes", "taboão da serra", "itapecerica",
        "mogi das cruzes", "suzano", "poá", "itaquaquecetuba", "arujá",
        "santana de parnaíba", "franco da rocha", "francisco morato",
        "caieiras", "mairiporã", "jundiaí", "campinas", "santos", "sorocaba"
    ]

    is_remoto = any(w in texto_completo for w in ["remoto", "home office", "100% digital", "trabalho remoto"])
    if not is_remoto:
        if any(uf in titulo_lower for uf in estados_fora_sp):
            return 0, "Descartada no pré-filtro local: vaga presencial fora do estado de São Paulo."
        if any(cidade in titulo_lower or cidade in cabecalho_desc for cidade in cidades_distantes_sp):
            return 0, "Descartada no pré-filtro local: município distante da Zona Leste / São Paulo Capital."

    return None


async def avaliar_vaga_llm_rotativo(
    client: genai.Client,
    perfil: dict,
    titulo: str,
    empresa: str,
    descricao: str,
    indice_inicial: int,
) -> Tuple[AvaliacaoVaga, str]:
    """
    Intercala requisições entre os modelos configurados (Round-Robin) e realiza failover
    imediato na mesma vaga caso um dos modelos atinja o limite de cota (429).
    """
    data_hoje = datetime.now().strftime("%d/%m/%Y")
    prompt = f"""
    DATA ATUAL DO SISTEMA: {data_hoje}. Considere esta data como o presente real ao calcular o tempo de experiência do candidato.
    Você é um especialista em recrutamento técnico (Tech Recruiter) e otimização de currículos para sistemas ATS.
    Analise a vaga abaixo em comparação com o perfil mestre do candidato.

    PERFIL E OBJETIVO DO CANDIDATO:
    - Nível alvo: Júnior, Assistente, Técnico ou Pleno de entrada.
    - Áreas de interesse válidas:
      1. Desenvolvimento Back-End / Full-Stack / IA / Automação (Python, Flask, PHP, WordPress/WooCommerce, APIs REST, n8n, Docker, SQL, HTML/CSS/JS).
      2. Analista de Sistemas / Analista de Implantação / Suporte a Sistemas & ERPs.
      3. Assistente de TI / Suporte Técnico / Help Desk (N1/N2) / Manutenção de Computadores, Redes e Infraestrutura de Escritório.

    REGRAS DE TRIAGEM (RIGOROSAS):
    1. Localização: O candidato mora na Zona Leste de São Paulo - SP. Aceite APENAS vagas 100% Remotas ou Presenciais/Híbridas dentro do município de São Paulo - SP (capital). Vagas presenciais ou híbridas em outras cidades (ex: Osasco, Cajamar, Barueri, Cotia, ABC distante, interior ou outros estados) devem receber score 0.
    2. Senioridade e Stack: Se a vaga exigir senioridade Sênior, Especialista ou anos avançados em stacks que o candidato não domina (ex: Laravel Sênior, React Sênior, Java, .NET), atribua score <= 4. Se for Júnior, Assistente, Técnico ou Pleno acessível com as stacks do candidato, dê score entre 7 e 10.
    3. Adaptação de Enquadramento e Foco do Currículo:
       - Se a vaga for de Assistente de TI, Help Desk, Suporte Técnico ou Manutenção: destaque fortemente as experiências de suporte operacional, hardware, redes, Windows/Linux, atendimento de chamados (INSS, Sunday Acessórios) e coloque os projetos de desenvolvimento como diferencial.
       - Se a vaga for de Desenvolvimento / Sistemas / WordPress: destaque os projetos em produção (Painel Ekko, Espaço Lumus, Rayssa Consultoria, Plugins WordPress) e a stack técnica.
       - Se a vaga for CLT tradicional, adapte o cargo na 'Elevus Tech' para 'Desenvolvedor Full-Stack / Analista de Sistemas (Projetos e Consultoria)' mantendo o link do portfólio. Se for PJ/Consultoria, mantenha 'Founder & Lead Developer - Elevus Tech'.
    4. Nunca invente experiências, certificações ou tecnologias que não constam no perfil mestre.

    PERFIL MESTRE DO CANDIDATO:
    {json.dumps(perfil, ensure_ascii=False)}

    DADOS DA VAGA:
    Título: {titulo}
    Empresa: {empresa}
    Descrição:
    {descricao[:5500]}
    """

    total_modelos = len(MODELOS_TRIAGEM)

    for ciclo in range(2):
        for offset in range(total_modelos):
            modelo_atual = MODELOS_TRIAGEM[(indice_inicial + offset) % total_modelos]
            try:
                response = client.models.generate_content(
                    model=modelo_atual,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=AvaliacaoVaga,
                        temperature=0.2,
                    ),
                )
                return AvaliacaoVaga.model_validate_json(response.text), modelo_atual
            except Exception as e:
                erro_str = str(e)
                if "429" in erro_str or "RESOURCE_EXHAUSTED" in erro_str:
                    print(f"[RATE LIMIT] '{modelo_atual}' saturado. Alternando para o próximo modelo...")
                    await asyncio.sleep(1.5)
                    continue
                if "404" in erro_str or "NOT_FOUND" in erro_str:
                    print(f"[AVISO] Modelo '{modelo_atual}' indisponível na chave atual. Pulando...")
                    continue
                raise e

        if ciclo == 0:
            print("[PAUSA COTA] Todos os modelos atingiram limite momentâneo. Aguardando 45s para retomar...")
            await asyncio.sleep(45)

    raise RuntimeError("Cota diária esgotada em todos os modelos configurados.")


async def gerar_pdf_curriculo(browser, perfil: dict, avaliacao: AvaliacaoVaga, caminho_saida: Path) -> None:
    """Renderiza o template HTML com os dados adaptados e exporta para PDF via Chromium."""
    env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)))
    template = env.get_template("template_cv.html")

    dados_pessoais = perfil["dados_pessoais"]
    html_renderizado = template.render(
        nome=dados_pessoais["nome"],
        localizacao=dados_pessoais["localizacao"],
        email=dados_pessoais.get("email", "mikael.r.joaquim@gmail.com"),
        telefone=dados_pessoais.get("telefone", "(11) 97772-1411"),
        portfolio=dados_pessoais.get("portfolio", "https://elevustech.com.br/projetos/"),
        linkedin=dados_pessoais.get("linkedin", ""),
        titulo_alvo=avaliacao.titulo_alvo,
        resumo_adaptado=avaliacao.resumo_adaptado,
        skills_destaque=avaliacao.skills_destaque,
        experiencias=[exp.model_dump() for exp in avaliacao.experiencias],
        projetos=[proj.model_dump() for proj in avaliacao.projetos],
        idiomas=dados_pessoais["idiomas"],
    )

    page = await browser.new_page()
    await page.set_content(html_renderizado, wait_until="networkidle")
    await page.pdf(path=str(caminho_saida), format="A4", print_background=True)
    await page.close()


def atualizar_status_vaga(
    vaga_id: int,
    empresa: str,
    score: int,
    justificativa: str,
    caminho_pdf: Optional[str],
    status: str,
) -> None:
    """Atualiza os metadados de triagem da vaga no SQLite."""
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE vagas
            SET empresa = ?,
                score_aderencia = ?,
                justificativa_llm = ?,
                caminho_curriculo_pdf = ?,
                status = ?,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (empresa, score, justificativa, caminho_pdf, status, vaga_id),
        )


async def processar_triagem_pendentes() -> None:
    """Processa vagas com status 'coletada' intercalando modelos LLM e gerando PDFs."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("[ERRO] Variável GEMINI_API_KEY não configurada no arquivo .env.")
        return

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version="v1beta"),
    )
    perfil = carregar_perfil_mestre()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    with get_connection() as conn:
        vagas = conn.execute(
            "SELECT id, portal, titulo, empresa, descricao FROM vagas WHERE status = 'coletada'"
        ).fetchall()

    if not vagas:
        print("[INFO] Nenhuma vaga pendente de triagem no banco de dados.")
        return

    print(f"[INFO] Iniciando triagem rotativa para {len(vagas)} vagas pendentes...\n")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        contador_rodizio = 0

        for vaga in vagas:
            vaga_id = vaga["id"]
            titulo = vaga["titulo"]
            empresa_limpa = vaga["empresa"].split("\n")[-1].strip()

            descarte_local = pre_filtrar_vaga_local(titulo, vaga["descricao"])
            if descarte_local:
                score_local, motivo_local = descarte_local
                atualizar_status_vaga(vaga_id, empresa_limpa, score_local, motivo_local, None, "descartada")
                print(f"[DESCARTADA LOCAL | Nota {score_local}/10] {titulo} ({empresa_limpa}) — {motivo_local}")
                continue

            try:
                avaliacao, modelo_usado = await avaliar_vaga_llm_rotativo(
                    client, perfil, titulo, empresa_limpa, vaga["descricao"], contador_rodizio
                )
                contador_rodizio += 1

                aprovada = avaliacao.score >= NOTA_CORTE
                novo_status = "aprovada" if aprovada else "descartada"
                caminho_pdf_str = None

                if aprovada:
                    nome_arquivo = f"cv_{vaga_id}_{limpar_nome_arquivo(titulo)}.pdf"
                    caminho_pdf = OUTPUT_DIR / nome_arquivo
                    await gerar_pdf_curriculo(browser, perfil, avaliacao, caminho_pdf)
                    caminho_pdf_str = str(caminho_pdf)
                    print(f"[APROVADA | {modelo_usado} | Nota {avaliacao.score}/10] {titulo} ({empresa_limpa}) -> PDF: {nome_arquivo}")
                    print(f"           Motivo: {avaliacao.justificativa}")
                else:
                    print(f"[DESCARTADA | {modelo_usado} | Nota {avaliacao.score}/10] {titulo} ({empresa_limpa}) — {avaliacao.justificativa}")

                atualizar_status_vaga(
                    vaga_id, empresa_limpa, avaliacao.score, avaliacao.justificativa, caminho_pdf_str, novo_status
                )

                await asyncio.sleep(INTERVALO_ENTRE_VAGAS_SEG)

            except Exception as e:
                print(f"[ERRO] Interrompendo triagem na vaga ID {vaga_id} ({titulo}): {e}")
                break

        await browser.close()