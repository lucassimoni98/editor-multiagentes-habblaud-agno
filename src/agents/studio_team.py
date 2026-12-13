"""Time Multiagente Agno do Gaming Media Studio (Leão do Frenético & Rei do ARAM).

Arquitetura do time em modo coordenado:
1. `triador` (Triador de Clipes): filtra ruído e aprova jogadas/zoeiras.
2. `diretor_edicao` (Diretor de Zoeira): define cortes, legendas, zooms no chat e renderiza.
3. `brand_copy` (Brand & Copy): cria títulos, legendas de post, hashtags e headline de thumb.
4. `gatekeeper` (Gatekeeper / CFO): verifica orçamento/risco e cria ASKs para aprovação humana.
5. `studio_team` (Orquestrador do Estúdio): coordena os 4 especialistas com histórico em SQLite
   (`data/agno_sessions.db`), observabilidade (`debug_mode` + chamadas de ferramentas) e
   suporte a CLI interativa e Agno Playground.

Observação:
- Se `agno` ainda não estiver instalado no ambiente Python atual, este módulo continua
  importável com segurança e `describe_team()` / `format_team_overview()` funcionam
  normalmente para inspeção e testes; chamadas que exigem execução do Agno exibem
  instrução clara de `pip install -r requirements.txt`.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from src.agents.tools import (
    StudioToolContext,
    configurar_contexto_tools,
    consultar_identidade_canal,
    consultar_regras_governanca_e_orcamento,
    executar_triagem_multimodal_clipe,
    inspecionar_clipe_tecnico,
    listar_asks_pendentes,
    listar_clipes_disponiveis,
    registrar_ask_aprovacao,
    renderizar_clipe_multiplataforma,
)
from src.storage.logger_db import StudioLoggerDB, resolver_raiz_projeto

try:
    from dotenv import load_dotenv

    load_dotenv(resolver_raiz_projeto() / ".env")
except ImportError:
    pass


# ---------------------------------------------------------------------------
# Detecção graciosa do framework Agno (compatível com Agno v1.x e v2.x)
# ---------------------------------------------------------------------------

AGNO_INSTALL_HINT = (
    "Framework 'agno' ou dependências auxiliares indisponíveis no ambiente Python atual.\n"
    "Execute:\n"
    "    pip install -r requirements.txt\n"
    "ou diretamente:\n"
    "    pip install -U agno google-genai sqlalchemy uvicorn fastapi"
)


def _garantir_compatibilidade_google_genai_agno() -> None:
    """Compatibiliza `agno 3.x` com `google-genai 1.47.x` (última versão para Python 3.9).

    O `agno 3.3.x` importa `google.genai.types.FileSearch` no carregamento do módulo
    `agno.models.google.gemini`, símbolo introduzido apenas em versões mais recentes
    do `google-genai` (Python 3.10+). Definimos um stub mínimo apenas se ausente.
    """
    try:
        import google.genai.types as gtypes  # type: ignore

        if not hasattr(gtypes, "FileSearch"):
            setattr(gtypes, "FileSearch", type("FileSearch", (), {}))
    except Exception:
        pass


AGNO_PACKAGE_INSTALLED = False
AGNO_AVAILABLE = False
AGNO_VERSION = "não instalado"
AGNO_IMPORT_ERROR = ""
_AGNO_IMPORT_ERROR = ""

try:
    import agno  # type: ignore

    AGNO_PACKAGE_INSTALLED = True
    AGNO_VERSION = str(getattr(agno, "__version__", "instalado"))
except Exception as exc:
    AGNO_IMPORT_ERROR = f"Falha ao importar 'agno': {type(exc).__name__}: {exc}"
    _AGNO_IMPORT_ERROR = AGNO_IMPORT_ERROR

if AGNO_PACKAGE_INSTALLED:
    try:
        _garantir_compatibilidade_google_genai_agno()
        from agno.agent import Agent  # type: ignore
        from agno.models.google import Gemini  # type: ignore
        from agno.team import Team  # type: ignore

        AGNO_AVAILABLE = True
    except Exception as exc:
        Agent = None  # type: ignore[assignment,misc]
        Team = None  # type: ignore[assignment,misc]
        Gemini = None  # type: ignore[assignment,misc]
        AGNO_IMPORT_ERROR = (
            f"Pacote 'agno' ({AGNO_VERSION}) encontrado, mas falhou ao carregar "
            f"Agent/Team/Gemini: {type(exc).__name__}: {exc}"
        )
        _AGNO_IMPORT_ERROR = AGNO_IMPORT_ERROR
else:
    Agent = None  # type: ignore[assignment,misc]
    Team = None  # type: ignore[assignment,misc]
    Gemini = None  # type: ignore[assignment,misc]


class AgnoNotInstalledError(RuntimeError):
    """Lançada quando uma operação exige o pacote `agno` e ele não pôde ser carregado."""


def _exigir_agno() -> None:
    if not AGNO_AVAILABLE:
        if AGNO_IMPORT_ERROR:
            raise AgnoNotInstalledError(f"{AGNO_IMPORT_ERROR}\n\n{AGNO_INSTALL_HINT}")
        raise AgnoNotInstalledError(AGNO_INSTALL_HINT)


def _filtrar_kwargs_suportados(callable_obj: Any, kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Filtra argumentos aceitos pela assinatura instalada do Agno (compatibilidade v1/v2)."""
    try:
        sig = inspect.signature(callable_obj)
    except (TypeError, ValueError):
        return kwargs

    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


