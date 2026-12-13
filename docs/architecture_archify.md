# Arquitetura Visual (Archify) — Gaming Media Studio

> **Visão Interativa no Navegador:** Abra [archify_overview.html](./archify_overview.html) diretamente no navegador para explorar o mapa clicável com entradas, saídas, arquivos e fluxos de dados de cada componente.

---

## 1. Arquitetura de Módulos e Camadas

```mermaid
flowchart TB
    subgraph CONFIG["Camada de Configuracao (config/ e .env)"]
        C1["config/channels.json\nIdentidade, Paletas, Presets 9:16 e 16:9"]
        C2["config/agent_prompts.json\nPrompts Gemini e Schemas JSON"]
        C3[".env\nGEMINI_API_KEY e DRIVE_FOLDER_ID"]
    end

    subgraph INGEST["Ingestao e Triagem (src/ingestion/ e src/analysis/)"]
        I1["drive_sync.py\nCLI gdrive / Fallback Local (READ-ONLY)"]
        I2["clip_analyzer.py\nFFprobe Local + Gemini Multimodal"]
    end

    subgraph AGNO["Time Multiagente Agno (src/agents/)"]
        A0["studio_team.py\nOrquestrador Agno Team"]
        A1["triador\nFiltro de Ruido e Aprovacao"]
        A2["diretor_edicao\nTimestamps, Legendas e Zoom Chat"]
        A3["brand_copy\nTitulos, Copy, Hashtags e Thumb"]
        A4["gatekeeper\nOrcamento, Risco e Criacao de ASKs"]
        AT["tools.py\nFerramentas Tipadas Python"]
    end

    subgraph PROD["Producao de Midia (src/editing/ e src/thumbnails/)"]
        P1["video_editor.py\nFFmpeg 9:16, 16:9 e Compilados"]
        P2["thumb_generator.py\nPillow + FFmpeg (1280x720 e 1080x1920)"]
    end

    subgraph OPS["Orquestracao e Governanca (src/orchestrator/ e src/approval_ui/)"]
        O1["heartbeat.py\nLoop Continuo + Monitor de Orcamento"]
        O2["approvals.py\nMotor de Governanca e Fila de ASKs"]
        O3["app.py\nCentral Desktop CustomTkinter (Alertas Piscantes)"]
        O4["run_studio.py\nCLI Unificada (--ui, --daemon, --run-once, --agno)"]
    end

    subgraph STORAGE["Dados, Acervo e Auditoria (data/ e output/)"]
        S1["data/raw_clips/\nAcervo Imutavel (READ-ONLY)"]
        S2["data/triagem.json\nManifesto de Clipes e Roteiros"]
        S3["data/studio_logs.db + studio_logs.xlsx\nSQLite + Espelho Excel 5 Abas"]
        S4["data/agno_sessions.db\nMemoria e Observabilidade Agno"]
        S5["output/canal/plataforma/\nMP4 + JSON + SRT + PNG Novos"]
    end

    C1 --> I2
    C1 --> P1
    C1 --> P2
    C1 --> O1
    C2 --> I2
    C3 --> I1
    C3 --> I2
    C3 --> A0

    I1 -->|Copia sem alterar origem| S1
    S1 -.->|Somente Leitura| I2
    I2 --> S2
    I2 --> S3

    A0 --> A1 & A2 & A3 & A4
    A1 & A2 & A3 & A4 --> AT
    A0 --> S4
    AT -.->|Somente Leitura| S1
    AT --> P1
    AT --> O2

    S2 --> P1
    S1 -.->|Somente Leitura| P1
    S1 -.->|Somente Leitura| P2
    P1 --> P2
    P1 --> S5
    P2 --> S5
    P1 --> S3

    O4 --> O1 & O3 & A0
    O1 --> I1 & I2 & P1 & O2
    O2 --> S3
    O3 <--> O2
```

---

## 2. Fluxo do Time Multiagente Agno (`src/agents/`)

O framework **Agno** (`agno.agent.Agent`, `agno.team.Team`, `agno.models.google.Gemini`) coordena 4 especialistas com observabilidade completa e histórico persistido em `data/agno_sessions.db`:

```mermaid
sequenceDiagram
    participant U as Usuario / Heartbeat
    participant T as Orquestrador (studio_team)
    participant TR as Triador de Clipes (triador)
    participant DE as Diretor de Zoeira (diretor_edicao)
    participant BC as Brand & Copy (brand_copy)
    participant GK as Gatekeeper / CFO (gatekeeper)
    participant TL as Ferramentas (tools.py)
    participant DB as SQLite/Excel (logger_db.py)

    U->>T: Novo clipe em data/raw_clips/ (READ-ONLY)
    T->>TR: Analisar qualidade tecnica e potencial de humor
    TR->>TL: run_audio_precheck() + analisar clipe
    TL-->>TR: Metadados FFprobe + classificacao (APROVADO ou DESCARTADO_*)
    TR-->>T: Veredito + canal (leao_do_frenetico ou rei_do_aram)

    alt Clipe APROVADO
        T->>DE: Gerar roteiro cirurgico de edicao
        DE-->>T: cut_start/end, legendas ASS/SRT, chat_zoom_moments, frame thumb
        T->>BC: Criar copy e headline no tom do canal
        BC->>TL: get_channel_identity(channel_id)
        TL-->>BC: Paleta, badge, templates e hashtags
        BC-->>T: Titulos por plataforma, legenda, hashtags, thumb_headline
        T->>TL: render_clip_multiplatform() -> output/<canal>/<plataforma>/
        TL-->>T: Caminhos dos MP4, JSON e PNG gerados
        T->>GK: Validar orcamento e criar ASK de publicacao
        GK->>DB: create_ask(POST_PUBLICACAO, status=PENDENTE)
        DB-->>GK: ASK #ID criado (Alerta Piscante ativo)
        GK-->>T: Bloqueado aguardando aprovacao humana
    else Clipe DESCARTADO_*
        T->>DB: Registrar motivo do descarte (sem alterar arquivo original)
    end
```

