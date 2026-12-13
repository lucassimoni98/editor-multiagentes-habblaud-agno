#!/usr/bin/env python3
"""Ponto de entrada CLI do Gaming Media Studio (Leão do Frenético & Rei do ARAM).

Comandos principais:
    python3 run_studio.py --ui           Abre a Central do Orquestrador (CustomTkinter).
    python3 run_studio.py --daemon       Inicia o loop contínuo de Heartbeat em terminal.
    python3 run_studio.py --run-once     Executa um único ciclo completo de Heartbeat.
    python3 run_studio.py --export-logs  Exporta todas as tabelas do SQLite para Excel.
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import List, Optional


def _garantir_raiz_no_sys_path() -> Path:
    """Garante que a raiz do projeto esteja no sys.path (inclusive em PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        raiz = Path(sys.executable).resolve().parent
    else:
        raiz = Path(__file__).resolve().parent
    raiz_str = str(raiz)
    if raiz_str not in sys.path:
        sys.path.insert(0, raiz_str)
    return raiz


_garantir_raiz_no_sys_path()

from src.agents.studio_team import AGNO_AVAILABLE, run_studio_cli  # noqa: E402
from src.approval_ui.app import CTK_DISPONIVEL, iniciar_app  # noqa: E402
from src.habblaud_office import start_habblaud_server  # noqa: E402
from src.orchestrator.approvals import ApprovalManager  # noqa: E402
from src.orchestrator.heartbeat import HeartbeatConfig, HeartbeatOrchestrator  # noqa: E402
from src.storage.logger_db import StudioLoggerDB, resolver_raiz_projeto  # noqa: E402


def construir_parser() -> argparse.ArgumentParser:
    """Constrói o parser de argumentos da CLI do Gaming Media Studio."""
    parser = argparse.ArgumentParser(
        prog="run_studio.py",
        description=(
            "Gaming Media Studio — Orquestrador Autônomo (Heartbeat) e "
            "Central de Aprovações (ASKs Piscantes)."
        ),
    )

    modo = parser.add_mutually_exclusive_group()
    modo.add_argument(
        "--ui",
        action="store_true",
        help="Abre a interface gráfica desktop em CustomTkinter (tema cinza claro).",
    )
    modo.add_argument(
        "--daemon",
        action="store_true",
        help="Executa o loop contínuo de Heartbeat em modo serviço/terminal.",
    )
    modo.add_argument(
        "--run-once",
        action="store_true",
        help="Executa apenas um ciclo completo de Heartbeat e encerra.",
    )
    modo.add_argument(
        "--export-logs",
        action="store_true",
        help="Exporta todas as tabelas do banco SQLite para data/studio_logs.xlsx.",
    )
    modo.add_argument(
        "--list-asks",
        action="store_true",
        help="Lista os ASKs pendentes de aprovação humana no terminal.",
    )
    modo.add_argument(
        "--approve",
        metavar="ASK_UID",
        help="Aprova explicitamente um ASK pendente pelo seu ask_uid.",
    )
    modo.add_argument(
        "--reject",
        metavar="ASK_UID",
        help="Rejeita explicitamente um ASK pendente pelo seu ask_uid.",
    )
    modo.add_argument(
        "--agno",
        action="store_true",
        help="Executa o time multiagente Agno (Triador, Diretor, Brand & Copy, Gatekeeper).",
    )
    modo.add_argument(
        "--habblaud",
        action="store_true",
        help="Inicia o Escritório Virtual Pixel-Art Habblaud (porta padrão 4747) com ASKs piscantes.",
    )
    modo.add_argument(
        "--all",
        action="store_true",
        help=(
            "Modo completo em 1 comando: abre Archify + Habblaud (Central Única) no navegador, "
            "roda 1 ciclo inicial rápido e sobe Agno Playground em background."
        ),
    )

    parser.add_argument(
        "--interval-minutes",
        type=float,
        default=None,
        help="Intervalo em minutos entre pulsos no modo --daemon.",
    )
    parser.add_argument(
        "--interval-seconds",
        type=float,
        default=None,
        help="Intervalo em segundos entre pulsos no modo --daemon (útil para testes).",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help="Número máximo de ciclos no modo --daemon (omita para rodar continuamente).",
    )
    parser.add_argument(
        "--max-downloads",
        type=int,
        default=None,
        help=(
            "Limite de downloads do Google Drive por ciclo "
            "(use 0 para operar apenas sobre clipes já presentes em data/raw_clips/)."
        ),
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Não abre o Archify no navegador durante o modo --all.",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Desabilita notificações nativas do macOS (osascript).",
    )
    parser.add_argument(
        "--db-path",
        type=str,
        default=None,
        help="Caminho customizado para o arquivo SQLite de logs.",
    )
    parser.add_argument(
        "--excel-path",
        type=str,
        default=None,
        help="Caminho customizado para o arquivo Excel de logs.",
    )
    parser.add_argument(
        "--obs",
        type=str,
        default="",
        help="Observação opcional ao usar --approve ou --reject.",
    )
    parser.add_argument(
        "--agno-prompt",
        type=str,
        default=None,
        help="Prompt ou caminho de clipe enviado ao time Agno (usado com --agno).",
    )
    parser.add_argument(
        "--agno-describe",
        action="store_true",
        help="Exibe o mapa dos agentes Agno sem chamar a API (usado com --agno).",
    )
    parser.add_argument(
        "--agno-playground",
        action="store_true",
        help="Inicia o Agno Playground web para acompanhar os agentes (usado com --agno).",
    )
    parser.add_argument(
        "--agno-host",
        type=str,
        default="127.0.0.1",
        help="Host do Agno Playground (padrão: 127.0.0.1).",
    )
    parser.add_argument(
        "--agno-port",
        type=int,
        default=7777,
        help="Porta do Agno Playground (padrão: 7777).",
    )
    parser.add_argument(
        "--habblaud-host",
        type=str,
        default="127.0.0.1",
        help="Host do Escritório Virtual Habblaud (padrão: 127.0.0.1).",
    )
    parser.add_argument(
        "--habblaud-port",
        type=int,
        default=4747,
        help="Porta do Escritório Virtual Habblaud (padrão: 4747).",
    )
    return parser


def _criar_orchestrator(args: argparse.Namespace, db: StudioLoggerDB) -> HeartbeatOrchestrator:
    approval_manager = ApprovalManager(db=db)
    intervalo_padrao = float(
        approval_manager.governance.get("heartbeat_interval_minutes", 15.0)
    )
    cfg = HeartbeatConfig(
        intervalo_minutos=(
            args.interval_minutes if args.interval_minutes is not None else intervalo_padrao
        ),
        intervalo_segundos=args.interval_seconds,
        max_downloads=args.max_downloads,
        habilitar_notificacao_macos=not args.no_notify,
    )
    return HeartbeatOrchestrator(
        db=db,
        approval_manager=approval_manager,
        config=cfg,
    )


def _executar_modo_completo(
    args: argparse.Namespace,
    db: StudioLoggerDB,
    orchestrator: HeartbeatOrchestrator,
) -> int:
    """Orquestra Archify + ciclo inicial rápido + Agno Playground + Habblaud (Central Única)."""
    raiz = resolver_raiz_projeto()

    # 1. Abre o diagrama Archify System Design no navegador
    archify_html = raiz / "docs" / "archify_overview.html"
    if not args.no_browser and archify_html.is_file():
        print(f"[1/4] Abrindo Archify System Design no navegador: {archify_html}")
        try:
            webbrowser.open(archify_html.as_uri())
        except Exception as exc:
            print(f"      Aviso: não foi possível abrir o navegador automaticamente ({exc}).")
    else:
        print("[1/4] Archify System Design disponível em: docs/archify_overview.html")

    # 2. Executa 1 ciclo inicial rápido (por padrão max_downloads=0 para usar data/raw_clips/)
    max_dl_original = orchestrator.config.max_downloads
    if args.max_downloads is None:
        orchestrator.config.max_downloads = 0
    print("[2/4] Executando ciclo inicial do Heartbeat (clipes locais em data/raw_clips/)...")
    try:
        resultado = orchestrator.executar_ciclo(
            on_progress=lambda pct, msg: print(f"      [{int(pct * 100):3d}%] {msg}")
        )
        print(f"      Resumo: {resultado['mensagem']}")
    finally:
        orchestrator.config.max_downloads = max_dl_original

    # 3. Sobe Agno Playground em background (se disponível)
    playground_proc: Optional[subprocess.Popen[bytes]] = None
    agno_url = "indisponível"
    if AGNO_AVAILABLE:
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--agno",
            "--agno-playground",
            "--agno-host",
            args.agno_host,
            "--agno-port",
            str(args.agno_port),
        ]
        agno_url = f"http://{args.agno_host}:{args.agno_port}"
        print(f"[3/4] Subindo Agno Playground em background: {agno_url}")
        try:
            playground_proc = subprocess.Popen(cmd)
        except Exception as exc:
            agno_url = "indisponível"
            print(f"      Aviso: falha ao iniciar Agno Playground ({exc}).")
    else:
        print(
            "[3/4] Agno Playground ignorado (pacote 'agno' não instalado neste Python; "
            "instale com: pip install -r requirements.txt)."
        )

    # 4. Sobe Habblaud em foreground como Central Única (Ctrl+C encerra tudo)
    habblaud_url = f"http://{args.habblaud_host}:{args.habblaud_port}"
    print("")
    print("=" * 72)
    print("  Gaming Media Studio ATIVO — Pressione Ctrl+C para encerrar tudo")
    print("-" * 72)
    print(f"  Central Habblaud 8-bit : {habblaud_url}")
    print(f"  Agno Playground        : {agno_url}")
    print("  Archify System Design  : docs/archify_overview.html")
    print("  (Opcional) Desktop UI  : python run_studio.py --ui")
    print("=" * 72)
    print("")

    if not args.no_browser and args.habblaud_host in ("127.0.0.1", "localhost"):
        try:
            webbrowser.open(habblaud_url)
        except Exception as exc:
            print(f"Aviso: não foi possível abrir o Habblaud no navegador ({exc}).")

    try:
        print(f"[4/4] Iniciando Central Única Habblaud em {habblaud_url}...")
        start_habblaud_server(
            host=args.habblaud_host,
            port=args.habblaud_port,
            logger_db=db,
            background=False,
        )
        return 0
    except KeyboardInterrupt:
        print("\nEncerrando Gaming Media Studio com segurança...")
        return 0
    finally:
        if playground_proc is not None and playground_proc.poll() is None:
            print("Encerrando Agno Playground em background...")
            playground_proc.terminate()
            try:
                playground_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                playground_proc.kill()


