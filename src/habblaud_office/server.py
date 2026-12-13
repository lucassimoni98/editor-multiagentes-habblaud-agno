"""Servidor HTTP leve em Python puro para o Escritório Virtual Habblaud.

Fornece:
- ``GET /`` -> interface pixel-art 8-bit full-bleed (`office.html`)
- ``GET /api/health`` -> verificação de saúde do servidor
- ``GET /api/state`` -> estado ao vivo do estúdio, agentes, canais, orçamento e ASKs
- ``GET /api/media/video?path=<caminho>`` -> streaming seguro de vídeo com HTTP ``Range`` (206)
- ``GET /api/media/thumb?path=<caminho>`` -> entrega segura de thumbnail (PNG/JPG/WEBP)
- ``POST /api/asks/<ask_uid>/approve`` -> aprova ASK no SQLite e exporta Excel
- ``POST /api/asks/<ask_uid>/reject`` -> rejeita ASK no SQLite e exporta Excel
- ``POST /api/asks/demo`` -> gera ASK de demonstração (vinculando vídeo real se disponível)
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import sys
import threading
import urllib.parse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.orchestrator.approvals import ApprovalManager, CATEGORIAS_ASK, carregar_config_canais
from src.orchestrator.heartbeat import HeartbeatConfig, HeartbeatOrchestrator
from src.storage.logger_db import StudioLoggerDB, agora_iso, resolver_raiz_projeto

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 4747

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
STREAM_CHUNK_SIZE = 65536
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# Metadados dos 5 agentes do escritório virtual
AGENTES_DEFINICAO: List[Dict[str, str]] = [
    {
        "id": "ingestor",
        "name": "Ingestor",
        "role": "Monitora Drive e capta novos clipes brutos",
        "room": "leao_do_frenetico",
        "default_speech": "Monitorando pasta de clipes...",
    },
    {
        "id": "triador",
        "name": "Triador IA",
        "role": "Avalia áudio, jogo e Score Zoeira",
        "room": "rei_do_aram",
        "default_speech": "Analisando pérolas do all-chat...",
    },
    {
        "id": "editor",
        "name": "Diretor Zoeira",
        "role": "Edita cortes 9:16/16:9 com zoom no chat",
        "room": "leao_do_frenetico",
        "default_speech": "Renderizando cortes com zoom!",
    },
    {
        "id": "brand_copy",
        "name": "Brand & Copy",
        "role": "Cria títulos, hashtags, thumbs e fila de posts",
        "room": "rei_do_aram",
        "default_speech": "Lapidando títulos virais...",
    },
    {
        "id": "gatekeeper",
        "name": "Gatekeeper CFO",
        "role": "Guardião do cofre, orçamento e ações críticas",
        "room": "ceo_vault",
        "default_speech": "Cofre trancado. Governança ativa!",
    },
]

# Exemplos realistas para o botão "Simular ASK"
DEMO_ASKS_CATALOG: List[Dict[str, Any]] = [
    {
        "categoria": "POST_PUBLICACAO",
        "canal_id": "leao_do_frenetico",
        "plataforma": "tiktok",
        "titulo": "O cara deu RAGE no modo FRENÉTICO 😂 | Clutch 1v4 de Sheriff",
        "descricao": (
            "Corte 9:16 pronto com zoom no chat e legenda destacada. "
            "Assista ao preview antes de aprovar a publicação no TikTok @leaodofrenetico."
        ),
        "custo_estimado_usd": 0.0,
        "caminho_midia": "",
        "caminho_thumb": "",
        "payload": {
            "demo": True,
            "score_zoeira": 94,
            "legenda": "O cara tiltou no modo que ninguém leva a sério 😂🦁 #valorantbr #leaodofrenetico",
            "hashtags": ["#valorant", "#valorantbr", "#leaodofrenetico", "#frenetico"],
        },
    },
    {
        "categoria": "CUSTO_FINANCEIRO",
        "canal_id": "studio",
        "plataforma": "gemini_api",
        "titulo": "Autorizar lote extra de análise IA + impulsionamento (US$ 4.50)",
        "descricao": (
            "Lote especial com 18 clipes longos de Valorant e ARAM. "
            "Custo estimado de US$ 4.50 dentro do teto mensal. Requer OK do CFO/Lucas."
        ),
        "custo_estimado_usd": 4.50,
        "caminho_midia": "",
        "caminho_thumb": "",
        "payload": {
            "demo": True,
            "tipo_alerta": "APROVACAO_GASTO_EXTRA",
            "clipes_no_lote": 18,
        },
    },
    {
        "categoria": "POST_PUBLICACAO",
        "canal_id": "rei_do_aram",
        "plataforma": "youtube_shorts",
        "titulo": "Build proibida + zoeira no all-chat do ARAM 👑💀",
        "descricao": (
            "Corte vertical de jogada absurda na ponte do ARAM com reação no all-chat. "
            "Assista ao vídeo antes de liberar no YouTube Shorts @reidoaram."
        ),
        "custo_estimado_usd": 0.0,
        "caminho_midia": "",
        "caminho_thumb": "",
        "payload": {
            "demo": True,
            "score_zoeira": 91,
            "legenda": "A coroa é no gelo, a zoeira é no all-chat 👑❄️ #aram #reidoaram",
            "hashtags": ["#leagueoflegends", "#aram", "#reidoaram", "#shorts"],
        },
    },
    {
        "categoria": "ACAO_CRITICA",
        "canal_id": "studio",
        "plataforma": "storage_cleanup",
        "titulo": "Limpeza de arquivos brutos já processados (> 30 dias)",
        "descricao": (
            "Ação crítica detectada: arquivar e remover 12 clipes brutos já renderizados "
            "para liberar 8.4 GB em disco. Requer aprovação explícita."
        ),
        "custo_estimado_usd": 0.0,
        "caminho_midia": "",
        "caminho_thumb": "",
        "payload": {
            "demo": True,
            "arquivos_afetados": 12,
            "espaco_gb": 8.4,
        },
    },
]


def _resolver_caminho_html() -> Path:
    """Resolve o caminho de `office.html` compatível com execução normal e PyInstaller."""
    candidato_local = Path(__file__).resolve().parent / "office.html"
    if candidato_local.exists():
        return candidato_local
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidato_bundle = Path(meipass) / "src" / "habblaud_office" / "office.html"
        if candidato_bundle.exists():
            return candidato_bundle
    return candidato_local


def _obter_raizes_midia_permitidas(raiz_projeto: Optional[Path] = None) -> List[Path]:
    """Retorna os diretórios estritamente permitidos para servir vídeo/thumbnail."""
    raiz = (raiz_projeto or resolver_raiz_projeto()).resolve()
    return [
        (raiz / "output").resolve(),
        (raiz / "data" / "raw_clips").resolve(),
    ]


def _esta_dentro_de(caminho: Path, raiz: Path) -> bool:
    """Verifica se `caminho` está contido em `raiz` (compatível com Python 3.9+)."""
    try:
        caminho.relative_to(raiz)
        return True
    except ValueError:
        return False


def _validar_caminho_midia(
    raw_path: str,
    raiz_projeto: Optional[Path] = None,
    allowed_roots: Optional[Sequence[Path]] = None,
) -> Tuple[Optional[Path], Optional[int], str]:
    """Valida um caminho de mídia estritamente dentro de `output/` ou `data/raw_clips/`.

    Returns:
        Tupla ``(caminho_resolvido, status_erro, mensagem_erro)``.
        Em caso de sucesso, ``status_erro`` é ``None``.
        Para caminhos fora das raízes permitidas, retorna ``403`` (Forbidden).
        Para arquivos inexistentes dentro das raízes permitidas, retorna ``404`` (Not Found).
    """
    texto = (raw_path or "").strip()
    if not texto:
        return None, HTTPStatus.BAD_REQUEST, "Parâmetro 'path' é obrigatório."

    raiz = (raiz_projeto or resolver_raiz_projeto()).resolve()
    raizes = [Path(r).resolve() for r in (allowed_roots or _obter_raizes_midia_permitidas(raiz))]

    candidato = Path(texto)
    if not candidato.is_absolute():
        candidato = raiz / candidato

    try:
        resolvido = candidato.resolve()
    except OSError:
        return None, HTTPStatus.FORBIDDEN, "Caminho de mídia inválido."

    if not any(_esta_dentro_de(resolvido, r) for r in raizes):
        return (
            None,
            HTTPStatus.FORBIDDEN,
            "Acesso negado: caminho fora dos diretórios permitidos (output/ ou data/raw_clips/).",
        )

    if not resolvido.exists() or not resolvido.is_file():
        return None, HTTPStatus.NOT_FOUND, "Arquivo de mídia não encontrado."

    return resolvido, None, ""


def _parse_range_header(range_header: str, file_size: int) -> Optional[Tuple[int, int]]:
    """Interpreta header HTTP ``Range: bytes=...`` retornando ``(start, end)`` inclusivo."""
    if not range_header or file_size <= 0:
        return None
    valor = range_header.strip()
    match = _RANGE_RE.match(valor)
    if not match:
        return None

    start_s, end_s = match.group(1), match.group(2)
    if not start_s and not end_s:
        return None

    if not start_s:
        # Suffix range: bytes=-500 -> últimos 500 bytes
        suffix_len = int(end_s)
        if suffix_len <= 0:
            return None
        start = max(0, file_size - suffix_len)
        end = file_size - 1
        return start, end

    start = int(start_s)
    end = int(end_s) if end_s else file_size - 1
    if start >= file_size or start < 0 or end < start:
        return None
    end = min(end, file_size - 1)
    return start, end


def _encontrar_midia_demo_real(
    canal_id: str,
    raiz_projeto: Optional[Path] = None,
) -> Tuple[str, str]:
    """Localiza um vídeo real (e opcionalmente thumb) em `output/` ou `data/raw_clips/`.

    Retorna caminhos relativos à raiz do projeto em formato POSIX para facilitar
    o preview imediato no player ``<video controls>`` ao testar ASKs demo.
    """
    raiz = (raiz_projeto or resolver_raiz_projeto()).resolve()
    output_dir = raiz / "output"
    raw_dir = raiz / "data" / "raw_clips"

    video_encontrado: Optional[Path] = None
    thumb_encontrada: Optional[Path] = None

    # 1. Prioriza vídeos prontos em output/<canal_id>/ e depois qualquer vídeo em output/
    if output_dir.exists():
        pastas_busca = [output_dir / canal_id, output_dir] if canal_id else [output_dir]
        for pasta in pastas_busca:
            if not pasta.exists():
                continue
            for arq in sorted(pasta.rglob("*")):
                if not arq.is_file():
                    continue
                suf = arq.suffix.lower()
                if video_encontrado is None and suf in VIDEO_EXTENSIONS:
                    video_encontrado = arq
                if thumb_encontrada is None and suf in IMAGE_EXTENSIONS:
                    thumb_encontrada = arq
            if video_encontrado is not None:
                break

    # 2. Fallback para clipes reais em data/raw_clips/ (filtrando pelo jogo do canal se possível)
    if video_encontrado is None and raw_dir.exists():
        videos_raw = [
            arq
            for arq in sorted(raw_dir.rglob("*"))
            if arq.is_file() and arq.suffix.lower() in VIDEO_EXTENSIONS
        ]
        if videos_raw:
            palavras_canal = (
                ("valorant", "frenetico", "leao")
                if canal_id == "leao_do_frenetico"
                else ("league", "lol", "aram")
                if canal_id == "rei_do_aram"
                else ()
            )
            for arq in videos_raw:
                nome_low = arq.name.lower()
                if any(p in nome_low for p in palavras_canal):
                    video_encontrado = arq
                    break
            if video_encontrado is None:
                video_encontrado = videos_raw[0]

    def _rel(p: Optional[Path]) -> str:
        if p is None:
            return ""
        try:
            return p.resolve().relative_to(raiz).as_posix()
        except ValueError:
            return str(p)

    return _rel(video_encontrado), _rel(thumb_encontrada)


def _parse_iso_datetime(valor: Optional[str]) -> Optional[datetime]:
    """Converte string ISO-8601 UTC para datetime aware com fallback seguro."""
    if not valor:
        return None
    try:
        texto = valor.strip()
        if texto.endswith("Z"):
            texto = texto[:-1] + "+00:00"
        return datetime.fromisoformat(texto)
    except ValueError:
        return None


def _listar_execucoes_recentes(logger_db: StudioLoggerDB, limit: int = 15) -> List[Dict[str, Any]]:
    """Lê as execuções mais recentes diretamente da tabela `execucoes` do SQLite."""
    with logger_db._conectar() as conn:
        rows = conn.execute(
            "SELECT * FROM execucoes ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()

    resultado: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        raw_detalhes = item.get("detalhes_json") or "{}"
        try:
            item["detalhes"] = json.loads(raw_detalhes)
        except (TypeError, json.JSONDecodeError):
            item["detalhes"] = {}
        resultado.append(item)
    return resultado


def _mapear_modulo_para_agente(modulo: str, acao: str = "") -> str:
    """Associa um nome de módulo/ação de execução a um dos 5 agentes do escritório."""
    texto = f"{modulo} {acao}".lower()
    if any(chave in texto for chave in ("ingest", "drive", "download", "watcher")):
        return "ingestor"
    if any(chave in texto for chave in ("triag", "analis", "analysis", "gemini", "score")):
        return "triador"
    if any(chave in texto for chave in ("edit", "ffmpeg", "corte", "compil", "render")):
        return "editor"
    if any(chave in texto for chave in ("brand", "thumb", "copy", "titulo", "publish", "post")):
        return "brand_copy"
    return "gatekeeper"


def _mapear_ask_para_agente(ask: Dict[str, Any]) -> str:
    """Determina qual bonequinho pisca o balão `! ASK !` para um ASK específico."""
    categoria = str(ask.get("categoria") or "").upper()
    if categoria in ("CUSTO_FINANCEIRO", "ACAO_CRITICA"):
        return "gatekeeper"
    if categoria == "POST_PUBLICACAO":
        return "brand_copy"
    return "gatekeeper"


def _mapear_ask_para_sala(ask: Dict[str, Any]) -> str:
    """Determina em qual sala do escritório o alerta visual do ASK deve pulsar."""
    canal = str(ask.get("canal_id") or "").lower()
    if canal in ("leao_do_frenetico", "rei_do_aram"):
        return canal
    return "ceo_vault"


def _montar_resumo_canais(
    config_canais: Dict[str, Any],
    clipes: List[Dict[str, Any]],
    cortes: List[Dict[str, Any]],
    asks_pendentes: List[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Agrega estatísticas de clipes, cortes e ASKs para os canais oficiais."""
    canais_cfg = config_canais.get("channels") or {}
    canais_alvo = ["leao_do_frenetico", "rei_do_aram"]
    resumo: Dict[str, Dict[str, Any]] = {}

    for canal_id in canais_alvo:
        cfg = canais_cfg.get(canal_id) or {}
        clipes_canal = [c for c in clipes if c.get("canal_id") == canal_id]
        aprovados = [
            c
            for c in clipes_canal
            if str(c.get("status_triagem") or "").upper().startswith("APROVADO")
        ]
        cortes_canal = [c for c in cortes if c.get("canal_id") == canal_id]
        asks_canal = [a for a in asks_pendentes if a.get("canal_id") == canal_id]

        resumo[canal_id] = {
            "id": canal_id,
            "name": cfg.get("name") or canal_id,
            "handle": cfg.get("handle") or f"@{canal_id}",
            "game": cfg.get("game_display") or cfg.get("game") or "",
            "palette": cfg.get("palette") or {},
            "clipes_total": len(clipes_canal),
            "clipes_aprovados": len(aprovados),
            "clipes_descartados": max(0, len(clipes_canal) - len(aprovados)),
            "cortes_total": len(cortes_canal),
            "asks_pendentes": len(asks_canal),
        }

    return resumo


