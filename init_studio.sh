#!/usr/bin/env bash
# ==============================================================================
# Gaming Media Studio — Inicializador Único (1 comando para ver TUDO funcionando)
# Canais: Leão do Frenético (Valorant) & Rei do ARAM (League of Legends)
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

VENV_DIR="$ROOT_DIR/.venv"
REQ_FILE="$ROOT_DIR/requirements.txt"
REQ_STAMP="$VENV_DIR/.requirements.sha256"

echo "========================================================================"
echo "  Gaming Media Studio — Inicialização Completa"
echo "========================================================================"

# (a) Seleciona Python 3 e cria/ativa .venv
PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Erro: Python 3 não encontrado no PATH." >&2
  exit 1
fi

if [ ! -d "$VENV_DIR" ]; then
  echo "[setup] Criando ambiente virtual em .venv..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# Instala/atualiza requirements.txt apenas se ainda não instalado ou se mudou
if [ -f "$REQ_FILE" ]; then
  CURRENT_HASH="$(shasum -a 256 "$REQ_FILE" | awk '{print $1}')"
  SAVED_HASH=""
  if [ -f "$REQ_STAMP" ]; then
    SAVED_HASH="$(cat "$REQ_STAMP")"
  fi
  if [ "$CURRENT_HASH" != "$SAVED_HASH" ]; then
    echo "[setup] Instalando dependências de requirements.txt..."
    python -m pip install --upgrade pip >/dev/null
    python -m pip install -r "$REQ_FILE"
    echo "$CURRENT_HASH" > "$REQ_STAMP"
  else
    echo "[setup] Dependências em .venv já atualizadas."
  fi
fi

# (b) Abre o mapa visual Archify no navegador
ARCHIFY_HTML="$ROOT_DIR/docs/archify_overview.html"
if [ -f "$ARCHIFY_HTML" ]; then
  echo "[1/4] Abrindo Archify no navegador: docs/archify_overview.html"
  if command -v open >/dev/null 2>&1; then
    open "$ARCHIFY_HTML" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$ARCHIFY_HTML" >/dev/null 2>&1 || true
  fi
fi

# (c) Executa 1 ciclo inicial rápido usando os clipes locais em data/raw_clips/
echo "[2/4] Executando ciclo inicial do Heartbeat (--run-once --max-downloads 0)..."
python "$ROOT_DIR/run_studio.py" --run-once --max-downloads 0 || true

# Sobe Agno Playground em background (se pacote agno estiver instalado)
AGNO_PID=""
cleanup() {
  if [ -n "$AGNO_PID" ] && kill -0 "$AGNO_PID" >/dev/null 2>&1; then
    echo ""
    echo "[shutdown] Encerrando Agno Playground (PID $AGNO_PID)..."
    kill "$AGNO_PID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

if python -c "import agno" >/dev/null 2>&1; then
  echo "[3/4] Subindo Agno Playground em background (http://127.0.0.1:7777)..."
  python "$ROOT_DIR/run_studio.py" --agno --agno-playground --agno-host 127.0.0.1 --agno-port 7777 &
  AGNO_PID=$!
else
  echo "[3/4] Agno não disponível no ambiente; pulando Playground web."
fi

# (d) Abre a Central Desktop (CustomTkinter) com Heartbeat e ASKs piscantes
echo "[4/4] Abrindo Central Desktop (CustomTkinter — Heartbeat + ASKs Piscantes)..."
python "$ROOT_DIR/run_studio.py" --ui
