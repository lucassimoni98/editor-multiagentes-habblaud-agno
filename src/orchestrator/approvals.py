"""Motor de governança e fila de ASKs de aprovação humana do Gaming Media Studio.

Garante que toda ação classificada como:
- ``POST_PUBLICACAO`` (publicação em TikTok, Reels, Shorts, YouTube)
- ``CUSTO_FINANCEIRO`` (gasto de API acima do limite, ads/impulsionamento, compras)
- ``ACAO_CRITICA`` (deleção de arquivos, mudanças de configuração crítica, etc.)

crie um ASK persistido na tabela ``asks_aprovacao`` (SQLite + espelho Excel) com
status inicial ``PENDENTE`` e bloqueie qualquer execução automática até aprovação
humana explícita (``APROVADO``) ou rejeição (``REJEITADO``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.storage.logger_db import StudioLoggerDB, resolver_raiz_projeto

CATEGORIAS_ASK: Tuple[str, ...] = (
    "POST_PUBLICACAO",
    "CUSTO_FINANCEIRO",
    "ACAO_CRITICA",
)

STATUS_ASK: Tuple[str, ...] = (
    "PENDENTE",
    "APROVADO",
    "REJEITADO",
    "CANCELADO",
)

GOVERNANCE_DEFAULTS: Dict[str, Any] = {
    "ask_required_categories": list(CATEGORIAS_ASK),
    "auto_publish_enabled": False,
    "heartbeat_interval_minutes": 15,
    "monthly_api_budget_usd": 25.0,
    "alert_budget_threshold_pct": 80,
    "max_daily_posts_per_channel": 3,
}


class AcaoBloqueadaPorGovernancaError(RuntimeError):
    """Exceção lançada quando uma ação crítica tenta executar sem ASK aprovado."""

    def __init__(self, ask_uid: str, categoria: str, motivo: str) -> None:
        self.ask_uid = ask_uid
        self.categoria = categoria
        self.motivo = motivo
        super().__init__(f"[{categoria}] Ação bloqueada (ASK {ask_uid}): {motivo}")


def carregar_config_canais(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Carrega ``config/channels.json`` com resolução segura para PyInstaller."""
    raiz = resolver_raiz_projeto()
    caminho = Path(config_path) if config_path else raiz / "config" / "channels.json"
    if not caminho.exists():
        return {"governance": dict(GOVERNANCE_DEFAULTS), "channels": {}, "platforms": {}}
    with caminho.open("r", encoding="utf-8") as arquivo:
        return json.load(arquivo)