def _montar_estado_agentes(
    execucoes: List[Dict[str, Any]],
    asks_enriquecidos: List[Dict[str, Any]],
    custo_total_usd: float,
    orcamento_mensal_usd: float,
) -> List[Dict[str, Any]]:
    """Calcula o estado vivo, fala e sinalização piscante de cada um dos 5 agentes."""
    agora = datetime.now(timezone.utc)
    ultima_exec_por_agente: Dict[str, Dict[str, Any]] = {}
    for execucao in execucoes:
        agente_id = _mapear_modulo_para_agente(
            str(execucao.get("modulo") or ""),
            str(execucao.get("acao") or ""),
        )
        if agente_id not in ultima_exec_por_agente:
            ultima_exec_por_agente[agente_id] = execucao

    asks_pendentes_por_agente: Dict[str, List[Dict[str, Any]]] = {}
    for ask in asks_enriquecidos:
        if ask.get("status") == "PENDENTE":
            agente_id = str(ask.get("assigned_agent") or "gatekeeper")
            asks_pendentes_por_agente.setdefault(agente_id, []).append(ask)

    agentes: List[Dict[str, Any]] = []
    for definicao in AGENTES_DEFINICAO:
        agente_id = definicao["id"]
        pendentes = asks_pendentes_por_agente.get(agente_id, [])
        ultima_exec = ultima_exec_por_agente.get(agente_id)

        status = "IDLE"
        speech = definicao["default_speech"]
        last_activity = ""

        if ultima_exec:
            last_activity = str(
                ultima_exec.get("finalizado_em") or ultima_exec.get("iniciado_em") or ""
            )
            dt_exec = _parse_iso_datetime(last_activity)
            exec_status = str(ultima_exec.get("status") or "").upper()
            acao = str(ultima_exec.get("acao") or "")
            if exec_status in ("EM_ANDAMENTO", "INICIADO") or (
                dt_exec is not None and (agora - dt_exec).total_seconds() <= 600
            ):
                status = "WORKING"
                speech = f"{acao.replace('_', ' ').title()} ({exec_status.lower()})"

        if agente_id == "gatekeeper" and not pendentes:
            speech = f"Gasto: US$ {custo_total_usd:.2f} / US$ {orcamento_mensal_usd:.2f}"

        blinking = len(pendentes) > 0
        if blinking:
            status = "ASK_BLINKING"
            primeiro = pendentes[0]
            cat = str(primeiro.get("categoria") or "ASK")
            if cat == "CUSTO_FINANCEIRO":
                custo = float(primeiro.get("custo_estimado_usd") or 0.0)
                speech = f"! ASK $ ! Aprovar US$ {custo:.2f}?"
            elif cat == "POST_PUBLICACAO":
                plat = str(primeiro.get("plataforma") or "rede").upper()
                speech = f"! ASK POST ! Ver vídeo ({plat})!"
            else:
                speech = "! ASK CRÍTICO ! Precisa do seu OK!"

        agentes.append(
            {
                "id": agente_id,
                "name": definicao["name"],
                "role": definicao["role"],
                "room": definicao["room"],
                "status": status,
                "blinking": blinking,
                "pending_asks_count": len(pendentes),
                "pending_ask_uids": [a["ask_uid"] for a in pendentes],
                "speech": speech,
                "last_activity": last_activity,
            }
        )

    return agentes


