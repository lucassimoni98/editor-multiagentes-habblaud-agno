"""Aplicativo Desktop em CustomTkinter — Gaming Media Studio (Central do Orquestrador).

Identidade visual:
- Tema cinza claro (`light`), limpo e moderno.
- Botões de ação positiva em verde claro (identidade visual solicitada).
- Banner e indicadores de ASKS PISCANTES (vermelho/âmbar) sempre que houver
  aprovações pendentes (publicações, custos financeiros ou ações críticas).
- Notificação nativa opcional do macOS via ``osascript``.
- Compatível com empacotamento ``pyinstaller`` (uso exclusivo de ``resolver_raiz_projeto``).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.orchestrator.approvals import ApprovalManager
from src.orchestrator.heartbeat import (
    HeartbeatConfig,
    HeartbeatOrchestrator,
    enviar_notificacao_macos,
)
from src.storage.logger_db import StudioLoggerDB, resolver_raiz_projeto

try:
    import customtkinter as ctk

    CTK_DISPONIVEL = True
except ImportError:  # pragma: no cover - permite importação headless sem GUI instalada
    ctk = None  # type: ignore[assignment]
    CTK_DISPONIVEL = False


# Paleta do aplicativo (tema cinza claro + verde claro de destaque + alertas piscantes)
COR_FUNDO = "#ECEEF2"
COR_CARD = "#FFFFFF"
COR_BORDA = "#D6DBE4"
COR_TEXTO = "#1F2937"
COR_TEXTO_SEC = "#5B6472"
COR_VERDE_PRINCIPAL = "#34C759"
COR_VERDE_HOVER = "#28A745"
COR_CINZA_BOTAO = "#E2E6EE"
COR_CINZA_BOTAO_HOVER = "#CFD6E2"
COR_VERMELHO_BOTAO = "#E11D48"
COR_VERMELHO_HOVER = "#BE123C"

# Cores do sistema de ASKs piscantes
COR_PISCA_VERMELHO = "#DC2626"
COR_PISCA_AMBAR = "#D97706"
COR_OK_BANNER = "#16A34A"

LABELS_CATEGORIA: Dict[str, str] = {
    "POST_PUBLICACAO": "POST / PUBLICAÇÃO",
    "CUSTO_FINANCEIRO": "DINHEIRO / API",
    "ACAO_CRITICA": "AÇÃO CRÍTICA",
}


def abrir_pasta_sistema(caminho: str) -> bool:
    """Abre a pasta do arquivo (ou a pasta informada) no explorador nativo do SO."""
    if not caminho:
        destino = resolver_raiz_projeto() / "output"
    else:
        alvo = Path(caminho)
        destino = alvo.parent if alvo.is_file() or alvo.suffix else alvo

    if not destino.exists():
        destino = resolver_raiz_projeto()

    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(destino)])
        elif sys.platform == "win32":
            os.startfile(str(destino))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(destino)])
        return True
    except Exception:
        return False


_BaseWindow = ctk.CTk if CTK_DISPONIVEL else object


class StudioApprovalApp(_BaseWindow):  # type: ignore[misc]
    """Janela principal da Central do Orquestrador e Aprovações (ASKs Piscantes)."""

    def __init__(
        self,
        db: Optional[StudioLoggerDB] = None,
        orchestrator: Optional[HeartbeatOrchestrator] = None,
    ) -> None:
        if not CTK_DISPONIVEL:
            raise RuntimeError(
                "A biblioteca 'customtkinter' não está instalada neste ambiente. "
                "Instale com: pip install customtkinter"
            )

        super().__init__()

        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("green")

        self.db = db or StudioLoggerDB()
        self.orchestrator = orchestrator or HeartbeatOrchestrator(
            db=self.db,
            approval_manager=ApprovalManager(db=self.db),
            config=HeartbeatConfig(),
        )
        self.approval_manager = self.orchestrator.approval_manager

        self._estado_pisca = False
        self._ultimo_total_pendentes_notificado = 0
        self._filtro_atual = "PENDENTES"
        self._badges_piscantes: List[Any] = []
        self._channel_labels: Dict[str, Dict[str, Any]] = {}

        self.title("Gaming Media Studio - Central do Orquestrador")
        self.geometry("1180x800")
        self.minsize(980, 680)
        self.configure(fg_color=COR_FUNDO)
        self.protocol("WM_DELETE_WINDOW", self._ao_fechar)

        self._construir_interface()
        self._atualizar_dados_tela()
        self._agendar_pisca_asks()
        self._agendar_refresh_periodico()

    # ------------------------------------------------------------------
    # Construção da interface
    # ------------------------------------------------------------------
    def _construir_interface(self) -> None:
        container = ctk.CTkFrame(self, fg_color=COR_FUNDO)
        container.pack(fill="both", expand=True, padx=18, pady=16)

        self._construir_cabecalho(container)
        self._construir_banner_asks_piscantes(container)
        self._construir_painel_superior(container)
        self._construir_painel_asks(container)

    def _construir_cabecalho(self, parent: Any) -> None:
        header = ctk.CTkFrame(parent, fg_color="transparent")
        header.pack(fill="x", pady=(0, 10))

        titulo_frame = ctk.CTkFrame(header, fg_color="transparent")
        titulo_frame.pack(side="left", fill="x", expand=True)

        ctk.CTkLabel(
            titulo_frame,
            text="Gaming Media Studio — Central do Orquestrador",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=COR_TEXTO,
        ).pack(anchor="w")

        ctk.CTkLabel(
            titulo_frame,
            text="Operação Autônoma com Heartbeat Contínuo • Leão do Frenético & Rei do ARAM",
            font=ctk.CTkFont(size=12),
            text_color=COR_TEXTO_SEC,
        ).pack(anchor="w")

        acoes_header = ctk.CTkFrame(header, fg_color="transparent")
        acoes_header.pack(side="right")

        ctk.CTkButton(
            acoes_header,
            text="Exportar Logs Excel",
            command=self._acao_exportar_excel,
            fg_color=COR_CINZA_BOTAO,
            hover_color=COR_CINZA_BOTAO_HOVER,
            text_color=COR_TEXTO,
            height=34,
            corner_radius=8,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            acoes_header,
            text="Abrir Pasta Output",
            command=lambda: abrir_pasta_sistema(str(resolver_raiz_projeto() / "output")),
            fg_color=COR_CINZA_BOTAO,
            hover_color=COR_CINZA_BOTAO_HOVER,
            text_color=COR_TEXTO,
            height=34,
            corner_radius=8,
        ).pack(side="left")

    def _construir_banner_asks_piscantes(self, parent: Any) -> None:
        self.banner_frame = ctk.CTkFrame(
            parent,
            fg_color=COR_OK_BANNER,
            corner_radius=10,
            height=54,
        )
        self.banner_frame.pack(fill="x", pady=(0, 12))
        self.banner_frame.pack_propagate(False)

        self.banner_label = ctk.CTkLabel(
            self.banner_frame,
            text="Nenhum ASK pendente — Operação em conformidade",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color="#FFFFFF",
        )
        self.banner_label.pack(side="left", padx=16, pady=10)

        self.banner_contador = ctk.CTkLabel(
            self.banner_frame,
            text="0 PENDENTES",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#FFFFFF",
            fg_color="#111827",
            corner_radius=6,
            padx=10,
            pady=4,
        )
        self.banner_contador.pack(side="right", padx=16, pady=10)

    def _construir_painel_superior(self, parent: Any) -> None:
        grid = ctk.CTkFrame(parent, fg_color="transparent")
        grid.pack(fill="x", pady=(0, 12))
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)
        grid.grid_columnconfigure(2, weight=1)

        # Card 1: Leão do Frenético
        self._criar_card_canal(
            parent=grid,
            coluna=0,
            canal_id="leao_do_frenetico",
            titulo="Leão do Frenético",
            subtitulo="Valorant • Modo Frenético",
            cor_destaque="#FF4655",
        )

        # Card 2: Rei do ARAM
        self._criar_card_canal(
            parent=grid,
            coluna=1,
            canal_id="rei_do_aram",
            titulo="Rei do ARAM",
            subtitulo="League of Legends • ARAM",
            cor_destaque="#0AC8B9",
        )

        # Card 3: Controle Vivo do Heartbeat
        hb_card = ctk.CTkFrame(
            grid,
            fg_color=COR_CARD,
            border_width=1,
            border_color=COR_BORDA,
            corner_radius=12,
        )
        hb_card.grid(row=0, column=2, sticky="nsew", padx=(8, 0))

        hb_top = ctk.CTkFrame(hb_card, fg_color="transparent")
        hb_top.pack(fill="x", padx=14, pady=(12, 6))

        ctk.CTkLabel(
            hb_top,
            text="Heartbeat Autônomo",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=COR_TEXTO,
        ).pack(side="left")

        self.hb_status_pill = ctk.CTkLabel(
            hb_top,
            text="PAUSADO",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#FFFFFF",
            fg_color="#6B7280",
            corner_radius=6,
            padx=8,
            pady=2,
        )
        self.hb_status_pill.pack(side="right")

        self.hb_info_label = ctk.CTkLabel(
            hb_card,
            text="Último pulso: aguardando primeira execução",
            font=ctk.CTkFont(size=11),
            text_color=COR_TEXTO_SEC,
            anchor="w",
            justify="left",
            wraplength=310,
        )
        self.hb_info_label.pack(fill="x", padx=14, pady=(0, 6))

        self.hb_custo_label = ctk.CTkLabel(
            hb_card,
            text="Custo API: US$ 0.00 / US$ 25.00",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COR_TEXTO,
            anchor="w",
        )
        self.hb_custo_label.pack(fill="x", padx=14, pady=(0, 8))

        self.progress_bar = ctk.CTkProgressBar(
            hb_card,
            progress_color=COR_VERDE_PRINCIPAL,
            fg_color="#E5E7EB",
            height=10,
        )
        self.progress_bar.pack(fill="x", padx=14, pady=(0, 4))
        self.progress_bar.set(0.0)

        self.progress_label = ctk.CTkLabel(
            hb_card,
            text="Pronto para iniciar ciclo.",
            font=ctk.CTkFont(size=11),
            text_color=COR_TEXTO_SEC,
            anchor="w",
        )
        self.progress_label.pack(fill="x", padx=14, pady=(0, 10))

        botoes_hb = ctk.CTkFrame(hb_card, fg_color="transparent")
        botoes_hb.pack(fill="x", padx=14, pady=(0, 12))

        self.btn_toggle_hb = ctk.CTkButton(
            botoes_hb,
            text="Iniciar Heartbeat",
            command=self._acao_toggle_heartbeat,
            fg_color=COR_VERDE_PRINCIPAL,
            hover_color=COR_VERDE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=12, weight="bold"),
            height=34,
            corner_radius=8,
        )
        self.btn_toggle_hb.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_rodar_agora = ctk.CTkButton(
            botoes_hb,
            text="Rodar Ciclo Agora",
            command=self._acao_rodar_ciclo_agora,
            fg_color=COR_CINZA_BOTAO,
            hover_color=COR_CINZA_BOTAO_HOVER,
            text_color=COR_TEXTO,
            font=ctk.CTkFont(size=12, weight="bold"),
            height=34,
            corner_radius=8,
        )
        self.btn_rodar_agora.pack(side="left", fill="x", expand=True)

    def _criar_card_canal(
        self,
        parent: Any,
        coluna: int,
        canal_id: str,
        titulo: str,
        subtitulo: str,
        cor_destaque: str,
    ) -> None:
        padx = (0, 8) if coluna == 0 else (4, 4)
        card = ctk.CTkFrame(
            parent,
            fg_color=COR_CARD,
            border_width=1,
            border_color=COR_BORDA,
            corner_radius=12,
        )
        card.grid(row=0, column=coluna, sticky="nsew", padx=padx)

        faixa = ctk.CTkFrame(card, fg_color=cor_destaque, height=6, corner_radius=6)
        faixa.pack(fill="x", padx=12, pady=(10, 8))

        ctk.CTkLabel(
            card,
            text=titulo,
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=COR_TEXTO,
            anchor="w",
        ).pack(fill="x", padx=14)

        ctk.CTkLabel(
            card,
            text=subtitulo,
            font=ctk.CTkFont(size=12),
            text_color=COR_TEXTO_SEC,
            anchor="w",
        ).pack(fill="x", padx=14, pady=(0, 10))

        metricas = ctk.CTkLabel(
            card,
            text="Analisados: 0  •  Aprovados: 0\nCortes Prontos: 0  •  ASKs Pendentes: 0",
            font=ctk.CTkFont(size=12),
            text_color=COR_TEXTO,
            justify="left",
            anchor="w",
        )
        metricas.pack(fill="x", padx=14, pady=(0, 14))

        self._channel_labels[canal_id] = {"metricas": metricas}

    def _construir_painel_asks(self, parent: Any) -> None:
        painel = ctk.CTkFrame(
            parent,
            fg_color=COR_CARD,
            border_width=1,
            border_color=COR_BORDA,
            corner_radius=12,
        )
        painel.pack(fill="both", expand=True)

        barra_topo = ctk.CTkFrame(painel, fg_color="transparent")
        barra_topo.pack(fill="x", padx=16, pady=(12, 8))

        ctk.CTkLabel(
            barra_topo,
            text="Fila de Aprovações Humanas (ASKs)",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=COR_TEXTO,
        ).pack(side="left")

        self.filtro_selector = ctk.CTkSegmentedButton(
            barra_topo,
            values=["Pendentes", "Todos", "Posts", "Financeiro", "Críticas"],
            command=self._ao_mudar_filtro,
            selected_color=COR_VERDE_PRINCIPAL,
            selected_hover_color=COR_VERDE_HOVER,
            unselected_color=COR_CINZA_BOTAO,
            text_color=COR_TEXTO,
        )
        self.filtro_selector.set("Pendentes")
        self.filtro_selector.pack(side="right")

        self.asks_scroll = ctk.CTkScrollableFrame(
            painel,
            fg_color=COR_FUNDO,
            corner_radius=8,
        )
        self.asks_scroll.pack(fill="both", expand=True, padx=14, pady=(0, 14))

    # ------------------------------------------------------------------
    # Atualização de dados, filtros e animação dos ASKs piscantes
    # ------------------------------------------------------------------
    def _ao_mudar_filtro(self, valor: str) -> None:
        mapa = {
            "Pendentes": "PENDENTES",
            "Todos": "TODOS",
            "Posts": "POST_PUBLICACAO",
            "Financeiro": "CUSTO_FINANCEIRO",
            "Críticas": "ACAO_CRITICA",
        }
        self._filtro_atual = mapa.get(valor, "PENDENTES")
        self._renderizar_lista_asks()

    def _carregar_asks_filtrados(self) -> List[Dict[str, Any]]:
        if self._filtro_atual == "PENDENTES":
            return self.approval_manager.listar_pendentes()
        if self._filtro_atual == "TODOS":
            return self.approval_manager.listar_todos()
        return self.approval_manager.listar_todos(categoria=self._filtro_atual)

    def _atualizar_dados_tela(self) -> None:
        status = self.orchestrator.obter_status()
        contagem = status["asks_pendentes"]
        total_pendentes = int(contagem.get("total", 0))

        # Atualiza cards dos 2 canais
        for canal_id, widgets in self._channel_labels.items():
            dados_canal = (status.get("canais") or {}).get(canal_id, {})
            texto = (
                f"Analisados: {dados_canal.get('clipes_analisados', 0)}  •  "
                f"Aprovados: {dados_canal.get('clipes_aprovados', 0)}\n"
                f"Cortes Prontos: {dados_canal.get('cortes_prontos', 0)}  •  "
                f"ASKs Pendentes: {dados_canal.get('asks_pendentes', 0)}"
            )
            widgets["metricas"].configure(text=texto)

        # Atualiza status do Heartbeat
        if status["executando_ciclo"]:
            self.hb_status_pill.configure(text="EXECUTANDO", fg_color=COR_PISCA_AMBAR)
        elif status["daemon_ativo"]:
            self.hb_status_pill.configure(text="ATIVO", fg_color=COR_VERDE_PRINCIPAL)
        else:
            self.hb_status_pill.configure(text="PAUSADO", fg_color="#6B7280")

        self.btn_toggle_hb.configure(
            text="Pausar Heartbeat" if status["daemon_ativo"] else "Iniciar Heartbeat"
        )

        ultimo_hb = status.get("ultimo_heartbeat")
        if ultimo_hb:
            self.hb_info_label.configure(
                text=(
                    f"Último pulso ({ultimo_hb.get('executado_em', '')}): "
                    f"{ultimo_hb.get('status', 'OK')} — {ultimo_hb.get('mensagem', '')}"
                )
            )

        self.hb_custo_label.configure(
            text=(
                f"Custo API: US$ {status['custo_acumulado_usd']:.2f} / "
                f"US$ {status['orcamento_mensal_usd']:.2f}"
            )
        )

        # Atualiza texto do banner
        if total_pendentes > 0:
            detalhes_cat = (
                f"Posts: {contagem.get('POST_PUBLICACAO', 0)} | "
                f"Dinheiro/API: {contagem.get('CUSTO_FINANCEIRO', 0)} | "
                f"Críticas: {contagem.get('ACAO_CRITICA', 0)}"
            )
            self.banner_label.configure(
                text=f"ATENÇÃO: {total_pendentes} ASK(s) AGUARDANDO APROVAÇÃO HUMANA — {detalhes_cat}"
            )
            self.banner_contador.configure(text=f"{total_pendentes} PENDENTE(S)")
            if total_pendentes > self._ultimo_total_pendentes_notificado:
                enviar_notificacao_macos(
                    titulo="Gaming Media Studio — Aprovação Necessária",
                    mensagem=f"{total_pendentes} ASK(s) pendente(s): {detalhes_cat}",
                )
        else:
            self.banner_frame.configure(fg_color=COR_OK_BANNER)
            self.banner_label.configure(
                text="Nenhum ASK pendente — Todos os posts, custos e ações críticas estão sob controle"
            )
            self.banner_contador.configure(text="0 PENDENTES")

        self._ultimo_total_pendentes_notificado = total_pendentes
        self._renderizar_lista_asks()

    def _renderizar_lista_asks(self) -> None:
        for child in self.asks_scroll.winfo_children():
            child.destroy()
        self._badges_piscantes.clear()

        asks = self._carregar_asks_filtrados()
        if not asks:
            ctk.CTkLabel(
                self.asks_scroll,
                text="Nenhum ASK encontrado para o filtro selecionado.",
                font=ctk.CTkFont(size=13),
                text_color=COR_TEXTO_SEC,
            ).pack(pady=36)
            return

        for ask in asks:
            self._criar_card_ask(ask)

    def _criar_card_ask(self, ask: Dict[str, Any]) -> None:
        ask_uid = str(ask.get("ask_uid") or "")
        categoria = str(ask.get("categoria") or "ACAO_CRITICA")
        status_ask = str(ask.get("status") or "PENDENTE")
        pendente = status_ask == "PENDENTE"

        card = ctk.CTkFrame(
            self.asks_scroll,
            fg_color=COR_CARD,
            border_width=2 if pendente else 1,
            border_color=COR_PISCA_AMBAR if pendente else COR_BORDA,
            corner_radius=10,
        )
        card.pack(fill="x", padx=6, pady=6)

        topo = ctk.CTkFrame(card, fg_color="transparent")
        topo.pack(fill="x", padx=12, pady=(10, 4))

        badge = ctk.CTkLabel(
            topo,
            text=LABELS_CATEGORIA.get(categoria, categoria),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#FFFFFF",
            fg_color=COR_PISCA_VERMELHO if pendente else "#6B7280",
            corner_radius=6,
            padx=8,
            pady=3,
        )
        badge.pack(side="left")
        if pendente:
            self._badges_piscantes.append(badge)

        meta_texto = (
            f"Canal: {ask.get('canal_id') or 'studio'}  |  "
            f"Plataforma: {ask.get('plataforma') or '-'}  |  "
            f"Custo: US$ {float(ask.get('custo_estimado_usd') or 0.0):.2f}  |  "
            f"Status: {status_ask}"
        )
        ctk.CTkLabel(
            topo,
            text=meta_texto,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=COR_TEXTO_SEC,
        ).pack(side="left", padx=(10, 0))

        ctk.CTkLabel(
            topo,
            text=str(ask.get("criado_em") or ""),
            font=ctk.CTkFont(size=10),
            text_color=COR_TEXTO_SEC,
        ).pack(side="right")

        ctk.CTkLabel(
            card,
            text=str(ask.get("titulo") or "Aprovação necessária"),
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=COR_TEXTO,
            anchor="w",
        ).pack(fill="x", padx=12, pady=(2, 2))

        descricao = str(ask.get("descricao") or "")
        if descricao:
            ctk.CTkLabel(
                card,
                text=descricao,
                font=ctk.CTkFont(size=12),
                text_color=COR_TEXTO_SEC,
                anchor="w",
                justify="left",
                wraplength=980,
            ).pack(fill="x", padx=12, pady=(0, 4))

        caminho_midia = str(ask.get("caminho_midia") or "")
        caminho_thumb = str(ask.get("caminho_thumb") or "")
        if caminho_midia or caminho_thumb:
            caminhos_txt = f"Vídeo: {caminho_midia or '-'}  |  Thumb: {caminho_thumb or '-'}"
            ctk.CTkLabel(
                card,
                text=caminhos_txt,
                font=ctk.CTkFont(size=11),
                text_color="#4B5563",
                anchor="w",
                wraplength=980,
            ).pack(fill="x", padx=12, pady=(0, 8))

        rodape = ctk.CTkFrame(card, fg_color="transparent")
        rodape.pack(fill="x", padx=12, pady=(0, 10))

        if pendente:
            ctk.CTkButton(
                rodape,
                text="Aprovar",
                width=110,
                height=32,
                fg_color=COR_VERDE_PRINCIPAL,
                hover_color=COR_VERDE_HOVER,
                text_color="#FFFFFF",
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda uid=ask_uid: self._acao_aprovar(uid),
            ).pack(side="left", padx=(0, 8))

            ctk.CTkButton(
                rodape,
                text="Rejeitar",
                width=110,
                height=32,
                fg_color=COR_VERMELHO_BOTAO,
                hover_color=COR_VERMELHO_HOVER,
                text_color="#FFFFFF",
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda uid=ask_uid: self._acao_rejeitar(uid),
            ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            rodape,
            text="Abrir Pasta",
            width=115,
            height=32,
            fg_color=COR_CINZA_BOTAO,
            hover_color=COR_CINZA_BOTAO_HOVER,
            text_color=COR_TEXTO,
            command=lambda p=caminho_midia or caminho_thumb: abrir_pasta_sistema(p),
        ).pack(side="left")

    def _agendar_pisca_asks(self) -> None:
        """Alterna cores vermelho/âmbar no banner e nos badges enquanto houver ASKs pendentes."""
        pendentes = self.approval_manager.contar_pendentes().get("total", 0)
        if pendentes > 0:
            self._estado_pisca = not self._estado_pisca
            cor_ativa = COR_PISCA_VERMELHO if self._estado_pisca else COR_PISCA_AMBAR
            self.banner_frame.configure(fg_color=cor_ativa)
            for badge in list(self._badges_piscantes):
                try:
                    if badge.winfo_exists():
                        badge.configure(fg_color=cor_ativa)
                except Exception:
                    pass
        else:
            self.banner_frame.configure(fg_color=COR_OK_BANNER)

        self.after(550, self._agendar_pisca_asks)

    def _agendar_refresh_periodico(self) -> None:
        """Atualiza métricas e fila de ASKs automaticamente a cada 5 segundos."""
        self._atualizar_dados_tela()
        self.after(5000, self._agendar_refresh_periodico)

    # ------------------------------------------------------------------
    # Ações dos botões
    # ------------------------------------------------------------------
    def _acao_aprovar(self, ask_uid: str) -> None:
        self.approval_manager.aprovar_ask(
            ask_uid=ask_uid,
            decidido_por="operador_ui",
            observacao="Aprovado via Central do Orquestrador",
        )
        self.progress_label.configure(text=f"ASK {ask_uid} aprovado e registrado no SQLite/Excel.")
        self._atualizar_dados_tela()

    def _acao_rejeitar(self, ask_uid: str) -> None:
        self.approval_manager.rejeitar_ask(
            ask_uid=ask_uid,
            decidido_por="operador_ui",
            observacao="Rejeitado via Central do Orquestrador",
        )
        self.progress_label.configure(text=f"ASK {ask_uid} rejeitado e mantido bloqueado.")
        self._atualizar_dados_tela()

    def _acao_exportar_excel(self) -> None:
        destino = self.db.exportar_excel()
        self.progress_label.configure(text=f"Excel exportado com sucesso: {destino.name}")

    def _acao_toggle_heartbeat(self) -> None:
        if self.orchestrator.ativo:
            self.orchestrator.parar_daemon()
            self.progress_label.configure(text="Heartbeat pausado pelo operador.")
            self._atualizar_dados_tela()
        else:
            self.orchestrator.iniciar_em_background(
                on_cycle_done=lambda _res: self.after(0, self._atualizar_dados_tela),
                on_progress=lambda pct, msg: self.after(
                    0, lambda: self._atualizar_progresso(pct, msg)
                ),
            )
            self.progress_label.configure(text="Heartbeat contínuo iniciado em segundo plano.")
            self._atualizar_dados_tela()

    def _acao_rodar_ciclo_agora(self) -> None:
        if self.orchestrator.executando_ciclo:
            return
        self.btn_rodar_agora.configure(state="disabled")
        self._atualizar_progresso(0.05, "Iniciando ciclo sob demanda...")

        def _worker() -> None:
            try:
                self.orchestrator.executar_ciclo(
                    on_progress=lambda pct, msg: self.after(
                        0, lambda p=pct, m=msg: self._atualizar_progresso(p, m)
                    )
                )
            except Exception as exc:
                self.after(
                    0,
                    lambda e=exc: self.progress_label.configure(
                        text=f"Erro ao executar ciclo: {e}"
                    ),
                )
            finally:
                self.after(0, self._finalizar_ciclo_ui)

        threading.Thread(target=_worker, name="ManualCycleThread", daemon=True).start()

    def _atualizar_progresso(self, pct: float, msg: str) -> None:
        self.progress_bar.set(max(0.0, min(1.0, float(pct))))
        self.progress_label.configure(text=msg)

    def _finalizar_ciclo_ui(self) -> None:
        self.btn_rodar_agora.configure(state="normal")
        self._atualizar_dados_tela()

    def _ao_fechar(self) -> None:
        self.orchestrator.parar_daemon()
        self.destroy()


def iniciar_app(
    db: Optional[StudioLoggerDB] = None,
    orchestrator: Optional[HeartbeatOrchestrator] = None,
) -> None:
    """Inicializa e executa o loop principal da interface CustomTkinter."""
    app = StudioApprovalApp(db=db, orchestrator=orchestrator)
    app.mainloop()
