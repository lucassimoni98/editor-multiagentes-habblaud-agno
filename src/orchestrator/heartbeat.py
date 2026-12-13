"""Daemon e motor de Heartbeat contínuo do Gaming Media Studio.

Responsabilidades a cada pulso de heartbeat:
1. Sincronizar novos clipes (Google Drive / pasta local ``data/raw_clips``).
2. Acionar a triagem e análise multimodal (Gemini) para novos clipes.
3. Acionar a edição multi-plataforma (9:16 e 16:9) + geração de thumbnails para clipes aprovados.
4. Criar ASKs ``POST_PUBLICACAO`` (status ``PENDENTE``) para cada entrega pronta sem ASK prévio.
5. Monitorar o orçamento estimado de API e criar ASK ``CUSTO_FINANCEIRO`` ao atingir alerta/limite.
6. Persistir o pulso na tabela ``heartbeats`` do SQLite e exportar o Excel espelho.
7. Emitir notificação nativa opcional e segura no macOS (via ``osascript``) quando houver ASKs pendentes.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.orchestrator.approvals import ApprovalManager, carregar_config_canais
from src.storage.logger_db import StudioLoggerDB, agora_iso, resolver_raiz_projeto


@dataclass
class HeartbeatConfig:
    """Configuração de execução do ciclo de Heartbeat."""

    intervalo_minutos: float = 15.0
    intervalo_segundos: Optional[float] = None
    habilitar_drive_sync: bool = True
    max_downloads: Optional[int] = None
    habilitar_analise: bool = True
    habilitar_edicao: bool = True
    habilitar_thumbs: bool = True
    habilitar_notificacao_macos: bool = True

    @property
    def intervalo_efetivo_segundos(self) -> float:
        """Retorna o intervalo entre pulsos em segundos (mínimo 1.0s)."""
        if self.intervalo_segundos is not None:
            return max(1.0, float(self.intervalo_segundos))
        return max(1.0, float(self.intervalo_minutos) * 60.0)


def enviar_notificacao_macos(titulo: str, mensagem: str) -> bool:
    """Envia notificação nativa do macOS via ``osascript`` de forma segura e não bloqueante.

    Retorna ``False`` silenciosamente em outros sistemas operacionais ou se falhar.
    """
    if sys.platform != "darwin":
        return False
    titulo_seguro = titulo.replace("\\", "\\\\").replace('"', '\\"')
    mensagem_segura = mensagem.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{mensagem_segura}" with title "{titulo_seguro}"'
    try:
        resultado = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return resultado.returncode == 0
    except Exception:
        return False


def _chamar_metodo_disponivel(
    alvo: Any,
    nomes: List[str],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Invoca o primeiro método disponível no objeto/módulo ``alvo``."""
    for nome in nomes:
        fn = getattr(alvo, nome, None)
        if callable(fn):
            return fn(*args, **kwargs)
    return None