def main(argv: Optional[List[str]] = None) -> int:
    """Executa o comando selecionado na CLI."""
    parser = construir_parser()
    args = parser.parse_args(argv)

    if not any(
        [
            args.ui,
            args.daemon,
            args.run_once,
            args.export_logs,
            args.list_asks,
            args.approve,
            args.reject,
            args.agno,
            args.habblaud,
            args.all,
        ]
    ):
        parser.print_help()
        return 0

    db = StudioLoggerDB(
        db_path=Path(args.db_path) if args.db_path else None,
        excel_path=Path(args.excel_path) if args.excel_path else None,
    )

    if args.export_logs:
        destino = db.exportar_excel()
        print(f"Logs exportados com sucesso para: {destino}")
        return 0

    approval_manager = ApprovalManager(db=db)

    if args.list_asks:
        pendentes = approval_manager.listar_pendentes()
        if not pendentes:
            print("Nenhum ASK pendente de aprovação.")
            return 0
        print(json.dumps(pendentes, ensure_ascii=False, indent=2))
        return 0

    if args.approve:
        ask = approval_manager.aprovar_ask(
            ask_uid=args.approve,
            decidido_por="operador_cli",
            observacao=args.obs,
        )
        print(f"ASK aprovado: {ask['ask_uid']} ({ask['titulo']})")
        return 0

    if args.reject:
        ask = approval_manager.rejeitar_ask(
            ask_uid=args.reject,
            decidido_por="operador_cli",
            observacao=args.obs,
        )
        print(f"ASK rejeitado: {ask['ask_uid']} ({ask['titulo']})")
        return 0

    orchestrator = _criar_orchestrator(args, db)

    if args.run_once:
        resultado = orchestrator.executar_ciclo(
            on_progress=lambda pct, msg: print(f"[{int(pct * 100):3d}%] {msg}")
        )
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
        return 0

    if args.daemon:
        def _tratar_sinal(_signum: int, _frame: object) -> None:
            print("\nEncerrando daemon de Heartbeat com segurança...")
            orchestrator.parar_daemon()

        signal.signal(signal.SIGINT, _tratar_sinal)
        signal.signal(signal.SIGTERM, _tratar_sinal)

        print(
            "Iniciando daemon de Heartbeat do Gaming Media Studio "
            f"(intervalo: {orchestrator.config.intervalo_efetivo_segundos:.0f}s)..."
        )
        orchestrator.iniciar_daemon(
            max_ciclos=args.max_cycles,
            on_cycle_done=lambda res: print(
                f"[HEARTBEAT {res['ciclo_id']}] {res['mensagem']}"
            ),
        )
        return 0

    if args.ui:
        iniciar_app(db=db, orchestrator=orchestrator)
        return 0

    if args.habblaud:
        url = f"http://{args.habblaud_host}:{args.habblaud_port}"
        print(f"Iniciando Escritório Virtual Pixel-Art Habblaud em {url} (Ctrl+C para sair)...")
        if not args.no_browser and args.habblaud_host in ("127.0.0.1", "localhost"):
            try:
                webbrowser.open(url)
            except Exception:
                pass
        start_habblaud_server(
            host=args.habblaud_host,
            port=args.habblaud_port,
            logger_db=db,
            background=False,
        )
        return 0

    if args.all:
        return _executar_modo_completo(args, db, orchestrator)

    if args.agno:
        return run_studio_cli(
            prompt=args.agno_prompt,
            interactive=(
                not args.agno_prompt
                and not args.agno_describe
                and not args.agno_playground
            ),
            describe_only=args.agno_describe,
            playground=args.agno_playground,
            host=args.agno_host,
            port=args.agno_port,
            logger_db=db,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
