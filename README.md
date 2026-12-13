<div align="center">

<img src="docs/assets/hero-banner.svg" alt="Editor Multiagentes — Habblaud & Agno" width="100%" />

<br />

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Agno](https://img.shields.io/badge/Agno-v3.3%20Multi--Agent-7C3AED?style=for-the-badge)](https://docs.agno.com/)
[![Gemini](https://img.shields.io/badge/Gemini-3.5%20Flash%20Lite-4285F4?style=for-the-badge&logo=google&logoColor=white)](https://ai.google.dev/)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-9%3A16%20%26%2016%3A9-007808?style=for-the-badge&logo=ffmpeg&logoColor=white)](https://ffmpeg.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose%20Ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![CustomTkinter](https://img.shields.io/badge/CustomTkinter-Desktop%20UI-10B981?style=for-the-badge)](#modos-individuais-run_studiopy)
[![Habblaud](https://img.shields.io/badge/Habblaud-8--bit%20Office-F59E0B?style=for-the-badge)](#escritório-virtual-pixel-art--habblaud)
[![Tests](https://img.shields.io/badge/E2E%20Tests-13%2F13%20Passing-16A34A?style=for-the-badge)](#testes-automatizados-e2e)
[![Read-Only](https://img.shields.io/badge/Raw%20Clips-100%25%20Read--Only-DC2626?style=for-the-badge)](#governança-human-in-the-loop--imutabilidade)

**Estúdio autônomo de produção de mídia gamer com time multiagente Agno, triagem multimodal via Gemini, edição multiplataforma com FFmpeg, Heartbeat contínuo e Escritório Virtual Pixel-Art 8-bit (Habblaud) com ASKs piscantes para aprovação humana.**

[Quickstart em 1 Comando](#-quickstart-em-1-comando) •
[Escritório Virtual Habblaud](#-escritório-virtual-pixel-art--habblaud) •
[Arquitetura](#-arquitetura-do-sistema) •
[Time Multiagente Agno](#-time-multiagente-agno) •
[Docker](#-execução-com-docker) •
[Testes E2E](#-testes-automatizados-e2e)

</div>

---

## 🎯 Visão Geral

O **Editor Multiagentes — Habblaud & Agno** opera dois canais de entretenimento gamer como uma produtora automatizada ponta a ponta:

| Canal | Jogo / Modo | Identidade | Plataformas Alvo |
| --- | --- | --- | --- |
| **Leão do Frenético** (`@leaodofrenetico`) | Valorant — Frenético | Vermelho `#FF4655` + Dourado `#FFB800` • Selo `LEÃO DO FRENÉTICO` | TikTok, Reels, Shorts (9:16) e YouTube (16:9 + Compilados) |
| **Rei do ARAM** (`@reidoaram`) | League of Legends — ARAM | Turquesa `#0AC8B9` + Ouro `#C89B3C` • Selo `REI DO ARAM` | TikTok, Reels, Shorts (9:16) e YouTube (16:9 + Compilados) |

**O problema resolvido:** clipes brutos de gameplay acumulam muito ruído (gravações sem querer, atrasadas, revisões de cheat ou sem microfone). O estúdio automatiza toda a cadeia — **ingestão, pré-checagem técnica, triagem multimodal com IA, cortes precisos, legendas queimadas, zoom no chat, thumbnails e metadados** — mantendo **controle humano absoluto** sobre tudo que envolve publicação, dinheiro ou risco.

---

## 🕹️ Escritório Virtual Pixel-Art — Habblaud

Acompanhe seus agentes trabalhando em tempo real em um escritório retrô 8-bit servido em Python puro (`http://127.0.0.1:4747`), conectado diretamente ao banco SQLite do estúdio:

<div align="center">

<img src="docs/assets/habblaud-preview.svg" alt="Preview animado do Escritório Virtual Pixel-Art Habblaud" width="92%" />

</div>

- **3 salas temáticas:** Sala *Leão do Frenético* (Valorant), Sala *Rei do ARAM* (LoL) e *Sala do CEO / Cofre*.
- **5 agentes pixel-art animados:** `Ingestor`, `Triador IA`, `Diretor Zoeira`, `Brand & Copy` e `Gatekeeper CFO`.
- **ASKs Piscantes em Tempo Real:** sempre que há uma aprovação pendente (`POST_PUBLICACAO`, `CUSTO_FINANCEIRO` ou `ACAO_CRITICA`), o balão **`! ASK !`** e a barra superior piscam em vermelho/âmbar. O operador aprova ou rejeita ao vivo, atualizando SQLite + Excel instantaneamente.

---

## 🏗️ Arquitetura do Sistema (System Design)

```mermaid
flowchart LR
    subgraph EXT["External & APIs"]
        GD["Google Drive\n(Read-Only)"]
        GEM["Gemini 3.5 Flash Lite\n(Fallback Automático)"]
    end

    subgraph STORE["Storage & State"]
        RAW[("data/raw_clips/\n100% Imutável")]
        TRI[("data/triagem.json")]
        DB[("SQLite + Excel Espelho\n5 Abas de Auditoria")]
    end

    subgraph AI["AI Brain — Agno v3.3 Team"]
        AGNO["Orquestrador Agno\nTriador • Diretor • Brand/Copy • Gatekeeper"]
    end

    subgraph MEDIA["Media Engine"]
        PRE["FFprobe + FFmpeg\nPré-checagem de Áudio"]
        EDIT["VideoEditor (FFmpeg)\n9:16 + 16:9 + Compilados"]
        THUMB["ThumbnailGenerator (Pillow)\n1080x1920 & 1280x720"]
        OUT[("output/<canal>/<plataforma>/\nMP4 + JSON + SRT + PNG")]
    end

    subgraph HITL["Control Plane (HITL)"]
        HB["HeartbeatOrchestrator\nCiclo Contínuo + Orçamento"]
        GATE{"ApprovalManager\nASK Piscante?"}
    end

    subgraph UI["User Interfaces"]
        HAB["Habblaud 8-bit (:4747)"]
        DESK["Central Desktop (CustomTkinter)"]
        PLAY["Agno Playground (:7777)"]
    end

    GD -->|SHA-256 Dedupe| RAW
    RAW --> PRE --> GEM --> TRI
    TRI --> AGNO --> EDIT --> THUMB --> OUT
    OUT --> HB --> GATE
    GATE -->|PENDENTE| HAB
    GATE -->|PENDENTE| DESK
    AGNO -.-> PLAY
    HAB -->|APROVADO / REJEITADO| DB
    DESK -->|APROVADO / REJEITADO| DB
    HB --> DB
```

> Explore o diagrama interativo de System Design (com zoom, destaque de fluxos e inspetor de componentes) em [`docs/archify_overview.html`](docs/archify_overview.html) e a documentação técnica em [`docs/architecture_archify.md`](docs/architecture_archify.md).

---

## 🤖 Time Multiagente Agno

Construído sobre **Agno v3.3** (`Agent` + `Team` em modo `coordinate`) com histórico persistido em SQLite (`data/agno_sessions.db`) e ferramentas tipadas 100% read-only sobre os clipes originais:

| Agente | Responsabilidade | Ferramentas Principais |
| --- | --- | --- |
| **`triador`** (Triador de Clipes) | Separa `APROVADO` de ruídos (`DESCARTADO_SEM_AUDIO`, `DESCARTADO_ATRASADO`, `DESCARTADO_CHEAT_REVIEW`, `DESCARTADO_SEM_QUERER`) | `listar_clipes_disponiveis`, `inspecionar_clipe_tecnico`, `executar_triagem_multimodal_clipe` |
| **`diretor_edicao`** (Diretor de Zoeira) | Define ritmo de corte, legendas estilizadas e momentos de zoom no chat para 9:16 e 16:9 | `consultar_identidade_canal`, `renderizar_clipe_multiplataforma` |
| **`brand_copy`** (Brand & Copy) | Gera títulos virais, legendas de post, hashtags por plataforma e headlines de thumbnail | `consultar_identidade_canal` |
| **`gatekeeper`** (Gatekeeper / CFO) | Audita orçamento mensal de API, aplica governança e abre ASKs bloqueantes para aprovação humana | `consultar_regras_governanca_e_orcamento`, `registrar_ask_aprovacao`, `listar_asks_pendentes` |

---

## 🛡️ Governança Human-in-the-Loop & Imutabilidade

| Ação | Execução | Regra de Auditoria |
| --- | --- | --- |
| Sincronização, pré-checagem, triagem, edição e geração de thumbs | **Autônoma** (Heartbeat contínuo) | Log completo em SQLite + espelho `data/studio_logs.xlsx` (5 abas) |
| **`POST_PUBLICACAO`** (publicação em TikTok, Reels, Shorts, YouTube) | **Bloqueada — ASK Piscante** | Exige aprovação explícita (`APROVADO`) no Habblaud, Desktop UI ou CLI |
| **`CUSTO_FINANCEIRO`** (alerta/limite de orçamento API, ads, gastos) | **Bloqueada — ASK Piscante** | Dispara alerta ao atingir `80%` ou `100%` de `monthly_api_budget_usd` |
| **`ACAO_CRITICA`** (deleções, mudanças estruturais) | **Bloqueada — ASK Piscante** | Nunca executa automaticamente; exige decisão humana auditada |

> **Imutabilidade Garantida:** todos os arquivos no Google Drive e em `data/raw_clips/` são tratados estritamente como **Read-Only**. Nenhuma edição sobrescreve, move ou apaga originais.

### Destaques de Engenharia
- **Imutabilidade Read-Only:** sincronização via `gdrive readonly` + validação de hash SHA-256; nenhuma operação altera ou deleta originais.
- **Auditoria SQLite + Espelho Excel (5 abas):** toda execução, clipe analisado, corte gerado, pulso de heartbeat e decisão de ASK é gravada em `data/studio_logs.db` e espelhada atomicamente em `data/studio_logs.xlsx`.
- **Fallback Automático de Modelos Gemini:** usa `gemini-3.5-flash-lite` como padrão com fallback transparente para `gemini-2.5-flash-lite` / `gemini-2.5-flash` em caso de `404` ou indisponibilidade, sem re-upload do vídeo.
- **Pronto para Produção em Docker:** `Dockerfile` com Python 3.11 + FFmpeg completo e `docker-compose.yml` orquestrando 3 serviços isolados sem embutir segredos na imagem.

---

## 🚀 Quickstart em 1 Comando

### 1. Configure sua chave de API

```bash
cp .env.example .env
# Edite .env e preencha GEMINI_API_KEY=<sua_chave>
```

### 2. Suba TUDO com um único comando

```bash
./init_studio.sh
```

O script `./init_studio.sh` executa automaticamente:
1. Cria/ativa `.venv` e instala `requirements.txt` (com cache inteligente por SHA-256).
2. Abre o diagrama interativo **Archify System Design** (`docs/archify_overview.html`) no navegador.
3. Executa 1 ciclo inicial rápido do Heartbeat (`--run-once --max-downloads 0`) usando os clipes locais em `data/raw_clips/`.
4. Sobe o **Agno Playground / AgentOS** em background (`http://127.0.0.1:7777`).
5. Sobe e abre no navegador a **Central Única Habblaud 8-bit** (`http://127.0.0.1:4747`) com botão **▶ Rodar Ciclo**, player de vídeo embutido e **ASKs piscantes** (pressione `Ctrl+C` no terminal para encerrar tudo).

> Opcionalmente, a interface desktop em CustomTkinter continua disponível de forma independente via `python run_studio.py --ui`.

---

## 💻 Modos Individuais (`run_studio.py`)

| Comando | Descrição |
| --- | --- |
| `python run_studio.py --all` | Orquestra Archify + ciclo inicial + Agno Playground (`:7777`) + Central Única **Habblaud** (`:4747`) |
| `python run_studio.py --habblaud` | Sobe apenas a Central Única **Habblaud** (`http://127.0.0.1:4747`) com 5 agentes, player de vídeo e `▶ Rodar Ciclo` |
| `python run_studio.py --ui` | *(Opcional)* Abre a Central Desktop em **CustomTkinter** (tema cinza claro, barra de progresso e ASKs piscantes) |
| `python run_studio.py --run-once` | Executa 1 ciclo completo do pipeline (Drive -> Triagem -> Edição -> Thumbs -> ASKs -> Excel) |
| `python run_studio.py --run-once --max-downloads 0` | Executa 1 ciclo rápido usando apenas os clipes já presentes em `data/raw_clips/` |
| `python run_studio.py --daemon` | Roda o daemon contínuo de Heartbeat no terminal (`--interval-minutes N`) |
| `python run_studio.py --agno` | Inicia o time multiagente **Agno** em modo interativo (`--agno-describe` ou `--agno-playground`) |
| `python run_studio.py --list-asks` | Lista os ASKs pendentes no terminal (`--approve <UID>` / `--reject <UID>`) |
| `python run_studio.py --export-logs` | Gera/sobrescreve `data/studio_logs.xlsx` a partir das 5 tabelas do SQLite |

---

## 🐳 Execução com Docker

O projeto inclui `Dockerfile` (Python 3.11 + FFmpeg completo + fontes, sem copiar `.env`) e `docker-compose.yml` com **3 serviços prontos**:

- **`studio-daemon`**: Heartbeat contínuo + pipeline de vídeo/áudio/logs.
- **`habblaud-office`**: Escritório Virtual Pixel-Art na porta `4747`.
- **`agno-playground`**: Interface web do time multiagente na porta `7777`.

```bash
docker compose up -d --build
docker compose logs -f
```

Volumes montados (`./data`, `./output`, `./config`) mantêm vídeos editados e auditoria SQLite/Excel persistidos no host.

---

## 🧪 Testes Automatizados E2E

A suíte [`tests/test_pipeline_e2e.py`](tests/test_pipeline_e2e.py) valida contratos JSON, SQLite + exportação Excel (5 abas), imutabilidade de originais, renderização real FFmpeg 9:16/16:9/compilados + Pillow thumbs, bloqueio/aprovação/rejeição de ASKs, Heartbeat, time Agno e servidor HTTP do Habblaud:

```bash
python3 -m unittest tests/test_pipeline_e2e.py -v
# Ran 13 tests — OK
```

---

## 📁 Estrutura do Projeto

```text
.
├── config/                  # Identidade dos 2 canais (channels.json) e prompts Gemini (agent_prompts.json)
├── docs/                    # Plano de negócios, Archify (MD + HTML interativo) e SVGs animados
├── src/
│   ├── agents/              # Time multiagente Agno (studio_team.py + tools.py)
│   ├── analysis/            # Pré-checagem FFprobe/FFmpeg + triagem multimodal Gemini (clip_analyzer.py)
│   ├── approval_ui/         # Central Desktop em CustomTkinter com ASKs piscantes (app.py)
│   ├── editing/             # Editor FFmpeg multiplataforma 9:16, 16:9 e compilados (video_editor.py)
│   ├── habblaud_office/     # Escritório Virtual Pixel-Art 8-bit (server.py + office.html)
│   ├── ingestion/           # Sincronização Read-Only Google Drive + dedupe SHA-256 (drive_sync.py)
│   ├── orchestrator/        # Motor de governança (approvals.py) e Heartbeat contínuo (heartbeat.py)
│   ├── storage/             # Auditoria SQLite + espelho automático Excel (logger_db.py)
│   └── thumbnails/          # Gerador Pillow 16:9 e 9:16 com selos dos canais (thumb_generator.py)
├── tests/                   # Suíte automatizada End-to-End (test_pipeline_e2e.py)
├── Dockerfile               # Imagem Python 3.11 + FFmpeg completo
├── docker-compose.yml       # Orquestração studio-daemon + habblaud-office + agno-playground
├── init_studio.sh           # Inicializador único (1 comando para subir tudo)
└── run_studio.py            # CLI unificada do estúdio
```

---

## 👤 Autor

**Lucas Simoni** ([@lucassimoni98](https://github.com/lucassimoni98))

<div align="center">

Feito para operar canais gamer com engenharia de software, agentes autônomos e governança real •
[Repositório no GitHub](https://github.com/lucassimoni98/editor-multiagentes-habblaud-agno)

</div>