class HeartbeatOrchestrator:
    """Orquestrador autônomo que executa ciclos periódicos de produção e governança."""

    def __init__(
        self,
        db: Optional[StudioLoggerDB] = None,
        approval_manager: Optional[ApprovalManager] = None,
        config: Optional[HeartbeatConfig] = None,
        config_path: Optional[Path] = None,
        sync_fn: Optional[Callable[[], Any]] = None,
        analyze_fn: Optional[Callable[[List[Dict[str, Any]]], Any]] = None,
        edit_fn: Optional[Callable[[], Any]] = None,
        thumb_fn: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.db = db or StudioLoggerDB()
        self.approval_manager = approval_manager or ApprovalManager(
            db=self.db,
            config_path=config_path,
        )
        self.config_path = config_path
        self._channels_config = carregar_config_canais(config_path)

        if config is None:
            intervalo_cfg = float(
                (self._channels_config.get("governance") or {}).get(
                    "heartbeat_interval_minutes", 15
                )
            )
            self.config = HeartbeatConfig(intervalo_minutos=intervalo_cfg)
        else:
            self.config = config

        self._sync_fn = sync_fn
        self._analyze_fn = analyze_fn
        self._edit_fn = edit_fn
        self._thumb_fn = thumb_fn

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ciclo_lock = threading.Lock()
        self._executando_ciclo = False
        self._ultimo_resultado: Optional[Dict[str, Any]] = None

    @property
    def ativo(self) -> bool:
        """Indica se o loop contínuo em background está ativo."""
        return bool(self._thread and self._thread.is_alive() and not self._stop_event.is_set())

    @property
    def executando_ciclo(self) -> bool:
        """Indica se há um ciclo de heartbeat em execução neste instante."""
        return self._executando_ciclo

    # ------------------------------------------------------------------
    # Adaptadores seguros para os módulos do pipeline
    # ------------------------------------------------------------------
    def _executar_ingestao(self) -> Dict[str, Any]:
        """Executa sincronização do Google Drive / varredura local de clipes."""
        if not self.config.habilitar_drive_sync:
            return {"novos_clipes": [], "erros": [], "origem": "desabilitado"}
        if self._sync_fn is not None:
            res = self._sync_fn()
            return self._normalizar_resultado_sync(res)

        try:
            mod = importlib.import_module("src.ingestion.drive_sync")
            service_cls = getattr(mod, "DriveSyncService", None)
            if service_cls is not None:
                service = service_cls(logger_db=self.db)
                if self.config.max_downloads == 0:
                    res = service.sincronizar(usar_drive=False)
                else:
                    res = service.sincronizar(
                        usar_drive=True,
                        max_downloads=self.config.max_downloads,
                    )
                return self._normalizar_resultado_sync(res)
        except Exception as exc:
            return {"novos_clipes": [], "erros": [f"Ingestão indisponível: {exc}"], "origem": "erro"}

        return {"novos_clipes": [], "erros": [], "origem": "indisponivel"}

    @staticmethod
    def _normalizar_resultado_sync(res: Any) -> Dict[str, Any]:
        """Normaliza retorno de `DriveSyncService.sincronizar` ou mock customizado."""
        if res is None:
            return {"novos_clipes": [], "erros": [], "origem": "vazio"}
        if hasattr(res, "to_dict"):
            dados = res.to_dict()
            return {
                "novos_clipes": dados.get("novos_clipes", []),
                "erros": dados.get("erros", []),
                "origem": dados.get("origem", "desconhecida"),
            }
        if isinstance(res, dict):
            return {
                "novos_clipes": res.get("novos_clipes", []),
                "erros": res.get("erros", []),
                "origem": res.get("origem", "custom"),
            }
        if isinstance(res, list):
            return {"novos_clipes": res, "erros": [], "origem": "custom_list"}
        return {"novos_clipes": [], "erros": [], "origem": "desconhecida"}

    def _executar_analise(self, novos_clipes: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Executa a análise/triagem Gemini para os novos clipes encontrados."""
        if not self.config.habilitar_analise:
            return {"aprovados": 0, "analisados": 0, "erros": []}
        if self._analyze_fn is not None:
            res = self._analyze_fn(novos_clipes)
            if isinstance(res, dict):
                return {
                    "aprovados": int(res.get("aprovados", 0)),
                    "analisados": int(res.get("analisados", len(novos_clipes))),
                    "erros": list(res.get("erros", [])),
                }
            return {"aprovados": 0, "analisados": len(novos_clipes), "erros": []}

        if not novos_clipes:
            return {"aprovados": 0, "analisados": 0, "erros": []}

        try:
            mod = importlib.import_module("src.analysis.clip_analyzer")
            analyzer_cls = getattr(mod, "ClipAnalyzer", None)
            if analyzer_cls is not None:
                analyzer = analyzer_cls(logger_db=self.db)
                caminhos = [
                    Path(c["arquivo_caminho"])
                    for c in novos_clipes
                    if isinstance(c, dict) and c.get("arquivo_caminho")
                ]
                res = _chamar_metodo_disponivel(
                    analyzer,
                    ["analisar_lote", "executar_triagem", "analisar_pasta"],
                    caminhos,
                )
                if isinstance(res, dict):
                    aprovados_val = res.get("aprovados", [])
                    total_aprovados = (
                        len(aprovados_val)
                        if isinstance(aprovados_val, list)
                        else int(aprovados_val or 0)
                    )
                    erros_lote = list(
                        res.get("erros_ultimo_lote") or res.get("erros") or []
                    )
                    return {
                        "aprovados": total_aprovados,
                        "analisados": len(caminhos),
                        "erros": erros_lote,
                    }
        except Exception as exc:
            return {"aprovados": 0, "analisados": 0, "erros": [f"Análise indisponível: {exc}"]}

        return {"aprovados": 0, "analisados": 0, "erros": []}

    def _executar_edicao(self) -> Dict[str, Any]:
        """Executa edição multi-plataforma para clipes aprovados em `data/triagem.json`."""
        if not self.config.habilitar_edicao:
            return {"cortes_criados": 0, "erros": []}
        if self._edit_fn is not None:
            res = self._edit_fn()
            if isinstance(res, dict):
                return {
                    "cortes_criados": int(res.get("cortes_criados", 0)),
                    "erros": list(res.get("erros", [])),
                }
            return {"cortes_criados": 0, "erros": []}

        triagem_path = resolver_raiz_projeto() / "data" / "triagem.json"
        if not triagem_path.exists():
            return {"cortes_criados": 0, "erros": []}

        try:
            mod = importlib.import_module("src.editing.video_editor")
            editor_cls = getattr(mod, "VideoEditor", None)
            if editor_cls is not None:
                antes = len(self.db.listar_cortes_gerados())
                editor = editor_cls(logger_db=self.db)
                _chamar_metodo_disponivel(
                    editor,
                    ["processar_triagem", "processar_manifesto", "executar_lote"],
                    triagem_path,
                )
                depois = len(self.db.listar_cortes_gerados())
                return {"cortes_criados": max(0, depois - antes), "erros": []}
        except Exception as exc:
            return {"cortes_criados": 0, "erros": [f"Edição indisponível: {exc}"]}

        return {"cortes_criados": 0, "erros": []}

    def _executar_thumbs(self) -> Dict[str, Any]:
        """Executa geração de thumbnails pendentes, caso haja callback ou módulo dedicado."""
        if not self.config.habilitar_thumbs:
            return {"thumbs_criadas": 0, "erros": []}
        if self._thumb_fn is not None:
            res = self._thumb_fn()
            if isinstance(res, dict):
                return {
                    "thumbs_criadas": int(res.get("thumbs_criadas", 0)),
                    "erros": list(res.get("erros", [])),
                }
            return {"thumbs_criadas": 0, "erros": []}
        return {"thumbs_criadas": 0, "erros": []}

    def _criar_asks_para_cortes_prontos(self) -> List[Dict[str, Any]]:
        """Garante que cada entrega pronta em `cortes_gerados` possua um ASK de publicação."""
        cortes = self.db.listar_cortes_gerados()
        asks_existentes = self.db.listar_asks(categoria="POST_PUBLICACAO")
        midias_com_ask = {
            (str(a.get("caminho_midia") or ""), str(a.get("plataforma") or ""))
            for a in asks_existentes
        }

        criados: List[Dict[str, Any]] = []
        canais_cfg = self._channels_config.get("channels") or {}
        plataformas_cfg = self._channels_config.get("platforms") or {}

        for corte in cortes:
            if str(corte.get("status") or "").upper() not in ("PRONTO", "CONCLUIDO"):
                continue
            arquivo_video = str(corte.get("arquivo_video") or "")
            plataforma = str(corte.get("plataforma") or "")
            if not arquivo_video:
                continue
            if (arquivo_video, plataforma) in midias_com_ask:
                continue

            canal_id = str(corte.get("canal_id") or "")
            canal_nome = (canais_cfg.get(canal_id) or {}).get("name", canal_id or "Canal")
            plat_nome = (plataformas_cfg.get(plataforma) or {}).get(
                "display_name", plataforma or "Plataforma"
            )
            titulo_corte = str(corte.get("titulo") or Path(arquivo_video).stem)

            metadados_post: Dict[str, Any] = {}
            arquivo_meta = str(corte.get("arquivo_metadata") or "")
            if arquivo_meta and Path(arquivo_meta).is_file():
                try:
                    metadados_post = json.loads(Path(arquivo_meta).read_text(encoding="utf-8"))
                except Exception:
                    metadados_post = {}

            descricao = (
                f"Entrega pronta para publicação em {plat_nome} ({canal_nome}). "
                f"Formato: {corte.get('formato', '')} | Duração: {corte.get('duracao_seg', 0)}s. "
                "Publicação automática bloqueada até aprovação humana explícita."
            )

            ask = self.approval_manager.solicitar_aprovacao(
                categoria="POST_PUBLICACAO",
                titulo=f"Publicar [{canal_nome} | {plat_nome}]: {titulo_corte}",
                descricao=descricao,
                canal_id=canal_id,
                plataforma=plataforma,
                custo_estimado_usd=0.0,
                payload={
                    "clip_id": corte.get("clip_id", ""),
                    "corte_id": corte.get("id"),
                    "tipo_video": corte.get("tipo_video", "individual"),
                    "formato": corte.get("formato", ""),
                    "arquivo_metadata": arquivo_meta,
                    "metadados_post": metadados_post,
                },
                caminho_midia=arquivo_video,
                caminho_thumb=str(corte.get("arquivo_thumb") or ""),
                deduplicar=True,
            )
            midias_com_ask.add((arquivo_video, plataforma))
            criados.append(ask)

        return criados

    # ------------------------------------------------------------------
    # Execução do pulso de Heartbeat
    # ------------------------------------------------------------------
    def executar_ciclo(
        self,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        """Executa um ciclo completo de Heartbeat, grava no SQLite e exporta Excel."""
        def _notificar_progresso(valor: float, texto: str) -> None:
            if on_progress is not None:
                try:
                    on_progress(valor, texto)
                except Exception:
                    pass

        with self._ciclo_lock:
            self._executando_ciclo = True
            ciclo_id = f"hb_{uuid.uuid4().hex[:10]}"
            exec_uid = self.db.registrar_execucao(
                modulo="orchestrator.heartbeat",
                acao="CICLO_HEARTBEAT",
                status="EM_ANDAMENTO",
                origem="heartbeat_daemon",
                destino="studio_pipeline",
                detalhes={"ciclo_id": ciclo_id},
                exportar=False,
            )

            erros: List[str] = []
            novos_clipes_qtd = 0
            aprovados_qtd = 0
            cortes_criados_qtd = 0
            asks_criados_qtd = 0

            try:
                _notificar_progresso(0.10, "Sincronizando novos clipes...")
                res_sync = self._executar_ingestao()
                novos_clipes = res_sync.get("novos_clipes") or []
                novos_clipes_qtd = len(novos_clipes)
                erros.extend(res_sync.get("erros") or [])

                _notificar_progresso(0.32, f"Analisando clipes ({novos_clipes_qtd} novos)...")
                res_analise = self._executar_analise(novos_clipes)
                aprovados_qtd = int(res_analise.get("aprovados") or 0)
                erros.extend(res_analise.get("erros") or [])

                _notificar_progresso(0.55, "Executando edição multi-plataforma...")
                res_edicao = self._executar_edicao()
                cortes_criados_qtd = int(res_edicao.get("cortes_criados") or 0)
                erros.extend(res_edicao.get("erros") or [])

                _notificar_progresso(0.70, "Verificando thumbnails...")
                res_thumbs = self._executar_thumbs()
                erros.extend(res_thumbs.get("erros") or [])

                _notificar_progresso(0.84, "Gerando ASKs de aprovação para entregas prontas...")
                asks_post = self._criar_asks_para_cortes_prontos()
                asks_criados_qtd += len(asks_post)

                _notificar_progresso(0.92, "Auditando orçamento mensal de API...")
                ask_orcamento = self.approval_manager.verificar_orcamento_api()
                if ask_orcamento is not None:
                    asks_criados_qtd += 1

                pendentes = self.approval_manager.listar_pendentes()
                custo_total = self.db.obter_custo_total_usd()
                status_ciclo = "OK" if not erros else "ALERTA"
                mensagem = (
                    f"Ciclo {ciclo_id}: {novos_clipes_qtd} novos clipes, "
                    f"{aprovados_qtd} aprovados, {cortes_criados_qtd} cortes, "
                    f"{len(pendentes)} ASKs pendentes."
                )
                if erros:
                    mensagem += f" Erros/Avisos: {'; '.join(erros[:3])}"

                executado_em = agora_iso()
                self.db.registrar_heartbeat(
                    {
                        "ciclo_id": ciclo_id,
                        "status": status_ciclo,
                        "novos_clipes": novos_clipes_qtd,
                        "aprovados": aprovados_qtd,
                        "cortes_criados": cortes_criados_qtd,
                        "asks_pendentes": len(pendentes),
                        "custo_acumulado_usd": custo_total,
                        "mensagem": mensagem,
                        "executado_em": executado_em,
                    },
                    exportar=False,
                )

                self.db.finalizar_execucao(
                    execucao_uid=exec_uid,
                    status="CONCLUIDO" if not erros else "CONCLUIDO_COM_AVISOS",
                    detalhes={
                        "ciclo_id": ciclo_id,
                        "novos_clipes": novos_clipes_qtd,
                        "aprovados": aprovados_qtd,
                        "cortes_criados": cortes_criados_qtd,
                        "asks_criados": asks_criados_qtd,
                        "asks_pendentes": len(pendentes),
                        "custo_acumulado_usd": custo_total,
                        "erros": erros[:5],
                    },
                    erro="; ".join(erros[:3]),
                    exportar=True,
                )

                if pendentes and self.config.habilitar_notificacao_macos:
                    enviar_notificacao_macos(
                        titulo="Gaming Media Studio — ASKs Pendentes",
                        mensagem=(
                            f"{len(pendentes)} aprovação(ões) aguardando decisão "
                            "(posts, orçamento ou ações críticas)."
                        ),
                    )

                resultado = {
                    "ciclo_id": ciclo_id,
                    "status": status_ciclo,
                    "novos_clipes": novos_clipes_qtd,
                    "aprovados": aprovados_qtd,
                    "cortes_criados": cortes_criados_qtd,
                    "asks_criados": asks_criados_qtd,
                    "asks_pendentes": len(pendentes),
                    "custo_acumulado_usd": custo_total,
                    "erros": erros,
                    "mensagem": mensagem,
                    "executado_em": executado_em,
                }
                self._ultimo_resultado = resultado
                _notificar_progresso(1.0, mensagem)
                return resultado

            except Exception as exc:
                self.db.finalizar_execucao(exec_uid, status="ERRO", erro=str(exc), exportar=True)
                self.db.registrar_heartbeat(
                    {
                        "ciclo_id": ciclo_id,
                        "status": "ERRO",
                        "novos_clipes": novos_clipes_qtd,
                        "aprovados": aprovados_qtd,
                        "cortes_criados": cortes_criados_qtd,
                        "asks_pendentes": len(self.approval_manager.listar_pendentes()),
                        "custo_acumulado_usd": self.db.obter_custo_total_usd(),
                        "mensagem": f"Falha no ciclo: {exc}",
                    },
                    exportar=True,
                )
                raise
            finally:
                self._executando_ciclo = False

    # ------------------------------------------------------------------
    # Loop contínuo (foreground e background)
    # ------------------------------------------------------------------
    def iniciar_daemon(
        self,
        max_ciclos: Optional[int] = None,
        on_cycle_done: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Executa ciclos de Heartbeat continuamente até ``parar_daemon`` ou ``max_ciclos``."""
        self._stop_event.clear()
        resultados: List[Dict[str, Any]] = []
        ciclos = 0
        intervalo = self.config.intervalo_efetivo_segundos

        while not self._stop_event.is_set():
            resultado = self.executar_ciclo(on_progress=on_progress)
            resultados.append(resultado)
            ciclos += 1

            if on_cycle_done is not None:
                try:
                    on_cycle_done(resultado)
                except Exception:
                    pass

            if max_ciclos is not None and ciclos >= max_ciclos:
                break

            if self._stop_event.wait(timeout=intervalo):
                break

        return resultados

    def iniciar_em_background(
        self,
        on_cycle_done: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_progress: Optional[Callable[[float, str], None]] = None,
    ) -> bool:
        """Inicia o loop de Heartbeat em uma thread daemon sem travar a UI."""
        if self.ativo:
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self.iniciar_daemon,
            kwargs={"on_cycle_done": on_cycle_done, "on_progress": on_progress},
            name="StudioHeartbeatThread",
            daemon=True,
        )
        self._thread.start()
        return True

    def parar_daemon(self) -> None:
        """Sinaliza parada limpa do loop de Heartbeat."""
        self._stop_event.set()

    def obter_status(self) -> Dict[str, Any]:
        """Retorna resumo vivo do estado do orquestrador e dos 2 canais."""
        contagem_asks = self.approval_manager.contar_pendentes()
        ultimos_hb = self.db.listar_heartbeats(limit=1)
        ultimo_hb = ultimos_hb[0] if ultimos_hb else None
        custo_total = self.db.obter_custo_total_usd()
        orcamento = float(
            self.approval_manager.governance.get("monthly_api_budget_usd") or 25.0
        )

        canais_status: Dict[str, Dict[str, Any]] = {}
        for canal_id, cfg in (self._channels_config.get("channels") or {}).items():
            clipes_canal = self.db.listar_clipes_analisados(canal_id=canal_id)
            aprovados_canal = [
                c for c in clipes_canal if c.get("status_triagem") == "APROVADO"
            ]
            cortes_canal = self.db.listar_cortes_gerados(canal_id=canal_id)
            asks_canal = [
                a
                for a in self.approval_manager.listar_pendentes()
                if a.get("canal_id") == canal_id
            ]
            canais_status[canal_id] = {
                "id": canal_id,
                "name": cfg.get("name", canal_id),
                "game_display": cfg.get("game_display", ""),
                "game_mode": cfg.get("game_mode", ""),
                "handle": cfg.get("handle", ""),
                "badge_text": cfg.get("badge_text", canal_id.upper()),
                "palette": cfg.get("palette", {}),
                "clipes_analisados": len(clipes_canal),
                "clipes_aprovados": len(aprovados_canal),
                "cortes_prontos": len(cortes_canal),
                "asks_pendentes": len(asks_canal),
            }

        return {
            "daemon_ativo": self.ativo,
            "executando_ciclo": self.executando_ciclo,
            "intervalo_segundos": self.config.intervalo_efetivo_segundos,
            "ultimo_heartbeat": ultimo_hb,
            "ultimo_resultado": self._ultimo_resultado,
            "asks_pendentes": contagem_asks,
            "custo_acumulado_usd": custo_total,
            "orcamento_mensal_usd": orcamento,
            "canais": canais_status,
        }
