"""Aplicativo Desktop em CustomTkinter — Gaming Media Studio (Central do Orquestrador).

Identidade visual:
- Tema cinza claro (`light`), limpo e moderno.
- Botões de ação positiva em verde claro (identidade visual solicitada).
- Banner e indicadores de ASKS PISCANTES (vermelho/âmbar) sempre que houver
  aprovações pendentes (publicações, custos financeiros ou ações críticas).
- Botão "Assistir Vídeo" nos cards de ASK (abre o MP4 no player nativo do SO).
- Notificação nativa opcional do macOS via ``osascript``.
- Compatibilidade automática no macOS com Apple Tk 8.5 (evita tela preta do
  CTkCanvas no Tk 8.5.9 depreciado da Apple, usando fallback nativo limpo em
  tema cinza claro enquanto Tk 8.6+ usa CustomTkinter completo).
- Compatível com empacotamento ``pyinstaller`` (uso exclusivo de ``resolver_raiz_projeto``).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any, Dict, List, Optional
import webbrowser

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

TK_VERSION: float = float(getattr(tk, "TkVersion", 8.6))
MACOS_TK85_COMPAT: bool = sys.platform == "darwin" and TK_VERSION < 8.6
USAR_CTK_NATIVO: bool = CTK_DISPONIVEL and not MACOS_TK85_COMPAT


# Paleta do aplicativo (tema cinza claro + verde claro de destaque + alertas piscantes)
COR_FUNDO = "#ECEEF2"
COR_CARD = "#FFFFFF"
COR_BORDA = "#D6DBE4"
COR_TEXTO = "#1F2937"
COR_TEXTO_SEC = "#5B6472"
COR_VERDE_PRINCIPAL = "#34C759"
COR_VERDE_HOVER = "#28A745"
COR_AZUL_VIDEO = "#2563EB"
COR_AZUL_VIDEO_HOVER = "#1D4ED8"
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


def abrir_video_sistema(caminho: str) -> bool:
    """Abre o arquivo de vídeo (MP4/MOV) no player padrão do sistema operacional."""
    if not caminho:
        return False
    alvo = Path(caminho)
    if not alvo.is_file():
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(alvo)])
        elif sys.platform == "win32":
            os.startfile(str(alvo))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(alvo)])
        return True
    except Exception:
        return False


_BaseWindow = ctk.CTk if CTK_DISPONIVEL else object


class StudioApprovalApp(_BaseWindow):  # type: ignore[misc]
    """Janela principal CustomTkinter (Tk 8.6+ / Windows / Linux / macOS Homebrew)."""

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

        # Define tema claro ANTES de inicializar CTk para evitar titlebar/surface escura no macOS
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("green")

        super().__init__(fg_color=COR_FUNDO)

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
        self.geometry("1200x820")
        self.minsize(980, 680)
        self.configure(fg_color=COR_FUNDO)
        self.protocol("WM_DELETE_WINDOW", self._ao_fechar)

        self._construir_interface()
        self._atualizar_dados_tela()
        self._agendar_pisca_asks()
        self._agendar_refresh_periodico()
        self.after(150, self._forcar_redraw_inicial)

    def _forcar_redraw_inicial(self) -> None:
        """Força repaint inicial seguro no macOS."""
        try:
            self.lift()
            self.update_idletasks()
            w, h = self.winfo_width(), self.winfo_height()
            if w > 100 and h > 100:
                self.geometry(f"{w + 1}x{h}")
                self.update_idletasks()
                self.geometry(f"{w}x{h}")
        except Exception:
            pass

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
            text="Habblaud 8-bit",
            command=lambda: webbrowser.open("http://127.0.0.1:4747"),
            fg_color=COR_AZUL_VIDEO,
            hover_color=COR_AZUL_VIDEO_HOVER,
            text_color="#FFFFFF",
            height=34,
            corner_radius=8,
        ).pack(side="left", padx=(0, 8))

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

        self._criar_card_canal(
            parent=grid,
            coluna=0,
            canal_id="leao_do_frenetico",
            titulo="Leão do Frenético",
            subtitulo="Valorant • Modo Frenético",
            cor_destaque="#FF4655",
        )

        self._criar_card_canal(
            parent=grid,
            coluna=1,
            canal_id="rei_do_aram",
            titulo="Rei do ARAM",
            subtitulo="League of Legends • ARAM",
            cor_destaque="#0AC8B9",
        )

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

        for canal_id, widgets in self._channel_labels.items():
            dados_canal = (status.get("canais") or {}).get(canal_id, {})
            texto = (
                f"Analisados: {dados_canal.get('clipes_analisados', 0)}  •  "
                f"Aprovados: {dados_canal.get('clipes_aprovados', 0)}\n"
                f"Cortes Prontos: {dados_canal.get('cortes_prontos', 0)}  •  "
                f"ASKs Pendentes: {dados_canal.get('asks_pendentes', 0)}"
            )
            widgets["metricas"].configure(text=texto)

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

        if caminho_midia and Path(caminho_midia).is_file():
            ctk.CTkButton(
                rodape,
                text="Assistir Vídeo",
                width=125,
                height=32,
                fg_color=COR_AZUL_VIDEO,
                hover_color=COR_AZUL_VIDEO_HOVER,
                text_color="#FFFFFF",
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda p=caminho_midia: self._acao_assistir_video(p),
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
        self._atualizar_dados_tela()
        self.after(5000, self._agendar_refresh_periodico)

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

    def _acao_assistir_video(self, caminho_midia: str) -> None:
        if abrir_video_sistema(caminho_midia):
            self.progress_label.configure(text=f"Abrindo vídeo: {Path(caminho_midia).name}")
        else:
            self.progress_label.configure(text="Arquivo de vídeo não encontrado no disco.")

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


class StudioApprovalTkCompatApp(tk.Tk):
    """Fallback nativo em tema cinza claro para macOS com Apple system Tk 8.5.

    Evita o bug conhecido do macOS + Tk 8.5.9 em que widgets baseados em CTkCanvas
    renderizam uma janela toda preta. Entrega a mesma experiência completa:
    2 canais, Heartbeat, barra de progresso, ASKs piscantes e botão Assistir Vídeo.
    """

    def __init__(
        self,
        db: Optional[StudioLoggerDB] = None,
        orchestrator: Optional[HeartbeatOrchestrator] = None,
    ) -> None:
        super().__init__()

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
        self._badges_piscantes: List[tk.Label] = []
        self._channel_labels: Dict[str, tk.Label] = {}
        self._filtro_botoes: Dict[str, tk.Button] = {}

        self.title("Gaming Media Studio - Central do Orquestrador")
        self.geometry("1200x820")
        self.minsize(960, 660)
        self.configure(bg=COR_FUNDO)
        self.protocol("WM_DELETE_WINDOW", self._ao_fechar)

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Studio.Horizontal.TProgressbar",
            troughcolor="#E5E7EB",
            background=COR_VERDE_PRINCIPAL,
            thickness=10,
        )

        self._construir_interface()
        self._atualizar_dados_tela()
        self._agendar_pisca_asks()
        self._agendar_refresh_periodico()
        self.after(150, self._forcar_redraw_macos)

    def _forcar_redraw_macos(self) -> None:
        """Força repaint da janela no macOS Tk 8.5."""
        try:
            self.lift()
            self.attributes("-topmost", True)
            self.update_idletasks()
            self.attributes("-topmost", False)
            w, h = self.winfo_width(), self.winfo_height()
            if w > 100 and h > 100:
                self.geometry(f"{w + 1}x{h}")
                self.update_idletasks()
                self.geometry(f"{w}x{h}")
        except Exception:
            pass

    @staticmethod
    def _botao(
        parent: tk.Widget,
        texto: str,
        cmd: Any,
        bg: str,
        fg: str = "#FFFFFF",
        bold: bool = True,
    ) -> tk.Button:
        font = ("Helvetica", 12, "bold") if bold else ("Helvetica", 12)
        return tk.Button(
            parent,
            text=texto,
            command=cmd,
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg,
            highlightbackground=bg,
            relief="flat",
            bd=0,
            padx=12,
            pady=6,
            font=font,
            cursor="pointinghand",
        )

    def _construir_interface(self) -> None:
        root = tk.Frame(self, bg=COR_FUNDO)
        root.pack(fill="both", expand=True, padx=18, pady=14)

        # Cabeçalho
        header = tk.Frame(root, bg=COR_FUNDO)
        header.pack(fill="x", pady=(0, 10))

        left = tk.Frame(header, bg=COR_FUNDO)
        left.pack(side="left", fill="x", expand=True)

        tk.Label(
            left,
            text="Gaming Media Studio — Central do Orquestrador",
            bg=COR_FUNDO,
            fg=COR_TEXTO,
            font=("Helvetica", 20, "bold"),
            anchor="w",
        ).pack(anchor="w")

        tk.Label(
            left,
            text=(
                "Operação Autônoma com Heartbeat Contínuo • Leão do Frenético & Rei do ARAM "
                f"(Modo Compatibilidade macOS Tk {TK_VERSION:.1f})"
            ),
            bg=COR_FUNDO,
            fg=COR_TEXTO_SEC,
            font=("Helvetica", 11),
            anchor="w",
        ).pack(anchor="w")

        right = tk.Frame(header, bg=COR_FUNDO)
        right.pack(side="right")

        self._botao(
            right,
            "Habblaud 8-bit",
            lambda: webbrowser.open("http://127.0.0.1:4747"),
            bg=COR_AZUL_VIDEO,
        ).pack(side="left", padx=(0, 8))

        self._botao(
            right,
            "Exportar Excel",
            self._acao_exportar_excel,
            bg=COR_CINZA_BOTAO,
            fg=COR_TEXTO,
            bold=False,
        ).pack(side="left", padx=(0, 8))

        self._botao(
            right,
            "Abrir Output",
            lambda: abrir_pasta_sistema(str(resolver_raiz_projeto() / "output")),
            bg=COR_CINZA_BOTAO,
            fg=COR_TEXTO,
            bold=False,
        ).pack(side="left")

        # Banner de ASKs piscantes
        self.banner_frame = tk.Frame(root, bg=COR_OK_BANNER, height=50)
        self.banner_frame.pack(fill="x", pady=(0, 12))
        self.banner_frame.pack_propagate(False)

        self.banner_label = tk.Label(
            self.banner_frame,
            text="Nenhum ASK pendente — Operação em conformidade",
            bg=COR_OK_BANNER,
            fg="#FFFFFF",
            font=("Helvetica", 13, "bold"),
            anchor="w",
        )
        self.banner_label.pack(side="left", padx=16, pady=10)

        self.banner_contador = tk.Label(
            self.banner_frame,
            text="0 PENDENTES",
            bg="#111827",
            fg="#FFFFFF",
            font=("Helvetica", 11, "bold"),
            padx=10,
            pady=4,
        )
        self.banner_contador.pack(side="right", padx=16, pady=10)

        # Painel superior (2 canais + Heartbeat)
        grid = tk.Frame(root, bg=COR_FUNDO)
        grid.pack(fill="x", pady=(0, 12))
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)
        grid.grid_columnconfigure(2, weight=1)

        self._criar_card_canal(
            grid, 0, "leao_do_frenetico", "Leão do Frenético", "Valorant • Modo Frenético", "#FF4655"
        )
        self._criar_card_canal(
            grid, 1, "rei_do_aram", "Rei do ARAM", "League of Legends • ARAM", "#0AC8B9"
        )

        hb_card = tk.Frame(grid, bg=COR_CARD, highlightbackground=COR_BORDA, highlightthickness=1)
        hb_card.grid(row=0, column=2, sticky="nsew", padx=(8, 0))

        hb_top = tk.Frame(hb_card, bg=COR_CARD)
        hb_top.pack(fill="x", padx=14, pady=(12, 6))

        tk.Label(
            hb_top,
            text="Heartbeat Autônomo",
            bg=COR_CARD,
            fg=COR_TEXTO,
            font=("Helvetica", 14, "bold"),
        ).pack(side="left")

        self.hb_status_pill = tk.Label(
            hb_top,
            text="PAUSADO",
            bg="#6B7280",
            fg="#FFFFFF",
            font=("Helvetica", 10, "bold"),
            padx=8,
            pady=2,
        )
        self.hb_status_pill.pack(side="right")

        self.hb_info_label = tk.Label(
            hb_card,
            text="Último pulso: aguardando primeira execução",
            bg=COR_CARD,
            fg=COR_TEXTO_SEC,
            font=("Helvetica", 11),
            anchor="w",
            justify="left",
            wraplength=320,
        )
        self.hb_info_label.pack(fill="x", padx=14, pady=(0, 6))

        self.hb_custo_label = tk.Label(
            hb_card,
            text="Custo API: US$ 0.00 / US$ 25.00",
            bg=COR_CARD,
            fg=COR_TEXTO,
            font=("Helvetica", 12, "bold"),
            anchor="w",
        )
        self.hb_custo_label.pack(fill="x", padx=14, pady=(0, 8))

        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(
            hb_card,
            variable=self.progress_var,
            maximum=100.0,
            style="Studio.Horizontal.TProgressbar",
        )
        self.progress_bar.pack(fill="x", padx=14, pady=(0, 4))

        self.progress_label = tk.Label(
            hb_card,
            text="Pronto para iniciar ciclo.",
            bg=COR_CARD,
            fg=COR_TEXTO_SEC,
            font=("Helvetica", 11),
            anchor="w",
        )
        self.progress_label.pack(fill="x", padx=14, pady=(0, 10))

        botoes_hb = tk.Frame(hb_card, bg=COR_CARD)
        botoes_hb.pack(fill="x", padx=14, pady=(0, 12))

        self.btn_toggle_hb = self._botao(
            botoes_hb, "Iniciar Heartbeat", self._acao_toggle_heartbeat, bg=COR_VERDE_PRINCIPAL
        )
        self.btn_toggle_hb.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_rodar_agora = self._botao(
            botoes_hb,
            "Rodar Ciclo Agora",
            self._acao_rodar_ciclo_agora,
            bg=COR_CINZA_BOTAO,
            fg=COR_TEXTO,
        )
        self.btn_rodar_agora.pack(side="left", fill="x", expand=True)

        # Painel inferior: Fila de ASKs com scroll
        painel = tk.Frame(root, bg=COR_CARD, highlightbackground=COR_BORDA, highlightthickness=1)
        painel.pack(fill="both", expand=True)

        topo_asks = tk.Frame(painel, bg=COR_CARD)
        topo_asks.pack(fill="x", padx=16, pady=(12, 8))

        tk.Label(
            topo_asks,
            text="Fila de Aprovações Humanas (ASKs)",
            bg=COR_CARD,
            fg=COR_TEXTO,
            font=("Helvetica", 15, "bold"),
        ).pack(side="left")

        filtros_bar = tk.Frame(topo_asks, bg=COR_CARD)
        filtros_bar.pack(side="right")

        for label, codigo in [
            ("Pendentes", "PENDENTES"),
            ("Todos", "TODOS"),
            ("Posts", "POST_PUBLICACAO"),
            ("Financeiro", "CUSTO_FINANCEIRO"),
            ("Críticas", "ACAO_CRITICA"),
        ]:
            btn = self._botao(
                filtros_bar,
                label,
                lambda c=codigo: self._mudar_filtro(c),
                bg=COR_VERDE_PRINCIPAL if codigo == "PENDENTES" else COR_CINZA_BOTAO,
                fg="#FFFFFF" if codigo == "PENDENTES" else COR_TEXTO,
                bold=(codigo == "PENDENTES"),
            )
            btn.pack(side="left", padx=(4, 0))
            self._filtro_botoes[codigo] = btn

        # Container scrollável nativo
        scroll_wrap = tk.Frame(painel, bg=COR_FUNDO)
        scroll_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        self.asks_canvas = tk.Canvas(scroll_wrap, bg=COR_FUNDO, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self.asks_canvas.yview)
        self.asks_list_frame = tk.Frame(self.asks_canvas, bg=COR_FUNDO)

        self.asks_list_frame.bind(
            "<Configure>",
            lambda _e: self.asks_canvas.configure(scrollregion=self.asks_canvas.bbox("all")),
        )
        self._canvas_window = self.asks_canvas.create_window(
            (0, 0), window=self.asks_list_frame, anchor="nw"
        )
        self.asks_canvas.bind(
            "<Configure>",
            lambda e: self.asks_canvas.itemconfigure(self._canvas_window, width=e.width),
        )
        self.asks_canvas.configure(yscrollcommand=scrollbar.set)

        self.asks_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _criar_card_canal(
        self,
        parent: tk.Frame,
        coluna: int,
        canal_id: str,
        titulo: str,
        subtitulo: str,
        cor_destaque: str,
    ) -> None:
        padx = (0, 8) if coluna == 0 else (4, 4)
        card = tk.Frame(parent, bg=COR_CARD, highlightbackground=COR_BORDA, highlightthickness=1)
        card.grid(row=0, column=coluna, sticky="nsew", padx=padx)

        tk.Frame(card, bg=cor_destaque, height=6).pack(fill="x", padx=12, pady=(10, 8))

        tk.Label(
            card,
            text=titulo,
            bg=COR_CARD,
            fg=COR_TEXTO,
            font=("Helvetica", 15, "bold"),
            anchor="w",
        ).pack(fill="x", padx=14)

        tk.Label(
            card,
            text=subtitulo,
            bg=COR_CARD,
            fg=COR_TEXTO_SEC,
            font=("Helvetica", 11),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(0, 10))

        metricas = tk.Label(
            card,
            text="Analisados: 0  •  Aprovados: 0\nCortes Prontos: 0  •  ASKs Pendentes: 0",
            bg=COR_CARD,
            fg=COR_TEXTO,
            font=("Helvetica", 12),
            justify="left",
            anchor="w",
        )
        metricas.pack(fill="x", padx=14, pady=(0, 14))
        self._channel_labels[canal_id] = metricas

    def _mudar_filtro(self, codigo: str) -> None:
        self._filtro_atual = codigo
        for c, btn in self._filtro_botoes.items():
            ativo = c == codigo
            bg = COR_VERDE_PRINCIPAL if ativo else COR_CINZA_BOTAO
            fg = "#FFFFFF" if ativo else COR_TEXTO
            btn.configure(bg=bg, fg=fg, highlightbackground=bg)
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

        for canal_id, lbl in self._channel_labels.items():
            d = (status.get("canais") or {}).get(canal_id, {})
            lbl.configure(
                text=(
                    f"Analisados: {d.get('clipes_analisados', 0)}  •  "
                    f"Aprovados: {d.get('clipes_aprovados', 0)}\n"
                    f"Cortes Prontos: {d.get('cortes_prontos', 0)}  •  "
                    f"ASKs Pendentes: {d.get('asks_pendentes', 0)}"
                )
            )

        if status["executando_ciclo"]:
            self.hb_status_pill.configure(text="EXECUTANDO", bg=COR_PISCA_AMBAR)
        elif status["daemon_ativo"]:
            self.hb_status_pill.configure(text="ATIVO", bg=COR_VERDE_PRINCIPAL)
        else:
            self.hb_status_pill.configure(text="PAUSADO", bg="#6B7280")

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
            self.banner_frame.configure(bg=COR_OK_BANNER)
            self.banner_label.configure(
                bg=COR_OK_BANNER,
                text="Nenhum ASK pendente — Todos os posts, custos e ações críticas estão sob controle",
            )
            self.banner_contador.configure(text="0 PENDENTES")

        self._ultimo_total_pendentes_notificado = total_pendentes
        self._renderizar_lista_asks()

    def _renderizar_lista_asks(self) -> None:
        for child in self.asks_list_frame.winfo_children():
            child.destroy()
        self._badges_piscantes.clear()

        asks = self._carregar_asks_filtrados()
        if not asks:
            tk.Label(
                self.asks_list_frame,
                text="Nenhum ASK encontrado para o filtro selecionado.",
                bg=COR_FUNDO,
                fg=COR_TEXTO_SEC,
                font=("Helvetica", 12),
            ).pack(pady=36)
            return

        for ask in asks:
            self._criar_card_ask(ask)

    def _criar_card_ask(self, ask: Dict[str, Any]) -> None:
        ask_uid = str(ask.get("ask_uid") or "")
        categoria = str(ask.get("categoria") or "ACAO_CRITICA")
        status_ask = str(ask.get("status") or "PENDENTE")
        pendente = status_ask == "PENDENTE"

        card = tk.Frame(
            self.asks_list_frame,
            bg=COR_CARD,
            highlightbackground=COR_PISCA_AMBAR if pendente else COR_BORDA,
            highlightthickness=2 if pendente else 1,
        )
        card.pack(fill="x", padx=6, pady=6)

        topo = tk.Frame(card, bg=COR_CARD)
        topo.pack(fill="x", padx=12, pady=(10, 4))

        badge = tk.Label(
            topo,
            text=LABELS_CATEGORIA.get(categoria, categoria),
            bg=COR_PISCA_VERMELHO if pendente else "#6B7280",
            fg="#FFFFFF",
            font=("Helvetica", 10, "bold"),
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
        tk.Label(
            topo,
            text=meta_texto,
            bg=COR_CARD,
            fg=COR_TEXTO_SEC,
            font=("Helvetica", 11, "bold"),
        ).pack(side="left", padx=(10, 0))

        tk.Label(
            topo,
            text=str(ask.get("criado_em") or ""),
            bg=COR_CARD,
            fg=COR_TEXTO_SEC,
            font=("Helvetica", 10),
        ).pack(side="right")

        tk.Label(
            card,
            text=str(ask.get("titulo") or "Aprovação necessária"),
            bg=COR_CARD,
            fg=COR_TEXTO,
            font=("Helvetica", 13, "bold"),
            anchor="w",
        ).pack(fill="x", padx=12, pady=(2, 2))

        descricao = str(ask.get("descricao") or "")
        if descricao:
            tk.Label(
                card,
                text=descricao,
                bg=COR_CARD,
                fg=COR_TEXTO_SEC,
                font=("Helvetica", 11),
                anchor="w",
                justify="left",
                wraplength=980,
            ).pack(fill="x", padx=12, pady=(0, 4))

        caminho_midia = str(ask.get("caminho_midia") or "")
        caminho_thumb = str(ask.get("caminho_thumb") or "")
        if caminho_midia or caminho_thumb:
            tk.Label(
                card,
                text=f"Vídeo: {caminho_midia or '-'}  |  Thumb: {caminho_thumb or '-'}",
                bg=COR_CARD,
                fg="#4B5563",
                font=("Helvetica", 10),
                anchor="w",
                wraplength=980,
            ).pack(fill="x", padx=12, pady=(0, 8))

        rodape = tk.Frame(card, bg=COR_CARD)
        rodape.pack(fill="x", padx=12, pady=(0, 10))

        if pendente:
            self._botao(
                rodape,
                "Aprovar",
                lambda uid=ask_uid: self._acao_aprovar(uid),
                bg=COR_VERDE_PRINCIPAL,
            ).pack(side="left", padx=(0, 8))

            self._botao(
                rodape,
                "Rejeitar",
                lambda uid=ask_uid: self._acao_rejeitar(uid),
                bg=COR_VERMELHO_BOTAO,
            ).pack(side="left", padx=(0, 8))

        if caminho_midia and Path(caminho_midia).is_file():
            self._botao(
                rodape,
                "Assistir Vídeo",
                lambda p=caminho_midia: self._acao_assistir_video(p),
                bg=COR_AZUL_VIDEO,
            ).pack(side="left", padx=(0, 8))

        self._botao(
            rodape,
            "Abrir Pasta",
            lambda p=caminho_midia or caminho_thumb: abrir_pasta_sistema(p),
            bg=COR_CINZA_BOTAO,
            fg=COR_TEXTO,
            bold=False,
        ).pack(side="left")

    def _agendar_pisca_asks(self) -> None:
        pendentes = self.approval_manager.contar_pendentes().get("total", 0)
        if pendentes > 0:
            self._estado_pisca = not self._estado_pisca
            cor_ativa = COR_PISCA_VERMELHO if self._estado_pisca else COR_PISCA_AMBAR
            self.banner_frame.configure(bg=cor_ativa)
            self.banner_label.configure(bg=cor_ativa)
            for badge in list(self._badges_piscantes):
                try:
                    if badge.winfo_exists():
                        badge.configure(bg=cor_ativa)
                except Exception:
                    pass
        else:
            self.banner_frame.configure(bg=COR_OK_BANNER)
            self.banner_label.configure(bg=COR_OK_BANNER)

        self.after(550, self._agendar_pisca_asks)

    def _agendar_refresh_periodico(self) -> None:
        self._atualizar_dados_tela()
        self.after(5000, self._agendar_refresh_periodico)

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

    def _acao_assistir_video(self, caminho_midia: str) -> None:
        if abrir_video_sistema(caminho_midia):
            self.progress_label.configure(text=f"Abrindo vídeo: {Path(caminho_midia).name}")
        else:
            self.progress_label.configure(text="Arquivo de vídeo não encontrado no disco.")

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
        self.progress_var.set(max(0.0, min(100.0, float(pct) * 100.0)))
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
    """Inicializa a Central Desktop (CustomTkinter em Tk 8.6+ ou fallback nativo no macOS Tk 8.5)."""
    if USAR_CTK_NATIVO:
        app: Any = StudioApprovalApp(db=db, orchestrator=orchestrator)
    elif MACOS_TK85_COMPAT:
        print(
            f"[UI] macOS Apple Tk {TK_VERSION:.1f} detectado — usando modo nativo compatível "
            "(evita tela preta do CTkCanvas no Tk 8.5)."
        )
        app = StudioApprovalTkCompatApp(db=db, orchestrator=orchestrator)
    else:
        app = StudioApprovalApp(db=db, orchestrator=orchestrator)
    app.mainloop()
