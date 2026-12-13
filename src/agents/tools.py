"""Ferramentas Python tipadas para o time multiagente Agno do Gaming Media Studio.

Regras invioláveis de segurança e governança:
- Todos os clipes originais em `data/raw_clips/` são estritamente **READ-ONLY**
  (nenhuma ferramenta modifica, move, renomeia ou apaga arquivos originais).
- Todas as renderizações e metadados gerados vão exclusivamente para `output/`.
- Toda ação de publicação (`POST_PUBLICACAO`), custo (`CUSTO_FINANCEIRO`) ou
  ação crítica (`ACAO_CRITICA`) registra um ASK `PENDENTE` no `StudioLoggerDB`
  para aprovação humana explícita.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.analysis.clip_analyzer import (
    ClipAnalyzer,
    inferir_jogo_por_nome,
    inspecionar_video_local,
)
from src.editing.video_editor import VideoEditor
from src.ingestion.drive_sync import (
    EXTENSOES_VIDEO_SUPORTADAS,
    calcular_hash_arquivo,
)
from src.storage.logger_db import StudioLoggerDB, resolver_raiz_projeto

CATEGORIAS_ASK_VALIDAS = (
    "POST_PUBLICACAO",
    "CUSTO_FINANCEIRO",
    "ACAO_CRITICA",
)


@dataclass
class StudioToolContext:
    """Contexto configurável de caminhos e banco para as ferramentas dos agentes."""

    raw_clips_dir: Optional[Path] = None
    output_dir: Optional[Path] = None
    channels_path: Optional[Path] = None
    prompts_path: Optional[Path] = None
    logger_db: Optional[StudioLoggerDB] = None

    def resolver_raw_clips_dir(self) -> Path:
        if self.raw_clips_dir is not None:
            return Path(self.raw_clips_dir)
        return resolver_raiz_projeto() / "data" / "raw_clips"

    def resolver_output_dir(self) -> Path:
        if self.output_dir is not None:
            return Path(self.output_dir)
        return resolver_raiz_projeto() / "output"

    def resolver_channels_path(self) -> Path:
        if self.channels_path is not None:
            return Path(self.channels_path)
        return resolver_raiz_projeto() / "config" / "channels.json"

    def resolver_prompts_path(self) -> Path:
        if self.prompts_path is not None:
            return Path(self.prompts_path)
        return resolver_raiz_projeto() / "config" / "agent_prompts.json"

    def obter_logger_db(self) -> StudioLoggerDB:
        if self.logger_db is None:
            self.logger_db = StudioLoggerDB()
        return self.logger_db


_DEFAULT_CONTEXT = StudioToolContext()


def configurar_contexto_tools(contexto: Optional[StudioToolContext] = None) -> StudioToolContext:
    """Define o contexto padrão usado pelas ferramentas (útil para testes e CLI)."""
    global _DEFAULT_CONTEXT
    _DEFAULT_CONTEXT = contexto if contexto is not None else StudioToolContext()
    return _DEFAULT_CONTEXT


def obter_contexto_tools() -> StudioToolContext:
    """Retorna o contexto ativo das ferramentas."""
    return _DEFAULT_CONTEXT


def _json_str(payload: Any) -> str:
    """Serializa resposta estruturada em JSON legível (UTF-8) para os agentes Agno."""
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _carregar_channels_json(ctx: StudioToolContext) -> Dict[str, Any]:
    caminho = ctx.resolver_channels_path()
    if not caminho.exists():
        return {"channels": {}, "platforms": {}, "governance": {}}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {"channels": {}, "platforms": {}, "governance": {}}


def _resolver_caminho_clipe_readonly(
    caminho_ou_nome: str,
    ctx: StudioToolContext,
) -> Path:
    """Resolve o caminho de um clipe em modo estritamente read-only.

    Aceita caminho absoluto existente ou nome de arquivo dentro de `data/raw_clips/`.
    """
    bruto = (caminho_ou_nome or "").strip()
    if not bruto:
        raise ValueError("Informe o nome ou caminho do clipe.")

    candidato = Path(bruto)
    if candidato.is_file():
        return candidato.resolve()

    raw_dir = ctx.resolver_raw_clips_dir()
    em_raw = raw_dir / bruto
    if em_raw.is_file():
        return em_raw.resolve()

    # Busca por nome exato em subpastas de data/raw_clips/ (read-only)
    if raw_dir.exists():
        for arquivo in sorted(raw_dir.rglob("*")):
            if arquivo.is_file() and arquivo.name == bruto:
                return arquivo.resolve()

    raise FileNotFoundError(
        f"Clipe '{caminho_ou_nome}' não encontrado em {raw_dir}."
    )


def _parse_json_seguro(texto: str, padrao: Any) -> Any:
    if not texto or not texto.strip():
        return padrao
    try:
        return json.loads(texto)
    except (TypeError, json.JSONDecodeError):
        return padrao


# ---------------------------------------------------------------------------
# Ferramentas expostas aos agentes Agno
# ---------------------------------------------------------------------------


def listar_clipes_disponiveis(
    incluir_ja_processados: bool = False,
    limite: int = 50,
) -> str:
    """Lista clipes de vídeo disponíveis em `data/raw_clips/` (estritamente read-only).

    Args:
        incluir_ja_processados: Se True, inclui clipes que já foram analisados no SQLite.
        limite: Quantidade máxima de clipes retornados na listagem.

    Returns:
        String JSON com a lista de clipes, tamanho, hash SHA-256, jogo inferido e status.
    """
    ctx = obter_contexto_tools()
    raw_dir = ctx.resolver_raw_clips_dir()
    db = ctx.obter_logger_db()

    if not raw_dir.exists():
        return _json_str(
            {
                "pasta_raw_clips": str(raw_dir),
                "total_encontrados": 0,
                "clipes": [],
                "aviso": "Pasta data/raw_clips/ ainda não existe ou está vazia.",
            }
        )

    clipes: List[Dict[str, Any]] = []
    limite_efetivo = max(1, min(int(limite), 200))

    for arquivo in sorted(raw_dir.rglob("*")):
        if not arquivo.is_file():
            continue
        if arquivo.suffix.lower() not in EXTENSOES_VIDEO_SUPORTADAS:
            continue

        file_hash = calcular_hash_arquivo(arquivo)
        ja_processado = db.clipe_ja_processado(file_hash=file_hash)
        if ja_processado and not incluir_ja_processados:
            continue

        jogo_inferido = inferir_jogo_por_nome(arquivo.name)
        canal_sugerido = (
            "leao_do_frenetico"
            if jogo_inferido == "valorant"
            else "rei_do_aram"
            if jogo_inferido == "lol"
            else ""
        )
        clipes.append(
            {
                "arquivo_nome": arquivo.name,
                "arquivo_caminho": str(arquivo.resolve()),
                "tamanho_mb": round(arquivo.stat().st_size / (1024 * 1024), 2),
                "file_hash": file_hash,
                "jogo_inferido_nome": jogo_inferido,
                "canal_sugerido": canal_sugerido,
                "ja_processado": ja_processado,
            }
        )
        if len(clipes) >= limite_efetivo:
            break

    return _json_str(
        {
            "pasta_raw_clips": str(raw_dir),
            "modo_acesso": "READ_ONLY",
            "total_retornados": len(clipes),
            "clipes": clipes,
        }
    )


def inspecionar_clipe_tecnico(caminho_ou_nome: str) -> str:
    """Executa pré-checagem técnica local (FFprobe + FFmpeg volumedetect) em um clipe.

    Valida integridade do arquivo, duração, resolução, FPS e presença de áudio
    audível sem gastar chamadas da Gemini API e sem alterar o arquivo original.

    Args:
        caminho_ou_nome: Nome do arquivo em `data/raw_clips/` ou caminho completo.

    Returns:
        String JSON com metadados técnicos e recomendação de pré-triagem.
    """
    ctx = obter_contexto_tools()
    try:
        caminho = _resolver_caminho_clipe_readonly(caminho_ou_nome, ctx)
    except (FileNotFoundError, ValueError) as exc:
        return _json_str({"ok": False, "erro": str(exc)})

    inspecao = inspecionar_video_local(caminho)
    if inspecao.corrompido or not inspecao.valido:
        recomendacao = "DESCARTADO_SEM_QUERER"
    elif not inspecao.tem_audio_valido:
        recomendacao = "DESCARTADO_SEM_AUDIO"
    else:
        recomendacao = "APTO_PARA_TRIAGEM_MULTIMODAL"

    jogo_nome = inferir_jogo_por_nome(caminho.name)
    return _json_str(
        {
            "ok": True,
            "arquivo_nome": caminho.name,
            "arquivo_caminho": str(caminho),
            "jogo_inferido_nome": jogo_nome,
            "inspecao": inspecao.to_dict(),
            "recomendacao_pre_triagem": recomendacao,
            "regra_integridade": "Arquivo original preservado (read-only).",
        }
    )


def executar_triagem_multimodal_clipe(
    caminho_ou_nome: str,
    salvar_no_db: bool = True,
) -> str:
    """Executa a triagem multimodal completa (FFprobe + Gemini Vídeo/Áudio) em um clipe.

    Classifica em APROVADO, DESCARTADO_SEM_AUDIO, DESCARTADO_ATRASADO,
    DESCARTADO_CHEAT_REVIEW ou DESCARTADO_SEM_QUERER e extrai roteiro inicial.

    Args:
        caminho_ou_nome: Nome do arquivo em `data/raw_clips/` ou caminho completo.
        salvar_no_db: Se True, persiste o resultado na tabela `clipes_analisados`.

    Returns:
        String JSON com o manifesto de triagem completo do clipe.
    """
    ctx = obter_contexto_tools()
    try:
        caminho = _resolver_caminho_clipe_readonly(caminho_ou_nome, ctx)
    except (FileNotFoundError, ValueError) as exc:
        return _json_str({"ok": False, "erro": str(exc)})

    analyzer = ClipAnalyzer(
        logger_db=ctx.obter_logger_db(),
        prompts_path=ctx.resolver_prompts_path(),
        channels_path=ctx.resolver_channels_path(),
    )
    try:
        resultado = analyzer.analisar_clipe(
            caminho,
            usar_gemini=True,
            salvar_no_db=salvar_no_db,
        )
        if salvar_no_db:
            analyzer.salvar_manifesto_triagem()
        return _json_str({"ok": True, "triagem": resultado})
    except Exception as exc:
        return _json_str(
            {
                "ok": False,
                "arquivo_nome": caminho.name,
                "erro": str(exc),
            }
        )


def consultar_identidade_canal(canal_id: str = "todos") -> str:
    """Consulta identidade visual, tom editorial, templates e hashtags em `config/channels.json`.

    Args:
        canal_id: `'leao_do_frenetico'`, `'rei_do_aram'` ou `'todos'`.

    Returns:
        String JSON com a configuração completa do(s) canal(is) e plataformas.
    """
    ctx = obter_contexto_tools()
    cfg = _carregar_channels_json(ctx)
    canais = cfg.get("channels") or {}
    plataformas = cfg.get("platforms") or {}

    chave = (canal_id or "todos").strip().lower()
    if chave in ("", "todos", "all"):
        return _json_str(
            {
                "ok": True,
                "player_nicks": cfg.get("player_nicks", ["lucas734", "lucassimoni"]),
                "canais": canais,
                "plataformas": list(plataformas.keys()),
            }
        )

    # Aliases amigáveis
    alias_map = {
        "valorant": "leao_do_frenetico",
        "frenetico": "leao_do_frenetico",
        "lol": "rei_do_aram",
        "aram": "rei_do_aram",
    }
    chave = alias_map.get(chave, chave)

    if chave not in canais:
        return _json_str(
            {
                "ok": False,
                "erro": f"Canal '{canal_id}' não encontrado.",
                "canais_disponiveis": list(canais.keys()),
            }
        )

    return _json_str(
        {
            "ok": True,
            "canal_id": chave,
            "identidade": canais[chave],
            "plataformas": plataformas,
        }
    )


def consultar_regras_governanca_e_orcamento() -> str:
    """Consulta orçamento mensal de API, gasto acumulado, limites e ASKs pendentes.

    Ferramenta principal do agente Gatekeeper / CFO para validar riscos e custos
    antes de recomendar qualquer publicação ou operação paga.

    Returns:
        String JSON com regras de governança, consumo atual de API e fila de ASKs.
    """
    ctx = obter_contexto_tools()
    cfg = _carregar_channels_json(ctx)
    gov = cfg.get("governance") or {}
    db = ctx.obter_logger_db()

    orcamento_mensal = float(gov.get("monthly_api_budget_usd", 25.0))
    alerta_pct = float(gov.get("alert_budget_threshold_pct", 80.0))
    custo_acumulado = round(db.obter_custo_total_usd(), 6)
    pct_utilizado = (
        round((custo_acumulado / orcamento_mensal) * 100.0, 2)
        if orcamento_mensal > 0
        else 0.0
    )

    pendentes = db.listar_asks(status="PENDENTE")
    por_categoria: Dict[str, int] = {cat: 0 for cat in CATEGORIAS_ASK_VALIDAS}
    for ask in pendentes:
        cat = str(ask.get("categoria") or "ACAO_CRITICA")
        por_categoria[cat] = por_categoria.get(cat, 0) + 1

    return _json_str(
        {
            "ok": True,
            "governanca": {
                "auto_publish_enabled": bool(gov.get("auto_publish_enabled", False)),
                "ask_required_categories": list(
                    gov.get("ask_required_categories", CATEGORIAS_ASK_VALIDAS)
                ),
                "max_daily_posts_per_channel": int(
                    gov.get("max_daily_posts_per_channel", 3)
                ),
                "monthly_api_budget_usd": orcamento_mensal,
                "alert_budget_threshold_pct": alerta_pct,
            },
            "orcamento_status": {
                "custo_acumulado_usd": custo_acumulado,
                "saldo_restante_usd": round(max(0.0, orcamento_mensal - custo_acumulado), 4),
                "percentual_utilizado": pct_utilizado,
                "em_alerta": pct_utilizado >= alerta_pct,
                "orcamento_excedido": custo_acumulado >= orcamento_mensal,
            },
            "asks_pendentes": {
                "total": len(pendentes),
                "por_categoria": por_categoria,
            },
        }
    )


def renderizar_clipe_multiplataforma(
    caminho_ou_nome_clipe: str,
    canal_id: str,
    inicio_seg: float,
    fim_seg: float,
    resumo_jogada: str = "",
    titulo_curto: str = "",
    titulo_youtube: str = "",
    thumb_headline: str = "",
    legenda_post: str = "",
    hashtags_csv: str = "",
    legendas_json: str = "[]",
    zooms_chat_json: str = "[]",
    plataformas_csv: str = "todas",
    seq: int = 1,
) -> str:
    """Aciona o `VideoEditor` para renderizar cortes 9:16 e 16:9 + thumbnails + JSON em `output/`.

    NUNCA modifica o clipe original em `data/raw_clips/`. Todas as entregas são
    criadas em `output/<canal_id>/<plataforma>/`.

    Args:
        caminho_ou_nome_clipe: Nome do arquivo em `data/raw_clips/` ou caminho completo.
        canal_id: `'leao_do_frenetico'` ou `'rei_do_aram'`.
        inicio_seg: Segundo inicial do corte no vídeo original.
        fim_seg: Segundo final do corte no vídeo original.
        resumo_jogada: Breve resumo da jogada/zoeira.
        titulo_curto: Título otimizado para TikTok / Reels / Shorts.
        titulo_youtube: Título otimizado para YouTube Horizontal.
        thumb_headline: Texto curto em CAIXA ALTA (máx. 4 palavras) para thumbnail.
        legenda_post: Legenda do post em PT-BR.
        hashtags_csv: Hashtags separadas por vírgula (ex.: `#valorant,#leaodofrenetico`).
        legendas_json: JSON array de legendas `[{"inicio_seg": 1.0, "fim_seg": 3.0, "texto": "...", "destaque": true}]`.
        zooms_chat_json: JSON array de zooms `[{"inicio_seg": 2.0, "fim_seg": 4.5, "motivo": "..."}]`.
        plataformas_csv: `'todas'` ou lista separada por vírgula (`tiktok,instagram_reels,youtube_shorts,youtube_horizontal`).
        seq: Número sequencial do arquivo gerado.

    Returns:
        String JSON com a lista de arquivos renderizados em `output/`.
    """
    ctx = obter_contexto_tools()
    try:
        caminho = _resolver_caminho_clipe_readonly(caminho_ou_nome_clipe, ctx)
    except (FileNotFoundError, ValueError) as exc:
        return _json_str({"ok": False, "erro": str(exc)})

    legendas = _parse_json_seguro(legendas_json, [])
    zooms_chat = _parse_json_seguro(zooms_chat_json, [])
    if not isinstance(legendas, list):
        legendas = []
    if not isinstance(zooms_chat, list):
        zooms_chat = []

    hashtags = [
        tag.strip()
        for tag in (hashtags_csv or "").split(",")
        if tag.strip()
    ]

    plataformas: Optional[Sequence[str]] = None
    if plataformas_csv and plataformas_csv.strip().lower() not in ("todas", "all"):
        plataformas = [
            p.strip() for p in plataformas_csv.split(",") if p.strip()
        ]

    file_hash = calcular_hash_arquivo(caminho)
    clip_id = f"clip_{file_hash[:12]}"
    thumb_ts = round((float(inicio_seg) + float(fim_seg)) / 2.0, 2)

    clipe_manifesto: Dict[str, Any] = {
        "clip_id": clip_id,
        "file_hash": file_hash,
        "arquivo_nome": caminho.name,
        "arquivo_caminho": str(caminho),
        "canal_id": canal_id,
        "status_triagem": "APROVADO",
        "resumo_jogada": resumo_jogada or titulo_curto or caminho.stem,
        "corte": {
            "inicio_seg": float(inicio_seg),
            "fim_seg": float(fim_seg),
        },
        "legendas": legendas,
        "zooms_chat": zooms_chat,
        "thumbnail": {
            "timestamp_seg": thumb_ts,
            "texto_principal": (thumb_headline or titulo_curto or "ZOEIRA INSANA").upper(),
            "subtexto": resumo_jogada[:60] if resumo_jogada else "",
        },
        "metadados_post": {
            "titulo_curto": titulo_curto or resumo_jogada or caminho.stem,
            "titulo_youtube": titulo_youtube or titulo_curto or caminho.stem,
            "legenda_post": legenda_post or resumo_jogada,
            "hashtags": hashtags,
        },
    }

    editor = VideoEditor(
        config_path=ctx.resolver_channels_path(),
        output_dir=ctx.resolver_output_dir(),
        logger_db=ctx.obter_logger_db(),
    )

    try:
        entregas = editor.editar_clipe_todas_plataformas(
            clipe=clipe_manifesto,
            plataformas=plataformas,
            seq=int(seq),
        )
        return _json_str(
            {
                "ok": True,
                "clip_id": clip_id,
                "canal_id": canal_id,
                "original_preservado": str(caminho),
                "total_entregas": len(entregas),
                "entregas": entregas,
            }
        )
    except Exception as exc:
        return _json_str(
            {
                "ok": False,
                "clip_id": clip_id,
                "erro": str(exc),
            }
        )


def registrar_ask_aprovacao(
    categoria: str,
    titulo: str,
    descricao: str,
    canal_id: str = "",
    plataforma: str = "",
    custo_estimado_usd: float = 0.0,
    caminho_midia: str = "",
    caminho_thumb: str = "",
    payload_json: str = "{}",
) -> str:
    """Registra um ASK de aprovação humana (`PENDENTE`) no `StudioLoggerDB`.

    Obrigatório antes de qualquer publicação (`POST_PUBLICACAO`), gasto financeiro
    (`CUSTO_FINANCEIRO`) ou ação crítica (`ACAO_CRITICA`).

    Args:
        categoria: Uma de `POST_PUBLICACAO`, `CUSTO_FINANCEIRO` ou `ACAO_CRITICA`.
        titulo: Título claro e objetivo do pedido de aprovação.
        descricao: Contexto completo para o operador humano decidir.
        canal_id: Canal relacionado (`leao_do_frenetico`, `rei_do_aram` ou `studio`).
        plataforma: Plataforma alvo (`tiktok`, `instagram_reels`, `youtube_shorts`, `youtube_horizontal`, `gemini_api`).
        custo_estimado_usd: Custo estimado em dólares (0.0 se não aplicável).
        caminho_midia: Caminho do vídeo renderizado em `output/` (se houver).
        caminho_thumb: Caminho da thumbnail em `output/` (se houver).
        payload_json: Metadados extras em JSON string (ex.: copy, hashtags, risco).

    Returns:
        String JSON com `ask_uid` criado e status `PENDENTE`.
    """
    cat_norm = (categoria or "").strip().upper()
    if cat_norm not in CATEGORIAS_ASK_VALIDAS:
        return _json_str(
            {
                "ok": False,
                "erro": (
                    f"Categoria inválida: '{categoria}'. "
                    f"Use uma de: {', '.join(CATEGORIAS_ASK_VALIDAS)}"
                ),
            }
        )

    ctx = obter_contexto_tools()
    db = ctx.obter_logger_db()
    payload = _parse_json_seguro(payload_json, {})
    if not isinstance(payload, dict):
        payload = {"dados": payload}

    ask_uid = db.criar_ask(
        {
            "categoria": cat_norm,
            "canal_id": canal_id,
            "plataforma": plataforma,
            "titulo": titulo,
            "descricao": descricao,
            "custo_estimado_usd": float(custo_estimado_usd or 0.0),
            "payload": payload,
            "caminho_midia": caminho_midia,
            "caminho_thumb": caminho_thumb,
            "status": "PENDENTE",
        },
        exportar=False,
    )
    db.registrar_execucao(
        modulo="agents.gatekeeper",
        acao="CRIAR_ASK",
        status="BLOQUEADO_AGUARDANDO_ASK",
        origem=canal_id or "studio",
        destino=plataforma or cat_norm,
        destinatario="operador_humano",
        detalhes={
            "ask_uid": ask_uid,
            "categoria": cat_norm,
            "titulo": titulo,
            "custo_estimado_usd": float(custo_estimado_usd or 0.0),
        },
        exportar=True,
    )
    ask_criado = db.obter_ask(ask_uid)
    return _json_str(
        {
            "ok": True,
            "ask_uid": ask_uid,
            "status": "PENDENTE",
            "mensagem": "ASK registrado com sucesso. Aguardando aprovação humana explícita.",
            "ask": ask_criado,
        }
    )


def listar_asks_pendentes(categoria: str = "") -> str:
    """Lista ASKs atualmente com status `PENDENTE` no `StudioLoggerDB`.

    Args:
        categoria: Filtro opcional (`POST_PUBLICACAO`, `CUSTO_FINANCEIRO`, `ACAO_CRITICA` ou vazio para todas).

    Returns:
        String JSON com a fila atual de ASKs pendentes.
    """
    ctx = obter_contexto_tools()
    db = ctx.obter_logger_db()
    cat = (categoria or "").strip().upper() or None
    pendentes = db.listar_asks(status="PENDENTE", categoria=cat)
    return _json_str(
        {
            "ok": True,
            "total_pendentes": len(pendentes),
            "asks": pendentes,
        }
    )


ALL_STUDIO_TOOLS = [
    listar_clipes_disponiveis,
    inspecionar_clipe_tecnico,
    executar_triagem_multimodal_clipe,
    consultar_identidade_canal,
    consultar_regras_governanca_e_orcamento,
    renderizar_clipe_multiplataforma,
    registrar_ask_aprovacao,
    listar_asks_pendentes,
]