class ApprovalManager:
    """Gerencia criação, aprovação, rejeição e bloqueio governado de ASKs."""

    def __init__(
        self,
        db: Optional[StudioLoggerDB] = None,
        config_path: Optional[Path] = None,
    ) -> None:
        self.db = db or StudioLoggerDB()
        self.config_path = config_path
        self._config = carregar_config_canais(config_path)
        self.governance: Dict[str, Any] = {
            **GOVERNANCE_DEFAULTS,
            **(self._config.get("governance") or {}),
        }

    def recarregar_config(self) -> Dict[str, Any]:
        """Recarrega as regras de governança a partir de ``config/channels.json``."""
        self._config = carregar_config_canais(self.config_path)
        self.governance = {
            **GOVERNANCE_DEFAULTS,
            **(self._config.get("governance") or {}),
        }
        return self.governance

    def requer_aprovacao(self, categoria: str, custo_estimado_usd: float = 0.0) -> bool:
        """Indica se a categoria ou custo informado exige ASK humano antes da execução."""
        categorias_obrigatorias = set(
            self.governance.get("ask_required_categories") or CATEGORIAS_ASK
        )
        if categoria in categorias_obrigatorias:
            return True
        if categoria == "POST_PUBLICACAO" and not self.governance.get(
            "auto_publish_enabled", False
        ):
            return True
        if custo_estimado_usd > 0.0:
            return True
        return False

    def _buscar_ask_duplicado(
        self,
        categoria: str,
        canal_id: str,
        plataforma: str,
        titulo: str,
        caminho_midia: str,
    ) -> Optional[Dict[str, Any]]:
        """Evita criar ASKs pendentes repetidos para o mesmo item em ciclos sucessivos."""
        pendentes = self.db.listar_asks(status="PENDENTE", categoria=categoria)
        for ask in pendentes:
            if categoria == "POST_PUBLICACAO" and caminho_midia:
                if (
                    ask.get("caminho_midia") == caminho_midia
                    and ask.get("plataforma") == plataforma
                ):
                    return ask
            if (
                ask.get("canal_id") == canal_id
                and ask.get("plataforma") == plataforma
                and ask.get("titulo") == titulo
            ):
                return ask
        return None

    def solicitar_aprovacao(
        self,
        categoria: str,
        titulo: str,
        descricao: str = "",
        canal_id: str = "",
        plataforma: str = "",
        custo_estimado_usd: float = 0.0,
        payload: Optional[Dict[str, Any]] = None,
        caminho_midia: str = "",
        caminho_thumb: str = "",
        deduplicar: bool = True,
    ) -> Dict[str, Any]:
        """Cria um novo ASK com status ``PENDENTE`` e registra auditoria no SQLite."""
        if categoria not in CATEGORIAS_ASK:
            raise ValueError(
                f"Categoria de ASK inválida: '{categoria}'. "
                f"Use uma de: {', '.join(CATEGORIAS_ASK)}"
            )

        if deduplicar:
            existente = self._buscar_ask_duplicado(
                categoria=categoria,
                canal_id=canal_id,
                plataforma=plataforma,
                titulo=titulo,
                caminho_midia=caminho_midia,
            )
            if existente is not None:
                return existente

        ask_uid = self.db.criar_ask(
            {
                "categoria": categoria,
                "canal_id": canal_id,
                "plataforma": plataforma,
                "titulo": titulo,
                "descricao": descricao,
                "custo_estimado_usd": float(custo_estimado_usd or 0.0),
                "payload": payload or {},
                "caminho_midia": str(caminho_midia or ""),
                "caminho_thumb": str(caminho_thumb or ""),
                "status": "PENDENTE",
            }
        )

        self.db.registrar_execucao(
            modulo="orchestrator.approvals",
            acao="CRIAR_ASK",
            status="BLOQUEADO_AGUARDANDO_ASK",
            origem=canal_id or "studio",
            destino=plataforma or categoria,
            destinatario="operador_humano",
            detalhes={
                "ask_uid": ask_uid,
                "categoria": categoria,
                "titulo": titulo,
                "custo_estimado_usd": float(custo_estimado_usd or 0.0),
                "caminho_midia": str(caminho_midia or ""),
            },
        )

        ask_criado = self.db.obter_ask(ask_uid)
        assert ask_criado is not None
        return ask_criado

    def aprovar_ask(
        self,
        ask_uid: str,
        decidido_por: str = "usuario",
        observacao: str = "",
    ) -> Dict[str, Any]:
        """Aprova explicitamente um ASK pendente e registra trilha de auditoria."""
        ask = self.db.obter_ask(ask_uid)
        if ask is None:
            raise ValueError(f"ASK não encontrado: {ask_uid}")
        if ask.get("status") != "PENDENTE":
            raise ValueError(
                f"ASK {ask_uid} não está PENDENTE (status atual: {ask.get('status')})."
            )

        self.db.atualizar_status_ask(
            ask_uid=ask_uid,
            status="APROVADO",
            decidido_por=decidido_por,
            observacao=observacao,
        )
        self.db.registrar_execucao(
            modulo="orchestrator.approvals",
            acao="APROVAR_ASK",
            status="APROVADO",
            origem=decidido_por,
            destino=ask.get("plataforma") or ask.get("categoria", ""),
            destinatario=ask.get("canal_id") or "studio",
            detalhes={
                "ask_uid": ask_uid,
                "categoria": ask.get("categoria"),
                "titulo": ask.get("titulo"),
                "observacao": observacao,
            },
        )
        atualizado = self.db.obter_ask(ask_uid)
        assert atualizado is not None
        return atualizado

    def rejeitar_ask(
        self,
        ask_uid: str,
        decidido_por: str = "usuario",
        observacao: str = "",
    ) -> Dict[str, Any]:
        """Rejeita explicitamente um ASK pendente e mantém a ação bloqueada."""
        ask = self.db.obter_ask(ask_uid)
        if ask is None:
            raise ValueError(f"ASK não encontrado: {ask_uid}")
        if ask.get("status") != "PENDENTE":
            raise ValueError(
                f"ASK {ask_uid} não está PENDENTE (status atual: {ask.get('status')})."
            )

        self.db.atualizar_status_ask(
            ask_uid=ask_uid,
            status="REJEITADO",
            decidido_por=decidido_por,
            observacao=observacao,
        )
        self.db.registrar_execucao(
            modulo="orchestrator.approvals",
            acao="REJEITAR_ASK",
            status="REJEITADO",
            origem=decidido_por,
            destino=ask.get("plataforma") or ask.get("categoria", ""),
            destinatario=ask.get("canal_id") or "studio",
            detalhes={
                "ask_uid": ask_uid,
                "categoria": ask.get("categoria"),
                "titulo": ask.get("titulo"),
                "observacao": observacao,
            },
        )
        atualizado = self.db.obter_ask(ask_uid)
        assert atualizado is not None
        return atualizado

    def esta_aprovado(self, ask_uid: str) -> bool:
        """Retorna True somente se o ASK existir e estiver explicitamente APROVADO."""
        ask = self.db.obter_ask(ask_uid)
        return bool(ask and ask.get("status") == "APROVADO")

    def executar_com_governanca(
        self,
        categoria: str,
        titulo: str,
        callback: Callable[[], Any],
        ask_uid: Optional[str] = None,
        descricao: str = "",
        canal_id: str = "",
        plataforma: str = "",
        custo_estimado_usd: float = 0.0,
        payload: Optional[Dict[str, Any]] = None,
        caminho_midia: str = "",
        caminho_thumb: str = "",
        raise_on_block: bool = False,
    ) -> Dict[str, Any]:
        """Executa ``callback`` apenas se a governança permitir ou se o ASK estiver APROVADO.

        Se a ação exigir aprovação e não houver ASK ``APROVADO``:
        - Cria um ASK ``PENDENTE`` (caso ``ask_uid`` não tenha sido informado).
        - Bloqueia a execução de ``callback`` sem chamá-lo.
        - Lança ``AcaoBloqueadaPorGovernancaError`` se ``raise_on_block=True`` ou
          retorna um dicionário estruturado com ``executado=False`` e ``bloqueado=True``.
        """
        if self.requer_aprovacao(categoria, custo_estimado_usd):
            if ask_uid:
                ask_atual = self.db.obter_ask(ask_uid)
                if ask_atual is None:
                    raise ValueError(f"ASK informado não existe: {ask_uid}")
                status_atual = str(ask_atual.get("status") or "PENDENTE")
                if status_atual != "APROVADO":
                    motivo = f"ASK possui status '{status_atual}'; execução bloqueada."
                    if raise_on_block:
                        raise AcaoBloqueadaPorGovernancaError(ask_uid, categoria, motivo)
                    return {
                        "executado": False,
                        "bloqueado": True,
                        "ask_uid": ask_uid,
                        "status": status_atual,
                        "motivo": motivo,
                    }
            else:
                novo_ask = self.solicitar_aprovacao(
                    categoria=categoria,
                    titulo=titulo,
                    descricao=descricao,
                    canal_id=canal_id,
                    plataforma=plataforma,
                    custo_estimado_usd=custo_estimado_usd,
                    payload=payload,
                    caminho_midia=caminho_midia,
                    caminho_thumb=caminho_thumb,
                )
                novo_uid = str(novo_ask["ask_uid"])
                motivo = "Ação exige aprovação humana explícita antes de executar."
                if raise_on_block:
                    raise AcaoBloqueadaPorGovernancaError(novo_uid, categoria, motivo)
                return {
                    "executado": False,
                    "bloqueado": True,
                    "ask_uid": novo_uid,
                    "status": str(novo_ask.get("status") or "PENDENTE"),
                    "motivo": motivo,
                }

        exec_uid = self.db.registrar_execucao(
            modulo="orchestrator.approvals",
            acao="EXECUTAR_ACAO_GOVERNADA",
            status="EM_ANDAMENTO",
            origem=canal_id or "studio",
            destino=plataforma or categoria,
            detalhes={"ask_uid": ask_uid or "", "categoria": categoria, "titulo": titulo},
            exportar=False,
        )
        try:
            resultado = callback()
        except Exception as exc:
            self.db.finalizar_execucao(exec_uid, status="ERRO", erro=str(exc))
            raise

        self.db.finalizar_execucao(
            exec_uid,
            status="CONCLUIDO",
            detalhes={"ask_uid": ask_uid or "", "categoria": categoria, "titulo": titulo},
        )
        return {
            "executado": True,
            "bloqueado": False,
            "ask_uid": ask_uid or "",
            "status": "CONCLUIDO",
            "resultado": resultado,
        }

    def verificar_orcamento_api(
        self,
        custo_adicional_usd: float = 0.0,
    ) -> Optional[Dict[str, Any]]:
        """Monitora o gasto acumulado de API frente ao orçamento mensal configurado.

        Cria um ASK ``CUSTO_FINANCEIRO`` quando o gasto atinge o percentual de alerta
        ou ultrapassa o limite mensal.
        """
        orcamento_mensal = float(self.governance.get("monthly_api_budget_usd") or 25.0)
        limite_alerta_pct = float(self.governance.get("alert_budget_threshold_pct") or 80.0)
        custo_atual = self.db.obter_custo_total_usd()
        custo_projetado = round(custo_atual + float(custo_adicional_usd or 0.0), 4)
        limite_alerta_usd = orcamento_mensal * (limite_alerta_pct / 100.0)

        if orcamento_mensal <= 0:
            return None

        if custo_projetado >= orcamento_mensal:
            titulo = f"Orçamento mensal de API atingido (US$ {custo_projetado:.2f} / US$ {orcamento_mensal:.2f})"
            descricao = (
                "O custo estimado de chamadas de IA atingiu ou ultrapassou 100% do "
                f"orçamento mensal configurado (US$ {orcamento_mensal:.2f}). "
                "Aprove para liberar novas chamadas ou ajuste o limite em config/channels.json."
            )
            return self.solicitar_aprovacao(
                categoria="CUSTO_FINANCEIRO",
                titulo=titulo,
                descricao=descricao,
                canal_id="studio",
                plataforma="gemini_api",
                custo_estimado_usd=custo_projetado,
                payload={
                    "tipo_alerta": "ORCAMENTO_EXCEDIDO",
                    "custo_atual_usd": custo_atual,
                    "custo_projetado_usd": custo_projetado,
                    "orcamento_mensal_usd": orcamento_mensal,
                },
            )

        if custo_projetado >= limite_alerta_usd:
            pct_uso = (custo_projetado / orcamento_mensal) * 100.0
            titulo = (
                f"Alerta de orçamento de API: {pct_uso:.0f}% utilizado "
                f"(US$ {custo_projetado:.2f} / US$ {orcamento_mensal:.2f})"
            )
            descricao = (
                f"O consumo estimado de API atingiu {pct_uso:.1f}% do teto mensal "
                f"(limite de alerta: {limite_alerta_pct:.0f}%). "
                "Confirme se deseja autorizar a continuidade dos ciclos automáticos."
            )
            return self.solicitar_aprovacao(
                categoria="CUSTO_FINANCEIRO",
                titulo=titulo,
                descricao=descricao,
                canal_id="studio",
                plataforma="gemini_api",
                custo_estimado_usd=custo_projetado,
                payload={
                    "tipo_alerta": "ALERTA_LIMITE_ORCAMENTO",
                    "percentual_uso": round(pct_uso, 2),
                    "custo_atual_usd": custo_atual,
                    "custo_projetado_usd": custo_projetado,
                    "orcamento_mensal_usd": orcamento_mensal,
                },
            )

        return None

    def obter_ask(self, ask_uid: str) -> Optional[Dict[str, Any]]:
        """Busca um ASK pelo identificador único."""
        return self.db.obter_ask(ask_uid)

    def listar_pendentes(self, categoria: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retorna todos os ASKs atualmente pendentes de aprovação humana."""
        return self.db.listar_asks(status="PENDENTE", categoria=categoria)

    def listar_todos(
        self,
        status: Optional[str] = None,
        categoria: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retorna ASKs com filtros opcionais de status e categoria."""
        return self.db.listar_asks(status=status, categoria=categoria)

    def contar_pendentes(self) -> Dict[str, int]:
        """Retorna a contagem total e por categoria dos ASKs pendentes."""
        pendentes = self.listar_pendentes()
        contagem = {cat: 0 for cat in CATEGORIAS_ASK}
        for ask in pendentes:
            cat = str(ask.get("categoria") or "ACAO_CRITICA")
            contagem[cat] = contagem.get(cat, 0) + 1
        contagem["total"] = len(pendentes)
        return contagem
