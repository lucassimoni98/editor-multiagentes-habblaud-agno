# Gaming Media Studio

Estúdio autônomo de mídia gamer com agentes de IA, Heartbeat contínuo e governança Human-in-the-Loop (**ASKs piscantes**) para os dois canais:

- **Leão do Frenético** (Valorant — Modo Frenético)
- **Rei do ARAM** (League of Legends — ARAM)

> **Regra de imutabilidade (Read-Only):** nenhum módulo altera, move ou deleta clipes originais no Google Drive ou em `data/raw_clips/`. Todas as edições, legendas, metadados e thumbnails são gerados exclusivamente em `output/`.

---

## 1. Um comando único para ver TUDO funcionando

Antes da primeira execução, confira se sua `GEMINI_API_KEY` está preenchida no arquivo `.env` na raiz do projeto.

Depois, rode:

```bash
./init_studio.sh
```

O que o `./init_studio.sh` faz automaticamente:
1. Cria/ativa `.venv` e instala `requirements.txt` (com cache por hash para não reinstalar sem necessidade).
2. Abre o mapa visual interativo **Archify** (`docs/archify_overview.html`) no navegador.
3. Executa 1 ciclo inicial rápido do Heartbeat (`--run-once --max-downloads 0`) usando os clipes já disponíveis em `data/raw_clips/`.
4. Sobe o **Escritório Virtual Pixel-Art Habblaud** (`http://127.0.0.1:4747`) com os 5 bonequinhos animados e ASKs piscantes em tempo real.
5. Sobe o **Agno Playground** em background (`http://127.0.0.1:7777`).
6. Abre a **Central Desktop em CustomTkinter** (tema cinza claro) com controle do Heartbeat e **ASKs piscantes** para aprovar/rejeitar posts, custos de API e ações críticas.

Você também pode disparar o mesmo fluxo direto via Python (com a `.venv` ativa):

```bash
python run_studio.py --all
```

---

## 2. Modos individuais (`run_studio.py`)

| Comando | O que faz |
| --- | --- |
| `python run_studio.py --ui` | Abre a Central Desktop (CustomTkinter) com painel dos 2 canais, Heartbeat e ASKs piscantes |
| `python run_studio.py --habblaud` | Sobe o Escritório Virtual Pixel-Art **Habblaud** (`http://127.0.0.1:4747`) com 5 agentes animados e ASKs piscantes |
| `python run_studio.py --run-once` | Roda 1 ciclo completo (Drive -> Triagem Gemini -> Edição 9:16/16:9 -> Thumbs -> ASKs -> SQLite/Excel) |
| `python run_studio.py --run-once --max-downloads 0` | Roda 1 ciclo rápido usando apenas os clipes já baixados em `data/raw_clips/` |
| `python run_studio.py --daemon` | Roda o serviço contínuo de Heartbeat no terminal (intervalo configurável via `--interval-minutes`) |
| `python run_studio.py --agno` | Inicia o time multiagente **Agno** (`Triador`, `Diretor de Zoeira`, `Brand & Copy`, `Gatekeeper`) |
| `python run_studio.py --agno --agno-describe` | Exibe o mapa do time Agno sem chamar a API |
| `python run_studio.py --agno --agno-playground` | Sobe o Agno Playground web em `http://127.0.0.1:7777` |
| `python run_studio.py --list-asks` | Lista os ASKs pendentes de aprovação no terminal |
| `python run_studio.py --approve <ASK_UID>` | Aprova um ASK pelo terminal |
| `python run_studio.py --reject <ASK_UID>` | Rejeita um ASK pelo terminal |
| `python run_studio.py --export-logs` | Atualiza/sobrescreve `data/studio_logs.xlsx` (espelho de todas as tabelas do SQLite) |

---

## 3. Docker (Produção / Backend)

O projeto inclui `Dockerfile` (Python 3.11 + FFmpeg completo, sem copiar `.env`) e `docker-compose.yml` com 3 serviços:
- `studio-daemon`: Heartbeat contínuo + pipeline de vídeo/áudio/logs.
- `habblaud-office`: Escritório Virtual Pixel-Art **Habblaud** na porta `4747`.
- `agno-playground`: interface web dos multiagentes na porta `7777`.

```bash
# Construir e subir em background
docker compose up -d --build

# Acompanhar logs em tempo real
docker compose logs -f

# Encerrar os serviços
docker compose down
```

Os diretórios `./data`, `./output` e `./config` são montados como volumes, mantendo logs SQLite/Excel (`data/studio_logs.db` e `data/studio_logs.xlsx`) e vídeos editados persistidos no host.

---

## 4. Como subir no GitHub com segurança

O `.gitignore` já protege `.env`, `.venv/`, `data/raw_clips/`, `output/`, `data/*.db` e `data/*.xlsx` para que nenhuma chave de API ou vídeo bruto seja versionado.

```bash
git init
git status                  # confirme que .env e data/raw_clips/ NÃO aparecem
git add .
git commit -m "feat: Gaming Media Studio (Leao do Frenetico & Rei do ARAM)"
git branch -M main
git remote add origin https://github.com/<seu-usuario>/<seu-repositorio>.git
git push -u origin main
```

---

## 5. Arquitetura e Testes

- Mapa visual interativo: `docs/archify_overview.html`
- Diagramas Mermaid e guia técnico: `docs/architecture_archify.md`
- Plano de negócios e governança: `docs/business_plan.md`
- Testes automatizados E2E:

```bash
python3 -m unittest tests/test_pipeline_e2e.py -v
```
# editor-multiagentes-habblaud-agno
