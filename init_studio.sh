#!/usr/bin/env bash
# ==============================================================================
# Gaming Media Studio — Inicializador Único (1 comando para ver TUDO funcionando)
# Central Única: Habblaud 8-bit (http://127.0.0.1:4747)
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

# (b) Abre o diagrama interativo Archify System Design no navegador
ARCHIFY_HTML="$ROOT_DIR/docs/archify_overview.html"
if [ -f "$ARCHIFY_HTML" ]; then
  echo "[1/4] Abrindo Archify System Design no navegador: docs/archify_overview.html"
  if command -v open >/dev/null 2>&1; then
    open "$ARCHIFY_HTML" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$ARCHIFY_HTML" >/dev/null 2>&1 || true
  fi
fi

# (c) Executa 1 ciclo inicial rápido usando os clipes locais em data/raw_clips/
echo "[2/4] Executando ciclo inicial do Heartbeat (--run-once --max-downloads 0)..."
python "$ROOT_DIR/run_studio.py" --run-once --max-downloads 0 || true

# (d) Sobe Agno Playground em background (se disponível) com encerramento limpo no Ctrl+C
AGNO_PID=""
cleanup() {
  if [ -n "$AGNO_PID" ] && kill -0 "$AGNO_PID" >/dev/null 2>&1; then
    echo ""
    echo "[shutdown] Encerrando Agno Playground (PID $AGNO_PID)..."
    kill "$AGNO_PID" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

AGNO_STATUS="indisponível"
if python -c "import agno, fastapi, uvicorn" >/dev/null 2>&1; then
  echo "[3/4] Subindo Agno Playground em background (http://127.0.0.1:7777)..."
  python "$ROOT_DIR/run_studio.py" --agno --agno-playground --agno-host 127.0.0.1 --agno-port 7777 &
  AGNO_PID=$!
  AGNO_STATUS="http://127.0.0.1:7777"
else
  echo "[3/4] Agno Playground ignorado (instale requirements.txt completo para habilitar)."
fi

# (e) Abre Habblaud no navegador e mantém o servidor em foreground (Ctrl+C encerra tudo)
echo ""
echo "========================================================================"
echo "  Gaming Media Studio ATIVO — Pressione Ctrl+C para encerrar tudo"
echo "------------------------------------------------------------------------"
echo "  Central Habblaud 8-bit : http://127.0.0.1:4747"
echo "  Agno Playground        : $AGNO_STATUS"
echo "  Archify System Design  : docs/archify_overview.html"
echo "  (Opcional) Desktop UI  : python run_studio.py --ui"
echo "========================================================================"
echo ""

(
  sleep 1
  if command -v open >/dev/null 2>&1; then
    open "http://127.0.0.1:4747" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://127.0.0.1:4747" >/dev/null 2>&1 || true
  fi
) &

echo "[4/4] Iniciando Central Única Habblaud em foreground..."
python "$ROOT_DIR/run_studio.py" --habblaud --no-browser --habblaud-host 127.0.0.1 --habblaud-port 4747
