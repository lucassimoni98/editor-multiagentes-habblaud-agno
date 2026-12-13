#!/usr/bin/env bash
# ==============================================================================
# Gaming Media Studio — Gerador Direto de Cortes Reais (Valorant & LoL)
# Roda triagem Gemini + edição multiplataforma (9:16 & 16:9) + thumbs nos clipes
# em data/raw_clips/, imprime resumo detalhado e abre a pasta output/ no Finder.
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

VENV_DIR="$ROOT_DIR/.venv"
REQ_FILE="$ROOT_DIR/requirements.txt"
REQ_STAMP="$VENV_DIR/.requirements.sha256"

echo "========================================================================"
echo "  Gaming Media Studio — Geração Direta de Cortes Reais"
echo "========================================================================"

# 1. Cria/ativa .venv e garante dependências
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
  fi
fi

# 2. Executa 1 ciclo completo nos clipes locais em data/raw_clips/
echo ""
echo "[1/3] Rodando triagem Gemini + edição FFmpeg + thumbnails (data/raw_clips/)..."
python "$ROOT_DIR/run_studio.py" --run-once --max-downloads 0 || true

# 3. Lê data/triagem.json e lista vídeos gerados em output/
echo ""
echo "[2/3] Resumo da Triagem e Cortes Gerados:"
MP4_COUNT="$(python - "$ROOT_DIR" <<'PYEOF'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
triagem_path = root / "data" / "triagem.json"
output_dir = root / "output"

sep = "=" * 78
print(sep)
if triagem_path.is_file():
    dados = json.loads(triagem_path.read_text(encoding="utf-8"))
    clipes = dados.get("clipes") or []
    aprovados = [c for c in clipes if c.get("status_triagem") == "APROVADO"]
    descartados = [c for c in clipes if c.get("status_triagem") != "APROVADO"]

    print(f"TRIAGEM: {len(clipes)} clipe(s) analisado(s) | {len(aprovados)} APROVADO(s) | {len(descartados)} DESCARTADO(s)")
    print("-" * 78)

    if aprovados:
        print("APROVADOS:")
        for c in aprovados:
            nome = c.get("arquivo_nome", "-")
            canal = c.get("canal_id") or "-"
            score = c.get("score_zoeira", 0)
            resumo = (c.get("resumo_jogada") or "").strip().replace("\n", " ")
            if len(resumo) > 95:
                resumo = resumo[:92] + "..."
            print(f"  [APROVADO] {nome}")
            print(f"             Canal: {canal} | Score zoeira: {score}/100")
            if resumo:
                print(f"             Resumo: {resumo}")
        print("-" * 78)

    if descartados:
        print("DESCARTADOS:")
        for c in descartados:
            nome = c.get("arquivo_nome", "-")
            st = c.get("status_triagem", "DESCARTADO")
            motivo = (c.get("motivo_descarte") or c.get("resumo_jogada") or "Sem detalhe").strip().replace("\n", " ")
            if len(motivo) > 100:
                motivo = motivo[:97] + "..."
            print(f"  [{st}] {nome}")
            print(f"             Motivo: {motivo}")
        print("-" * 78)
else:
    print("Aviso: data/triagem.json ainda não foi gerado.")
    print("-" * 78)

mp4s = sorted(output_dir.rglob("*.mp4")) if output_dir.is_dir() else []
print(f"VÍDEOS EDITADOS EM output/: {len(mp4s)} arquivo(s) .mp4")
for mp4 in mp4s:
    rel = mp4.relative_to(root)
    mb = mp4.stat().st_size / (1024 * 1024)
    print(f"  • {rel} ({mb:.1f} MB)")
print(sep)
print(f"__MP4_COUNT__={len(mp4s)}")
PYEOF
)"

# Imprime tudo menos a linha sentinela e extrai a contagem
echo "$MP4_COUNT" | sed '/^__MP4_COUNT__=/d'
TOTAL_MP4="$(echo "$MP4_COUNT" | awk -F= '/^__MP4_COUNT__=/{print $2}' | tail -n 1)"
TOTAL_MP4="${TOTAL_MP4:-0}"

# 4. Abre output/ no Finder se houver vídeos gerados, ou data/triagem.json caso contrário
echo ""
if [ "$TOTAL_MP4" -gt 0 ]; then
  echo "[3/3] Abrindo pasta output/ no Finder ($TOTAL_MP4 vídeo(s) prontos para assistir)..."
  if command -v open >/dev/null 2>&1; then
    open "$ROOT_DIR/output" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$ROOT_DIR/output" >/dev/null 2>&1 || true
  fi
elif [ -f "$ROOT_DIR/data/triagem.json" ]; then
  echo "[3/3] Nenhum corte .mp4 gerado ainda — abrindo data/triagem.json para inspeção..."
  if command -v open >/dev/null 2>&1; then
    open "$ROOT_DIR/data/triagem.json" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$ROOT_DIR/data/triagem.json" >/dev/null 2>&1 || true
  fi
else
  echo "[3/3] Nenhum corte nem triagem gerados. Verifique data/raw_clips/ e sua GEMINI_API_KEY no .env."
fi