def build_office_state(
    logger_db: StudioLoggerDB,
    approval_manager: ApprovalManager,
    raiz_projeto: Optional[Path] = None,
    heartbeat_status: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Monta o snapshot completo em tempo real do Escritório Virtual Habblaud."""
    raiz = (raiz_projeto or resolver_raiz_projeto()).resolve()
    raizes_midia = _obter_raizes_midia_permitidas(raiz)

    config_canais = carregar_config_canais(approval_manager.config_path)
    governance = approval_manager.recarregar_config()

    heartbeats = logger_db.listar_heartbeats(limit=10)
    execucoes = _listar_execucoes_recentes(logger_db, limit=15)
    clipes = logger_db.listar_clipes_analisados()
    cortes = logger_db.listar_cortes_gerados()
    todos_asks = approval_manager.listar_todos()

    asks_enriquecidos: List[Dict[str, Any]] = []
    for ask in todos_asks[:60]:
        copia = dict(ask)
        is_pending = str(copia.get("status") or "").upper() == "PENDENTE"
        copia["blinking"] = is_pending
        copia["assigned_agent"] = _mapear_ask_para_agente(copia)
        copia["room_id"] = _mapear_ask_para_sala(copia)

        caminho_midia = str(copia.get("caminho_midia") or "").strip()
        caminho_thumb = str(copia.get("caminho_thumb") or "").strip()

        video_ok, _, _ = (
            _validar_caminho_midia(caminho_midia, raiz_projeto=raiz, allowed_roots=raizes_midia)
            if caminho_midia
            else (None, 404, "")
        )
        thumb_ok, _, _ = (
            _validar_caminho_midia(caminho_thumb, raiz_projeto=raiz, allowed_roots=raizes_midia)
            if caminho_thumb
            else (None, 404, "")
        )

        copia["has_video"] = bool(video_ok and video_ok.suffix.lower() in VIDEO_EXTENSIONS)
        copia["has_thumb"] = bool(thumb_ok and thumb_ok.suffix.lower() in IMAGE_EXTENSIONS)
        copia["video_url"] = (
            f"/api/media/video?path={urllib.parse.quote(caminho_midia)}"
            if copia["has_video"]
            else ""
        )
        copia["thumb_url"] = (
            f"/api/media/thumb?path={urllib.parse.quote(caminho_thumb)}"
            if copia["has_thumb"]
            else ""
        )
        asks_enriquecidos.append(copia)

    # Garante pendentes primeiro, preservando ordem mais recente dentro de cada grupo
    asks_enriquecidos.sort(
        key=lambda item: (0 if item["blinking"] else 1, -int(item.get("id") or 0))
    )
    asks_pendentes = [a for a in asks_enriquecidos if a["blinking"]]

    custo_total_usd = round(logger_db.obter_custo_total_usd(), 4)
    orcamento_mensal_usd = float(governance.get("monthly_api_budget_usd") or 25.0)
    alerta_pct = float(governance.get("alert_budget_threshold_pct") or 80.0)
    uso_pct = (
        round((custo_total_usd / orcamento_mensal_usd) * 100.0, 1)
        if orcamento_mensal_usd > 0
        else 0.0
    )

    canais_resumo = _montar_resumo_canais(
        config_canais=config_canais,
        clipes=clipes,
        cortes=cortes,
        asks_pendentes=asks_pendentes,
    )
    agentes = _montar_estado_agentes(
        execucoes=execucoes,
        asks_enriquecidos=asks_enriquecidos,
        custo_total_usd=custo_total_usd,
        orcamento_mensal_usd=orcamento_mensal_usd,
    )

    hb_status = heartbeat_status or {}
    hb_running = bool(hb_status.get("heartbeat_running", False))
    hb_progress = int(hb_status.get("heartbeat_progress", 0) or 0)
    hb_step = str(hb_status.get("heartbeat_step", "") or "")
    hb_error = str(hb_status.get("heartbeat_last_error", "") or "")

    if hb_running:
        for ag in agentes:
            if not ag["blinking"]:
                ag["status"] = "WORKING"
                if hb_step:
                    ag["speech"] = hb_step

    contagem_categorias = {cat: 0 for cat in CATEGORIAS_ASK}
    for ask in asks_pendentes:
        cat = str(ask.get("categoria") or "ACAO_CRITICA")
        contagem_categorias[cat] = contagem_categorias.get(cat, 0) + 1

    return {
        "server_time": agora_iso(),
        "studio_name": config_canais.get("studio_name") or "Gaming Media Studio",
        "heartbeat_running": hb_running,
        "heartbeat_progress": hb_progress,
        "heartbeat_step": hb_step,
        "heartbeat_last_error": hb_error,
        "budget": {
            "spent_usd": custo_total_usd,
            "monthly_limit_usd": orcamento_mensal_usd,
            "alert_threshold_pct": alerta_pct,
            "usage_pct": uso_pct,
            "alert_active": uso_pct >= alerta_pct,
        },
        "totals": {
            "clipes_total": len(clipes),
            "cortes_total": len(cortes),
            "heartbeats_total": len(heartbeats),
            "asks_pendentes": len(asks_pendentes),
        },
        "channels": canais_resumo,
        "agents": agentes,
        "asks": {
            "pending_count": len(asks_pendentes),
            "blinking_any": len(asks_pendentes) > 0,
            "counts_by_category": contagem_categorias,
            "items": asks_enriquecidos,
        },
        "heartbeats": heartbeats,
        "recent_executions": execucoes,
    }


class _HabblaudHTTPServer(ThreadingHTTPServer):
    """Subclasse de ThreadingHTTPServer com contexto compartilhado do estúdio."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        logger_db: StudioLoggerDB,
        approval_manager: ApprovalManager,
        html_path: Path,
        project_root: Optional[Path] = None,
        heartbeat_runner: Optional[Callable[[Callable[[float, str], None]], Dict[str, Any]]] = None,
    ) -> None:
        self.logger_db = logger_db
        self.approval_manager = approval_manager
        self.html_path = html_path
        self.project_root = (project_root or resolver_raiz_projeto()).resolve()
        self.allowed_media_roots = _obter_raizes_midia_permitidas(self.project_root)
        self.write_lock = threading.Lock()
        self.heartbeat_lock = threading.Lock()
        self.heartbeat_running = False
        self.heartbeat_progress = 0
        self.heartbeat_step = ""
        self.heartbeat_last_error = ""
        self.heartbeat_runner = heartbeat_runner
        self.demo_counter = 0
        super().__init__(server_address, _HabblaudRequestHandler)

    def get_heartbeat_status_snapshot(self) -> Dict[str, Any]:
        with self.heartbeat_lock:
            return {
                "heartbeat_running": self.heartbeat_running,
                "heartbeat_progress": self.heartbeat_progress,
                "heartbeat_step": self.heartbeat_step,
                "heartbeat_last_error": self.heartbeat_last_error,
            }

    def trigger_heartbeat_cycle(self, max_downloads: int = 0) -> Tuple[bool, Dict[str, Any]]:
        """Dispara 1 ciclo do HeartbeatOrchestrator em thread separada sem concorrência."""
        with self.heartbeat_lock:
            if self.heartbeat_running:
                return False, {
                    "heartbeat_running": True,
                    "heartbeat_progress": self.heartbeat_progress,
                    "heartbeat_step": self.heartbeat_step,
                    "heartbeat_last_error": self.heartbeat_last_error,
                }
            self.heartbeat_running = True
            self.heartbeat_progress = 5
            self.heartbeat_step = "Iniciando ciclo do estúdio..."
            self.heartbeat_last_error = ""

        def _on_progress(frac: float, step: str) -> None:
            pct = max(0, min(100, int(round(float(frac) * 100))))
            with self.heartbeat_lock:
                self.heartbeat_progress = pct
                self.heartbeat_step = str(step or "")

        def _worker() -> None:
            try:
                if self.heartbeat_runner is not None:
                    self.heartbeat_runner(_on_progress)
                else:
                    orch = HeartbeatOrchestrator(
                        db=self.logger_db,
                        approval_manager=self.approval_manager,
                        config=HeartbeatConfig(max_downloads=max_downloads),
                    )
                    orch.executar_ciclo(on_progress=_on_progress)
                with self.heartbeat_lock:
                    self.heartbeat_progress = 100
                    if not self.heartbeat_step:
                        self.heartbeat_step = "Ciclo concluído."
            except Exception as exc:
                with self.heartbeat_lock:
                    self.heartbeat_last_error = str(exc)
                    self.heartbeat_step = f"Erro no ciclo: {exc}"
            finally:
                with self.heartbeat_lock:
                    self.heartbeat_running = False

        threading.Thread(
            target=_worker,
            name="habblaud-heartbeat-once",
            daemon=True,
        ).start()

        return True, self.get_heartbeat_status_snapshot()