---

## 3. Pipeline de Mídia (Imutabilidade Absoluta)

> **Regra Inviolável:** O Google Drive (`1sOSeMCUvNx67Npfaz0O_wjlh_PABnpZG`) e a pasta `data/raw_clips/` são **100% READ-ONLY**. Nenhum arquivo original é alterado, movido ou apagado. Toda renderização gera arquivos novos em `output/`.

```mermaid
flowchart LR
    GD["Google Drive\nPasta 1sOSeMCUvNx67Npfaz0O_wjlh_PABnpZG\n(227 MP4 / 13 GB)"]
    SYNC["drive_sync.py\nCLI gdrive + Deduplicacao SHA-256"]
    RAW["data/raw_clips/\nOriginais 1440p\n(IMUTAVEL / READ-ONLY)"]
    FFP["Pre-checagem Local\nffprobe + volumedetect"]
    GEM["Gemini Multimodal\nclip_analyzer.py"]
    DISC["Descartados\nSEM_AUDIO / ATRASADO /\nCHEAT_REVIEW / SEM_QUERER"]
    TRI["data/triagem.json\nClipes APROVADOS + Roteiros"]
    EDIT["video_editor.py (FFmpeg)\nCortes + Zoom Chat + Legendas + Badge"]
    THM["thumb_generator.py (Pillow)\n1280x720 e 1080x1920"]
    OUT["output/<canal>/<plataforma>/\nTikTok | Reels | Shorts (9:16)\nYouTube Individual e Compilado (16:9)"]

    GD -->|Download seguro| SYNC
    SYNC --> RAW
    RAW -.->|Leitura| FFP
    FFP -->|Mudo/Corrompido| DISC
    FFP -->|Audio OK| GEM
    GEM -->|Ruido| DISC
    GEM -->|APROVADO| TRI
    TRI --> EDIT
    RAW -.->|Leitura| EDIT
    RAW -.->|Leitura| THM
    EDIT --> OUT
    EDIT --> THM
    THM --> OUT
```

---

## 4. Ciclo de Heartbeat, Governança e ASKs Piscantes

```mermaid
stateDiagram-v2
    [*] --> AguardandoPulso
    AguardandoPulso --> ExecutandoCiclo: Timer Heartbeat (15 min) ou Botao Rodar Agora
    ExecutandoCiclo --> ChecagemOrcamento: Atualiza custo estimado de API
    ChecagemOrcamento --> AskPiscante: Custo >= 80% do teto ($25/mes)\n[CUSTO_FINANCEIRO]
    ChecagemOrcamento --> PipelineProducao: Dentro do orcamento
    PipelineProducao --> AskPiscante: Novo video/thumb pronto\n[POST_PUBLICACAO]
    PipelineProducao --> ExportaLogs: Sem novos clipes aprovados
    AskPiscante --> AguardandoHumano: Banner Piscante Vermelho/Ambar\n+ Notificacao macOS
    AguardandoHumano --> AprovadoHumano: Clique em APROVAR
    AguardandoHumano --> RejeitadoHumano: Clique em REJEITAR
    AprovadoHumano --> ExportaLogs: Registra auditoria no SQLite
    RejeitadoHumano --> ExportaLogs: Bloqueia acao e registra auditoria
    ExportaLogs --> AguardandoPulso: Sobrescreve data/studio_logs.xlsx
```

---

## 5. Passo a Passo de Execução

1. **Configurar credenciais (`.env`):**
   - Abra o arquivo `.env` na raiz do projeto (`/Users/lucassimoni/.gemini/antigravity/scratch/gaming-media-studio/.env`).
   - Cole sua chave em `GEMINI_API_KEY=sua_chave_aqui`.
   - `GOOGLE_DRIVE_FOLDER_ID` já vem preenchido com `1sOSeMCUvNx67Npfaz0O_wjlh_PABnpZG`.
2. **Instalar dependências Python:**
   ```bash
   cd /Users/lucassimoni/.gemini/antigravity/scratch/gaming-media-studio
   pip install -r requirements.txt
   ```
3. **Executar o estúdio via `run_studio.py`:**
   - **Abrir a Central de Aprovações (Interface Desktop com Asks Piscantes):**
     ```bash
     python3 run_studio.py --ui
     ```
   - **Rodar 1 ciclo completo agora (Ingestão -> Triagem -> Edição -> Thumbs -> ASKs):**
     ```bash
     python3 run_studio.py --run-once
     ```
   - **Rodar em modo contínuo (Heartbeat Daemon em segundo plano):**
     ```bash
     python3 run_studio.py --daemon
     ```
   - **Acionar o Time Multiagente Agno diretamente (com observabilidade no terminal):**
     ```bash
     python3 run_studio.py --agno
     ```
   - **Exportar/atualizar manualmente o Excel de auditoria (`data/studio_logs.xlsx`):**
     ```bash
     python3 run_studio.py --export-logs
     ```