def resolver_modelo_padrao() -> str:
    """Resolve o ID do modelo Gemini padrão a partir do ambiente ou `config/agent_prompts.json`."""
    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    if env_model:
        return env_model

    prompts_path = resolver_raiz_projeto() / "config" / "agent_prompts.json"
    if prompts_path.exists():
        try:
            cfg = json.loads(prompts_path.read_text(encoding="utf-8"))
            if cfg.get("default_model"):
                return str(cfg["default_model"])
        except (OSError, json.JSONDecodeError):
            pass
    return "gemini-3.5-flash-lite"


def resolver_api_key(api_key: Optional[str] = None) -> str:
    """Obtém a chave da Gemini API (`GEMINI_API_KEY` ou fallback `GOOGLE_API_KEY`)."""
    if api_key is not None and api_key.strip():
        return api_key.strip()
    return (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def resolver_session_db_path(session_db_path: Optional[Path | str] = None) -> Path:
    """Retorna o caminho do banco SQLite de sessões do Agno (`data/agno_sessions.db`)."""
    caminho = (
        Path(session_db_path)
        if session_db_path is not None
        else resolver_raiz_projeto() / "data" / "agno_sessions.db"
    )
    caminho.parent.mkdir(parents=True, exist_ok=True)
    return caminho


# ---------------------------------------------------------------------------
# Especificação declarativa do time (funciona mesmo sem Agno instalado)
# ---------------------------------------------------------------------------

REGRA_READ_ONLY = (
    "REGRA ABSOLUTA: Nunca modifique, mova, renomeie ou apague clipes originais em "
    "`data/raw_clips/` ou no Google Drive. Tudo em `data/raw_clips/` é estritamente "
    "READ-ONLY; todas as renderizações e metadados vão exclusivamente para `output/`."
)

REGRA_GOVERNANCA_ASK = (
    "REGRA DE GOVERNANÇA: Nunca publique automaticamente nem aprove seus próprios ASKs. "
    "Qualquer publicação (`POST_PUBLICACAO`), custo (`CUSTO_FINANCEIRO`) ou ação crítica "
    "(`ACAO_CRITICA`) deve obrigatoriamente gerar um ASK `PENDENTE` via `registrar_ask_aprovacao`."
)


def _especificacoes_agentes() -> List[Dict[str, Any]]:
    """Retorna a definição completa dos 4 especialistas do time."""
    return [
        {
            "id": "triador",
            "name": "Triador de Clipes",
            "role": (
                "Especialista em triagem rigorosa de clipes brutos de Valorant "
                "(Leão do Frenético) e League of Legends (Rei do ARAM)."
            ),
            "tools": [
                listar_clipes_disponiveis,
                inspecionar_clipe_tecnico,
                executar_triagem_multimodal_clipe,
                consultar_identidade_canal,
            ],
            "instructions": [
                "Responda sempre em português do Brasil (pt-BR).",
                REGRA_READ_ONLY,
                "Os nicks do jogador dono dos canais são `lucas734` e `lucassimoni`.",
                "Antes de acionar triagem multimodal paga, execute `inspecionar_clipe_tecnico` para descartar clipes corrompidos ou sem áudio (DESCARTADO_SEM_AUDIO) sem desperdiçar API.",
                "Classifique rigorosamente em: APROVADO, DESCARTADO_SEM_AUDIO, DESCARTADO_ATRASADO, DESCARTADO_CHEAT_REVIEW ou DESCARTADO_SEM_QUERER.",
                "Mapeie Valorant -> `leao_do_frenetico` e League of Legends/ARAM -> `rei_do_aram`.",
                "Entregue um veredito objetivo com status, jogo, canal_id, score de zoeira (0-100) e justificativa curta.",
            ],
        },
        {
            "id": "diretor_edicao",
            "name": "Diretor de Zoeira",
            "role": (
                "Diretor de edição viral especializado em ritmo de Shorts/Reels/TikTok (9:16) "
                "e YouTube Horizontal (16:9), cortes secos, legendas engraçadas e zooms no chat."
            ),
            "tools": [
                consultar_identidade_canal,
                inspecionar_clipe_tecnico,
                renderizar_clipe_multiplataforma,
            ],
            "instructions": [
                "Responda sempre em português do Brasil (pt-BR).",
                REGRA_READ_ONLY,
                "Defina timestamps exatos de corte (`inicio_seg`, `fim_seg`) eliminando tempos mortos antes/depois do clímax.",
                "Para formatos verticais (9:16: TikTok, Reels, Shorts), priorize duração entre 10s e 55s com gancho forte nos primeiros 3 segundos.",
                "Crie legendas curtas e engraçadas em PT-BR destacando falas do voice/Discord e pérolas do chat, marcando `destaque: true` nos momentos de zoeira/grito.",
                "Identifique janelas de `zooms_chat` sempre que houver mensagem engraçada ou rage no chat.",
                "Quando solicitado a renderizar, chame `renderizar_clipe_multiplataforma` gravando apenas em `output/`.",
            ],
        },
        {
            "id": "brand_copy",
            "name": "Brand & Copy",
            "role": (
                "Head de Growth e Copywriter para os canais 'Leão do Frenético' (Valorant) "
                "e 'Rei do ARAM' (LoL), responsável por títulos, legendas, hashtags e thumbnails."
            ),
            "tools": [
                consultar_identidade_canal,
            ],
            "instructions": [
                "Responda sempre em português do Brasil (pt-BR).",
                "Consulte `consultar_identidade_canal` antes de redigir para respeitar exatamente o tom editorial, templates, paleta e hashtags do canal.",
                "Para 'Leão do Frenético' (Valorant Frenético): zoeira ácida e bem-humorada de lobby BR, ironizando rage em modo for-fun e celebrando clutch como final de Champions.",
                "Para 'Rei do ARAM' (LoL ARAM): humor ácido e debochado da ponte de gelo, zoando builds meme, flash na parede, pentakill roubado e provocações no all-chat.",
                "Headline de thumbnail deve ter no MÁXIMO 4 palavras em CAIXA ALTA, alto contraste e sem clickbait mentiroso.",
                "Entregue pacote completo: `thumb_headline`, títulos por plataforma (`tiktok`, `instagram_reels`, `youtube_shorts`, `youtube_horizontal`), `legenda_post`, comentário fixado e hashtags.",
            ],
        },
        {
            "id": "gatekeeper",
            "name": "Gatekeeper / CFO",
            "role": (
                "Guardião de governança, orçamento de API e aprovação humana (Human-in-the-Loop). "
                "Monitora custos, limites diários e cria ASKs pendentes no SQLite/Excel."
            ),
            "tools": [
                consultar_regras_governanca_e_orcamento,
                registrar_ask_aprovacao,
                listar_asks_pendentes,
            ],
            "instructions": [
                "Responda sempre em português do Brasil (pt-BR).",
                REGRA_READ_ONLY,
                REGRA_GOVERNANCA_ASK,
                "Sempre consulte `consultar_regras_governanca_e_orcamento` e `listar_asks_pendentes` antes de criar novos ASKs para evitar duplicidade.",
                "Se o consumo de API atingir >= 80% do orçamento mensal ou ultrapassar o teto, crie um ASK `CUSTO_FINANCEIRO`.",
                "Para cada pacote de vídeo pronto para publicação, crie um ASK `POST_PUBLICACAO` com título, descrição, canal_id, plataforma, caminho_midia e caminho_thumb.",
                "Para qualquer operação de risco ou alteração sensível, crie um ASK `ACAO_CRITICA`.",
                "Informe claramente os `ask_uid` gerados para o operador humano aprovar na Central de Aprovações (`run_studio.py --ui` ou `--approve <ask_uid>`).",
            ],
        },
    ]


def describe_team(
    model_id: Optional[str] = None,
    session_db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Retorna o mapa estruturado do time multiagente (funciona mesmo sem `agno` instalado)."""
    modelo = model_id or resolver_modelo_padrao()
    db_path = (
        Path(session_db_path)
        if session_db_path is not None
        else resolver_raiz_projeto() / "data" / "agno_sessions.db"
    )
    specs = _especificacoes_agentes()
    membros = [
        {
            "id": spec["id"],
            "name": spec["name"],
            "role": spec["role"],
            "model": modelo,
            "tools": [fn.__name__ for fn in spec["tools"]],
        }
        for spec in specs
    ]

    return {
        "team_id": "studio_team",
        "name": "Orquestrador do Estúdio (Gaming Media Studio)",
        "framework": "Agno",
        "agno_installed": AGNO_AVAILABLE,
        "agno_package_installed": AGNO_PACKAGE_INSTALLED,
        "agno_version": AGNO_VERSION,
        "agno_import_error": AGNO_IMPORT_ERROR,
        "install_hint": "" if AGNO_AVAILABLE else AGNO_INSTALL_HINT,
        "mode": "coordinate",
        "model": modelo,
        "api_key_configured": bool(resolver_api_key()),
        "session_db_path": str(db_path),
        "channels": ["leao_do_frenetico", "rei_do_aram"],
        "policies": {
            "raw_clips_read_only": True,
            "output_only_dir": str(resolver_raiz_projeto() / "output"),
            "human_approval_required_for": [
                "POST_PUBLICACAO",
                "CUSTO_FINANCEIRO",
                "ACAO_CRITICA",
            ],
        },
        "members": membros,
    }


def format_team_overview(
    model_id: Optional[str] = None,
    session_db_path: Optional[Path | str] = None,
) -> str:
    """Formata um resumo legível do time Agno para exibição em terminal/CLI."""
    info = describe_team(model_id=model_id, session_db_path=session_db_path)
    if info["agno_installed"]:
        status_agno = f"instalado e pronto (v{info['agno_version']})"
    elif info["agno_package_installed"]:
        status_agno = (
            f"instalado (v{info['agno_version']}), mas com erro de importação: "
            f"{info['agno_import_error']}"
        )
    else:
        status_agno = "NÃO instalado (execute: pip install -r requirements.txt)"
    status_key = "configurada" if info["api_key_configured"] else "AUSENTE (defina GEMINI_API_KEY no .env)"

    linhas = [
        "=" * 72,
        f"  {info['name']}",
        "=" * 72,
        f"  Framework Agno : {status_agno}",
        f"  Modelo Gemini  : {info['model']} | API Key: {status_key}",
        f"  Modo do Team   : {info['mode']}",
        f"  Sessões SQLite : {info['session_db_path']}",
        f"  Canais         : {', '.join(info['channels'])}",
        "  Regra Raw Clips: READ-ONLY (originais nunca são modificados/apagados)",
        "-" * 72,
        "  Agentes Especialistas:",
    ]
    for idx, membro in enumerate(info["members"], start=1):
        tools_str = ", ".join(membro["tools"])
        linhas.append(f"  {idx}. [{membro['id']}] {membro['name']}")
        linhas.append(f"     Papel : {membro['role']}")
        linhas.append(f"     Tools : {tools_str}")
    linhas.append("=" * 72)
    return "\n".join(linhas)


# ---------------------------------------------------------------------------
# Construtores reais do Agno (Agent, Team, Gemini, SQLite Storage, Playground)
# ---------------------------------------------------------------------------


def build_gemini_model(
    model_id: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Any:
    """Instancia `agno.models.google.Gemini` usando `GEMINI_API_KEY` do `.env`."""
    _exigir_agno()
    modelo = model_id or resolver_modelo_padrao()
    chave = resolver_api_key(api_key)
    if not chave:
        raise RuntimeError(
            "GEMINI_API_KEY não configurada. Preencha GEMINI_API_KEY no arquivo .env na raiz do projeto."
        )

    kwargs: Dict[str, Any] = {"id": modelo, "api_key": chave}
    return Gemini(**_filtrar_kwargs_suportados(Gemini.__init__, kwargs))


def build_sqlite_storage(
    session_db_path: Optional[Path | str] = None,
    table_name: str = "studio_team_sessions",
) -> tuple[Optional[str], Any]:
    """Cria backend SQLite de sessões compatível com Agno v2 (`SqliteDb`) ou v1 (`SqliteStorage`).

    Returns:
        Tupla `(nome_parametro, instancia_storage)` onde `nome_parametro` é `'db'` ou `'storage'`.
    """
    _exigir_agno()
    db_file = str(resolver_session_db_path(session_db_path))

    # Agno v2.x: agno.db.sqlite.SqliteDb
    try:
        from agno.db.sqlite import SqliteDb  # type: ignore

        return "db", SqliteDb(db_file=db_file)
    except ImportError:
        pass

    # Agno v1.x: agno.storage.sqlite.SqliteStorage
    try:
        from agno.storage.sqlite import SqliteStorage  # type: ignore

        return "storage", SqliteStorage(table_name=table_name, db_file=db_file)
    except ImportError:
        pass

    return None, None


def create_specialist_agents(
    model_id: Optional[str] = None,
    api_key: Optional[str] = None,
    debug_mode: bool = True,
    show_tool_calls: bool = True,
) -> Dict[str, Any]:
    """Instancia os 4 agentes especialistas Agno (`triador`, `diretor_edicao`, `brand_copy`, `gatekeeper`)."""
    _exigir_agno()
    agentes: Dict[str, Any] = {}

    for spec in _especificacoes_agentes():
        model = build_gemini_model(model_id=model_id, api_key=api_key)
        kwargs: Dict[str, Any] = {
            "id": spec["id"],
            "name": spec["name"],
            "role": spec["role"],
            "model": model,
            "tools": spec["tools"],
            "instructions": spec["instructions"],
            "markdown": True,
            "debug_mode": debug_mode,
            "show_tool_calls": show_tool_calls,
            "add_datetime_to_instructions": True,
        }
        agentes[spec["id"]] = Agent(
            **_filtrar_kwargs_suportados(Agent.__init__, kwargs)
        )

    return agentes


def create_studio_team(
    model_id: Optional[str] = None,
    api_key: Optional[str] = None,
    session_db_path: Optional[Path | str] = None,
    debug_mode: bool = True,
    show_tool_calls: bool = True,
    logger_db: Optional[StudioLoggerDB] = None,
    tool_context: Optional[StudioToolContext] = None,
) -> Any:
    """Cria o `Team` Agno coordenado (`studio_team`) com os 4 especialistas e histórico SQLite."""
    _exigir_agno()

    if tool_context is not None:
        configurar_contexto_tools(tool_context)
    elif logger_db is not None:
        configurar_contexto_tools(StudioToolContext(logger_db=logger_db))

    agentes = create_specialist_agents(
        model_id=model_id,
        api_key=api_key,
        debug_mode=debug_mode,
        show_tool_calls=show_tool_calls,
    )
    leader_model = build_gemini_model(model_id=model_id, api_key=api_key)
    storage_param, storage_obj = build_sqlite_storage(session_db_path=session_db_path)

    team_instructions = [
        "Você é o Orquestrador do Estúdio (Gaming Media Studio), coordenando a produção dos canais 'Leão do Frenético' (Valorant - modo Frenético) e 'Rei do ARAM' (League of Legends - ARAM).",
        "Responda sempre em português do Brasil (pt-BR), de forma clara, estruturada e transparente sobre o que cada agente decidiu.",
        REGRA_READ_ONLY,
        REGRA_GOVERNANCA_ASK,
        "Fluxo padrão de trabalho do time:",
        "1. Delegue ao **Triador de Clipes** (`triador`) a listagem e pré-checagem/triagem dos clipes em `data/raw_clips/`.",
        "2. Para clipes APROVADOS, delegue ao **Diretor de Zoeira** (`diretor_edicao`) a definição de cortes, legendas engraçadas, zooms no chat e (quando solicitado) a renderização multi-plataforma em `output/`.",
        "3. Delegue ao **Brand & Copy** (`brand_copy`) a criação de títulos por plataforma, legenda de post, hashtags e headline de thumbnail no tom do canal.",
        "4. Delegue ao **Gatekeeper / CFO** (`gatekeeper`) a checagem de orçamento/risco e a criação de ASKs `PENDENTE` para aprovação humana antes de qualquer publicação ou custo.",
        "Ao concluir, apresente um relatório consolidado destacando: decisão da triagem, plano/arquivos de edição, pacote de copy e IDs dos ASKs pendentes.",
    ]

    try:
        from agno.team.mode import TeamMode  # type: ignore

        team_mode: Any = TeamMode.coordinate
    except ImportError:
        team_mode = "coordinate"

    team_kwargs: Dict[str, Any] = {
        "id": "studio_team",
        "name": "Orquestrador do Estúdio",
        "mode": team_mode,
        "model": leader_model,
        "members": [
            agentes["triador"],
            agentes["diretor_edicao"],
            agentes["brand_copy"],
            agentes["gatekeeper"],
        ],
        "instructions": team_instructions,
        "markdown": True,
        "debug_mode": debug_mode,
        "show_tool_calls": show_tool_calls,
        "show_members_responses": True,
        "enable_agentic_context": True,
        "add_history_to_context": True,
        "add_history_to_messages": True,
        "num_history_runs": 5,
        "add_datetime_to_instructions": True,
    }
    if storage_param and storage_obj is not None:
        team_kwargs[storage_param] = storage_obj

    return Team(**_filtrar_kwargs_suportados(Team.__init__, team_kwargs))


def _montar_prompt_execucao(prompt_ou_clip: str) -> str:
    """Converte um caminho/nome de clipe ou instrução livre em prompt claro para o Team."""
    texto = (prompt_ou_clip or "").strip()
    if not texto:
        return (
            "Liste os clipes disponíveis em data/raw_clips/, faça a pré-checagem técnica "
            "dos novos arquivos, apresente o status de governança/orçamento e indique os próximos passos."
        )

    candidato = Path(texto)
    raw_dir = resolver_raiz_projeto() / "data" / "raw_clips"
    eh_arquivo_clipe = candidato.is_file() or (raw_dir / texto).is_file()
    if eh_arquivo_clipe:
        return (
            f"Processe o clipe '{texto}' seguindo o fluxo completo do estúdio "
            "(mantendo o arquivo original 100% read-only):\n"
            "1. Triador de Clipes: faça a pré-checagem técnica e a triagem rigorosa.\n"
            "2. Diretor de Zoeira: se aprovado, defina corte, legendas, zooms no chat e plano de renderização em output/.\n"
            "3. Brand & Copy: crie títulos, legenda, hashtags e headline de thumbnail no tom do canal.\n"
            "4. Gatekeeper / CFO: verifique orçamento e registre os ASKs de aprovação humana pendentes."
        )
    return texto


def _extrair_texto_resposta(resposta: Any) -> str:
    if resposta is None:
        return ""
    if isinstance(resposta, str):
        return resposta
    for attr in ("content", "text", "output"):
        valor = getattr(resposta, attr, None)
        if valor is not None:
            return str(valor)
    return str(resposta)


def run_studio_team(
    prompt_ou_clip: str,
    *,
    model_id: Optional[str] = None,
    api_key: Optional[str] = None,
    session_id: str = "studio_default",
    user_id: str = "lucas",
    stream: bool = True,
    debug_mode: bool = True,
    show_tool_calls: bool = True,
    print_output: bool = True,
    session_db_path: Optional[Path | str] = None,
    logger_db: Optional[StudioLoggerDB] = None,
) -> Dict[str, Any]:
    """Executa o time multiagente Agno para um prompt livre ou caminho/nome de clipe.

    Registra início e fim da execução no `StudioLoggerDB` (SQLite + Excel) e retorna
    um dicionário estruturado com a resposta consolidada.
    """
    _exigir_agno()
    db = logger_db or StudioLoggerDB()
    modelo = model_id or resolver_modelo_padrao()
    prompt_final = _montar_prompt_execucao(prompt_ou_clip)

    exec_uid = db.registrar_execucao(
        modulo="agents.studio_team",
        acao="run_studio_team",
        status="EM_ANDAMENTO",
        origem=prompt_ou_clip[:200],
        destino=f"agno:{modelo}",
        destinatario=user_id,
        detalhes={"session_id": session_id, "debug_mode": debug_mode},
        exportar=False,
    )

    try:
        team = create_studio_team(
            model_id=modelo,
            api_key=api_key,
            session_db_path=session_db_path,
            debug_mode=debug_mode,
            show_tool_calls=show_tool_calls,
            logger_db=db,
        )

        run_kwargs = _filtrar_kwargs_suportados(
            team.run,
            {
                "session_id": session_id,
                "user_id": user_id,
                "stream": False,
            },
        )
        if print_output and stream and hasattr(team, "print_response"):
            print_kwargs = _filtrar_kwargs_suportados(
                team.print_response,
                {
                    "session_id": session_id,
                    "user_id": user_id,
                    "stream": True,
                    "show_full_reasoning": debug_mode,
                },
            )
            team.print_response(prompt_final, **print_kwargs)
            response_text = _extrair_texto_resposta(
                getattr(team, "run_response", None)
            )
        else:
            resposta = team.run(prompt_final, **run_kwargs)
            response_text = _extrair_texto_resposta(resposta)
            if print_output and response_text:
                print(response_text)

        db.finalizar_execucao(
            exec_uid,
            status="CONCLUIDO",
            detalhes={
                "session_id": session_id,
                "model": modelo,
                "tamanho_resposta": len(response_text),
            },
            exportar=True,
        )
        return {
            "ok": True,
            "execucao_uid": exec_uid,
            "session_id": session_id,
            "model": modelo,
            "prompt": prompt_final,
            "response_text": response_text,
        }
    except Exception as exc:
        db.finalizar_execucao(
            exec_uid,
            status="ERRO",
            erro=str(exc),
            exportar=True,
        )
        raise


# ---------------------------------------------------------------------------
# Agno Playground / AgentOS (visualização interativa no navegador)
# ---------------------------------------------------------------------------


def create_playground_app(
    model_id: Optional[str] = None,
    api_key: Optional[str] = None,
    session_db_path: Optional[Path | str] = None,
    debug_mode: bool = True,
) -> Any:
    """Cria a aplicação web do Agno Playground / AgentOS com o time e os 4 agentes."""
    _exigir_agno()
    agentes = create_specialist_agents(
        model_id=model_id,
        api_key=api_key,
        debug_mode=debug_mode,
    )
    team = create_studio_team(
        model_id=model_id,
        api_key=api_key,
        session_db_path=session_db_path,
        debug_mode=debug_mode,
    )

    # Agno v2.x / v3.x: AgentOS
    erros_playground: List[str] = []
    try:
        from agno.os import AgentOS  # type: ignore

        agent_os = AgentOS(
            id="gaming-media-studio",
            description="Gaming Media Studio — Time Multiagente (Leão do Frenético & Rei do ARAM)",
            agents=list(agentes.values()),
            teams=[team],
        )
        return agent_os.get_app()
    except Exception as exc:
        erros_playground.append(f"agno.os.AgentOS: {type(exc).__name__}: {exc}")

    # Agno v1.x: Playground
    try:
        from agno.playground import Playground  # type: ignore

        playground = Playground(
            agents=list(agentes.values()),
            teams=[team],
        )
        return playground.get_app()
    except Exception as exc:
        erros_playground.append(f"agno.playground.Playground: {type(exc).__name__}: {exc}")

    raise RuntimeError(
        "Não foi possível inicializar o Agno Playground / AgentOS. "
        f"Detalhes: {' | '.join(erros_playground)}. "
        "Instale as dependências web/SQLite com: pip install -U fastapi uvicorn sqlalchemy"
    )


def launch_playground(
    host: str = "127.0.0.1",
    port: int = 7777,
    model_id: Optional[str] = None,
    api_key: Optional[str] = None,
    session_db_path: Optional[Path | str] = None,
    debug_mode: bool = True,
) -> None:
    """Inicia o servidor local do Agno Playground/AgentOS para visualização no navegador."""
    app = create_playground_app(
        model_id=model_id,
        api_key=api_key,
        session_db_path=session_db_path,
        debug_mode=debug_mode,
    )
    try:
        import uvicorn  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Biblioteca 'uvicorn' não instalada. Execute: pip install uvicorn fastapi"
        ) from exc

    print(f"Iniciando Agno Playground do Gaming Media Studio em http://{host}:{port}")
    uvicorn.run(app, host=host, port=int(port))


# ---------------------------------------------------------------------------
# Interface CLI (chamável via `run_studio.py --agno` ou `python3 -m src.agents.studio_team`)
# ---------------------------------------------------------------------------


def run_studio_cli(
    prompt: Optional[str] = None,
    *,
    interactive: bool = False,
    describe_only: bool = False,
    playground: bool = False,
    host: str = "127.0.0.1",
    port: int = 7777,
    debug_mode: bool = True,
    model_id: Optional[str] = None,
    session_id: str = "studio_cli",
    logger_db: Optional[StudioLoggerDB] = None,
) -> int:
    """Ponto de entrada amigável para integrar com `run_studio.py --agno`."""
    if describe_only:
        print(format_team_overview(model_id=model_id))
        return 0

    if not AGNO_AVAILABLE:
        print(format_team_overview(model_id=model_id))
        print()
        print(AGNO_INSTALL_HINT)
        return 1

    if playground:
        launch_playground(
            host=host,
            port=port,
            model_id=model_id,
            debug_mode=debug_mode,
        )
        return 0

    if interactive or not prompt:
        print(format_team_overview(model_id=model_id))
        print("\nModo interativo do Time Agno. Digite sua instrução (ou 'sair' para encerrar).\n")
        while True:
            try:
                entrada = input("Você > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nEncerrando sessão do Time Agno.")
                return 0
            if not entrada:
                continue
            if entrada.lower() in ("sair", "exit", "quit", "q"):
                print("Sessão encerrada.")
                return 0
            run_studio_team(
                entrada,
                model_id=model_id,
                session_id=session_id,
                debug_mode=debug_mode,
                print_output=True,
                logger_db=logger_db,
            )

    run_studio_team(
        prompt,
        model_id=model_id,
        session_id=session_id,
        debug_mode=debug_mode,
        print_output=True,
        logger_db=logger_db,
    )
    return 0


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m src.agents.studio_team",
        description="Time Multiagente Agno — Gaming Media Studio (Leão do Frenético & Rei do ARAM).",
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        default=None,
        help="Prompt livre ou caminho/nome de um clipe em data/raw_clips/.",
    )
    parser.add_argument(
        "--describe",
        action="store_true",
        help="Exibe o mapa do time multiagente (funciona mesmo sem `agno` instalado).",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Abre chat interativo no terminal com o Orquestrador do Estúdio.",
    )
    parser.add_argument(
        "--playground",
        action="store_true",
        help="Inicia o servidor web local do Agno Playground/AgentOS.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host do Agno Playground.")
    parser.add_argument("--port", type=int, default=7777, help="Porta do Agno Playground.")
    parser.add_argument("--model", default=None, help="ID do modelo Gemini (ex.: gemini-3.5-flash-lite).")
    parser.add_argument("--session-id", default="studio_cli", help="ID da sessão SQLite.")
    parser.add_argument("--no-debug", action="store_true", help="Desativa logs verbosos do Agno.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    return run_studio_cli(
        prompt=args.prompt,
        interactive=args.interactive,
        describe_only=args.describe,
        playground=args.playground,
        host=args.host,
        port=args.port,
        debug_mode=not args.no_debug,
        model_id=args.model,
        session_id=args.session_id,
    )


if __name__ == "__main__":
    raise SystemExit(main())