class _HabblaudRequestHandler(BaseHTTPRequestHandler):
    """Handler HTTP para a interface pixel-art, mídia com Range e API REST do Habblaud."""

    server: _HabblaudHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        """Mantém saída limpa no terminal (suprime log verboso por polling)."""
        return

    def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(corpo)

    def _send_html(self, html_bytes: bytes) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_json_body(self) -> Dict[str, Any]:
        tamanho = int(self.headers.get("Content-Length", "0") or 0)
        if tamanho <= 0:
            return {}
        bruto = self.rfile.read(min(tamanho, 1_048_576))
        if not bruto:
            return {}
        try:
            dados = json.loads(bruto.decode("utf-8"))
            return dados if isinstance(dados, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def _serve_video(self, query_params: Dict[str, List[str]]) -> None:
        raw_path = (query_params.get("path") or [""])[0]
        arquivo, erro_status, erro_msg = _validar_caminho_midia(
            raw_path,
            raiz_projeto=self.server.project_root,
            allowed_roots=self.server.allowed_media_roots,
        )
        if erro_status is not None or arquivo is None:
            self._send_json({"ok": False, "error": erro_msg}, status=erro_status or 404)
            return

        file_size = arquivo.stat().st_size
        mime_type, _ = mimetypes.guess_type(str(arquivo))
        if not mime_type or not mime_type.startswith("video/"):
            mime_type = "video/mp4"

        range_header = self.headers.get("Range")
        if range_header:
            parsed = _parse_range_header(range_header, file_size)
            if parsed is None:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                return

            start, end = parsed
            chunk_total = end - start + 1
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", mime_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Content-Length", str(chunk_total))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self._stream_file_range(arquivo, start, chunk_total)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(file_size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self._stream_file_range(arquivo, 0, file_size)

    def _stream_file_range(self, arquivo: Path, offset: int, remaining: int) -> None:
        try:
            with arquivo.open("rb") as fh:
                fh.seek(offset)
                restante = remaining
                while restante > 0:
                    bloco = fh.read(min(STREAM_CHUNK_SIZE, restante))
                    if not bloco:
                        break
                    self.wfile.write(bloco)
                    restante -= len(bloco)
        except (BrokenPipeError, ConnectionResetError):
            # Cliente/navegador cancelou o Range durante seek — comportamento normal
            return

    def _serve_thumb(self, query_params: Dict[str, List[str]]) -> None:
        raw_path = (query_params.get("path") or [""])[0]
        arquivo, erro_status, erro_msg = _validar_caminho_midia(
            raw_path,
            raiz_projeto=self.server.project_root,
            allowed_roots=self.server.allowed_media_roots,
        )
        if erro_status is not None or arquivo is None:
            self._send_json({"ok": False, "error": erro_msg}, status=erro_status or 404)
            return

        mime_type, _ = mimetypes.guess_type(str(arquivo))
        if not mime_type or not mime_type.startswith("image/"):
            mime_type = "image/png"

        dados = arquivo.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(dados)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        caminho = parsed.path
        query_params = urllib.parse.parse_qs(parsed.query)

        if caminho in ("/", "/index.html"):
            if not self.server.html_path.exists():
                self._send_json(
                    {"ok": False, "error": "Arquivo office.html não encontrado."},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return
            self._send_html(self.server.html_path.read_bytes())
            return

        if caminho == "/api/health":
            self._send_json(
                {
                    "ok": True,
                    "service": "habblaud_office",
                    "server_time": agora_iso(),
                }
            )
            return

        if caminho == "/api/state":
            try:
                estado = build_office_state(
                    logger_db=self.server.logger_db,
                    approval_manager=self.server.approval_manager,
                    raiz_projeto=self.server.project_root,
                    heartbeat_status=self.server.get_heartbeat_status_snapshot(),
                )
                self._send_json(estado)
            except Exception as exc:
                self._send_json(
                    {"ok": False, "error": f"Falha ao montar estado: {exc}"},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
            return

        if caminho == "/api/media/video":
            self._serve_video(query_params)
            return

        if caminho == "/api/media/thumb":
            self._serve_thumb(query_params)
            return

        self._send_json(
            {"ok": False, "error": f"Rota não encontrada: {caminho}"},
            status=HTTPStatus.NOT_FOUND,
        )

    def do_POST(self) -> None:
        caminho = urllib.parse.urlparse(self.path).path
        partes = [p for p in caminho.strip("/").split("/") if p]

        # POST /api/heartbeat/run
        if partes == ["api", "heartbeat", "run"]:
            self._handle_heartbeat_run()
            return

        # POST /api/asks/demo
        if partes == ["api", "asks", "demo"]:
            self._handle_demo_ask()
            return

        # POST /api/asks/<ask_uid>/approve ou /reject
        if len(partes) == 4 and partes[0] == "api" and partes[1] == "asks":
            ask_uid = urllib.parse.unquote(partes[2])
            acao = partes[3]
            if acao in ("approve", "reject"):
                self._handle_ask_decision(ask_uid=ask_uid, acao=acao)
                return

        self._send_json(
            {"ok": False, "error": f"Rota POST não encontrada: {caminho}"},
            status=HTTPStatus.NOT_FOUND,
        )

    def _handle_heartbeat_run(self) -> None:
        body = self._read_json_body()
        raw_max = body.get("max_downloads", 0)
        try:
            max_downloads = int(raw_max) if raw_max is not None else 0
        except (TypeError, ValueError):
            max_downloads = 0

        started, status_snap = self.server.trigger_heartbeat_cycle(
            max_downloads=max_downloads
        )
        if not started:
            self._send_json(
                {
                    "ok": False,
                    "already_running": True,
                    "error": "Já existe um ciclo de Heartbeat em execução.",
                    **status_snap,
                },
                status=HTTPStatus.CONFLICT,
            )
            return

        self._send_json(
            {"ok": True, "started": True, **status_snap},
            status=HTTPStatus.ACCEPTED,
        )

    def _handle_demo_ask(self) -> None:
        body = self._read_json_body()
        categoria_desejada = str(body.get("categoria") or "").upper().strip()

        with self.server.write_lock:
            if categoria_desejada in CATEGORIAS_ASK:
                candidatos = [
                    item
                    for item in DEMO_ASKS_CATALOG
                    if item["categoria"] == categoria_desejada
                ]
                modelo = candidatos[self.server.demo_counter % len(candidatos)]
            else:
                modelo = DEMO_ASKS_CATALOG[
                    self.server.demo_counter % len(DEMO_ASKS_CATALOG)
                ]
            self.server.demo_counter += 1
            numero = self.server.demo_counter

            caminho_midia = modelo["caminho_midia"]
            caminho_thumb = modelo["caminho_thumb"]
            if modelo["categoria"] == "POST_PUBLICACAO":
                video_real, thumb_real = _encontrar_midia_demo_real(
                    canal_id=modelo["canal_id"],
                    raiz_projeto=self.server.project_root,
                )
                if video_real:
                    caminho_midia = video_real
                if thumb_real:
                    caminho_thumb = thumb_real

            ask_criado = self.server.approval_manager.solicitar_aprovacao(
                categoria=modelo["categoria"],
                titulo=f"{modelo['titulo']} [Demo #{numero}]",
                descricao=modelo["descricao"],
                canal_id=modelo["canal_id"],
                plataforma=modelo["plataforma"],
                custo_estimado_usd=float(modelo["custo_estimado_usd"]),
                payload=dict(modelo["payload"]),
                caminho_midia=caminho_midia,
                caminho_thumb=caminho_thumb,
                deduplicar=False,
            )
            estado = build_office_state(
                logger_db=self.server.logger_db,
                approval_manager=self.server.approval_manager,
                raiz_projeto=self.server.project_root,
                heartbeat_status=self.server.get_heartbeat_status_snapshot(),
            )

        self._send_json(
            {"ok": True, "ask": ask_criado, "state": estado},
            status=HTTPStatus.CREATED,
        )

    def _handle_ask_decision(self, ask_uid: str, acao: str) -> None:
        body = self._read_json_body()
        decidido_por = str(body.get("decidido_por") or "lucas_habblaud").strip()
        observacao = str(body.get("observacao") or "").strip()

        with self.server.write_lock:
            try:
                if acao == "approve":
                    ask_atualizado = self.server.approval_manager.aprovar_ask(
                        ask_uid=ask_uid,
                        decidido_por=decidido_por,
                        observacao=observacao,
                    )
                else:
                    ask_atualizado = self.server.approval_manager.rejeitar_ask(
                        ask_uid=ask_uid,
                        decidido_por=decidido_por,
                        observacao=observacao,
                    )
            except ValueError as exc:
                mensagem = str(exc)
                status_code = (
                    HTTPStatus.NOT_FOUND
                    if "não encontrado" in mensagem.lower()
                    else HTTPStatus.CONFLICT
                )
                self._send_json({"ok": False, "error": mensagem}, status=status_code)
                return
            except Exception as exc:
                self._send_json(
                    {"ok": False, "error": f"Erro ao processar decisão: {exc}"},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return

            estado = build_office_state(
                logger_db=self.server.logger_db,
                approval_manager=self.server.approval_manager,
                raiz_projeto=self.server.project_root,
                heartbeat_status=self.server.get_heartbeat_status_snapshot(),
            )

        self._send_json({"ok": True, "ask": ask_atualizado, "state": estado})


class HabblaudOfficeServer:
    """Controlador do ciclo de vida do servidor HTTP do Escritório Virtual Habblaud."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        logger_db: Optional[StudioLoggerDB] = None,
        project_root: Optional[Path] = None,
        heartbeat_runner: Optional[Callable[[Callable[[float, str], None]], Dict[str, Any]]] = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.logger_db = logger_db or StudioLoggerDB()
        self.approval_manager = ApprovalManager(db=self.logger_db)
        self.html_path = _resolver_caminho_html()
        self.project_root = (project_root or resolver_raiz_projeto()).resolve()
        self.heartbeat_runner = heartbeat_runner
        self._httpd: Optional[_HabblaudHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        host_exibicao = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        porta_real = self._httpd.server_address[1] if self._httpd else self.port
        return f"http://{host_exibicao}:{porta_real}"

    def start(self, background: bool = False) -> "HabblaudOfficeServer":
        """Inicia o servidor HTTP em foreground (bloqueante) ou background (thread daemon)."""
        self._httpd = _HabblaudHTTPServer(
            server_address=(self.host, self.port),
            logger_db=self.logger_db,
            approval_manager=self.approval_manager,
            html_path=self.html_path,
            project_root=self.project_root,
            heartbeat_runner=self.heartbeat_runner,
        )
        self.port = int(self._httpd.server_address[1])

        if background:
            self._thread = threading.Thread(
                target=self._httpd.serve_forever,
                kwargs={"poll_interval": 0.5},
                name="habblaud-office-http",
                daemon=True,
            )
            self._thread.start()
            return self

        print(f"[Habblaud Office] Escritório Virtual Pixel-Art ativo em {self.url}")
        print("[Habblaud Office] Pressione Ctrl+C para encerrar.")
        try:
            self._httpd.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            print("\n[Habblaud Office] Encerrando servidor...")
        finally:
            self.stop()
        return self

    def stop(self) -> None:
        """Encerra o servidor HTTP de forma segura."""
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None


def start_habblaud_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    logger_db: Optional[StudioLoggerDB] = None,
    background: bool = False,
) -> HabblaudOfficeServer:
    """Inicializa o servidor do Escritório Virtual Habblaud.

    Args:
        host: Endereço de bind (padrão ``127.0.0.1``; use ``0.0.0.0`` no Docker).
        port: Porta HTTP (padrão ``4747``).
        logger_db: Instância opcional de ``StudioLoggerDB`` compartilhada.
        background: Se ``True``, executa em thread daemon e retorna imediatamente.

    Returns:
        Instância ativa de ``HabblaudOfficeServer`` (com ``.url`` e ``.stop()``).
    """
    servidor = HabblaudOfficeServer(host=host, port=port, logger_db=logger_db)
    return servidor.start(background=background)


def _cli() -> None:
    parser = argparse.ArgumentParser(
        description="Escritório Virtual Pixel-Art Habblaud (Gaming Media Studio)"
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="Host de bind (padrão: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Porta HTTP (padrão: 4747)")
    args = parser.parse_args()
    start_habblaud_server(host=args.host, port=args.port, background=False)


if __name__ == "__main__":
    _cli()
